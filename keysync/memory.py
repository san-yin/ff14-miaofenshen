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
# Client::Game::HousingManager（FFXIVClientStructs）：静态指针 + 当前室外/室内住宅区域 + 名下房屋槽位
SIG_HOUSING_MANAGER = "48 89 1D ?? ?? ?? ?? EB 07"
OFF_HOUSING_MANAGER_CURRENT = 0x00
OFF_HOUSING_MANAGER_OUTDOOR = 0x08
OFF_HOUSING_MANAGER_INDOOR = 0x10
OFF_HOUSING_HOUSE_ID = 0x125D0          # OutdoorTerritory / IndoorTerritory 的 HouseId 偏移
OFF_HOUSING_OUTDOOR_HOUSE_UNIT = 0x125D8  # OutdoorTerritory.HouseUnit（站在空地为 0xFF）
OWNED_HOUSING_HOUSEID_OFFSET = 0xB8     # 相对 HousingManager 静态指针槽地址的 5 个房屋槽位 HouseId
OWNED_HOUSING_SLOT_STRIDE = 0x18
OWNED_HOUSING_SLOT_KEYS = (
    ("personal", 0), ("apartment", 1), ("fc", 2), ("shared1", 3), ("shared2", 4),
)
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
# 传送菜单窗口（AddonTeleport / AtkComponentTreeList）只读校验（国服当前版本实测布局）
OFF_RAPTURE_ATK_UNIT_MANAGER = 0x13460
OFF_ATK_UNIT_MANAGER_ALL_LOADED = 0x6900
ATK_UNIT_LIST_HEADER = 0x8
ATK_UNIT_LIST_MAX = 256
OFF_ATK_UNIT_NAME = 0x8
OFF_ATK_UNIT_FLAGS = 0x198
ATK_UNIT_VISIBILITY_SHIFT = 20
ATK_UNIT_VISIBILITY_MASK = 0xF
ATK_UNIT_VISIBLE_BIT = 0x1
ADDON_TELEPORT_NAME = "Teleport"
OFF_ADDON_TELEPORT_TREE_LIST = 0x378
OFF_ATK_TREE_LIST_LENGTH = 0x120
OFF_ATK_TREE_LIST_SELECTED_A = 0x13C
OFF_ATK_TREE_LIST_SELECTED_B = 0x140
OFF_ATK_TREE_LIST_ITEMS = 0x1B0
ATK_TREE_ITEM_HEADER_MASK = 0x06      # Group | SectionHeader，均不是可选传送目的地
ATK_TREE_ITEM_READ_OFFSET = 0x43      # 从 type 开始读 3 字节（type/depth/hidden）
# 队伍成员只读视图：Client::Game::Group::GroupManager（静态对象）+ MainGroup
# 实测 MainGroup 起始为 GroupManager+0x20；MemberCount 限定有效槽位，其余槽位会残留历史成员数据不可用
SIG_GROUP_MANAGER = "33 D2 48 8D 0D ?? ?? ?? ?? 33 DB"
OFF_GROUP_MANAGER_MAIN_GROUP = 0x0020
GROUP_MAX_MEMBERS = 8
GROUP_PARTY_MEMBER_SIZE = 0x490
OFF_GROUP_MEMBER_COUNT = 0x7FDC
OFF_PARTY_MEMBER_CONTENT_ID = 0x3F8
OFF_PARTY_MEMBER_NAME = 0x41C
PARTY_MEMBER_NAME_BYTES = 64
# 通用确认弹窗 SelectYesno（队伍邀请/传送邀请共用，只读识别）
ADDON_SELECT_YESNO_NAME = "SelectYesno"
OFF_ADDON_YESNO_ATK_VALUES = 0x178      # AtkUnitBase.AtkValues：第 0 项为提示文本
OFF_ADDON_YESNO_CACHED_STRINGS = 0x180  # AtkUnitBase.CachedAtkValueStrings 备用文本来源
YESNO_TEXT_MAX_BYTES = 512
PARTY_INVITE_PREFIX = "确定要加入"
PARTY_INVITE_SUFFIXES = ("的小队吗？", "的小队吗?")
TELEPORT_INVITE_PREFIX = "要接受前往"
TELEPORT_INVITE_SUFFIXES = ("的传送邀请吗？", "的传送邀请吗?")
# “进入副本”确认窗：任务搜索器匹配成功后的参加确认，文本是副本名（非固定句式），只能按界面名+可见性识别
ADDON_CONTENTS_FINDER_CONFIRM_NAME = "ContentsFinderConfirm"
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
CALIB_STUCK_COOLDOWN = 10.0  # 被地形挡住/长时间无法靠近时的暂停时长（秒）；留出房区选列表/传送时间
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
# 镜头/相机距离自动校准（真机只读实测：俯仰 -1.4835~+0.7854 rad，距离 1.5~20.0，每格滚轮 0.75）
CAMERA_TICK = 0.05
CAMERA_PITCH_MIN = -1.4835
CAMERA_PITCH_MAX = 0.7854
CAMERA_DIST_MIN = 1.5
CAMERA_DIST_MAX = 20.0
CAMERA_DIST_STEP = 0.75
CAMERA_GAIN_H = 0.00193        # 每像素水平转角（rad/px）
CAMERA_GAIN_V = 0.00209        # 每像素俯仰转角（rad/px）
CAMERA_STEADY = 0.30           # 主号视角需安静多久（右键松开且无转角）才允许视角校准（秒）
CAMERA_STEADY_EPS = 0.004      # 视角静止判定：单次采样角变化上限
CAMERA_CONFIRM = 1.0           # 偏差持续多久才确认触发（秒）
CAMERA_STEP_MAX_RAD = 0.6      # 单轮最大修正角（约 34°）：大偏差（换图/刚复活）也能在超时内收敛
CAMERA_WHEEL_MAX_STEP = 30     # 单轮最多滚轮格数（含倍率余量，防止一次补太猛）
CAMERA_DIST_WHEEL_GAIN = 5.0   # 距离修正倍率：理论格数 × 该倍率（游戏对注入滚轮响应偏小时需要放大）
CAMERA_DIST_GAIN_MIN = 1.0     # 过冲自适应下调后的最低倍率
CAMERA_HOLD_SEC = 0.18         # 单轮按住右键的时长（秒）
CAMERA_ALIGN_TIMEOUT = 2.0     # 视角单次对齐超时（秒）
CAMERA_ALIGN_ROUNDS = 4        # 视角单次对齐最多修正轮数
CAMERA_INIT_ROUNDS = 3         # 初次/复活/换图一次性对齐最多修正轮数
CAMERA_OK_COOLDOWN = 15.0      # 对齐成功后的静默（秒）
CAMERA_FAIL_COOLDOWN = 15.0    # 对齐失败后的静默（秒）
CAMERA_ABORT_COOLDOWN = 3.0    # 因主号开始操作而中止后的静默（秒）
CAMERA_FAIL_GIVEUP = 3         # 同一窗口连续失败次数上限，超过则暂停该维度一段时间
CAMERA_GIVEUP_RETRY_VIEW = 60.0  # 视角放弃后多久重新尝试（秒）：视角失败多因真在操作，不宜频繁重试
CAMERA_GIVEUP_RETRY_DIST = 6.0   # 距离放弃后多久重新尝试（秒）：副本循环短，6 秒内必须再给机会
# 连续跟随（真人一直按着右键时）：不需要伪造右键，每 tick 补一点相对位移把视角拉回主号
CAMERA_SERVO_DEAD = 0.026      # 连续跟随死区（约 1.5°）
CAMERA_SERVO_MAX_PX = 8        # 连续跟随每 tick 最多补充像素（约 0.9°）
CAMERA_INIT_SETTLE = 1.5       # 同步开始后多久允许初次对齐（秒）
# 距离校准：滚轮不需要伪造右键，可独立于视角安静期，只看“主号没在滚”与两号是否同处一地
CAMERA_DIST_QUIET = 0.30       # 主号滚轮需静止多久才评估距离（秒）
CAMERA_DIST_EPS = 0.05         # 距离变化判定阈值
CAMERA_DIST_SETTLE = 0.15      # 连续滚动节奏：每轮之间等待游戏生效的时间（秒）
CAMERA_DIST_TICK_MAX = 12      # 连续滚动每轮最多下发的格数（含倍率，实际游戏只吃其中一部分）
CAMERA_DIST_TIMEOUT = 8.0      # 连续滚动最多持续多久（秒），超时按失败收尾
CAMERA_DIST_CONFIRM = 0.4      # 距离偏差持续多久才确认触发（秒），比视角灵敏
CAMERA_DIST_COOLDOWN = 3.0     # 距离对齐后的静默（秒）：不能沿用视角的 15 秒，否则跟不上滚轮
CAMERA_DIST_RATIO_RESTRICTED = 0.15  # 受限空间（副本/室内）触发比例
CAMERA_DIST_RATIO_OPEN = 0.35        # 开放世界默认触发比例（可被配置项覆盖）
CAMERA_DIST_DEAD_RATIO = 0.4         # 死区 = 触发比例 × 该系数
CAMERA_DIST_MIN_NOTCHES = 2          # 绝对下限：差不到 2 格不滚，防小距离抖动
CAMERA_DIST_ALIGN_RANGE = 15.0       # 两号水平距离超过该值不做距离对齐（地形不同，滚了也没意义）
AUTO_START_DELAY_MS = 5000    # 开启“启动时自动开始同步”后，识别到窗口再等待的时间（毫秒）


def _wrap_pi(a):
    """把角度差归一化到 [-π, π]。"""
    while a > math.pi:
        a -= 2 * math.pi
    while a < -math.pi:
        a += 2 * math.pi
    return a


def decode_house_id(raw8):
    """解码 8 字节 HouseId（TeleportInfo.HouseId / IndoorTerritory.HouseId）：
    byte0=HouseUnit(plot0 或公寓标记)、uint16@2=Data2(低6位 ward0/高位 room)、uint16@4=Territory、uint16@6=World。"""
    if not raw8 or len(raw8) < 8:
        return None
    unit = raw8[0]
    data2 = struct.unpack_from("<H", raw8, 2)[0]
    terr = struct.unpack_from("<H", raw8, 4)[0]
    world = struct.unpack_from("<H", raw8, 6)[0]
    if not (0 < terr < 60000):
        return None
    ward0 = data2 & 0x3F
    if ward0 >= 30:
        return None
    apt = bool(unit & 0x80)
    if apt:
        return {"territory": terr, "ward": ward0 + 1, "plot": 0, "apartment": True,
                "room": data2 >> 6, "world": world, "house_key": None}
    plot0 = unit & 0x7F
    if plot0 >= 60:
        return None
    ward = ward0 + 1
    plot = plot0 + 1
    return {"territory": terr, "ward": ward, "plot": plot, "apartment": False,
            "room": 0, "world": world, "house_key": (terr, ward, plot)}


def decode_housing_record(raw16, indoor):
    """解析 OutdoorTerritory / IndoorTerritory 偏移 0x125D0 起 16 字节：
    室外 HouseId 取 ward，HouseUnit(+0x125D8) 取 plot；室内 HouseId.Unit 取 plot。
    区/号 0-based → 返回 1-based；空地(0xFF)或无效返回 plot=0、house_key=None。"""
    if not raw16 or len(raw16) < 16:
        return None
    unit = raw16[0]
    data2 = struct.unpack_from("<H", raw16, 2)[0]
    terr = struct.unpack_from("<H", raw16, 4)[0]
    world = struct.unpack_from("<H", raw16, 6)[0]
    if not (0 < terr < 60000):
        return None
    ward0 = data2 & 0x3F
    apt = bool(unit & 0x80) if indoor else False
    if indoor:
        plot0 = unit & 0x7F
        plot_valid = (not apt) and plot0 < 60 and ward0 < 30
    else:
        house_unit = raw16[8]
        plot0 = house_unit & 0x7F
        plot_valid = (house_unit != 0xFF) and plot0 < 60 and ward0 < 30
    ward = ward0 + 1 if ward0 < 30 else 0
    plot = plot0 + 1 if plot_valid else 0
    return {
        "in_housing": True, "indoor": bool(indoor), "territory": terr,
        "ward": ward, "plot": plot, "apartment": apt,
        "room": (data2 >> 6) if apt else 0, "world": world,
        "house_key": (terr, ward, plot) if (ward and plot) else None,
    }


def parse_select_yesno_prompt(text):
    """解析 SelectYesno 提示文本，只识别队伍邀请与传送邀请；其余一律返回 unknown（调用方不得自动按键）。
    实测文本：
    - 队伍邀请：确定要加入希伊·珂琳娜<控制符>白金幻象的小队吗？ → 发起者取前缀后、首个控制符前的名字
    - 传送邀请：要接受前往“格里达尼亚新街”的传送邀请吗？ → 文本不含发起者，只提取目的地
    """
    raw = str(text or "").strip()
    if not raw:
        return {"kind": "unknown", "reason": "提示文本为空", "prompt": raw}
    if raw.startswith(PARTY_INVITE_PREFIX):
        body = None
        for suf in PARTY_INVITE_SUFFIXES:
            if raw.endswith(suf):
                body = raw[len(PARTY_INVITE_PREFIX):-len(suf)]
                break
        if body is None:
            return {"kind": "unknown", "reason": "队伍邀请文本格式不符", "prompt": raw}
        cut = len(body)
        for i, ch in enumerate(body):
            if ord(ch) < 0x20 or ord(ch) == 0x7F:
                cut = i
                break
        sender = body[:cut].strip()
        if not sender:
            return {"kind": "unknown", "reason": "无法解析队伍邀请发起者", "prompt": raw}
        return {"kind": "party", "sender": sender, "prompt": raw}
    if raw.startswith(TELEPORT_INVITE_PREFIX):
        dest_raw = None
        for suf in TELEPORT_INVITE_SUFFIXES:
            if raw.endswith(suf):
                dest_raw = raw[len(TELEPORT_INVITE_PREFIX):-len(suf)]
                break
        if dest_raw is None:
            return {"kind": "unknown", "reason": "传送邀请文本格式不符", "prompt": raw}
        dest = re.sub(r"[\x00-\x1f\x7f]", "", dest_raw).strip().strip("“”\"'")
        if not dest:
            return {"kind": "unknown", "reason": "无法解析传送邀请目的地", "prompt": raw}
        return {"kind": "teleport", "destination": dest, "prompt": raw}
    return {"kind": "unknown", "reason": "非邀请类确认弹窗", "prompt": raw}


def resolve_tree_selection(raw_a, raw_b):
    """校验 AtkComponentTreeList 的两个选中项字段：仅当两者一致且非负时才可信。"""
    try:
        if raw_a is None or raw_b is None:
            return None
        a, b = int(raw_a), int(raw_b)
        if a >= 0 and a == b:
            return a
    except Exception:
        pass
    return None


def tree_items_to_destination(layout, tree_index):
    """把 TreeList 项序号（含分组标题）换算为真实传送目的地 0-based 索引；无效项返回 None。"""
    try:
        if tree_index is None or tree_index < 0 or tree_index >= len(layout):
            return None
        if not layout[tree_index]:
            return None
        return sum(1 for selectable in layout[:tree_index] if selectable)
    except Exception:
        return None


def _compile_sig(sig):
    parts = []
    for p in sig.split():
        parts.append(b"." if p == "??" else re.escape(bytes([int(p, 16)])))
    return re.compile(b"".join(parts), re.S)


class MemoryReadError(OSError):
    """只读内存读取失败（目标进程退出、权限不足、读取不完整）。消息可直接展示给用户。"""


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
        self.framework_static = 0
        self.housing_static = 0
        self.housing_manager_ptr = 0
        self.teleport_addon = 0
        self.group_manager = 0
        self.select_yesno_addon = 0
        self._tree_layout_cache = None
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
            raise MemoryReadError("读取 0x%X（%d 字节）失败（错误码 %d），目标进程可能已退出或缺少权限"
                                  % (addr, size, ctypes.get_last_error()))
        if n.value != size:
            raise MemoryReadError("读取 0x%X 只返回 %d/%d 字节（目标进程可能正在退出）"
                                  % (addr, n.value, size))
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
            self.framework_static = cached.get("framework_static", 0)
            self.housing_static = cached.get("housing_static", 0)
            self.housing_manager_ptr = cached.get("housing_manager_ptr", 0)
            self.group_manager = cached.get("group_manager", 0)
            if not self.housing_static:
                self._prepare_housing()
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
        self.framework_static = 0
        try:
            _hf, fw_addr = self.resolve(SIG_FRAMEWORK, 0)
            self.framework_static = fw_addr
            fw = self.ptr(fw_addr)
            ui_mod = self.ptr(fw + OFF_FRAMEWORK_UIMODULE) if fw else 0
            if ui_mod:
                agent_module = ui_mod + OFF_UIMODULE_RAPTURE_ATK + OFF_RAPTURE_AGENT_MODULE
                ap = self.ptr(agent_module + OFF_AGENT_MODULE_AGENTS + AGENT_ID_TELEPORT * 8)
                if ap:
                    self.agent_teleport = ap
        except Exception:
            self.agent_teleport = 0
            self.framework_static = 0
        self.teleport_addon = 0
        self.select_yesno_addon = 0
        self._tree_layout_cache = None
        self.group_manager = 0
        try:
            _hg, self.group_manager = self.resolve(SIG_GROUP_MANAGER, 2)
        except Exception:
            self.group_manager = 0
        self._prepare_housing()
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
                    "framework_static": self.framework_static,
                    "housing_static": self.housing_static,
                    "housing_manager_ptr": self.housing_manager_ptr,
                    "group_manager": self.group_manager,
                }

    def _prepare_housing(self):
        """解析 HousingManager 静态指针（版本更新后特征码失效时静默置空，不影响其他功能）。"""
        self.housing_static = 0
        self.housing_manager_ptr = 0
        try:
            _hit, static_addr = self.resolve(SIG_HOUSING_MANAGER, 0)
            self.housing_static = static_addr
            self.housing_manager_ptr = self.ptr(static_addr)
        except Exception:
            self.housing_static = 0
            self.housing_manager_ptr = 0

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
        """Telepo.ActiveTeleportRequest：传送确认后/读图中为 True，未在传送为 False；
        指针缺失或读取失败返回 None（未知，调用方必须保守处理，不得当作“未开始”补按）。"""
        if not self._ready:
            try:
                self.prepare()
            except Exception:
                return None
        if not self.telepo:
            return None
        try:
            return bool(self.read(self.telepo + OFF_TELEPO_ACTIVE_REQUEST, 1)[0])
        except Exception:
            return None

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
                house_id = decode_house_id(rec[0x10:0x18])
                entries.append({
                    "index": i,
                    "aetheryte_id": aid,
                    "gil": gil,
                    "territory": terr,
                    "estate_type": estate,
                    "ward": ward,
                    "plot": plot,
                    "sub_index": sub,
                    "house_id": house_id,
                    "house_key": house_id.get("house_key") if house_id else None,
                })
            return entries
        except Exception:
            return None

    # ---------- 传送窗口（AddonManager / AddonTeleport / AtkComponentTreeList）只读校验 ----------
    def _loaded_addon_ptrs(self):
        if not self.framework_static:
            _h, self.framework_static = self.resolve(SIG_FRAMEWORK, 0)
        fw = self.ptr(self.framework_static)
        if not fw:
            return []
        ui_mod = self.ptr(fw + OFF_FRAMEWORK_UIMODULE)
        if not ui_mod:
            return []
        all_list = (ui_mod + OFF_UIMODULE_RAPTURE_ATK + OFF_RAPTURE_ATK_UNIT_MANAGER
                    + OFF_ATK_UNIT_MANAGER_ALL_LOADED)
        raw = self.read(all_list, ATK_UNIT_LIST_HEADER + ATK_UNIT_LIST_MAX * 8)
        out = []
        for i in range(ATK_UNIT_LIST_MAX):
            ptr = struct.unpack_from("<Q", raw, ATK_UNIT_LIST_HEADER + i * 8)[0]
            if ptr:
                out.append(ptr)
        return out

    def _addon_name(self, ptr):
        try:
            raw = self.read(ptr + OFF_ATK_UNIT_NAME, 32)
            return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
        except OSError:
            return ""

    def _find_teleport_addon(self):
        ptrs = self._loaded_addon_ptrs()
        if self.teleport_addon and self.teleport_addon in ptrs:
            return self.teleport_addon
        self.teleport_addon = 0
        for ptr in ptrs:
            if self._addon_name(ptr) == ADDON_TELEPORT_NAME:
                self.teleport_addon = ptr
                return ptr
        return 0

    def _tree_layout(self, tree, begin, end):
        cache = self._tree_layout_cache
        if cache and cache[0] == tree and cache[1] == begin and cache[2] == end:
            return cache[3]
        count = (end - begin) // 8
        ptrs = struct.unpack("<%dQ" % count, self.read(begin, count * 8))
        layout = []
        for ptr in ptrs:
            if not ptr:
                layout.append(False)
                continue
            try:
                raw = self.read(ptr + ATK_TREE_ITEM_READ_OFFSET, 3)
            except OSError:
                layout.append(False)
                continue
            item_type, hidden = raw[0], raw[2]
            selectable = (not (item_type & ATK_TREE_ITEM_HEADER_MASK)) and (not hidden)
            layout.append(selectable)
        self._tree_layout_cache = (tree, begin, end, tuple(layout))
        return self._tree_layout_cache[3]

    def teleport_menu_state(self):
        """只读读取传送窗口状态与当前选中目的地索引（0-based，与 TeleportList 一致）。
        读不到/字段冲突时返回 available=False 或 selected_index=None，调用方必须 fail-closed。"""
        if not self._ready:
            try:
                self.prepare()
            except Exception:
                return {"available": False, "menu_open": None, "selected_index": None,
                        "selected_tree_index": None, "list_length": 0,
                        "reason": "FF14 内存未就绪"}
        try:
            addon = self._find_teleport_addon()
        except Exception as e:
            return {"available": False, "menu_open": None, "selected_index": None,
                    "selected_tree_index": None, "list_length": 0,
                    "reason": "无法读取 AddonManager：%s" % e}
        if not addon:
            return {"available": True, "menu_open": False, "selected_index": None,
                    "selected_tree_index": None, "list_length": 0,
                    "reason": "Teleport addon not loaded"}
        try:
            flags = self.u32(addon + OFF_ATK_UNIT_FLAGS)
            vis = (flags >> ATK_UNIT_VISIBILITY_SHIFT) & ATK_UNIT_VISIBILITY_MASK
            menu_open = bool(vis & ATK_UNIT_VISIBLE_BIT)
            if not menu_open:
                return {"available": True, "menu_open": False, "selected_index": None,
                        "selected_tree_index": None, "list_length": 0,
                        "reason": "Teleport addon hidden"}
            tree = self.ptr(addon + OFF_ADDON_TELEPORT_TREE_LIST)
            if not tree:
                return {"available": True, "menu_open": True, "selected_index": None,
                        "selected_tree_index": None, "list_length": 0,
                        "reason": "Teleport tree list 未就绪"}
            list_length = struct.unpack("<i", self.read(tree + OFF_ATK_TREE_LIST_LENGTH, 4))[0]
            raw_sel = self.read(tree + OFF_ATK_TREE_LIST_SELECTED_A, 8)
            sel_a, sel_b = struct.unpack("<2i", raw_sel)
            sel_tree = resolve_tree_selection(sel_a, sel_b)
            begin, end, _cap = struct.unpack(
                "<QQQ", self.read(tree + OFF_ATK_TREE_LIST_ITEMS, 24))
            layout = ()
            if begin and end >= begin and (end - begin) % 8 == 0:
                count = (end - begin) // 8
                if 0 < count <= 1024:
                    layout = self._tree_layout(tree, begin, end)
            selected_index = tree_items_to_destination(layout, sel_tree)
            reason = ""
            if sel_tree is None:
                reason = "当前选中行字段未就绪或冲突（%d/%d）" % (sel_a, sel_b)
            elif selected_index is None:
                reason = "当前选中行不是可传送目的地或列表布局无效"
            return {"available": True, "menu_open": True, "selected_index": selected_index,
                    "selected_tree_index": sel_tree, "list_length": int(list_length),
                    "reason": reason}
        except Exception as e:
            return {"available": False, "menu_open": None, "selected_index": None,
                    "selected_tree_index": None, "list_length": 0,
                    "reason": "读取 Teleport 窗口失败：%s" % e}

    # ---------- SelectYesno 确认弹窗（只读识别，不发送输入） ----------
    def _find_yesno_addon(self):
        ptrs = self._loaded_addon_ptrs()
        if self.select_yesno_addon and self.select_yesno_addon in ptrs:
            return self.select_yesno_addon
        self.select_yesno_addon = 0
        for ptr in ptrs:
            if self._addon_name(ptr) == ADDON_SELECT_YESNO_NAME:
                self.select_yesno_addon = ptr
                return ptr
        return 0

    def _read_cstring(self, addr, max_len=YESNO_TEXT_MAX_BYTES):
        if not addr:
            return ""
        try:
            raw = self.read(addr, max_len)
        except OSError:
            return ""
        part = raw.split(b"\x00", 1)[0]
        if not part:
            return ""
        return part.decode("utf-8", "replace").strip()

    def _read_yesno_prompt(self, addon):
        """读取弹窗提示文本：优先 AtkValues[0]（String/ConstString/ManagedString），失败回退 CachedAtkValueStrings。"""
        try:
            values = self.ptr(addon + OFF_ADDON_YESNO_ATK_VALUES)
            if values:
                vtype = self.u32(values)
                if (vtype & 0x0F) in (0x8, 0xA):  # String / ManagedString / ConstString
                    text = self._read_cstring(self.ptr(values + 8))
                    if text:
                        return text
        except Exception:
            pass
        try:
            begin, end = struct.unpack(
                "<QQ", self.read(addon + OFF_ADDON_YESNO_CACHED_STRINGS, 16))
            if begin and end > begin and (end - begin) <= 0x1000:
                text = self._read_cstring(self.ptr(begin))
                if text:
                    return text
        except Exception:
            pass
        return ""

    def select_yesno_state(self):
        """只读读取 SelectYesno 弹窗可见性与提示文本；读不到/字段异常返回 available=False，调用方必须 fail-closed。"""
        if not self._ready:
            try:
                self.prepare()
            except Exception:
                return {"available": False, "open": None, "prompt": "", "reason": "FF14 内存未就绪"}
        try:
            addon = self._find_yesno_addon()
        except Exception as e:
            return {"available": False, "open": None, "prompt": "", "reason": "无法读取 AddonManager：%s" % e}
        if not addon:
            return {"available": True, "open": False, "prompt": "", "reason": "SelectYesno addon not loaded"}
        try:
            flags = self.u32(addon + OFF_ATK_UNIT_FLAGS)
            vis = (flags >> ATK_UNIT_VISIBILITY_SHIFT) & ATK_UNIT_VISIBILITY_MASK
            if not (vis & ATK_UNIT_VISIBLE_BIT):
                return {"available": True, "open": False, "prompt": "", "reason": "SelectYesno addon hidden"}
            prompt = self._read_yesno_prompt(addon)
            if not prompt:
                return {"available": True, "open": True, "prompt": "",
                        "reason": "无法读取 SelectYesno 提示文本"}
            return {"available": True, "open": True, "prompt": prompt, "reason": ""}
        except Exception as e:
            return {"available": False, "open": None, "prompt": "", "reason": "读取 SelectYesno 失败：%s" % e}

    def contents_finder_confirm_state(self):
        """只读识别“进入副本”确认窗（ContentsFinderConfirm）：匹配成功后带“参加/取消”的确认框。

        该窗文本是副本名而非固定句式，所以只按界面名 + 可见性判定；读不到一律 fail-closed。
        返回 {"available": bool, "open": bool|None, "name": 副本名, "reason": str}。
        """
        if not self._ready:
            try:
                self.prepare()
            except Exception:
                return {"available": False, "open": None, "name": "", "reason": "FF14 内存未就绪"}
        try:
            addon = 0
            for ptr in self._loaded_addon_ptrs():
                if self._addon_name(ptr) == ADDON_CONTENTS_FINDER_CONFIRM_NAME:
                    addon = ptr
                    break
        except Exception as e:
            return {"available": False, "open": None, "name": "", "reason": "无法读取 AddonManager：%s" % e}
        if not addon:
            return {"available": True, "open": False, "name": "", "reason": "ContentsFinderConfirm addon not loaded"}
        try:
            flags = self.u32(addon + OFF_ATK_UNIT_FLAGS)
            vis = (flags >> ATK_UNIT_VISIBILITY_SHIFT) & ATK_UNIT_VISIBILITY_MASK
            if not (vis & ATK_UNIT_VISIBLE_BIT):
                return {"available": True, "open": False, "name": "", "reason": "ContentsFinderConfirm addon hidden"}
            try:
                name = self._read_yesno_prompt(addon) or ""
            except Exception:
                name = ""
            return {"available": True, "open": True, "name": name, "reason": ""}
        except Exception as e:
            return {"available": False, "open": None, "name": "", "reason": "读取 ContentsFinderConfirm 失败：%s" % e}

    def addon_window_state(self, names):
        """只读判断给定界面名里是否有可见窗口（用于确认“任务菜单”真的打开了）。

        返回 {"available", "open", "found", "visible", "reason"}；visible 是当前可见界面名列表
        （诊断用，界面名随版本改变时据此定位）。读不到一律 available=False，调用方必须 fail-closed。
        """
        wanted = tuple(n for n in (names or ()) if n)
        if not self._ready:
            try:
                self.prepare()
            except Exception:
                return {"available": False, "open": None, "found": "", "visible": [],
                        "reason": "FF14 内存未就绪"}
        try:
            ptrs = self._loaded_addon_ptrs()
        except Exception as e:
            return {"available": False, "open": None, "found": "", "visible": [],
                    "reason": "无法读取 AddonManager：%s" % e}
        visible = []
        found = ""
        try:
            for ptr in ptrs:
                name = self._addon_name(ptr)
                if not name:
                    continue
                flags = self.u32(ptr + OFF_ATK_UNIT_FLAGS)
                vis = (flags >> ATK_UNIT_VISIBILITY_SHIFT) & ATK_UNIT_VISIBILITY_MASK
                if not (vis & ATK_UNIT_VISIBLE_BIT):
                    continue
                visible.append(name)
                if not found and name in wanted:
                    found = name
        except Exception as e:
            return {"available": False, "open": None, "found": "", "visible": visible,
                    "reason": "读取界面状态失败：%s" % e}
        return {"available": True, "open": bool(found), "found": found, "visible": visible,
                "reason": "" if found else "未检测到任务菜单窗口"}

    # ---------- 队伍成员（只读 GroupManager.MainGroup） ----------
    def party_state(self):
        """只读读取当前队伍成员；按 MemberCount 限定有效槽位（未使用槽位会残留历史成员，必须忽略）。
        返回 {"available": bool, "in_party": bool|None, "member_count": int, "members": [{"name","content_id"}], "reason"}。"""
        if not self._ready:
            try:
                self.prepare()
            except Exception:
                return {"available": False, "in_party": None, "member_count": 0,
                        "members": [], "reason": "FF14 内存未就绪"}
        if not self.group_manager:
            return {"available": False, "in_party": None, "member_count": 0,
                    "members": [], "reason": "GroupManager 地址不可用"}
        try:
            mg = self.group_manager + OFF_GROUP_MANAGER_MAIN_GROUP
            count = self.read(mg + OFF_GROUP_MEMBER_COUNT, 1)[0]
            if count > GROUP_MAX_MEMBERS:
                return {"available": False, "in_party": None, "member_count": int(count),
                        "members": [], "reason": "队伍成员数量异常（%d）" % count}
            members = []
            for i in range(count):
                base = mg + i * GROUP_PARTY_MEMBER_SIZE
                cid = struct.unpack("<Q", self.read(base + OFF_PARTY_MEMBER_CONTENT_ID, 8))[0]
                raw_name = self.read(base + OFF_PARTY_MEMBER_NAME, PARTY_MEMBER_NAME_BYTES)
                name = raw_name.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
                if not name or not cid:
                    return {"available": False, "in_party": None, "member_count": int(count),
                            "members": [], "reason": "队伍成员数据不完整（槽位 %d）" % i}
                members.append({"name": name, "content_id": int(cid)})
            return {"available": True, "in_party": count >= 2, "member_count": int(count),
                    "members": members, "reason": ""}
        except Exception as e:
            return {"available": False, "in_party": None, "member_count": 0,
                    "members": [], "reason": "读取队伍信息失败：%s" % e}

    # ---------- 住宅区/房屋门牌（只读 HousingManager，室外/室内通用） ----------
    def housing_lookup(self):
        """三态住宅探测：返回 (status, state)：
        - ("ok", {...})：在住宅区且成功读到区/号（空地为 plot=0/house_key=None）
        - ("outside", None)：明确不在住宅区
        - ("unavailable", None)：HousingManager 指针缺失或读取失败（未知，调用方必须 fail-closed）。"""
        if not self._ready:
            try:
                self.prepare()
            except Exception:
                return "unavailable", None
        if not self.housing_manager_ptr:
            return "unavailable", None
        try:
            mgr = self.read(self.housing_manager_ptr, 0x18)
            cur, outdoor, indoor = struct.unpack_from("<QQQ", mgr, 0)
            if not cur:
                return "outside", None
            if indoor and cur == indoor:
                raw = self.read(indoor + OFF_HOUSING_HOUSE_ID, 16)
                indoor_flag = True
            elif outdoor and cur == outdoor:
                raw = self.read(outdoor + OFF_HOUSING_HOUSE_ID, 16)
                indoor_flag = False
            else:
                return "unavailable", None
            st = decode_housing_record(raw, indoor_flag)
            if st is None:
                return "unavailable", None
            return "ok", st
        except Exception:
            return "unavailable", None

    def housing_state(self):
        """兼容接口：仅在住宅区且读取成功时返回状态，否则 None（需要区分失败时用 housing_lookup）。"""
        status, st = self.housing_lookup()
        return st if status == "ok" else None

    def owned_housing_entries(self):
        """只读返回本角色名下/共享房屋槽位（个人/公寓/部队/共享1/共享2）的精确 HouseId。"""
        if not self._ready:
            self.prepare()
        if not self.housing_static:
            return {}
        out = {}
        try:
            base = self.housing_static + OWNED_HOUSING_HOUSEID_OFFSET
            for slot, slot_idx in OWNED_HOUSING_SLOT_KEYS:
                raw = self.read(base + slot_idx * OWNED_HOUSING_SLOT_STRIDE, 8)
                if raw == b"\xff" * 8:
                    continue
                unit = raw[0]
                data2 = struct.unpack_from("<H", raw, 2)[0]
                terr = struct.unpack_from("<H", raw, 4)[0]
                if not (0 < terr < 60000):
                    continue
                ward0 = data2 & 0x3F
                if ward0 >= 30:
                    continue
                apt = bool(unit & 0x80) or slot == "apartment"
                if apt:
                    out[slot] = {"territory": terr, "ward": ward0 + 1, "plot": 0, "apartment": True}
                    continue
                plot0 = unit & 0x7F
                if plot0 >= 60:
                    continue
                out[slot] = {"territory": terr, "ward": ward0 + 1, "plot": plot0 + 1, "apartment": False}
        except Exception:
            return {}
        return out

    # ---------- 快照 ----------
    def snapshot(self):
        """读取一次角色快照，返回 dict。接口契约（F22）：

        - 核心状态（加载状态 / 地图 / 角色指针 / 坐标 / 朝向 / entity）读失败时抛
          `MemoryReadError`（`OSError` 子类）。调用方据此回收连接并进入退避重试，
          不得沿用上一次的值继续动作；短读（ReadProcessMemory 只返回部分字节）同样按失败处理，
          不会冒 `struct.error`。
        - 可选字段（名字 / HP / 最大 HP / 战斗标志 / 镜头朝向）读失败按 unknown 返回
          （`None` / `camera=False`），不用 0 或默认值伪装合法数据。
        - `ok=False` 只表示“读到了但语义不可用”（角色列表为空、坐标非有限值），不表示读取异常。
        - 首次调用会触发 `prepare()`，特征码不唯一等版本问题仍抛 `RuntimeError`（不属于读取异常）。
        """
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
        # HP / 战斗 / 镜头一律 fail-closed：读失败返回 None（unknown），下游据此停止动作，不用 0 伪装合法值
        hp = max_hp = None
        in_combat = None
        try:
            hp = self.u32(char_ptr + OFF_CHARACTER_HP)
            max_hp = self.u32(char_ptr + OFF_CHARACTER_MAX_HP)
            in_combat = bool(self.read(char_ptr + OFF_CHARACTER_DATA_FLAGS, 1)[0] & 0x02)
        except OSError:
            hp = max_hp = None
            in_combat = None
        dir_h = None
        dir_v = None
        cam_dist = None
        cam = 0
        try:
            cam = self.ptr(self.control)
            if cam:
                dir_h = self.f32(cam + OFF_CAMERA_DIR_H)
        except OSError:
            cam = 0
        if dir_h is None or not math.isfinite(dir_h):
            dir_h = None
            cam = 0  # 镜头朝向不可用：与拿不到镜头指针同等处理（camera=False）
        # 俯仰/相机距离独立 try：读不到只让对应字段 unknown，不影响 dir_h/camera 的既有语义
        if cam:
            try:
                dir_v = self.f32(cam + OFF_CAMERA_DIR_V)
            except OSError:
                dir_v = None
            try:
                cam_dist = self.f32(cam + OFF_CAMERA_DISTANCE)
            except OSError:
                cam_dist = None
            if dir_v is not None and not math.isfinite(dir_v):
                dir_v = None
            if cam_dist is not None and not math.isfinite(cam_dist):
                cam_dist = None
        if not all(math.isfinite(v) and abs(v) < 50000 for v in pos):
            return {"ok": False, "reason": "坐标数据异常"}
        return {
            "ok": True,
            "pos": pos,
            "rot": rot,
            "entity": entity,
            "name": name,
            "hp": hp,
            "max_hp": max_hp,
            "dead": None if (hp is None or max_hp is None) else bool(max_hp > 0 and hp == 0),
            "in_combat": in_combat,
            "teleporting": self.teleport_active(),
            "dir_h": dir_h,
            "dir_v": dir_v,
            "cam_dist": cam_dist,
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
TELEPORT_MENU_TIMEOUT = 1.8      # 等待 AddonTeleport 菜单打开/关闭的上限（秒）
TELEPORT_SELECTION_TIMEOUT = 0.6  # 每次导航/重开后等待 TreeList 选中行校验的上限（秒）
TELEPORT_NAV_RETRIES = 2          # 下移后若确认选中行未变化，最多条件补按次数（每次补按后仍校验）
TELEPORT_FLAG_STALE = 12.0        # Telepo.ActiveTeleportRequest 同图已加载持续超该值视为滞留标志，按就绪处理（秒）
TELEPORT_NAV_SETTLE = 0.25       # 菜单重开后/最后一次下移后到确认前的稳定等待（秒）
TELEPORT_NAV_HOLD = 0.09         # 导航键按下时长（秒）；传送期间全局暂停键鼠同步后提速验证（此前 240ms/步已通过两轮）
TELEPORT_NAV_GAP = 0.07          # 导航键抬起后的间隔（秒）；按住+间隔合计约 160ms/步，若仍丢键再回调到 200~240ms
TELEPORT_CONFIRM_WAIT = 1.0      # 第一次确认后观察是否开始传送的等待（秒）
TELEPORT_RETRY_GRACE = 10.0      # 未观察到读图/地图变化时补按一次确认的等待（秒；确认后咏唱/传送约 7~8 秒才进入读图，不能过早补按）
TELEPORT_CONFIRM_RETRIES = 1     # 确认后未开始传送时最多补按确认的次数
TELEPORT_LAND_TIMEOUT = 30.0     # 等待落地校验超时（秒）
TELEPORT_NAV_DOWN_VK = 0x62      # 小键盘 2
TELEPORT_NAV_OK_VK = 0x60        # 小键盘 0
# 自动同意邀请（SelectYesno）：只读识别 → 校验 → 单次确认 → 再读 UI 确认消失
INVITE_TICK = 0.3                # 轮询周期（秒）
INVITE_STABLE_READS = 2          # 连续读到同一可处理弹窗的次数（防半更新文本误判）
INVITE_SELECT_VK = 0x64          # 小键盘 4（左）：实机确认需按两次才能把焦点从默认切到“是”
INVITE_SELECT_PRESSES = 2        # 选择键次数（实测 1 次仍落在“否”，2 次选中“是”）
INVITE_CONFIRM_VK = TELEPORT_NAV_OK_VK  # 游戏默认“确定操作”键：小键盘 0
INVITE_SELECT_GAP = 0.25         # 相邻按键间隔（秒）
INVITE_CONFIRM_WAIT = 1.2        # 发送确认键后等待弹窗消失的上限（秒）
INVITE_CONFIRM_RETRIES = 1       # 同一弹窗仍开着且无变化时的重试次数（防后台按键被吞）
INVITE_RETRY_GAP = 0.4           # 重试前等待（秒）
INVITE_CONFIRM_POLL = 0.08       # 等待弹窗消失时的轮询间隔（秒）
INVITE_STATUS_HOLD = 5.0         # 同意/跳过状态行保留时长（秒）
# 自动确认进入副本 / 自动退本（AutoDutyHelper）：只读识别弹窗与地图状态 → 统一延迟 → 后台发送按键
DUTY_TICK = 0.3                  # 轮询周期（秒）
DUTY_STABLE_READS = 2            # 连续读到同一确认窗的次数（防半更新误判）
# 进入副本确认窗：「参加」不是默认焦点，真机实测 2026-12-31 小键盘 0 → 4 → 0 才能进本
DUTY_ENTER_VKS = (TELEPORT_NAV_OK_VK, INVITE_SELECT_VK, TELEPORT_NAV_OK_VK)
DUTY_CONFIRM_WAIT = 1.2          # 发送确认键后等待确认窗消失的上限（秒）
DUTY_CONFIRM_RETRIES = 1         # 确认窗仍开着且无变化时的补按次数（防后台按键被吞）
DUTY_RETRY_GAP = 0.4             # 补按前等待（秒）
DUTY_POLL = 0.08                 # 等待界面变化时的轮询间隔（秒）
# 自动退本：先用可配置的“任务菜单键”（默认 U，游戏默认的任务搜索器键）打开任务菜单，
# 再发 小键盘 0 → 0 → 4 → 0：真机实测 2026-12-31 该导航已含“确定要退出任务吗？”弹窗的选项与确认
ADDON_DUTY_MENU_NAMES = ("ContentsFinder", "DutyFinder")
DUTY_LEAVE_NAV_VKS = (TELEPORT_NAV_OK_VK, TELEPORT_NAV_OK_VK, INVITE_SELECT_VK, TELEPORT_NAV_OK_VK)
DUTY_MENU_OPEN_WAIT = 1.5        # 发送任务菜单键后等待菜单窗口出现的上限（秒）
DUTY_FOREGROUND_SETTLE = 0.25    # 临时切前台后等待游戏接收焦点的时长（秒）
DUTY_ARM_SETTLE = 2.0            # 布防后多久才把“主号读图/窗口消失”当作离开信号（避开刚进本那一下）
DUTY_MAIN_GONE_LEAVE = 4.0       # 主号窗口持续不可见多久视为已离开（秒）
DUTY_MAIN_GONE_GRACE = 20.0      # 主号窗口持续不可见超过多久则放弃本次布防（秒）
DUTY_LEAVE_VERIFY_WAIT = 10.0    # 发完序列后等待地图真正离开的上限（秒）
DUTY_LEAVE_RETRIES = 1           # 菜单没打开或超时未离开时补发一次的次数
DUTY_STATUS_HOLD = 5.0           # 状态行保留时长（秒）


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
