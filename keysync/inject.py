# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""后台 DirectInput GetDeviceData hook、IAT 补丁与 x64 机器码拼装（仅后台游戏进程）。"""

import collections
import ctypes
import os
import struct
import time
import uuid
import ctypes.wintypes as wintypes

from .common import D_CALLS, D_CAPTURE, D_DATA, D_ENABLED, D_EXTRA, D_FEED, D_LASTRES, D_OFS, D_ORIG, D_RING, D_RING_N, D_TIME, D_VALID, HOOK_CODE_OFFSET, kernel32, psapi


# -------------------- PE 导入表 / 进程模块辅助（用于 IAT hook） --------------------
class PeFormatError(ValueError):
    """PE 结构不完整或越界（文件截断、RVA 非法、非 PE32+），消息可直接展示给用户。"""


def _pe_unpack(fmt, data, off, what):
    """按结构大小先校验文件范围再解包，越界抛 PeFormatError，不再冒出裸 struct.error。"""
    size = struct.calcsize(fmt)
    if off < 0 or off + size > len(data):
        raise PeFormatError("%s越界：偏移 0x%X 需要 %d 字节，文件只有 %d 字节（可能被截断）"
                            % (what, off, size, len(data)))
    return struct.unpack_from(fmt, data, off)


def _pe_cstr(data, off):
    if off is None or off < 0 or off >= len(data):
        return ""
    end = data.find(b"\x00", off)
    return data[off:end].decode("ascii", "replace") if end > off else ""


def parse_exe_iat(path):
    """解析 exe 的导入表，返回 {(dll_lower, func_name): IAT RVA}（结果按路径缓存）。

    结构不完整（截断、越界、RVA 无法映射到节、非 PE32+）时抛 PeFormatError 并说明具体位置；
    合法但没有导入表的文件返回空字典。
    """
    cached = _IAT_CACHE.get(path)
    if cached is not None:
        return cached
    with open(path, "rb") as fp:
        data = fp.read()
    if len(data) < 0x40:
        raise PeFormatError("文件过小（%d 字节），不是有效的 PE" % len(data))
    pe = _pe_unpack("<I", data, 0x3C, "DOS 头 e_lfanew")[0]
    if _pe_unpack("<4s", data, pe, "PE 签名")[0] != b"PE\x00\x00":
        raise PeFormatError("PE 签名无效（e_lfanew=0x%X）" % pe)
    nsec = _pe_unpack("<H", data, pe + 6, "节数量")[0]
    optsz = _pe_unpack("<H", data, pe + 20, "可选头长度")[0]
    opt = pe + 24
    if _pe_unpack("<H", data, opt, "可选头 Magic")[0] != 0x20B:
        raise PeFormatError("不是 PE32+（x64）文件，无法解析导入表")
    imp_rva = _pe_unpack("<I", data, opt + 112 + 8, "导入表 RVA")[0]
    secs = []
    so = opt + optsz
    for i in range(nsec):
        vs, va, rawsz, rawptr = _pe_unpack("<IIII", data, so + i * 40 + 8, "第 %d 个节头" % i)
        secs.append((va, vs, rawptr, rawsz))

    def rva2off(rva, what):
        for va, vs, rawptr, rawsz in secs:
            if va <= rva < va + max(vs, rawsz):
                off = rawptr + (rva - va)
                if off >= len(data):
                    raise PeFormatError("%s的文件偏移 0x%X 超出文件大小 0x%X（文件可能被截断）"
                                        % (what, off, len(data)))
                return off
        raise PeFormatError("%s的 RVA 0x%X 无法映射到任何节（文件可能被截断或 RVA 非法）"
                            % (what, rva))

    out = {}
    if not imp_rva:
        _IAT_CACHE[path] = out
        return out
    off = rva2off(imp_rva, "导入表")
    while True:
        ilt, ts, fc, name_rva, iat = _pe_unpack("<IIIII", data, off, "导入描述符")
        if not (ilt or name_rva or iat):
            break
        if not iat:
            raise PeFormatError("导入描述符缺少 IAT RVA（偏移 0x%X）" % off)
        dll = _pe_cstr(data, rva2off(name_rva, "DLL 名称")).lower() if name_rva else "?"
        t = rva2off(ilt, "导入查找表") if ilt else rva2off(iat, "导入地址表")
        idx = 0
        while True:
            val = _pe_unpack("<Q", data, t, "导入查找表项")[0]
            if val == 0:
                break
            if val & (1 << 63):
                fname = "ord#%d" % (val & 0xFFFF)
            else:
                fname = _pe_cstr(data, rva2off(val & 0x7FFFFFFF, "导入函数名") + 2)
            out[(dll, fname)] = iat + idx * 8
            idx += 1
            t += 8
        off += 20
    _IAT_CACHE[path] = out
    return out


_IAT_CACHE = {}


def get_process_exe(h, pid=None):
    """取进程主模块路径和基址（psapi）。"""
    mods = (ctypes.c_void_p * 8)()
    need = wintypes.DWORD()
    if not psapi.EnumProcessModules(h, mods, ctypes.sizeof(mods), ctypes.byref(need)):
        raise RuntimeError("EnumProcessModules 失败（错误码 %d）" % ctypes.get_last_error())
    if need.value < ctypes.sizeof(ctypes.c_void_p):
        raise RuntimeError("无法获取主模块")
    buf = ctypes.create_unicode_buffer(520)
    if not psapi.GetModuleFileNameExW(h, mods[0], buf, 520):
        raise RuntimeError("GetModuleFileNameExW 失败（错误码 %d）" % ctypes.get_last_error())
    return buf.value, mods[0] or 0


def find_process_module(h, module_name):
    """在目标进程中按文件名查找已加载模块，返回 (路径, 基址) 或 None。"""
    want = module_name.lower()
    mods = (ctypes.c_void_p * 1024)()
    need = wintypes.DWORD()
    if not psapi.EnumProcessModules(h, mods, ctypes.sizeof(mods), ctypes.byref(need)):
        return None
    count = need.value // ctypes.sizeof(ctypes.c_void_p)
    buf = ctypes.create_unicode_buffer(520)
    for i in range(min(count, 1024)):
        try:
            if psapi.GetModuleFileNameExW(h, mods[i], buf, 520):
                if os.path.basename(buf.value).lower() == want:
                    return buf.value, mods[i] or 0
        except Exception:
            continue
    return None


# -------------------- DirectInput 注入（鼠标视角/滚轮原生同步） ----------------
class _Asm:
    """极简 x64 机器码拼装器（仅支持短跳转）。"""

    def __init__(self):
        self.b = bytearray()
        self.labels = {}
        self.fix = []

    def emit(self, *chunks):
        for c in chunks:
            if isinstance(c, int):
                self.b.append(c)
            else:
                self.b.extend(c)

    def label(self, name):
        self.labels[name] = len(self.b)

    def jcc(self, op, target):
        self.b.append(op)
        self.fix.append((len(self.b), target))
        self.b.append(0)

    def jmp(self, target):
        self.jcc(0xEB, target)

    def finalize(self):
        for pos, target in self.fix:
            rel = self.labels[target] - (pos + 1)
            if not -128 <= rel <= 127:
                raise ValueError("short jump out of range")
            self.b[pos] = rel & 0xFF
        return bytes(self.b)


def build_dinput_hook(data_addr):
    """生成 hook IDirectInputDevice8W/A::GetDeviceData(slot10) 的 x64 代码：
    1) 当 ENABLED=1（后台喂事件模式）时不调用原函数，直接返回 S_OK：
       有待发事件(VALID=1)则写入完整 24 字节事件并令 *pdwInOut=1，否则 *pdwInOut=0；
       配合 Acquire 空实现（见 InjectedClient），后台进程不会真正独占鼠标；
    2) 当 ENABLED=0 时原样调用原函数，保留 DirectInput 内部状态。
    """
    a = _Asm()
    a.emit(b"\x8B\x44\x24\x28")              # mov eax,[rsp+0x28] 第5参数 flags
    a.emit(0x53)                              # push rbx
    a.emit(b"\x41\x54")                       # push r12
    a.emit(0x57)                              # push rdi
    a.emit(b"\x48\xBB", struct.pack("<Q", data_addr))  # mov rbx,data
    # 3 个 push 后 rsp 已 16 字节对齐；再留 0x30：0x20 阴影区+第5参数(在 rsp+0x20)，
    # 0x28~0x40 放被保存的 r12/rdi/rbx，避免覆盖保存的 rdi（曾导致前台游戏崩溃）
    a.emit(b"\x48\x83\xEC", 0x30)             # sub rsp,0x30
    a.emit(b"\x89\x44\x24\x20")               # mov [rsp+0x20],eax
    a.emit(b"\xF0\x48\xFF\x43", D_CALLS)      # lock inc qword [rbx+CALLS]
    a.emit(b"\x4D\x89\xC4")                   # mov r12,r8 (rgdod)
    a.emit(b"\x4C\x89\xCF")                   # mov rdi,r9 (pdwInOut)
    a.emit(b"\x8B\x43", D_ENABLED)            # mov eax,[rbx+ENABLED]
    a.emit(0x85, 0xC0)                        # test eax,eax
    a.jcc(0x74, "call_orig")                  # jz call_orig
    # ---- 喂事件模式：不调用原函数，避免依赖真实设备状态 ----
    a.emit(b"\x31\xC0")                       # xor eax,eax
    a.emit(b"\x89\x07")                       # mov [rdi],eax  (*pdwInOut=0)
    a.emit(b"\x8B\x43", D_VALID)              # mov eax,[rbx+VALID]
    a.emit(0x85, 0xC0)                        # test eax,eax
    a.jcc(0x74, "return_ok")                  # jz return_ok
    a.emit(b"\x31\xC0")                       # xor eax,eax
    a.emit(b"\x49\x89\x04\x24")               # mov [r12],rax
    a.emit(b"\x49\x89\x44\x24\x08")           # mov [r12+8],rax
    a.emit(b"\x49\x89\x44\x24\x10")           # mov [r12+16],rax
    a.emit(b"\x8B\x43", D_OFS)
    a.emit(b"\x41\x89\x04\x24")               # mov [r12],eax
    a.emit(b"\x8B\x43", D_DATA)
    a.emit(b"\x41\x89\x44\x24\x04")           # mov [r12+4],eax
    a.emit(b"\x8B\x43", D_TIME)
    a.emit(b"\x41\x89\x44\x24\x08")           # mov [r12+8],eax
    a.emit(b"\x48\x8B\x43", D_EXTRA)
    a.emit(b"\x49\x89\x44\x24\x10")           # mov [r12+16],rax
    a.emit(b"\xC7\x43", D_VALID, b"\x00\x00\x00\x00")
    a.emit(b"\xC7\x07\x01\x00\x00\x00")       # mov dword [rdi],1
    a.emit(b"\xF0\x48\xFF\x43", D_FEED)       # lock inc qword [rbx+FEED]
    a.label("return_ok")
    a.emit(b"\x31\xC0")                       # xor eax,eax -> S_OK
    a.jmp("exit")
    a.label("call_orig")
    a.emit(b"\x48\x8B\x03")                   # mov rax,[rbx+ORIG]
    a.emit(b"\xFF\xD0")                       # call rax
    a.emit(b"\x89\x43", D_LASTRES)            # mov [rbx+LASTRES],eax
    a.emit(b"\x8B\x43", D_LASTRES)            # mov eax,[rbx+LASTRES]
    a.label("exit")
    a.emit(b"\x48\x83\xC4", 0x30)
    a.emit(0x5F)                              # pop rdi
    a.emit(b"\x41\x5C")                       # pop r12
    a.emit(0x5B)                              # pop rbx
    a.emit(b"\xC3")                              # ret
    return a.finalize()


# 传送隔离期间固定光标：数据区头部 0x48 之后尚有 0xB8 字节空闲，够放「标志 + 固定坐标」。
CURSOR_PIN_OFFSET = 0x48     # u32 是否固定 GetCursorPos 结果
CURSOR_STUB_OFFSET = 0x1200  # GetCursorPos 替换桩代码（数据区 0x1000~ 与 DInput 桩之后）


def build_get_cursor_pos_stub(pin_flag_addr, orig_addr):
    """生成 GetCursorPos 的 IAT 替换桩（x64）。

    pin_flag_addr 处的 u32 为 1 时，把 lpPoint 写成固定坐标 (0,0) 并返回 TRUE；
    否则跳回原函数。固定坐标选屏幕左上角：传送菜单在屏幕中部，不会悬停到任何列表项，
    避免后台小号读取到主号真实光标位置、把传送列表的高亮项从键盘导航上抢走。
    """
    pin_flag_addr = int(pin_flag_addr)
    orig_addr = int(orig_addr)
    code = bytearray()
    code += b"\x48\xB8" + struct.pack("<Q", pin_flag_addr)   # mov rax, pin_flag_addr
    code += b"\x83\x38\x00"                                   # cmp dword ptr [rax], 0
    code += b"\x74\x1B"                                       # je .orig (+0x1B)
    code += b"\x48\x85\xC9"                                   # test rcx, rcx
    code += b"\x74\x13"                                       # jz .fail (+0x13)
    code += b"\xC7\x01" + struct.pack("<i", 0)                # mov dword ptr [rcx], 0
    code += b"\xC7\x41\x04" + struct.pack("<i", 0)            # mov dword ptr [rcx+4], 0
    code += b"\xB8\x01\x00\x00\x00"                           # mov eax, 1
    code += b"\xC3"                                           # ret
    code += b"\x31\xC0\xC3"                                   # .fail: xor eax,eax; ret（lpPoint 为空）
    code += b"\x48\xB8" + struct.pack("<Q", orig_addr)        # .orig: mov rax, orig
    code += b"\xFF\xE0"                                       # jmp rax
    return bytes(code)


_DINPUT_VT = None


def discover_dinput_vtables():
    """在本进程内创建 DirectInput 鼠标设备，动态取得 IDirectInputDevice8W/A
    的 vtable 地址和 GetDeviceData(slot10) 函数指针（同系统会话内 dinput8 基址共享）。"""
    global _DINPUT_VT
    if _DINPUT_VT:
        return _DINPUT_VT
    dinput8 = ctypes.WinDLL("dinput8")

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def mkg(sp):
        return GUID.from_buffer_copy(uuid.UUID(sp).bytes_le)

    IID_W = mkg("BF798031-483A-4DA2-AA99-5D64ED369700")
    IID_A = mkg("BF798030-483A-4DA2-AA99-5D64ED369700")
    GIF_MOUSE = mkg("6F1D2B60-D5A0-11CF-BFC7-444553540000")
    dinput8.DirectInput8Create.argtypes = [wintypes.HINSTANCE, wintypes.DWORD, ctypes.POINTER(GUID),
                                           ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    dinput8.DirectInput8Create.restype = ctypes.c_long

    def vptr(p):
        return ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p))[0]

    def slot(p, i):
        return ctypes.cast(vptr(p), ctypes.POINTER(ctypes.c_void_p))[i]

    Release_t = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
    CreateDevice_t = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID),
                                        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)
    out = {}
    hinst = kernel32.GetModuleHandleW(None)
    for label, iid in (("w", IID_W), ("a", IID_A)):
        pDI = ctypes.c_void_p()
        hr = dinput8.DirectInput8Create(hinst, 0x0800, ctypes.byref(iid), ctypes.byref(pDI), None)
        if hr != 0 or not pDI.value:
            raise RuntimeError("DirectInput8Create 失败 0x%08X" % (hr & 0xFFFFFFFF))
        pDI_obj = pDI.value
        pDev = ctypes.c_void_p()
        hr = CreateDevice_t(slot(pDI_obj, 3))(pDI_obj, ctypes.byref(GIF_MOUSE), ctypes.byref(pDev), None)
        if hr != 0 or not pDev.value:
            Release_t(slot(pDI_obj, 2))(pDI_obj)
            raise RuntimeError("CreateDevice 失败 0x%08X" % (hr & 0xFFFFFFFF))
        out[label + "_vtable"] = vptr(pDev.value)
        out[label + "_slot7"] = slot(pDev.value, 7)   # Acquire
        out["slot10"] = slot(pDev.value, 10)
        Release_t(slot(pDev.value, 2))(pDev.value)
        Release_t(slot(pDI_obj, 2))(pDI_obj)
    _DINPUT_VT = out
    return out


# -------------------- 残留注入只读自检（F24） --------------------
_MEM_COMMIT = 0x1000
_MEM_IMAGE = 0x1000000
_MEM_MAPPED = 0x40000
_MEM_PRIVATE = 0x20000


class _MemoryBasicInformation(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wintypes.DWORD), ("PartitionId", wintypes.WORD),
                ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD)]


kernel32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p,
                                   ctypes.POINTER(_MemoryBasicInformation), ctypes.c_size_t]
kernel32.VirtualQueryEx.restype = ctypes.c_size_t


def _read_qword(h, addr):
    """读目标进程 8 字节；失败返回 None。"""
    buf = ctypes.create_string_buffer(8)
    n = ctypes.c_size_t()
    if not kernel32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, 8, ctypes.byref(n)):
        return None
    return struct.unpack("<Q", buf.raw)[0]


def _query_region_type(h, addr):
    """返回地址所在已提交内存的类型（MEM_IMAGE / MEM_PRIVATE / MEM_MAPPED）；查不到返回 None。"""
    mbi = _MemoryBasicInformation()
    if not kernel32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
        return None
    if mbi.State != _MEM_COMMIT:
        return None
    return int(mbi.Type)


def classify_vtable_slot(cur, expected, region_type):
    """判定目标进程 vtable 槽位是否可信（纯逻辑，方便单测）：
    ok（等于 dinput8 原始函数）/ leftover（指向私有或映射内存，疑似上一位进程残留补丁）/
    foreign（指向别的映像，多为版本差异或第三方 hook）/ unknown（读不到或不是已提交内存）。"""
    if not cur:
        return "unknown"
    if cur == expected:
        return "ok"
    if region_type is None:
        return "unknown"
    if region_type & _MEM_IMAGE:
        return "foreign"
    if region_type & (_MEM_PRIVATE | _MEM_MAPPED):
        return "leftover"
    return "unknown"


def probe_target_vtable(pid, vt):
    """只读检查目标进程 IDirectInputDevice8W/A 的 slot10 / slot7 是否被残留补丁占用。
    返回 (state, detail)，state ∈ ok / leftover / foreign / unknown。绝不写入目标进程。"""
    try:
        h = kernel32.OpenProcess(0x0410, False, int(pid))  # QUERY_INFORMATION | VM_READ
    except Exception:
        h = None
    if not h:
        return "unknown", "无法打开进程"
    try:
        for name in ("w_vtable", "a_vtable"):
            label = name[0]
            for off, expect in ((80, vt["slot10"]), (56, vt[label + "_slot7"])):
                cur = _read_qword(h, vt[name] + off)
                if cur is None:
                    return "unknown", "读取 vtable 失败"
                state = classify_vtable_slot(cur, expect, _query_region_type(h, cur))
                if state == "leftover":
                    return "leftover", "slot@0x%X → 0x%X（私有内存）" % (vt[name] + off, cur)
                if state == "foreign":
                    return "foreign", "slot@0x%X → 0x%X（其他映像）" % (vt[name] + off, cur)
    finally:
        try:
            kernel32.CloseHandle(h)
        except Exception:
            pass
    return "ok", ""


class InjectedClient:
    """单个 FF14 进程内的 DirectInput GetDeviceData hook 管理对象。"""

    def __init__(self, hwnd, pid, vt):
        self.hwnd = hwnd
        self.pid = pid
        self.vt = vt
        self.h = None
        self.base = None
        self.data_addr = None
        self.code_addr = None
        self.patched = []
        self.iat_patched = []
        self.iat_summary = []
        self.role = None
        self.queue = collections.deque()
        self.inflight = None
        self.inflight_at = 0.0
        self._stuck_logged = False
        self.rbutton_sent = False
        self.pending_dx = 0
        self.pending_dy = 0
        try:
            h = kernel32.OpenProcess(0x1F0FFF, False, pid)
            if not h:
                raise RuntimeError("OpenProcess 失败（错误码 %d）" % ctypes.get_last_error())
            self.h = h
            for name in ("w_vtable", "a_vtable"):
                cur = self._read_qword(vt[name] + 80)
                if cur != vt["slot10"]:
                    raise RuntimeError("DirectInput vtable 校验不一致")
                label = name[0]
                cur7 = self._read_qword(vt[name] + 56)
                if cur7 != vt[label + "_slot7"]:
                    raise RuntimeError("DirectInput Acquire vtable 校验不一致")
            base = kernel32.VirtualAllocEx(h, None, 0x3000, 0x3000, 0x40)
            if not base:
                raise RuntimeError("VirtualAllocEx 失败（错误码 %d）" % ctypes.get_last_error())
            self.base = base
            self.data_addr = base
            self.code_addr = base + HOOK_CODE_OFFSET
            self.write_header(enabled=0, valid=0, ofs=0, data=0, capture=0)
            self._wpm(self.code_addr, build_dinput_hook(self.data_addr))
            # Acquire 空实现：返回 S_OK 但不真正 Acquire DirectInput 设备。
            # 后台游戏被伪造为前台后若真正 Acquire 鼠标，独占 DirectInput 会冻结系统光标
            # （光标钉死、Raw Input 仍在动、ClipCursor 却显示整屏）；配合 GetDeviceData
            # hook 在 ENABLED=1 时不调用原函数，游戏仍能正常收到我们喂的镜头/滚轮事件。
            stub_acquire = self.base + 0x1830
            self._wpm(stub_acquire, b"\x31\xC0\xC3")  # xor eax,eax; ret
            for name in ("w_vtable", "a_vtable"):
                for slot_off, new_ptr in ((80, self.code_addr), (56, stub_acquire)):
                    sa = vt[name] + slot_off
                    orig = self._read_qword(sa)
                    op = wintypes.DWORD()
                    if not kernel32.VirtualProtectEx(h, sa, 8, 0x04, ctypes.byref(op)):
                        raise RuntimeError("VirtualProtectEx 失败（错误码 %d）" % ctypes.get_last_error())
                    self._wpm(sa, struct.pack("<Q", new_ptr))
                    rst = wintypes.DWORD()
                    kernel32.VirtualProtectEx(h, sa, 8, op.value, ctypes.byref(rst))
                    self.patched.append((sa, orig, op.value))
            # 让后台游戏以为自己在前台（否则它不处理右键拖动转镜头），
            # 同时屏蔽它去裁剪/移动真实光标，避免影响前台窗口操作。
            self._install_iat_hooks(hwnd, h)
        except Exception:
            self.restore()
            raise

    def _install_iat_hooks(self, hwnd, h):
        stub_fg = self.base + 0x1800
        stub_true = self.base + 0x1810
        stub_zero = self.base + 0x1820
        self._wpm(stub_fg, b"\x48\xB8" + struct.pack("<Q", hwnd) + b"\xC3")
        self._wpm(stub_true, b"\xB8\x01\x00\x00\x00\xC3")
        self._wpm(stub_zero, b"\x31\xC0\xC3")
        funcs = {
            "GetForegroundWindow": stub_fg,
            "GetActiveWindow": stub_fg,
            "ClipCursor": stub_true,
            "SetCursorPos": stub_true,
            "ReleaseCapture": stub_true,
            "SetCapture": stub_zero,
            # 传送隔离期间固定光标坐标（桩需按模块原始函数地址动态生成，见下方循环）
            "GetCursorPos": None,
        }
        # 需要补丁的模块：主程序 exe + dinput8.dll。
        # dinput8.dll 自身也会导入 ClipCursor/SetCursorPos/SetCapture 等光标/捕获 API，
        # 后台游戏的 DirectInput 鼠标在 Acquire/独占抓取时会直接调用它们（绕过 exe 的 IAT），
        # 曾导致真实鼠标被裁剪/钉死在前台窗口或抖动。这里只补后台进程内这两处 IAT，前台依然零注入。
        modules = []
        try:
            exe_path, exe_base = get_process_exe(h, self.pid)
            modules.append((exe_path, exe_base))
        except Exception:
            pass
        try:
            di = find_process_module(h, "dinput8.dll")
            if di:
                modules.append(di)
        except Exception:
            pass
        self.iat_summary = []
        cursor_stub_off = CURSOR_STUB_OFFSET
        for path, mbase in modules:
            try:
                iat_map = parse_exe_iat(path)
            except Exception:
                continue
            count = 0
            for fn, stub in funcs.items():
                rva = iat_map.get(("user32.dll", fn))
                if rva is None:
                    continue
                addr = mbase + rva
                orig = self._read_qword(addr)
                if stub is None:
                    # GetCursorPos：按该模块的真实函数地址生成“隔离时返回固定坐标、否则跳回原函数”的桩
                    stub = self.base + cursor_stub_off
                    self._wpm(stub, build_get_cursor_pos_stub(self.data_addr + CURSOR_PIN_OFFSET, orig))
                    cursor_stub_off += 0x80
                op = wintypes.DWORD()
                if not kernel32.VirtualProtectEx(h, addr, 8, 0x04, ctypes.byref(op)):
                    continue
                self._wpm(addr, struct.pack("<Q", stub))
                rst = wintypes.DWORD()
                kernel32.VirtualProtectEx(h, addr, 8, op.value, ctypes.byref(rst))
                self.iat_patched.append((addr, orig, op.value))
                count += 1
            self.iat_summary.append((os.path.basename(path).lower(), count))

    def _read_qword(self, addr):
        val = _read_qword(self.h, addr)
        if val is None:
            raise RuntimeError("ReadProcessMemory 失败（错误码 %d）" % ctypes.get_last_error())
        return val

    def _wpm(self, addr, data):
        n = ctypes.c_size_t()
        if not kernel32.WriteProcessMemory(self.h, addr, bytes(data), len(data), ctypes.byref(n)):
            raise RuntimeError("WriteProcessMemory 失败（错误码 %d）" % ctypes.get_last_error())

    def _rpm(self, addr, size):
        if not self.h:
            return None
        buf = (ctypes.c_ubyte * size)()
        n = ctypes.c_size_t()
        if not kernel32.ReadProcessMemory(self.h, addr, buf, size, ctypes.byref(n)):
            return None
        return bytes(buf)

    def write_header(self, enabled, valid, ofs, data, capture):
        b = bytearray(0x48)
        struct.pack_into("<Q", b, D_ORIG, self.vt["slot10"])
        struct.pack_into("<I", b, D_ENABLED, 1 if enabled else 0)
        struct.pack_into("<I", b, D_VALID, 1 if valid else 0)
        struct.pack_into("<I", b, D_OFS, ofs & 0xFFFFFFFF)
        struct.pack_into("<I", b, D_DATA, data & 0xFFFFFFFF)
        struct.pack_into("<I", b, D_TIME, kernel32.GetTickCount() & 0xFFFFFFFF)
        struct.pack_into("<Q", b, D_EXTRA, 0xFFFFFFFFFFFFFFFF)
        struct.pack_into("<I", b, D_CAPTURE, 1 if capture else 0)
        self._wpm(self.data_addr, bytes(b))

    def set_role(self, role):
        self.queue.clear()
        self.inflight = None
        self.inflight_at = 0.0
        self._stuck_logged = False
        self.rbutton_sent = False
        self.pending_dx = 0
        self.pending_dy = 0
        self.role = role
        self.write_header(enabled=1, valid=0, ofs=0, data=0, capture=0)

    def set_cursor_pin(self, enabled):
        """传送隔离期间固定该进程读到的系统光标（GetCursorPos），避免主号鼠标移动抢走传送列表选中项。"""
        try:
            self._wpm(self.data_addr + CURSOR_PIN_OFFSET, struct.pack("<I", 1 if enabled else 0))
        except Exception:
            pass

    def read_valid(self):
        raw = self._rpm(self.data_addr + D_VALID, 4)
        if raw is None:
            return None
        return struct.unpack("<I", raw)[0]

    def read_header(self):
        return self._rpm(self.data_addr, 0x48)

    def read_ring(self):
        return self._rpm(self.data_addr + D_RING, D_RING_N * 8)

    def restore(self):
        h = self.h
        if not h:
            return
        n = ctypes.c_size_t()
        for addr, orig, op in self.iat_patched:
            cur = wintypes.DWORD()
            try:
                if kernel32.VirtualProtectEx(h, addr, 8, 0x04, ctypes.byref(cur)):
                    kernel32.WriteProcessMemory(h, addr, struct.pack("<Q", orig), 8, ctypes.byref(n))
                    rst = wintypes.DWORD()
                    kernel32.VirtualProtectEx(h, addr, 8, op, ctypes.byref(rst))
            except Exception:
                pass
        for sa, orig, op in self.patched:
            cur = wintypes.DWORD()
            try:
                if kernel32.VirtualProtectEx(h, sa, 8, 0x04, ctypes.byref(cur)):
                    kernel32.WriteProcessMemory(h, sa, struct.pack("<Q", orig), 8, ctypes.byref(n))
                    rst = wintypes.DWORD()
                    kernel32.VirtualProtectEx(h, sa, 8, op, ctypes.byref(rst))
            except Exception:
                pass
        if self.patched or self.iat_patched:
            time.sleep(0.12)  # 等可能正在执行的 hook 返回
        if self.base:
            try:
                kernel32.VirtualFreeEx(h, self.base, 0, 0x8000)
            except Exception:
                pass
        try:
            kernel32.CloseHandle(h)
        except Exception:
            pass
        self.h = None
        self.patched = []
        self.iat_patched = []
        self.base = None
