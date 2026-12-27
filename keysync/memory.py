# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""只读内存视图：特征码/偏移、FF14Memory、角色名与传送数据读取辅助。"""

import ctypes
import math
import re
import struct
import threading

from .common import MODULEINFO, enumerate_ffxiv_windows, kernel32, psapi
from .config import sanitize_character_name
from .inject import find_process_module


# 特征码解析结果缓存：同一游戏进程生命周期内静态地址不变，避免每次读取重复全模块扫描。
# key = (pid, module_base, module_size)，仅缓存解析出的整数地址，不共享进程句柄。
_PREPARE_CACHE = {}
_PREPARE_CACHE_LOCK = threading.Lock()
_LAST_DETECTED_CHARACTERS = []
_LAST_DETECTED_LOCK = threading.Lock()


# -------------------- 坐标读取（外部只读内存，不写游戏内存） --------------------
# 特征码与偏移基于 FFXIVClientStructs main，已用当前国服 ffxiv_dx11.exe 实测唯一命中。
# 游戏更新后若命中数异常，程序会提示并回退为纯镜像同步，不会尝试写入或猜测地址。
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400

SIG_CHARACTER_MANAGER = "8B D0 48 8D 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 85 C0 0F 84 ?? ?? ?? ?? 48 8B D0"
SIG_GAME_MAIN = "48 8D 0D ?? ?? ?? ?? 0F 28 F2 48 89 44 24 ??"
SIG_CONTROL = "4C 8D 35 ?? ?? ?? ?? 48 8B 09"
# FFXIVClientStructs UIState.Instance()：用于读取以太之光解锁位图（国服当前版本实测唯一命中）
SIG_UI_STATE = "48 8D 0D ?? ?? ?? ?? 45 33 C0 BA ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8B 0D ?? ?? ?? ?? BA"
OFF_UI_STATE_UNLOCKED_AETHERYTES = 0x1A050  # FixedSizeArray30<byte>，240 bit，按 Aetheryte 行号索引
UI_STATE_UNLOCKED_BYTES = 30
# FFXIVClientStructs Telepo.Instance()：包含完整的可见传送列表（住宅条目 + 静态以太之光，顺序与传送界面一致）
SIG_TELEPO = "48 8D 0D ?? ?? ?? ?? 48 8B 12"
OFF_TELEPO_TELEPORT_LIST = 0x10       # StdVector<TeleportInfo>：begin/end/capacity 三个指针
OFF_TELEPO_ACTIVE_REQUEST = 0x51      # bool：是否有正在进行的传送请求/读图
TELEPORT_INFO_SIZE = 0x20
# Framework -> UIModule -> RaptureAtkModule -> AgentModule -> AgentTeleport（AgentId.Teleport = 52）
SIG_FRAMEWORK = "48 8B 1D ?? ?? ?? ?? 8B 7C 24"
OFF_FRAMEWORK_UIMODULE = 0x2B68
OFF_UIMODULE_RAPTURE_ATK = 0xD2690
OFF_RAPTURE_AGENT_MODULE = 0x12438
OFF_AGENT_MODULE_AGENTS = 0x20
AGENT_ID_TELEPORT = 52
OFF_AGENT_TELEPORT_CONTEXT = 0x58
OFF_AGENT_TELEPORT_PENDING = 0x5C
OFF_AGENT_TELEPORT_COUNT = 0x60
OFF_AGENT_TELEPORT_LIST = 0x68
# Character + 0x1A0 处是 CharacterData：Health +0x0C / MaxHealth +0x10 / Flags +0x34（bit1 = InCombat）
OFF_CHARACTER_HP = 0x1AC
OFF_CHARACTER_MAX_HP = 0x1B0
OFF_CHARACTER_DATA_FLAGS = 0x1D4

OFF_CHAR_MGR_BATTLE_CHARAS = 0x50   # Character* BattleCharas[100]，slot 0 为本地玩家
OFF_CHARACTER_NAME = 0x30
OFF_CHARACTER_ENTITY = 0x78
OFF_CHARACTER_POSITION = 0xB0       # x, y(高度), z 三个 float
OFF_CHARACTER_ROTATION = 0xC0
OFF_GAME_MAIN_LOAD_STATE = 0x4100   # 2 = 地图已加载
OFF_GAME_MAIN_TERRITORY = 0x4108
OFF_GAME_MAIN_MAP = 0x4120
OFF_CONTROL_LOCAL_PLAYER = 0x76A0
OFF_CAMERA_DIR_H = 0x140            # 镜头水平朝向（弧度）
OFF_CAMERA_DIR_V = 0x144
OFF_CAMERA_DISTANCE = 0x124

VK_W = 0x57
VK_LEFT = 0x25
VK_RIGHT = 0x27
# 自动校准接管期间由程序自己控制的键（移动与转向）；其余按键（技能/跳跃/疾跑/侧键等）照常镜像
CALIB_BLOCKED_VKS = frozenset((VK_W, 0x41, 0x53, 0x44, VK_LEFT, VK_RIGHT, 0x26, 0x28))

CALIB_TICK = 0.05          # 校准轮询周期（秒）
CALIB_STOP_DIST = 0.9      # 到位判定（码）
CALIB_TURN_START = 0.16    # 开始转向的朝向误差（弧度，约 9°）
CALIB_TURN_STOP = 0.07     # 停止转向的误差（弧度，约 4°，滞回避免抖动）
CALIB_TURN_PIVOT = 0.85    # 行走中误差超过该值时先停下原地转向（约 49°）
CALIB_TURN_WALK_ON = 0.50  # 原地转向后误差降到该值以下即开始边走边微调（约 29°）
CALIB_TRAIL_GAP = 0.15     # 主号轨迹采样间隔（秒）
CALIB_TRAIL_MAX_AGE = 25.0  # 轨迹保留时长（秒）
CALIB_CONNECT_BACKOFF = 15.0  # 特征码/进程连接失败后的重试间隔（秒）
CALIB_READ_BACKOFF = 3.0      # 读取快照失败后的重连间隔（秒）
CALIB_SWITCH_GRACE = 0.8      # 切换主号后的稳定期（秒），期间不接管旧主号
AUTO_START_DELAY_MS = 5000    # 开启“启动时自动开始同步”后，识别到窗口再等待的时间（毫秒）


def _wrap_pi(a):
    """把角度差归一化到 [-π, π]。"""
    while a > math.pi:
        a -= 2 * math.pi
    while a < -math.pi:
        a += 2 * math.pi
    return a


def _compile_sig(sig):
    parts = []
    for p in sig.split():
        parts.append(b"." if p == "??" else re.escape(bytes([int(p, 16)])))
    return re.compile(b"".join(parts), re.S)


class FF14Memory:
    """单个 FF14 进程的只读内存视图：解析静态地址并读取角色坐标/镜头/地图。"""

    def __init__(self, pid):
        self.pid = int(pid)
        self.handle = kernel32.OpenProcess(
            PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, self.pid)
        if not self.handle:
            raise RuntimeError("OpenProcess 失败（错误码 %d），请以管理员身份运行"
                               % ctypes.get_last_error())
        found = find_process_module(self.handle, "ffxiv_dx11.exe")
        if not found:
            self.close()
            raise RuntimeError("未找到 ffxiv_dx11.exe 主模块")
        _path, self.base = found
        info = MODULEINFO()
        if not psapi.GetModuleInformation(self.handle, ctypes.c_void_p(self.base),
                                          ctypes.byref(info), ctypes.sizeof(info)):
            self.close()
            raise RuntimeError("GetModuleInformation 失败（错误码 %d）"
                               % ctypes.get_last_error())
        self.size = int(info.SizeOfImage)
        self.character_manager = 0
        self.game_main = 0
        self.control = 0
        self.ui_state = 0
        self.telepo = 0
        self.agent_teleport = 0
        self._ready = False

    def close(self):
        if self.handle:
            try:
                kernel32.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None

    # ---------- 基础读取 ----------
    def read(self, addr, size):
        buf = ctypes.create_string_buffer(size)
        n = ctypes.c_size_t(0)
        if not kernel32.ReadProcessMemory(self.handle, ctypes.c_void_p(addr), buf, size,
                                          ctypes.byref(n)):
            raise OSError("ReadProcessMemory 0x%X 失败（错误码 %d）"
                          % (addr, ctypes.get_last_error()))
        return buf.raw[:n.value]

    def u32(self, addr):
        return struct.unpack("<I", self.read(addr, 4))[0]

    def f32(self, addr):
        return struct.unpack("<f", self.read(addr, 4))[0]

    def ptr(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    # ---------- 特征码扫描 ----------
    def scan(self, sig, chunk=8 * 1024 * 1024):
        pat = _compile_sig(sig)
        hits = []
        overlap = 256
        tail = b""
        offset = 0
        while offset < self.size:
            n = min(chunk, self.size - offset)
            try:
                data = self.read(self.base + offset, n)
            except OSError:
                offset += n
                continue
            buf = tail + data
            for m in pat.finditer(buf):
                hits.append(self.base + offset - len(tail) + m.start())
            tail = buf[-overlap:]
            offset += n
        return hits

    def resolve(self, sig, lea_offset):
        """解析 RIP 相对 LEA：返回 (命中地址, 目标静态对象地址)。"""
        hits = self.scan(sig)
        if len(hits) != 1:
            raise RuntimeError("特征码命中 %d 处（应为 1 处），游戏可能已更新" % len(hits))
        hit = hits[0]
        disp = struct.unpack("<i", self.read(hit + lea_offset + 3, 4))[0]
        return hit, hit + lea_offset + 7 + disp

    def prepare(self):
        key = (self.pid, self.base, self.size)
        cached = None
        with _PREPARE_CACHE_LOCK:
            cached = _PREPARE_CACHE.get(key)
        if cached is not None:
            self.character_manager = cached["character_manager"]
            self.game_main = cached["game_main"]
            self.control = cached["control"]
            self.ui_state = cached["ui_state"]
            self.telepo = cached["telepo"]
            self.agent_teleport = cached["agent_teleport"]
            # 轻量校验读取，确认缓存地址仍可读且地图 ID 合理；失败则重新解析
            try:
                territory = self.u32(self.game_main + OFF_GAME_MAIN_TERRITORY)
                if 0 < territory < 100000:
                    self._ready = True
                    return
            except Exception:
                pass
        _h1, self.character_manager = self.resolve(SIG_CHARACTER_MANAGER, 2)
        _h2, self.game_main = self.resolve(SIG_GAME_MAIN, 0)
        _h3, self.control = self.resolve(SIG_CONTROL, 0)
        # UIState 仅用于自动校验/实时读取传送解锁位图；解析失败不影响坐标校准与同步
        self.ui_state = 0
        try:
            _h4, self.ui_state = self.resolve(SIG_UI_STATE, 0)
        except Exception:
            self.ui_state = 0
        self.telepo = 0
        try:
            _h5, self.telepo = self.resolve(SIG_TELEPO, 0)
        except Exception:
            self.telepo = 0
        self.agent_teleport = 0
        try:
            _hf, fw_addr = self.resolve(SIG_FRAMEWORK, 0)
            fw = self.ptr(fw_addr)
            ui_mod = self.ptr(fw + OFF_FRAMEWORK_UIMODULE) if fw else 0
            if ui_mod:
                agent_module = ui_mod + OFF_UIMODULE_RAPTURE_ATK + OFF_RAPTURE_AGENT_MODULE
                ap = self.ptr(agent_module + OFF_AGENT_MODULE_AGENTS + AGENT_ID_TELEPORT * 8)
                if ap:
                    self.agent_teleport = ap
        except Exception:
            self.agent_teleport = 0
        territory = self.u32(self.game_main + OFF_GAME_MAIN_TERRITORY)
        if not (0 < territory < 100000):
            raise RuntimeError("地图 ID 校验失败（读到 %d）" % territory)
        self._ready = True
        # 仅当传送所需的 UIState/Telepo 也解析成功时缓存；局部失败时保留下次重试机会
        if self.ui_state and self.telepo:
            with _PREPARE_CACHE_LOCK:
                _PREPARE_CACHE[key] = {
                    "character_manager": self.character_manager,
                    "game_main": self.game_main,
                    "control": self.control,
                    "ui_state": self.ui_state,
                    "telepo": self.telepo,
                    "agent_teleport": self.agent_teleport,
                }

    def unlocked_aetheryte_ids(self):
        """只读读取 UIState 以太之光解锁位图，返回已置位的 Aetheryte 行号集合；不可用时返回 None。"""
        if not self._ready:
            self.prepare()
        if not self.ui_state:
            return None
        try:
            raw = self.read(self.ui_state + OFF_UI_STATE_UNLOCKED_AETHERYTES, UI_STATE_UNLOCKED_BYTES)
        except OSError:
            return None
        if len(raw) < UI_STATE_UNLOCKED_BYTES:
            return None
        return {i for i in range(UI_STATE_UNLOCKED_BYTES * 8)
                if raw[i >> 3] & (1 << (i & 7))}

    def teleport_active(self):
        """Telepo.ActiveTeleportRequest：传送确认后/读图中为 True；不可用返回 False。"""
        if not self._ready:
            self.prepare()
        if not self.telepo:
            return False
        try:
            return bool(self.read(self.telepo + OFF_TELEPO_ACTIVE_REQUEST, 1)[0])
        except OSError:
            return False

    def agent_teleport_state(self):
        """读取 AgentTeleport 状态（菜单是否打开、条目数、待确认目的地）；不可用返回 None。"""
        if not self._ready:
            self.prepare()
        if not self.agent_teleport:
            return None
        try:
            raw = self.read(self.agent_teleport + OFF_AGENT_TELEPORT_CONTEXT, 0x18)
            count = struct.unpack_from("<i", raw, OFF_AGENT_TELEPORT_COUNT - OFF_AGENT_TELEPORT_CONTEXT)[0]
            if count < 0 or count > 400:
                return None
            return {
                "context_menu_index": raw[0],
                "pending_aetheryte_id": raw[OFF_AGENT_TELEPORT_PENDING - OFF_AGENT_TELEPORT_CONTEXT],
                "aetheryte_count": count,
                "list_ptr": struct.unpack_from(
                    "<Q", raw, OFF_AGENT_TELEPORT_LIST - OFF_AGENT_TELEPORT_CONTEXT)[0],
            }
        except Exception:
            return None

    def teleport_list(self):
        """只读读取 Telepo.TeleportList，返回可见传送列表（含住宅条目，索引与传送界面顺序一致）；失败返回 None。"""
        if not self._ready:
            self.prepare()
        if not self.telepo:
            return None
        try:
            raw = self.read(self.telepo + OFF_TELEPO_TELEPORT_LIST, 24)
            begin, end, _cap = struct.unpack("<QQQ", raw)
            if not begin or end < begin:
                return []
            count = (end - begin) // TELEPORT_INFO_SIZE
            if count <= 0 or count > 300:
                return None
            data = self.read(begin, count * TELEPORT_INFO_SIZE)
            entries = []
            for i in range(count):
                rec = data[i * TELEPORT_INFO_SIZE:(i + 1) * TELEPORT_INFO_SIZE]
                aid, gil, terr = struct.unpack_from("<IIH", rec, 0)
                estate = struct.unpack_from("<I", rec, 0x0C)[0]
                ward, plot, sub = struct.unpack_from("<BBB", rec, 0x18)
                entries.append({
                    "index": i,
                    "aetheryte_id": aid,
                    "gil": gil,
                    "territory": terr,
                    "estate_type": estate,
                    "ward": ward,
                    "plot": plot,
                    "sub_index": sub,
                })
            return entries
        except Exception:
            return None

    # ---------- 快照 ----------
    def snapshot(self):
        if not self._ready:
            self.prepare()
        load_state = self.u32(self.game_main + OFF_GAME_MAIN_LOAD_STATE)
        territory = self.u32(self.game_main + OFF_GAME_MAIN_TERRITORY)
        map_id = self.u32(self.game_main + OFF_GAME_MAIN_MAP)
        char_ptr = self.ptr(self.character_manager + OFF_CHAR_MGR_BATTLE_CHARAS)
        if not char_ptr:
            return {"ok": False, "reason": "角色列表为空"}
        pos = struct.unpack("<3f", self.read(char_ptr + OFF_CHARACTER_POSITION, 12))
        rot = self.f32(char_ptr + OFF_CHARACTER_ROTATION)
        entity = self.u32(char_ptr + OFF_CHARACTER_ENTITY)
        name = ""
        try:
            raw_name = self.read(char_ptr + OFF_CHARACTER_NAME, 64)
            name = raw_name.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
        except Exception:
            name = ""
        hp = max_hp = 0
        in_combat = False
        try:
            hp = self.u32(char_ptr + OFF_CHARACTER_HP)
            max_hp = self.u32(char_ptr + OFF_CHARACTER_MAX_HP)
            in_combat = bool(self.read(char_ptr + OFF_CHARACTER_DATA_FLAGS, 1)[0] & 0x02)
        except OSError:
            hp = max_hp = 0
            in_combat = False
        dir_h = 0.0
        cam = 0
        try:
            cam = self.ptr(self.control)
            if cam:
                dir_h = self.f32(cam + OFF_CAMERA_DIR_H)
        except OSError:
            cam = 0
        if not all(math.isfinite(v) and abs(v) < 50000 for v in pos) or not math.isfinite(dir_h):
            return {"ok": False, "reason": "坐标数据异常"}
        return {
            "ok": True,
            "pos": pos,
            "rot": rot,
            "entity": entity,
            "name": name,
            "hp": hp,
            "max_hp": max_hp,
            "dead": bool(max_hp > 0 and hp == 0),
            "in_combat": in_combat,
            "teleporting": self.teleport_active(),
            "dir_h": dir_h,
            "camera": bool(cam),
            "territory": territory,
            "map_id": map_id,
            "loaded": load_state == 2,
        }


TELEPORT_TICK = 0.25             # 自动传送轮询周期（秒）
TELEPORT_STABLE = 1.5            # 跨图状态持续多久才触发（秒）
TELEPORT_FAIL_COOLDOWN = 30.0    # 传送失败后的冷却（秒），避免重复打开菜单
TELEPORT_OPEN_WAIT = 0.8         # 无法读取 AgentTeleport 时，打开传送菜单后的固定等待（秒）
TELEPORT_CLOSE_WAIT = 0.5        # 无法读取 AgentTeleport 时，ESC 关闭传送菜单后的固定等待（秒）
TELEPORT_MENU_TIMEOUT = 1.8      # 有 AgentTeleport 状态时，等待菜单打开/关闭的上限（秒）
TELEPORT_NAV_SETTLE = 0.25       # 菜单重开后/最后一次下移后到确认前的稳定等待（秒）
TELEPORT_NAV_HOLD = 0.09         # 导航键按下时长（秒）；后台低帧率下需跨过至少一帧，避免按键被吞
TELEPORT_NAV_GAP = 0.07          # 导航键抬起后的间隔（秒）；需让低帧率游戏采样到抬起，避免连按被合并
TELEPORT_CONFIRM_WAIT = 1.0      # 第一次确认后观察是否开始传送的等待（秒）
TELEPORT_RETRY_GRACE = 10.0      # 未观察到读图/地图变化时补按一次确认的等待（秒；确认后咏唱/传送约 7~8 秒才进入读图，不能过早补按）
TELEPORT_CONFIRM_RETRIES = 1     # 确认后未开始传送时最多补按确认的次数
TELEPORT_LAND_TIMEOUT = 30.0     # 等待落地校验超时（秒）
TELEPORT_NAV_DOWN_VK = 0x62      # 小键盘 2
TELEPORT_NAV_OK_VK = 0x60        # 小键盘 0


def get_last_detected_character_names():
    """返回最近一次 detect_ffxiv_character_names 的结果副本（供弹窗先展示缓存、后台刷新）。"""
    with _LAST_DETECTED_LOCK:
        return list(_LAST_DETECTED_CHARACTERS)


def detect_ffxiv_character_names():
    """只读扫描当前 FF14 窗口的角色名，返回 [(hwnd, pid, name), ...]（用于自动传送角色绑定）。"""
    out = []
    for hwnd, pid, _title in enumerate_ffxiv_windows():
        name = ""
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            snap = mem.snapshot()
            if snap and snap.get("ok"):
                name = str(snap.get("name") or "")
        except Exception:
            name = ""
        finally:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
        out.append((hwnd, pid, name))
    with _LAST_DETECTED_LOCK:
        _LAST_DETECTED_CHARACTERS[:] = list(out)
    return out


def _ordered_windows_for_name(want):
    """优先返回最近检测到该角色名的窗口，减少在多个客户端间的无谓遍历。"""
    windows = list(enumerate_ffxiv_windows())
    with _LAST_DETECTED_LOCK:
        pid_names = {pid: str(nm or "").strip() for _h, pid, nm in _LAST_DETECTED_CHARACTERS}
    preferred = [w for w in windows if pid_names.get(w[1]) == want]
    others = [w for w in windows if w not in preferred]
    return preferred + others


def read_character_teleport_data(character_name):
    """按角色名只读读取（解锁位图, Telepo 传送列表）；失败返回 (None, None)。"""
    want = sanitize_character_name(character_name)
    if not want:
        return None, None
    for _hwnd, pid, _title in _ordered_windows_for_name(want):
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            snap = mem.snapshot()
            if snap and snap.get("ok") and str(snap.get("name") or "").strip() == want:
                return mem.unlocked_aetheryte_ids(), mem.teleport_list()
        except Exception:
            pass
        finally:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
    return None, None


def read_teleport_data_for_names(character_names):
    """批量读取多个角色的传送数据：每个 FF14 窗口只打开一次；返回 {name: (ids, entries)}。"""
    wants = []
    for raw in character_names or []:
        nm = sanitize_character_name(raw)
        if nm and nm != "未绑定" and nm not in wants:
            wants.append(nm)
    result = {nm: (None, None) for nm in wants}
    remaining = set(wants)
    if not remaining:
        return result
    for _hwnd, pid, _title in enumerate_ffxiv_windows():
        if not remaining:
            break
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            snap = mem.snapshot()
            if snap and snap.get("ok"):
                name = str(snap.get("name") or "").strip()
                if name in remaining:
                    result[name] = (mem.unlocked_aetheryte_ids(), mem.teleport_list())
                    remaining.discard(name)
        except Exception:
            pass
        finally:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
    return result


def read_unlocked_aetherytes_for_character(character_name):
    """按角色名只读读取其 UIState 以太之光解锁位图，返回 Aetheryte 行号集合；失败返回 None。"""
    ids, _entries = read_character_teleport_data(character_name)
    return ids
