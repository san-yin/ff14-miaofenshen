# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""战斗感知层只读读取与解析核心（阶段一成果迁入主程序）。

只 OpenProcess(只读权限) + ReadProcessMemory：不写游戏内存、不发送输入、
不调用游戏函数、不安装 hook。本模块不依赖 keysync 其它模块，可被
tools/readonly_probe.py（命令行实验脚本）与 keysync.perception_observer
（主程序后台观测）共用同一份解析逻辑；字段契约见私有规划
`猫分身·内部规划\\感知层-只读数据契约.md`。

说明：
  - 读取失败或数值不合理时字段返回 null（unknown），不会用 0/false 冒充；
  - 偏移/特征码草案来自 FFXIVClientStructs main（MIT，2026-12-24），国服 7.59 真机核对；
  - 需要与游戏同级或管理员权限（普通权限可能 OpenProcess 失败）。
"""
import ctypes
import math
import re
import struct
from ctypes import wintypes

# -------------------- Win32 只读访问 --------------------
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
TH32CS_SNAPPROCESS = 0x00000002
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
TARGET_MODULE = "ffxiv_dx11.exe"
MAX_PATH = 260
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * MAX_PATH),
    ]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlblcntUsage", wintypes.DWORD),
        ("ProccntUsage", wintypes.DWORD),
        ("modBaseAddr", ctypes.POINTER(ctypes.c_byte)),
        ("modBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", wintypes.WCHAR * 256),
        ("szExePath", wintypes.WCHAR * MAX_PATH),
    ]


_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
_kernel32.Module32FirstW.restype = wintypes.BOOL
_kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
_kernel32.Module32NextW.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.ReadProcessMemory.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
_kernel32.ReadProcessMemory.restype = wintypes.BOOL


class ReadError(OSError):
    """只读内存读取失败（目标进程退出、权限不足、越界或短读）。"""


class DecodeError(ValueError):
    """内存数据长度不足或无法解析。"""


def list_ffxiv_pids():
    """枚举 ffxiv_dx11.exe 进程 PID（双开时返回多个，按 PID 升序）。"""
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []
    pids = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = _kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == TARGET_MODULE:
                pids.append(int(entry.th32ProcessID))
            ok = _kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return sorted(pids)


def find_main_module(pid):
    """返回目标进程主模块 (base, size)；找不到返回 None。"""
    snap = _kernel32.CreateToolhelp32Snapshot(
        TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return None
    try:
        entry = MODULEENTRY32W()
        entry.dwSize = ctypes.sizeof(MODULEENTRY32W)
        ok = _kernel32.Module32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szModule.lower() == TARGET_MODULE:
                base = ctypes.cast(entry.modBaseAddr, ctypes.c_void_p).value or 0
                return int(base), int(entry.modBaseSize)
            ok = _kernel32.Module32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return None


def compile_sig(sig):
    parts = []
    for p in sig.split():
        parts.append(b"." if p == "??" else re.escape(bytes([int(p, 16)])))
    return re.compile(b"".join(parts), re.S)


# -------------------- 特征码 / 偏移草案（FFXIVClientStructs main，MIT，2026-12-24） --------------------
SIG_PLAYER_STATE = "48 8D 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 84 C0 75 06 F6 43 18 02"
SIG_CONTROL = "4C 8D 35 ?? ?? ?? ?? 48 8B 09"
SIG_GROUP_MANAGER = "33 D2 48 8D 0D ?? ?? ?? ?? 33 DB"
SIG_ACTION_MANAGER = "48 8D 0D ?? ?? ?? ?? F3 0F 10 13"
SIG_JOB_GAUGE_MANAGER = "48 8D 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? B8 ?? ?? ?? ?? 66 3B F0"

# PlayerState
PS_OFF_ENTITY_ID = 0x64
PS_OFF_CLASSJOB = 0x7E
PS_OFF_LEVEL = 0x88
PS_SIZE = 0x8A

# Character / GameObject / CharacterData
OFF_CHARACTER_POSITION = 0xB0  # x, y(高度), z 三个 float
OFF_CHARACTER_NAME = 0x30
OFF_CHARACTER_ENTITY = 0x78
OFF_CHARACTER_BASE_ID = 0x84
OFF_CHARACTER_OBJECT_KIND = 0x90
OFF_CHARACTER_HP = 0x1AC
OFF_CHARACTER_MAX_HP = 0x1B0
OFF_CHARACTER_MP = 0x1B4
OFF_CHARACTER_MAX_MP = 0x1B8
OFF_CHARACTER_CLASSJOB = 0x1CA
OFF_CHARACTER_LEVEL = 0x1CB
OFF_CHARACTER_FLAGS = 0x1D4  # bit1 = InCombat
CHARACTER_READ_SIZE = 0x1D5
PARTY_MEMBER_SIZE = 0x490

# BattleChara
OFF_BATTLECHARA_STATUS = 0x23B0
OFF_BATTLECHARA_CAST = 0x2790
CAST_READ_SIZE = 0x40
STATUS_READ_SIZE = 0x3DA  # 0x8 + 60*0x10 + 0x3D8 + 2

# Control / TargetSystem
OFF_CONTROL_TARGET_SYSTEM = 0x190
OFF_CONTROL_LOCAL_PLAYER = 0x76A0
OFF_TARGET_SYSTEM_TARGET = 0x80
CONTROL_READ_SIZE = 0x76B0

# ActionManager（原始只读字段，不调用任何函数）
AM_READ_SIZE = 0x68
AM_OFF_ANIMATION_LOCK = 0x08
AM_OFF_CAST_SPELL_ID = 0x24
AM_OFF_CAST_ACTION_TYPE = 0x28  # ActionType : uint
AM_OFF_CAST_ACTION_ID = 0x2C
AM_OFF_CAST_TIME_ELAPSED = 0x30
AM_OFF_CAST_TIME_TOTAL = 0x34
AM_OFF_CAST_TARGET_ID = 0x38
AM_OFF_COMBO_TIMER = 0x60
AM_OFF_COMBO_ACTION = 0x64

# JobGaugeManager（量谱联合体在 +0x08，当前职业 ID 在 +0x58）
JG_READ_SIZE = 0x60
JG_OFF_CURRENT_GAUGE = 0x00
JG_OFF_GAUGE = 0x08
JG_OFF_CLASSJOB = 0x58
GAUGE_UNION_SIZE = 0x50

# GroupManager
OFF_GROUP_MANAGER_MAIN_GROUP = 0x0020
OFF_GROUP_MEMBER_COUNT = 0x7FDC
GROUP_MAX_MEMBERS = 8
OFF_PARTY_MEMBER_NAME = 0x41C
OFF_PARTY_MEMBER_ENTITY = 0x400
OFF_PARTY_MEMBER_HP = 0x40C
OFF_PARTY_MEMBER_MAX_HP = 0x410
OFF_PARTY_MEMBER_MP = 0x414
OFF_PARTY_MEMBER_MAX_MP = 0x416
OFF_PARTY_MEMBER_CLASSJOB = 0x469
OFF_PARTY_MEMBER_LEVEL = 0x46A
OFF_PARTY_MEMBER_FLAGS = 0x484

MAX_CLASSJOB = 45
MAX_LEVEL = 120
MAX_HP_REASONABLE = 100_000_000
MAX_STATUS_COUNT = 60
MAX_PARTY_STATUSES = 12

OBJECT_KIND_NAMES = {0: "None", 1: "Player", 2: "BattleNpc", 3: "EventNpc", 4: "Treasure",
                     5: "Aetheryte", 6: "GatheringPoint", 7: "EventObj", 8: "Mount"}


class ProcessReader:
    """单个 FF14 进程的只读内存读取器（只拿 VM_READ | QUERY_INFORMATION）。"""

    def __init__(self, pid):
        self.pid = int(pid)
        self.handle = _kernel32.OpenProcess(
            PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, self.pid)
        if not self.handle:
            raise ReadError("OpenProcess 失败（错误码 %d），请尝试以管理员权限运行"
                            % ctypes.get_last_error())
        found = find_main_module(self.pid)
        if not found:
            self.close()
            raise ReadError("未找到 ffxiv_dx11.exe 主模块")
        self.base, self.size = found
        self._sig_cache = {}

    def close(self):
        if self.handle:
            try:
                _kernel32.CloseHandle(self.handle)
            except Exception:
                pass
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def read(self, addr, size):
        if not addr or addr <= 0 or size <= 0:
            raise ReadError("非法读取地址/长度：0x%X / %d" % (addr or 0, size))
        buf = ctypes.create_string_buffer(size)
        n = ctypes.c_size_t(0)
        ok = _kernel32.ReadProcessMemory(
            self.handle, ctypes.c_void_p(addr), buf, size, ctypes.byref(n))
        if not ok:
            raise ReadError("读取 0x%X（%d 字节）失败（错误码 %d）"
                            % (addr, size, ctypes.get_last_error()))
        if n.value != size:
            raise ReadError("读取 0x%X 只返回 %d/%d 字节" % (addr, n.value, size))
        return buf.raw[:n.value]

    def ptr(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def u8(self, addr):
        return self.read(addr, 1)[0]

    def scan(self, sig, chunk=8 * 1024 * 1024):
        pat = compile_sig(sig)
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
        """解析 RIP 相对 LEA：返回 (命中地址, 目标地址)；命中数不为 1 报错。"""
        if sig in self._sig_cache:
            hits = self._sig_cache[sig]
        else:
            hits = self.scan(sig)
            self._sig_cache[sig] = hits
        if len(hits) != 1:
            raise RuntimeError("特征码命中 %d 处（应为 1 处），游戏可能已更新" % len(hits))
        hit = hits[0]
        disp = struct.unpack("<i", self.read(hit + lea_offset + 3, 4))[0]
        return hit, hit + lea_offset + 7 + disp


# -------------------- 纯解析函数（合成样本可测，不依赖真实游戏） --------------------
def _f32(buf, off):
    return struct.unpack_from("<f", buf, off)[0]


def _finite(v):
    return isinstance(v, (int, float)) and math.isfinite(v)


def _clean_name(raw):
    text = raw.split(b"\x00", 1)[0]
    return text.decode("utf-8", errors="replace").strip()


def _valid_classjob(v):
    return 1 <= v <= MAX_CLASSJOB


def _valid_level(v):
    return 1 <= v <= MAX_LEVEL


def _read_position(buf):
    try:
        x, y, z = struct.unpack_from("<3f", buf, OFF_CHARACTER_POSITION)
    except struct.error:
        raise DecodeError("位置数据不足")
    if not all(_finite(v) for v in (x, y, z)):
        return None
    if max(abs(x), abs(y), abs(z)) > 100000:
        return None
    return [round(x, 3), round(y, 3), round(z, 3)]


def decode_player_state(buf):
    if len(buf) < PS_SIZE:
        raise DecodeError("PlayerState 数据不足（%d 字节）" % len(buf))
    loaded = bool(buf[0])
    anomalies = []
    out = {
        "loaded": loaded,
        "name": _clean_name(buf[1:0x41]),
        "entity_id": struct.unpack_from("<I", buf, PS_OFF_ENTITY_ID)[0],
        "classjob": None,
        "level": None,
    }
    if not loaded:
        anomalies.append("PlayerState.IsLoaded=false")
        out["anomalies"] = anomalies
        return out
    job = buf[PS_OFF_CLASSJOB]
    level = struct.unpack_from("<h", buf, PS_OFF_LEVEL)[0]
    if _valid_classjob(job):
        out["classjob"] = job
    else:
        anomalies.append("职业 ID 越界: %d" % job)
    if _valid_level(level):
        out["level"] = level
    else:
        anomalies.append("等级越界: %d" % level)
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_character(buf):
    """解析 Character 本体（GameObject + CharacterData）基础状态；不合法字段给 None。"""
    if len(buf) < CHARACTER_READ_SIZE:
        raise DecodeError("Character 数据不足（%d 字节）" % len(buf))
    anomalies = []
    max_hp = struct.unpack_from("<I", buf, OFF_CHARACTER_MAX_HP)[0]
    hp = struct.unpack_from("<I", buf, OFF_CHARACTER_HP)[0]
    if max_hp <= 0 or max_hp > MAX_HP_REASONABLE or hp > max_hp:
        anomalies.append("HP 不合理: %d/%d" % (hp, max_hp))
        hp = None
        max_hp = None
    max_mp = struct.unpack_from("<I", buf, OFF_CHARACTER_MAX_MP)[0]
    mp = struct.unpack_from("<I", buf, OFF_CHARACTER_MP)[0]
    if max_mp <= 0 or max_mp > MAX_HP_REASONABLE or mp > max_mp:
        anomalies.append("MP 不合理: %d/%d" % (mp, max_mp))
        mp = None
        max_mp = None
    job = buf[OFF_CHARACTER_CLASSJOB]
    level = buf[OFF_CHARACTER_LEVEL]
    if not _valid_classjob(job):
        anomalies.append("职业 ID 越界: %d" % job)
        job = None
    if not _valid_level(level):
        anomalies.append("等级越界: %d" % level)
        level = None
    flags = buf[OFF_CHARACTER_FLAGS]
    out = {
        "name": _clean_name(buf[OFF_CHARACTER_NAME:OFF_CHARACTER_NAME + 64]),
        "entity_id": struct.unpack_from("<I", buf, OFF_CHARACTER_ENTITY)[0],
        "hp": hp,
        "max_hp": max_hp,
        "mp": mp,
        "max_mp": max_mp,
        "classjob": job,
        "level": level,
        "dead": (hp == 0) if hp is not None else None,
        "in_combat": bool(flags & 0x02),
        "position": _read_position(buf),
    }
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_cast_info(buf):
    if len(buf) < CAST_READ_SIZE:
        raise DecodeError("CastInfo 数据不足（%d 字节）" % len(buf))
    flags = buf[0]
    casting = bool(flags & 0x01)
    out = {
        "casting": casting,
        "interruptible": bool(flags & 0x02),
        "action_type": None,
        "action_id": None,
        "target_id": None,
        "elapsed": None,
        "total": None,
        "remaining": None,
        "progress": None,
    }
    if not casting:
        return out
    action_id = struct.unpack_from("<I", buf, 0x04)[0]
    target_id = struct.unpack_from("<Q", buf, 0x10)[0]
    elapsed = _f32(buf, 0x34)
    base = _f32(buf, 0x38)
    total = _f32(buf, 0x3C)
    anomalies = []
    out["action_type"] = buf[0x01]
    out["action_id"] = action_id or None
    out["target_id"] = target_id or None
    if not _finite(elapsed) or not _finite(total) or elapsed < 0:
        anomalies.append("读条时间不合理")
    elif total > 0:
        total_use = total if total <= 3600 else base
        out["elapsed"] = round(elapsed, 3)
        out["total"] = round(total_use, 3) if _finite(total_use) else None
        if out["total"]:
            out["remaining"] = round(max(total_use - elapsed, 0.0), 3)
            out["progress"] = round(min(max(elapsed / total_use, 0.0), 1.0), 3)
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_status_manager(buf, limit=None):
    """解析 StatusManager：返回当前有效状态条（过滤 StatusId=0）。"""
    if len(buf) < STATUS_READ_SIZE:
        raise DecodeError("StatusManager 数据不足（%d 字节）" % len(buf))
    count = buf[0x3D8]
    anomalies = []
    if count > MAX_STATUS_COUNT:
        anomalies.append("状态数量越界: %d" % count)
        count = MAX_STATUS_COUNT
    statuses = []
    max_n = count if limit is None else min(count, limit)
    for i in range(max_n):
        off = 0x8 + i * 0x10
        sid, param = struct.unpack_from("<HH", buf, off)
        if sid == 0:
            continue
        remaining = _f32(buf, off + 0x4)
        source = struct.unpack_from("<Q", buf, off + 0x8)[0]
        if not _finite(remaining) or remaining < -1.0 or remaining > 86400.0:
            remaining = None
        item = {"id": sid, "param": param, "source": source}
        item["remaining"] = None if remaining is None else round(remaining, 2)
        statuses.append(item)
    out = {"count": count, "statuses": statuses}
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_party_member(buf):
    if len(buf) < PARTY_MEMBER_SIZE:
        raise DecodeError("PartyMember 数据不足（%d 字节）" % len(buf))
    anomalies = []
    max_hp = struct.unpack_from("<I", buf, OFF_PARTY_MEMBER_MAX_HP)[0]
    hp = struct.unpack_from("<I", buf, OFF_PARTY_MEMBER_HP)[0]
    if max_hp <= 0 or max_hp > MAX_HP_REASONABLE or hp > max_hp:
        anomalies.append("HP 不合理: %d/%d" % (hp, max_hp))
        hp = None
        max_hp = None
    max_mp = struct.unpack_from("<H", buf, OFF_PARTY_MEMBER_MAX_MP)[0]
    mp = struct.unpack_from("<H", buf, OFF_PARTY_MEMBER_MP)[0]
    if max_mp <= 0 or mp > max_mp:
        anomalies.append("MP 不合理: %d/%d" % (mp, max_mp))
        mp = None
        max_mp = None
    job = buf[OFF_PARTY_MEMBER_CLASSJOB]
    level = buf[OFF_PARTY_MEMBER_LEVEL]
    if not _valid_classjob(job):
        anomalies.append("职业 ID 越界: %d" % job)
        job = None
    if not _valid_level(level):
        anomalies.append("等级越界: %d" % level)
        level = None
    try:
        statuses = decode_status_manager(buf[:0x3E0], limit=MAX_PARTY_STATUSES)["statuses"]
    except DecodeError:
        statuses = None
    out = {
        "name": _clean_name(buf[OFF_PARTY_MEMBER_NAME:OFF_PARTY_MEMBER_NAME + 64]),
        "entity_id": struct.unpack_from("<I", buf, OFF_PARTY_MEMBER_ENTITY)[0],
        "hp": hp,
        "max_hp": max_hp,
        "mp": mp,
        "max_mp": max_mp,
        "classjob": job,
        "level": level,
        "dead": (hp == 0) if hp is not None else None,
        "statuses": statuses,
    }
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_target(buf):
    """解析目标 GameObject 头部；仅 Player / BattleNpc 才读 HP 等战斗字段。"""
    if len(buf) < CHARACTER_READ_SIZE:
        raise DecodeError("目标数据不足（%d 字节）" % len(buf))
    kind = buf[OFF_CHARACTER_OBJECT_KIND]
    out = {
        "name": _clean_name(buf[OFF_CHARACTER_NAME:OFF_CHARACTER_NAME + 64]),
        "entity_id": struct.unpack_from("<I", buf, OFF_CHARACTER_ENTITY)[0],
        "base_id": struct.unpack_from("<I", buf, OFF_CHARACTER_BASE_ID)[0],
        "object_kind": kind,
        "kind_name": OBJECT_KIND_NAMES.get(kind, "Unknown"),
        "hp": None,
        "max_hp": None,
        "classjob": None,
        "level": None,
        "position": _read_position(buf),
    }
    if kind in (1, 2):
        try:
            basic = decode_character(buf)
        except DecodeError:
            basic = {}
        for key in ("hp", "max_hp", "classjob", "level"):
            out[key] = basic.get(key)
        anomalies = list(basic.get("anomalies", []))
        if kind == 2:
            # 敌对/木桩没有玩家职业与魔力，只保留 HP 合理性提示
            out["classjob"] = None
            anomalies = [a for a in anomalies if a.startswith("HP")]
        if anomalies:
            out["anomalies"] = anomalies
    return out


def distance_3d(a, b):
    if not a or not b:
        return None
    try:
        dx = a[0] - b[0]
        dy = a[1] - b[1]
        dz = a[2] - b[2]
        d = math.sqrt(dx * dx + dy * dy + dz * dz)
        if not math.isfinite(d):
            return None
        return round(d, 2)
    except (TypeError, IndexError):
        return None


def decode_action_manager(buf):
    """解析 ActionManager 原始只读字段（不调用游戏函数，不代表技能是否可用）。"""
    if len(buf) < AM_READ_SIZE:
        raise DecodeError("ActionManager 数据不足（%d 字节）" % len(buf))
    anomalies = []

    def checked_f32(off, name, lo, hi):
        v = _f32(buf, off)
        if not _finite(v):
            anomalies.append("%s 不是有限数值" % name)
            return None
        if v < lo or v > hi:
            anomalies.append("%s 越界: %s" % (name, v))
            return None
        return round(v, 3)

    out = {
        "animation_lock": checked_f32(AM_OFF_ANIMATION_LOCK, "AnimationLock", 0.0, 60.0),
        "cast_spell_id": struct.unpack_from("<I", buf, AM_OFF_CAST_SPELL_ID)[0] or None,
        "cast_action_type": struct.unpack_from("<I", buf, AM_OFF_CAST_ACTION_TYPE)[0],
        "cast_action_id": struct.unpack_from("<I", buf, AM_OFF_CAST_ACTION_ID)[0] or None,
        "cast_time_elapsed": checked_f32(AM_OFF_CAST_TIME_ELAPSED, "CastTimeElapsed", 0.0, 3600.0),
        "cast_time_total": checked_f32(AM_OFF_CAST_TIME_TOTAL, "CastTimeTotal", 0.0, 3600.0),
        "cast_target_id": struct.unpack_from("<Q", buf, AM_OFF_CAST_TARGET_ID)[0] or None,
        "combo_timer": checked_f32(AM_OFF_COMBO_TIMER, "Combo.Timer", 0.0, 60.0),
        "combo_action": struct.unpack_from("<I", buf, AM_OFF_COMBO_ACTION)[0] or None,
    }
    if anomalies:
        out["anomalies"] = anomalies
    return out


def _u8(buf, off):
    return buf[off]


def _i8(buf, off):
    return struct.unpack_from("<b", buf, off)[0]


def _u16(buf, off):
    return struct.unpack_from("<H", buf, off)[0]


def _i16(buf, off):
    return struct.unpack_from("<h", buf, off)[0]


_GAUGE_INT_READERS = {
    "u8": (1, _u8),
    "i8": (1, _i8),
    "u16": (2, _u16),
    "i16": (2, _i16),
}


def _gauge_put(out, anomalies, key, value, lo, hi):
    """写入一个量谱字段；超出范围置 None 并记录 anomaly（上下限为 None 表示不校验）。"""
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        out[key] = None
        anomalies.append("%s 越界: %d" % (key, value))
    else:
        out[key] = value


def _decode_gauge_fields(job, union, size, fields):
    """按字段表解析量谱：fields 为 (键, 偏移, 类型, 下限, 上限) 序列。"""
    if len(union) < size:
        raise DecodeError("%sGauge 数据不足（%d 字节）" % (job, len(union)))
    out = {"supported": True, "job": job}
    anomalies = []
    for key, off, kind, lo, hi in fields:
        width, reader = _GAUGE_INT_READERS[kind]
        if off + width > size:
            raise DecodeError("%sGauge 字段 %s 超出结构体大小" % (job, key))
        _gauge_put(out, anomalies, key, reader(union, off), lo, hi)
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_whm_gauge(union):
    """WhiteMageGauge（FieldOffset 相对量谱结构起点，即 Manager+0x08 起的联合体）。"""
    if len(union) < 0x10:
        raise DecodeError("WhiteMageGauge 数据不足（%d 字节）" % len(union))
    anomalies = []
    timer = struct.unpack_from("<h", union, 0x0A)[0]
    lily = union[0x0C]
    blood_lily = union[0x0D]
    out = {"supported": True, "job": "WhiteMage"}
    if 0 <= lily <= 3:
        out["lily"] = lily
    else:
        out["lily"] = None
        anomalies.append("Lily 越界: %d" % lily)
    if 0 <= blood_lily <= 3:
        out["blood_lily"] = blood_lily
    else:
        out["blood_lily"] = None
        anomalies.append("BloodLily 越界: %d" % blood_lily)
    out["lily_timer_raw"] = timer
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_sch_gauge(union):
    """ScholarGauge（Size 0x10）。"""
    return _decode_gauge_fields("Scholar", union, 0x10, (
        ("aetherflow", 0x08, "u8", 0, 3),
        ("fairy_gauge", 0x09, "u8", 0, 100),
        ("seraph_timer_raw", 0x0A, "i16", None, None),
        ("dismissed_fairy", 0x0C, "u8", 0, 1),
    ))


def decode_ast_gauge(union):
    """AstrologianGauge（Size 0x30）：0x08 起 4 张卡各占 4 bit，0x0A 抽卡流派。"""
    if len(union) < 0x30:
        raise DecodeError("AstrologianGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "Astrologian"}
    anomalies = []
    cards = _u16(union, 0x08)
    for i, key in enumerate(("card1", "card2", "card3", "current_arcana")):
        _gauge_put(out, anomalies, key, (cards >> (i * 4)) & 0x0F, 0, 8)
    _gauge_put(out, anomalies, "current_draw", _u8(union, 0x0A), 0, 1)
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_sge_gauge(union):
    """SageGauge（Size 0x10）。"""
    if len(union) < 0x10:
        raise DecodeError("SageGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "Sage"}
    anomalies = []
    out["addersgall_timer_raw"] = _i16(union, 0x08)
    _gauge_put(out, anomalies, "addersgall", _u8(union, 0x0A), 0, 3)
    _gauge_put(out, anomalies, "addersting", _u8(union, 0x0B), 0, 3)
    eukrasia = _u8(union, 0x0C)
    out["eukrasia"] = eukrasia
    out["eukrasia_active"] = eukrasia > 0
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_blm_gauge(union):
    """BlackMageGauge（Size 0x30）：0x0D 位域拆 EnochianActive/ParadoxActive/AstralSoulStacks。"""
    if len(union) < 0x30:
        raise DecodeError("BlackMageGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "BlackMage"}
    anomalies = []
    out["enochian_timer_raw"] = _i16(union, 0x08)
    _gauge_put(out, anomalies, "element_stance", _i8(union, 0x0A), -3, 3)
    _gauge_put(out, anomalies, "umbral_hearts", _u8(union, 0x0B), 0, 3)
    _gauge_put(out, anomalies, "polyglot_stacks", _u8(union, 0x0C), 0, 6)
    bits = _u8(union, 0x0D)
    out["enochian_active"] = bool(bits & 0x01)
    out["paradox_active"] = bool(bits & 0x02)
    out["astral_soul_stacks"] = (bits >> 2) & 0x07
    stance = out["element_stance"]
    if stance is None:
        out["umbral_stacks"] = None
        out["astral_stacks"] = None
    else:
        out["umbral_stacks"] = 0 if stance >= 0 else -stance
        out["astral_stacks"] = 0 if stance <= 0 else stance
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_smn_gauge(union):
    """SummonerGauge（Size 0x10）：0x0E 位域拆 AttunementType/AttunementCount。"""
    if len(union) < 0x10:
        raise DecodeError("SummonerGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "Summoner"}
    out["summon_timer_raw"] = _u16(union, 0x08)      # 毫秒倒计时（源码注释）
    out["attunement_timer_raw"] = _u16(union, 0x0A)  # 毫秒倒计时（源码注释）
    out["return_summon"] = _u8(union, 0x0C)
    out["return_summon_glam"] = _u8(union, 0x0D)
    attunement = _u8(union, 0x0E)
    out["attunement_type"] = attunement & 0x03
    out["attunement_count"] = (attunement >> 2) & 0x3F
    out["aether_flags"] = _u8(union, 0x0F)
    return out


def decode_nin_gauge(union):
    """NinjaGauge（FieldOffset 相对量谱结构起点）。"""
    if len(union) < 0x10:
        raise DecodeError("NinjaGauge 数据不足（%d 字节）" % len(union))
    anomalies = []
    ninki = union[0x08]
    kazematoi = union[0x0A]
    out = {"supported": True, "job": "Ninja"}
    if 0 <= ninki <= 100:
        out["ninki"] = ninki
    else:
        out["ninki"] = None
        anomalies.append("Ninki 越界: %d" % ninki)
    if 0 <= kazematoi <= 5:
        out["kazematoi"] = kazematoi
    else:
        out["kazematoi"] = None
        anomalies.append("Kazematoi 越界: %d" % kazematoi)
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_rdm_gauge(union):
    """RedMageGauge（Size 0x50，源码仅定义 0x08~0x0A 三个字段）。"""
    return _decode_gauge_fields("RedMage", union, 0x50, (
        ("white_mana", 0x08, "u8", 0, 100),
        ("black_mana", 0x09, "u8", 0, 100),
        ("mana_stacks", 0x0A, "u8", 0, 3),
    ))


def decode_pct_gauge(union):
    """PictomancerGauge（Size 0x10）；标志位派生属性按源码位与判断计算。"""
    if len(union) < 0x10:
        raise DecodeError("PictomancerGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "Pictomancer"}
    anomalies = []
    _gauge_put(out, anomalies, "pallete_gauge", _u8(union, 0x08), 0, 100)
    _gauge_put(out, anomalies, "paint", _u8(union, 0x0A), 0, 5)
    canvas = _u8(union, 0x0B)
    creature = _u8(union, 0x0C)
    out["canvas_flags"] = canvas
    out["creature_flags"] = creature
    out["creature_motif_drawn"] = bool(canvas & 0x0F)
    out["weapon_motif_drawn"] = bool(canvas & 0x10)
    out["landscape_motif_drawn"] = bool(canvas & 0x20)
    out["moogle_portrait_ready"] = bool(creature & 0x10)
    out["madeen_portrait_ready"] = bool(creature & 0x20)
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_brd_gauge(union):
    """BardGauge（Size 0x10）。"""
    return _decode_gauge_fields("Bard", union, 0x10, (
        ("song_timer_raw", 0x08, "u16", None, None),
        ("repertoire", 0x0C, "u8", 0, 3),
        ("soul_voice", 0x0D, "u8", 0, 100),
        ("radiant_finale_coda", 0x0E, "u8", 0, 3),
        ("song_flags", 0x0F, "u8", None, None),
    ))


def decode_mch_gauge(union):
    """MachinistGauge（Size 0x10）。"""
    return _decode_gauge_fields("Machinist", union, 0x10, (
        ("overheat_time_remaining_raw", 0x08, "i16", None, None),
        ("summon_time_remaining_raw", 0x0A, "i16", None, None),
        ("heat", 0x0C, "u8", 0, 100),
        ("battery", 0x0D, "u8", 0, 100),
        ("last_summon_battery_power", 0x0E, "u8", 0, 100),
        # 真机实测为枚举：0=无、1=过热计时、2=召唤计时
        ("timer_active", 0x0F, "u8", 0, 2),
    ))


def decode_dnc_gauge(union):
    """DancerGauge（Size 0x10）：0x0A 起 4 格舞步，0x0E 当前索引；越界索引按源码返回 Finish=0。"""
    if len(union) < 0x10:
        raise DecodeError("DancerGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "Dancer"}
    anomalies = []
    _gauge_put(out, anomalies, "feathers", _u8(union, 0x08), 0, 4)
    _gauge_put(out, anomalies, "esprit", _u8(union, 0x09), 0, 100)
    steps = []
    for i in range(4):
        key = "dance_step%d" % (i + 1)
        _gauge_put(out, anomalies, key, _u8(union, 0x0A + i), 0, 4)
        steps.append(out[key])
    step_index = _u8(union, 0x0E)
    out["step_index"] = step_index
    out["current_step"] = 0 if step_index >= 4 else steps[step_index]
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_mnk_gauge(union):
    """MonkGauge（Size 0x10）：0x0C 位域拆三种兽魂连击计数。"""
    if len(union) < 0x10:
        raise DecodeError("MonkGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "Monk"}
    anomalies = []
    _gauge_put(out, anomalies, "chakra", _u8(union, 0x08), 0, 5)
    _gauge_put(out, anomalies, "beast_chakra1", _u8(union, 0x09), 0, 3)
    _gauge_put(out, anomalies, "beast_chakra2", _u8(union, 0x0A), 0, 3)
    _gauge_put(out, anomalies, "beast_chakra3", _u8(union, 0x0B), 0, 3)
    stacks = _u8(union, 0x0C)
    out["opo_opo_stacks"] = stacks & 0x03
    out["raptor_stacks"] = (stacks >> 2) & 0x03
    out["coeurl_stacks"] = (stacks >> 4) & 0x03
    _gauge_put(out, anomalies, "nadi", _u8(union, 0x0D), 0, 3)
    out["blitz_time_remaining_raw"] = _u16(union, 0x0E)
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_drg_gauge(union):
    """DragoonGauge（Size 0x10）。"""
    return _decode_gauge_fields("Dragoon", union, 0x10, (
        ("lotd_timer_raw", 0x08, "i16", None, None),
        ("lotd_state", 0x0A, "u8", 0, 2),
        ("eye_count", 0x0B, "u8", 0, 5),
        ("firstminds_focus_count", 0x0C, "u8", 0, 2),
    ))


def decode_sam_gauge(union):
    """SamuraiGauge（Size 0x10）。"""
    return _decode_gauge_fields("Samurai", union, 0x10, (
        ("kaeshi", 0x0A, "u8", 0, 4),
        ("kenki", 0x0B, "u8", 0, 100),
        ("meditation_stacks", 0x0C, "u8", 0, 5),
        ("sen_flags", 0x0D, "u8", 0, 7),
    ))


def decode_rpr_gauge(union):
    """ReaperGauge（Size 0x30）。"""
    return _decode_gauge_fields("Reaper", union, 0x30, (
        ("soul", 0x08, "u8", 0, 100),
        ("shroud", 0x09, "u8", 0, 100),
        ("enshrouded_time_remaining_raw", 0x0A, "u16", None, None),
        ("lemure_shroud", 0x0C, "u8", 0, 5),
        ("void_shroud", 0x0D, "u8", 0, 5),
    ))


def decode_vpr_gauge(union):
    """ViperGauge（Size 0x18）：0x10 按位拆 SerpentCombo（bit 2..7）。"""
    if len(union) < 0x18:
        raise DecodeError("ViperGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "Viper"}
    anomalies = []
    _gauge_put(out, anomalies, "rattling_coil_stacks", _u8(union, 0x08), 0, 3)
    _gauge_put(out, anomalies, "anguine_tribute", _u8(union, 0x09), 0, 3)
    _gauge_put(out, anomalies, "serpent_offering", _u8(union, 0x0A), 0, 100)
    _gauge_put(out, anomalies, "dread_combo", _u8(union, 0x0B), 0, 6)
    out["reawakened_timer_raw"] = _u16(union, 0x0E)
    state = _u8(union, 0x10)
    out["serpent_combo_state"] = state
    out["serpent_combo"] = (state >> 2) & 0x3F
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_bst_gauge(union):
    """BeastmasterGauge（Size 0x18，限定职业）：0x0F/0x10 按位拆状态位域。"""
    if len(union) < 0x18:
        raise DecodeError("BeastmasterGauge 数据不足（%d 字节）" % len(union))
    out = {"supported": True, "job": "Beastmaster"}
    anomalies = []
    for key, off in (("tp_gauge", 0x08), ("pet_tp_gauge", 0x09),
                     ("pet_tp_at_last_use", 0x0A), ("active_battlehorn", 0x0B),
                     ("instinctual_combo_state", 0x0C)):
        out[key] = _u8(union, off)
    _gauge_put(out, anomalies, "current_affinity", _u8(union, 0x0D), 0, 6)
    out["chain_count"] = _u8(union, 0x0E)
    kinship = _u8(union, 0x0F)
    out["kinship_state"] = kinship
    out["kinship_battlehorn"] = kinship & 0x0F
    out["kinship_classification"] = (kinship >> 4) & 0x0F
    instinct = _u8(union, 0x10)
    out["instinct_state"] = instinct
    out["natural_instinct"] = instinct & 0x03
    out["mastered_instinct"] = (instinct >> 2) & 0x03
    if anomalies:
        out["anomalies"] = anomalies
    return out


def decode_drk_gauge(union):
    """DarkKnightGauge（Size 0x18）。"""
    return _decode_gauge_fields("DarkKnight", union, 0x18, (
        ("blood", 0x08, "u8", 0, 100),
        ("dark_arts_state", 0x09, "u8", 0, 3),
        ("darkside_timer_raw", 0x0A, "u16", None, None),
        ("shadow_timer_raw", 0x0C, "u16", None, None),
        ("delirium_step", 0x10, "u16", None, None),
    ))


def decode_pld_gauge(union):
    """PaladinGauge（Size 0x10）。"""
    return _decode_gauge_fields("Paladin", union, 0x10, (
        ("oath_gauge", 0x08, "u8", 0, 100),
        ("confiteor_combo_timer_raw", 0x0A, "u16", None, None),
        ("confiteor_combo_step", 0x0C, "u8", 0, 5),
    ))


def decode_war_gauge(union):
    """WarriorGauge（Size 0x10）。"""
    return _decode_gauge_fields("Warrior", union, 0x10, (
        ("beast_gauge", 0x08, "u8", 0, 100),
    ))


def decode_gnb_gauge(union):
    """GunbreakerGauge（Size 0x10）。"""
    return _decode_gauge_fields("Gunbreaker", union, 0x10, (
        ("ammo", 0x08, "u8", 0, 4),
        ("max_timer_duration_raw", 0x0A, "i16", None, None),
        ("ammo_combo_step", 0x0C, "u8", 0, 5),
    ))


# 职业 ID -> 量谱解析器（ClassJob 表编号；27=召唤、28=学者、43=兽王，已真机核对）
_GAUGE_DECODERS = {
    19: decode_pld_gauge,
    20: decode_mnk_gauge,
    21: decode_war_gauge,
    22: decode_drg_gauge,
    23: decode_brd_gauge,
    24: decode_whm_gauge,
    25: decode_blm_gauge,
    27: decode_smn_gauge,
    28: decode_sch_gauge,
    30: decode_nin_gauge,
    31: decode_mch_gauge,
    32: decode_drk_gauge,
    33: decode_ast_gauge,
    34: decode_sam_gauge,
    35: decode_rdm_gauge,
    37: decode_gnb_gauge,
    38: decode_dnc_gauge,
    39: decode_rpr_gauge,
    40: decode_sge_gauge,
    41: decode_vpr_gauge,
    42: decode_pct_gauge,
    43: decode_bst_gauge,
}


def decode_gauge(job_id, union):
    """按职业 ID 解析量谱；无职业量谱或未接入的职业返回 supported=False + 原始头字节。"""
    decoder = _GAUGE_DECODERS.get(job_id)
    if decoder is None:
        return {"supported": False, "job": "Unsupported", "raw_head": union[:0x18].hex()}
    return decoder(union)


def decode_job_gauge_manager(buf):
    if len(buf) < JG_READ_SIZE:
        raise DecodeError("JobGaugeManager 数据不足（%d 字节）" % len(buf))
    anomalies = []
    job_id = buf[JG_OFF_CLASSJOB]
    current_ptr = struct.unpack_from("<Q", buf, JG_OFF_CURRENT_GAUGE)[0]
    union = buf[JG_OFF_GAUGE:JG_OFF_GAUGE + GAUGE_UNION_SIZE]
    out = {"classjob": None, "current_gauge_ptr": current_ptr or None, "gauge": None}
    if _valid_classjob(job_id):
        out["classjob"] = job_id
        try:
            out["gauge"] = decode_gauge(job_id, union)
        except DecodeError as e:
            anomalies.append(str(e))
    else:
        anomalies.append("JobGaugeManager.ClassJobId 越界: %d" % job_id)
    if anomalies:
        out["anomalies"] = anomalies
    return out


# -------------------- 进程快照采集 --------------------
def resolve_static(reader):
    """解析本进程需要的静态地址；失败的项记入 errors，不抛异常。"""
    out = {"errors": {}}
    for key, sig, lea in (
        ("player_state_static", SIG_PLAYER_STATE, 0),
        ("control", SIG_CONTROL, 0),
        ("group_manager", SIG_GROUP_MANAGER, 2),
        ("action_manager", SIG_ACTION_MANAGER, 0),
        ("job_gauge_manager", SIG_JOB_GAUGE_MANAGER, 0),
    ):
        try:
            _hit, addr = reader.resolve(sig, lea)
            out[key] = addr
        except Exception as e:
            out[key] = None
            out["errors"][key] = str(e)
    return out


def _section_unknown(reason):
    return {"readable": False, "error": str(reason)}


def collect_snapshot(reader, static):
    """按已解析静态地址读取一份摘要；每个模块独立 try，失败仅该模块 unknown。"""
    snap = {"pid": getattr(reader, "pid", None), "sections": {}}
    static_errors = static.get("errors") or {}

    def missing(key):
        return static_errors.get(key) or ("未解析到 %s" % key)

    control = static.get("control")
    local = None
    local_error = None
    if control:
        try:
            local = reader.ptr(control + OFF_CONTROL_LOCAL_PLAYER)
            if not local:
                local_error = "LocalPlayer 指针为空"
        except Exception as e:
            local_error = str(e)
    else:
        local_error = missing("control")

    # 职业与等级（StaticAddress 解析出的就是 PlayerState 对象地址，不再解引用）
    ps_static = static.get("player_state_static")
    if ps_static:
        try:
            snap["sections"]["player_state"] = decode_player_state(reader.read(ps_static, PS_SIZE))
        except Exception as e:
            snap["sections"]["player_state"] = _section_unknown(e)
    else:
        snap["sections"]["player_state"] = _section_unknown(missing("player_state_static"))

    # 自身角色基础
    character = None
    if local:
        try:
            character = decode_character(reader.read(local, CHARACTER_READ_SIZE))
            snap["sections"]["character"] = character
        except Exception as e:
            snap["sections"]["character"] = _section_unknown(e)
    else:
        snap["sections"]["character"] = _section_unknown(local_error)

    # 自身增益 / 减益
    if local:
        try:
            snap["sections"]["statuses"] = decode_status_manager(
                reader.read(local + OFF_BATTLECHARA_STATUS, STATUS_READ_SIZE))
        except Exception as e:
            snap["sections"]["statuses"] = _section_unknown(e)
    else:
        snap["sections"]["statuses"] = _section_unknown(local_error)

    # 自身读条
    if local:
        try:
            snap["sections"]["cast"] = decode_cast_info(
                reader.read(local + OFF_BATTLECHARA_CAST, CAST_READ_SIZE))
        except Exception as e:
            snap["sections"]["cast"] = _section_unknown(e)
    else:
        snap["sections"]["cast"] = _section_unknown(local_error)

    # 当前目标
    target_ptr = None
    if control:
        try:
            target_ptr = reader.ptr(control + OFF_CONTROL_TARGET_SYSTEM + OFF_TARGET_SYSTEM_TARGET)
        except Exception as e:
            snap["sections"]["target"] = _section_unknown(e)
    else:
        snap["sections"]["target"] = _section_unknown(missing("control"))
    if "target" not in snap["sections"]:
        if not target_ptr:
            snap["sections"]["target"] = {"readable": True, "target": None}
        else:
            try:
                target = decode_target(reader.read(target_ptr, CHARACTER_READ_SIZE))
                target["distance"] = distance_3d(
                    (character or {}).get("position"), target.get("position"))
                try:
                    target["cast"] = decode_cast_info(
                        reader.read(target_ptr + OFF_BATTLECHARA_CAST, CAST_READ_SIZE))
                except Exception as e:
                    target["cast"] = _section_unknown(e)
                try:
                    target["statuses"] = decode_status_manager(
                        reader.read(target_ptr + OFF_BATTLECHARA_STATUS, STATUS_READ_SIZE))
                except Exception as e:
                    target["statuses"] = _section_unknown(e)
                snap["sections"]["target"] = {"readable": True, "target": target}
            except Exception as e:
                snap["sections"]["target"] = _section_unknown(e)

    # 队伍
    gm = static.get("group_manager")
    if gm:
        try:
            group = gm + OFF_GROUP_MANAGER_MAIN_GROUP
            count = reader.read(group + OFF_GROUP_MEMBER_COUNT, 1)[0]
            anomalies = []
            if count > GROUP_MAX_MEMBERS:
                anomalies.append("MemberCount 越界: %d" % count)
                count = GROUP_MAX_MEMBERS
            members = []
            for i in range(count):
                base = group + i * PARTY_MEMBER_SIZE
                try:
                    members.append(decode_party_member(reader.read(base, PARTY_MEMBER_SIZE)))
                except Exception as e:
                    members.append({"readable": False, "error": str(e)})
            party = {"count": count, "members": members}
            if anomalies:
                party["anomalies"] = anomalies
            snap["sections"]["party"] = party
        except Exception as e:
            snap["sections"]["party"] = _section_unknown(e)
    else:
        snap["sections"]["party"] = _section_unknown(missing("group_manager"))

    # 职业量谱（JobGaugeManager 静态地址为对象地址本身）
    jgm = static.get("job_gauge_manager")
    if jgm:
        try:
            snap["sections"]["job_gauge"] = decode_job_gauge_manager(
                reader.read(jgm, JG_READ_SIZE))
        except Exception as e:
            snap["sections"]["job_gauge"] = _section_unknown(e)
    else:
        snap["sections"]["job_gauge"] = _section_unknown(missing("job_gauge_manager"))

    # 动作管理（只读原始字段，不调用任何函数）
    am = static.get("action_manager")
    if am:
        try:
            snap["sections"]["action_manager"] = decode_action_manager(
                reader.read(am, AM_READ_SIZE))
        except Exception as e:
            snap["sections"]["action_manager"] = _section_unknown(e)
    else:
        snap["sections"]["action_manager"] = _section_unknown(missing("action_manager"))

    return snap


# -------------------- 输出 --------------------
def _fmt_unknown(sec):
    return "unknown（%s）" % sec.get("error", "读取失败")


def _target_statuses_text(sec):
    """把目标的状态列表拼成一句话；读取失败/缺失明确标 unknown。"""
    if not isinstance(sec, dict):
        return ""
    if sec.get("readable") is False:
        return " buff=unknown（%s）" % sec.get("error", "读取失败")
    items = ["%d(参数%d,%s)" % (
        s["id"], s["param"], "?" if s["remaining"] is None else "%ss" % s["remaining"])
        for s in sec.get("statuses", [])]
    return " buff=%s" % ("、".join(items) if items else "无")


def _format_gauge_fields(gauge):
    """按字段顺序拼量谱文本；白魔 lily_timer_raw 沿用旧标签。"""
    parts = []
    for key, value in gauge.items():
        if key in ("supported", "job", "anomalies"):
            continue
        label = "lily_timer(原始值)" if key == "lily_timer_raw" else key
        parts.append("%s=%s" % (label, value))
    return " ".join(parts)


def format_summary(snap):
    lines = []
    pid = snap.get("pid")
    if snap.get("error"):
        return "=== PID %s ===\n  连接失败：%s" % (pid, snap["error"])
    lines.append("=== PID %s ===" % pid)
    sec = snap.get("sections", {})

    ps = sec.get("player_state", {})
    if ps.get("readable") is False:
        lines.append("[职业/等级] " + _fmt_unknown(ps))
    else:
        lines.append("[职业/等级] name=%s classjob=%s level=%s loaded=%s%s" % (
            ps.get("name"), ps.get("classjob"), ps.get("level"), ps.get("loaded"),
            (" | 异常: " + "; ".join(ps["anomalies"])) if ps.get("anomalies") else ""))
    ch = sec.get("character", {})
    if ch.get("readable") is False:
        lines.append("[角色] " + _fmt_unknown(ch))
    else:
        lines.append("[角色] name=%s hp=%s/%s mp=%s/%s dead=%s in_combat=%s pos=%s%s" % (
            ch.get("name"), ch.get("hp"), ch.get("max_hp"), ch.get("mp"), ch.get("max_mp"),
            ch.get("dead"), ch.get("in_combat"), ch.get("position"),
            (" | 异常: " + "; ".join(ch["anomalies"])) if ch.get("anomalies") else ""))
    st = sec.get("statuses", {})
    if st.get("readable") is False:
        lines.append("[增益/减益] " + _fmt_unknown(st))
    else:
        items = ["%d(参数%d,%s)" % (
            s["id"], s["param"], "?" if s["remaining"] is None else "%ss" % s["remaining"])
            for s in st.get("statuses", [])]
        lines.append("[增益/减益] 有效 %d 条（NumValidStatuses=%s）：%s" % (
            len(items), st.get("count"), "、".join(items) if items else "无"))
    ca = sec.get("cast", {})
    if ca.get("readable") is False:
        lines.append("[自身读条] " + _fmt_unknown(ca))
    else:
        if ca.get("casting"):
            lines.append("[自身读条] action=%s target=%s 进度=%s/%s 剩余=%s 可打断=%s" % (
                ca.get("action_id"), ca.get("target_id"), ca.get("elapsed"),
                ca.get("total"), ca.get("remaining"), ca.get("interruptible")))
        else:
            lines.append("[自身读条] 未读条")

    tg = sec.get("target", {})
    if tg.get("readable") is False:
        lines.append("[目标] " + _fmt_unknown(tg))
    elif not tg.get("target"):
        lines.append("[目标] 无目标")
    else:
        t = tg["target"]
        tcast = t.get("cast")
        if isinstance(tcast, dict) and tcast.get("casting"):
            cast_txt = "读条 action=%s %s/%s" % (
                tcast.get("action_id"), tcast.get("elapsed"), tcast.get("total"))
        elif isinstance(tcast, dict) and tcast.get("readable") is False:
            cast_txt = "读条 unknown"
        else:
            cast_txt = "未读条"
        lines.append("[目标] name=%s kind=%s(%s) entity=%s hp=%s/%s 距离=%s %s%s" % (
            t.get("name"), t.get("kind_name"), t.get("object_kind"), t.get("entity_id"),
            t.get("hp"), t.get("max_hp"), t.get("distance"), cast_txt,
            _target_statuses_text(t.get("statuses"))))

    pt = sec.get("party", {})
    if pt.get("readable") is False:
        lines.append("[队伍] " + _fmt_unknown(pt))
    elif not pt.get("members"):
        lines.append("[队伍] 单人（count=%s）" % pt.get("count"))
    else:
        lines.append("[队伍] count=%s" % pt.get("count"))
        for i, m in enumerate(pt.get("members", [])):
            if m.get("readable") is False:
                lines.append("  #%d unknown（%s）" % (i + 1, m.get("error")))
                continue
            ids = [s["id"] for s in (m.get("statuses") or [])]
            lines.append("  #%d %s job=%s lv=%s hp=%s/%s mp=%s/%s dead=%s statuses=%s" % (
                i + 1, m.get("name"), m.get("classjob"), m.get("level"),
                m.get("hp"), m.get("max_hp"), m.get("mp"), m.get("max_mp"),
                m.get("dead"), ids))

    jg = sec.get("job_gauge", {})
    if jg.get("readable") is False:
        lines.append("[职业量谱] " + _fmt_unknown(jg))
    else:
        g = jg.get("gauge") or {}
        if g.get("supported"):
            txt = "%s %s" % (g.get("job"), _format_gauge_fields(g))
            lines.append("[职业量谱] job=%s %s%s" % (
                jg.get("classjob"), txt,
                (" | 异常: " + "; ".join(g["anomalies"])) if g.get("anomalies") else ""))
        else:
            lines.append("[职业量谱] job=%s 暂未接入该职业解析 raw=%s" % (
                jg.get("classjob"), g.get("raw_head")))
        if jg.get("anomalies"):
            lines.append("  量谱异常: " + "; ".join(jg["anomalies"]))

    am = sec.get("action_manager", {})
    if am.get("readable") is False:
        lines.append("[动作管理] " + _fmt_unknown(am))
    else:
        lines.append("[动作管理] animation_lock=%s combo=%s(timer=%s) cast_spell=%s cast_action=%s(type=%s) cast_time=%s/%s cast_target=%s%s" % (
            am.get("animation_lock"), am.get("combo_action"), am.get("combo_timer"),
            am.get("cast_spell_id"), am.get("cast_action_id"), am.get("cast_action_type"),
            am.get("cast_time_elapsed"), am.get("cast_time_total"), am.get("cast_target_id"),
            (" | 异常: " + "; ".join(am["anomalies"])) if am.get("anomalies") else ""))
    lines.append("")
    return "\n".join(lines)
