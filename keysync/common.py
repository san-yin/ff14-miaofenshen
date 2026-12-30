# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""平台与通用基础：Win32 常量/函数原型、窗口与光标辅助、按键格式化、界面缩放状态、目录与图标定位、日志诊断。"""




import ctypes
import ctypes.wintypes as wintypes
import os
import sys
import threading
import time

VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_G = 0x47
VK_BACK = 0x08
VK_DELETE = 0x2E
VK_F10 = 0x79
VK_F12 = 0x7B
FOLLOW_WL_SLOTS = 5  # 跟随模式自定义放行单键槽位数（空格键固定放行）
MOVE_KEY_SLOTS = 4   # 跟随模式自动切回时排除的移动键槽位数（默认 W/S/A/D）
DEFAULT_MOVE_KEYS = [0x57, 0x53, 0x41, 0x44]  # 前 W、后 S、左 A、右 D
GROUND_MACRO_SLOTS = 8  # 场地技能宏槽位数
GROUND_PLACEHOLDERS = ("t",) + tuple("attack%d" % i for i in range(1, 9)) + tuple(str(i) for i in range(2, 9))
DEFAULT_GROUND_PLACEHOLDER = "t"


def release_cursor_clip():
    """强制解除系统鼠标裁剪区域（避免游戏残留 ClipCursor 把真实鼠标锁在窗口里）。"""
    try:
        user32.ClipCursor(None)
        return True
    except Exception:
        return False


def clear_window_layered_style(win):
    """清除 Tk 使用 -alpha 后残留的 WS_EX_LAYERED 扩展样式。

    Tk 在 attributes('-alpha', 1.0) 后仍保留 WS_EX_LAYERED（分层窗口），
    大量子控件窗口在任务栏最小化/恢复时可能出现短暂黑块或重绘异常；
    恢复为不透明后移除该样式即可回到普通窗口绘制路径。
    """
    try:
        hwnd = int(win.wm_frame(), 16)
    except Exception:
        try:
            hwnd = int(win.winfo_id())
        except Exception:
            return False
    if not hwnd:
        return False
    try:
        u = ctypes.windll.user32
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            get_long = u.GetWindowLongPtrW
            set_long = u.SetWindowLongPtrW
        else:
            get_long = u.GetWindowLongW
            set_long = u.SetWindowLongW
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_long.restype = ctypes.c_ssize_t
        ex = get_long(hwnd, GWL_EXSTYLE)
        if not (ex & WS_EX_LAYERED):
            return False
        set_long(hwnd, GWL_EXSTYLE, ex & ~WS_EX_LAYERED)
        u.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, 0, 0,
                       SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
        return True
    except Exception:
        return False


# -------------------- 程序信息 --------------------
APP_NAME = "狒狒猫分身"
APP_VERSION = "v2.8.4"
APP_AUTHORS = "三音 & Trae AI & DeepSeek 大肥鱼 & 千问大小姐"
APP_LICENSE = "MIT License"

# 跟随宏一键复制：模板固定三行，不做额外包装或空行
FOLLOW_MACRO_TEMPLATE = "/micon 跟随 pet\n/follow <2>\n/follow <t>"
FOLLOW_MACRO_COPY_LOG = "已复制跟随宏模板到剪贴板"
FOLLOW_MACRO_COPY_HINT = (
    "已复制，请在游戏内粘贴并绑定快捷键。下一步：把这里录制为同一按键；主号不要绑该宏。")
FOLLOW_MACRO_TIP_NEXT = (
    "已复制，请在游戏内粘贴并绑定快捷键。下一步：把「键位设置 → 跟随宏键」"
    "录制为与小号游戏内宏相同的按键（主号不要绑该宏）。")
FOLLOW_MACRO_FEEDBACK_MS = 2500


# -------------------- 界面缩放（DPI + 用户档位） --------------------
UI_SCALE_OPTIONS = (1.0, 0.9, 0.8)  # 100% / 90% / 80%
_UI_SCALE = 1.0   # 用户界面缩放档位
_DPI_SCALE = 1.0  # 系统 DPI / 96


def scale_px(v):
    """按 DPI 与用户界面缩放档位换算像素尺寸。"""
    try:
        return max(1, int(round(float(v) * _DPI_SCALE * _UI_SCALE)))
    except Exception:
        return max(1, int(v))

def app_dir():
    """程序所在目录（兼容 PyInstaller 打包后的单文件 exe；源码运行时为项目根目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_dir():
    """打包资源目录（--add-data 解包到 sys._MEIPASS）；源码运行时为项目根目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", app_dir())
    return app_dir()


def find_icon_path():
    """查找窗口图标 ico：优先 --add-data 打进 exe 的资源，再找程序/源码同目录的 icon-final。"""
    candidates = (
        os.path.join(resource_dir(), "icon-final", "ff14_keysync.ico"),
        os.path.join(app_dir(), "icon-final", "ff14_keysync.ico"),
    )
    for p in candidates:
        try:
            if os.path.isfile(p):
                return p
        except Exception:
            pass
    return None


def find_logo_path():
    """查找主界面顶部 LOGO PNG（按当前缩放优先 48/40/36/32/64）；找不到返回 None。"""
    target = max(16, int(round(48 * _UI_SCALE)))
    sizes = sorted((48, 40, 36, 32, 64), key=lambda s: (abs(s - target), s))
    for s in sizes:
        name = "ff14_keysync_%d.png" % s
        for base in (resource_dir(), app_dir()):
            try:
                p = os.path.join(base, "icon-final", name)
                if os.path.isfile(p):
                    return p
            except Exception:
                pass
    return None

# -------------------- Win32 常量与类型 --------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
try:
    winmm = ctypes.WinDLL("winmm")
except Exception:
    winmm = None

HHOOK = ctypes.c_void_p
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
HC_ACTION = 0
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
MK_RBUTTON = 0x0002
MK_XBUTTON1 = 0x0020
MK_XBUTTON2 = 0x0040
LLMHF_INJECTED = 0x01

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_F9 = 0x78
FFXIV_CLASS = "FFXIVGAME"

# 注入 hook 数据块布局（GetDeviceData 捕获 + 喂事件）
D_ORIG = 0x00       # u64 原 slot10 函数地址
D_CALLS = 0x08      # u64 调用计数
D_FEED = 0x10       # u64 喂事件计数
D_ENABLED = 0x18    # u32 是否启用喂事件
D_VALID = 0x1C      # u32 是否有待喂事件
D_OFS = 0x20        # u32 待喂 dwOfs
D_DATA = 0x24       # u32 待喂 dwData
D_TIME = 0x28       # u32 待喂 dwTime
D_EXTRA = 0x30      # u64 待喂 dwExtraInfo
D_LASTRES = 0x38    # i32 原 GetDeviceData 返回值
D_CAPTURE = 0x3C    # u32 是否记录真实事件
D_CAPCNT = 0x40     # u32 已捕获事件总数（环形写入序号）
D_RING = 0x100      # 环形事件记录 256 条 x 8 字节 (dwOfs, dwData)
D_RING_N = 256
D_DATA_SIZE = 0x1000   # 数据区：头部 0x48 + 环形捕获 256*8=0x800，整体在 0x1000 以内
HOOK_CODE_OFFSET = 0x1000  # 代码放在数据区之后，避免环形捕获覆盖代码（曾导致游戏闪退）

ULONG_PTR = ctypes.c_size_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
    ]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
        ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND),
    ]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("hCursor", wintypes.HANDLE), ("ptScreenPos", wintypes.POINT),
    ]


SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


WM_INPUT = 0x00FF
RIDEV_INPUTSINK = 0x00000100
RID_INPUT = 0x10000003
HWND_MESSAGE = wintypes.HWND(-3)


# -------------------- Win32 函数签名 --------------------
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = HHOOK
user32.UnhookWindowsHookEx.argtypes = [HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ScreenToClient.restype = wintypes.BOOL
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClientRect.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetKeyNameTextW.argtypes = [wintypes.LONG, wintypes.LPWSTR, ctypes.c_int]
user32.GetKeyNameTextW.restype = ctypes.c_int
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
user32.CreateWindowExW.restype = wintypes.HWND
user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT]
user32.RegisterRawInputDevices.restype = wintypes.BOOL
user32.GetRawInputData.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
                                   ctypes.POINTER(wintypes.UINT), wintypes.UINT]
user32.GetRawInputData.restype = wintypes.UINT
user32.GetClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
user32.GetClipCursor.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
try:
    user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    user32.SwitchToThisWindow.restype = None
except Exception:
    pass
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = ctypes.c_void_p

kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = ctypes.c_void_p
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
kernel32.VirtualAllocEx.restype = ctypes.c_void_p
kernel32.VirtualFreeEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
kernel32.VirtualFreeEx.restype = wintypes.BOOL
kernel32.VirtualProtectEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
kernel32.VirtualProtectEx.restype = wintypes.BOOL
kernel32.WriteProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.WriteProcessMemory.restype = wintypes.BOOL
kernel32.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.ReadProcessMemory.restype = wintypes.BOOL
kernel32.GetTickCount.restype = wintypes.DWORD
shell32.IsUserAnAdmin.restype = wintypes.BOOL
psapi.EnumProcessModules.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
psapi.EnumProcessModules.restype = wintypes.BOOL
psapi.GetModuleFileNameExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]
psapi.GetModuleFileNameExW.restype = wintypes.DWORD


class MODULEINFO(ctypes.Structure):
    _fields_ = [
        ("lpBaseOfDll", ctypes.c_void_p),
        ("SizeOfImage", wintypes.DWORD),
        ("EntryPoint", ctypes.c_void_p),
    ]


psapi.GetModuleInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.POINTER(MODULEINFO), wintypes.DWORD]
psapi.GetModuleInformation.restype = wintypes.BOOL

# 顶层窗口最小化/恢复保护：仅拦截图标化与恢复后的极短窗口内的 WM_WINDOWPOSCHANGED
if ctypes.sizeof(ctypes.c_void_p) == 8:
    _get_window_long = user32.GetWindowLongPtrW
    _set_window_long = user32.SetWindowLongPtrW
else:
    _get_window_long = user32.GetWindowLongW
    _set_window_long = user32.SetWindowLongW
_get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
_get_window_long.restype = ctypes.c_void_p
_set_window_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
_set_window_long.restype = ctypes.c_void_p
user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPARAM]
user32.CallWindowProcW.restype = LRESULT
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL

_ICONIC_GUARD_REFS = []


def suppress_iconic_repaint_flash(win):
    """抑制 Tk 顶层窗口最小化/恢复时子控件重映射造成的短暂黑块闪烁。

    Tk 处理 TkTopLevel 外层窗口的 WM_WINDOWPOSCHANGED 时会把全部子控件
    Unmap，恢复后逐个重新 Map；重新映射/重绘期间各子窗口尚未绘制，会
    短暂显示为黑色或空白块。这里只拦截“图标化/被隐藏时”以及“恢复或
    重新显示后极短时间窗内”的 WM_WINDOWPOSCHANGED（含主窗口最小化时
    被系统一并隐藏的所属弹窗），让 Tk 不摘除/重建子控件，保留的窗口
    表面可直接完整显示；普通移动、缩放消息照常传递。
    """
    try:
        hwnd = int(win.wm_frame(), 16)
    except Exception:
        try:
            hwnd = int(win.winfo_id())
        except Exception:
            return False
    if not hwnd:
        return False
    try:
        if getattr(win, "_iconic_flash_guard_hwnd", None) == hwnd:
            return True
    except Exception:
        pass
    try:
        orig = _get_window_long(hwnd, -4)  # GWLP_WNDPROC
        if not orig:
            return False
    except Exception:
        return False

    WM_WINDOWPOSCHANGED = 0x0047
    WM_NCDESTROY = 0x0082
    GWLP_WNDPROC = -4
    ref = [None]
    state = {"minimized": False, "swallow_until": 0.0}

    def _proc(h, msg, wp, lp):
        try:
            if msg == WM_WINDOWPOSCHANGED:
                if user32.IsIconic(h) or not user32.IsWindowVisible(h):
                    state["minimized"] = True
                    state["swallow_until"] = 0.0
                    return 0
                if state["minimized"]:
                    now = time.monotonic()
                    if state["swallow_until"] == 0.0 or now < state["swallow_until"]:
                        state["swallow_until"] = now + 0.3
                        return 0
                    state["minimized"] = False
            elif msg == WM_NCDESTROY:
                try:
                    _set_window_long(h, GWLP_WNDPROC, orig)
                except Exception:
                    pass
                try:
                    if getattr(win, "_iconic_flash_guard_hwnd", None) == h:
                        win._iconic_flash_guard_hwnd = 0
                except Exception:
                    pass
                try:
                    _ICONIC_GUARD_REFS.remove(ref[0])
                except Exception:
                    pass
                ref[0] = None
        except Exception:
            pass
        return user32.CallWindowProcW(orig, h, msg, wp, lp)

    try:
        cb = WNDPROC(_proc)
        ref[0] = cb
        _ICONIC_GUARD_REFS.append(cb)
        prev = _set_window_long(hwnd, GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p))
        if not prev:
            try:
                _ICONIC_GUARD_REFS.remove(cb)
            except Exception:
                pass
            return False
        try:
            win._iconic_flash_guard_hwnd = hwnd
        except Exception:
            pass
        return True
    except Exception:
        return False


def guard_iconic_repaint_flash(win):
    """为 Tk 顶层窗口安装最小化/恢复防黑块保护，并在每次重新映射时自动重装。

    Tk 顶层窗口在首次映射（或 withdraw 后 deiconify）时外层窗口句柄会变化，
    因此绑定 <Map>，等句柄确定后再安装拦截；已映射的窗口立即安装。
    """
    try:
        if not getattr(win, "_iconic_flash_guard_bound", False):
            def _on_map(e, w=win):
                if e.widget is w:
                    suppress_iconic_repaint_flash(w)

            win.bind("<Map>", _on_map, add="+")
            win._iconic_flash_guard_bound = True
    except Exception:
        pass
    try:
        if win.winfo_ismapped():
            suppress_iconic_repaint_flash(win)
    except Exception:
        pass


# -------------------- 通用工具函数 --------------------
def is_admin():
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def _window_text(hwnd, fn):
    buf = ctypes.create_unicode_buffer(512)
    fn(hwnd, buf, 512)
    return buf.value


def is_ffxiv_window(hwnd):
    if not hwnd:
        return False
    try:
        return _window_text(hwnd, user32.GetClassNameW).upper() == FFXIV_CLASS
    except Exception:
        return False


def enumerate_ffxiv_windows():
    """返回 [(hwnd, pid, title), ...]，按 PID 排序，保证界面顺序稳定。"""
    result = []

    def _cb(hwnd, lparam):
        try:
            if user32.IsWindowVisible(hwnd) and _window_text(hwnd, user32.GetClassNameW).upper() == FFXIV_CLASS:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                title = _window_text(hwnd, user32.GetWindowTextW) or "最终幻想XIV"
                result.append((hwnd, pid.value, title))
        except Exception:
            pass
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    result.sort(key=lambda x: x[1])
    return result


def window_pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


# -------------------- 鼠标异常诊断辅助 --------------------
_diag_lock = threading.Lock()
LOG_ROTATE_MAX_BYTES = 1536 * 1024  # 单个日志超过 1.5MB 时归档为 .1（只保留一份旧归档）


def rotate_log_if_needed(path, max_bytes=LOG_ROTATE_MAX_BYTES):
    """日志文件达到上限时改名为 <path>.1（覆盖旧归档），返回是否发生轮转。"""
    try:
        if max_bytes <= 0 or not os.path.isfile(path):
            return False
        if os.path.getsize(path) < max_bytes:
            return False
        backup = path + ".1"
        try:
            if os.path.exists(backup):
                os.remove(backup)
        except Exception:
            pass
        os.replace(path, backup)
        return True
    except Exception:
        return False


def diag_log(msg):
    """写入鼠标异常诊断日志（程序同目录 keysync_diag.log，追加写入）。"""
    try:
        path = os.path.join(app_dir(), "keysync_diag.log")
        with _diag_lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass


def get_clip_rect():
    """返回系统当前鼠标裁剪区 (left, top, right, bottom)，失败返回 None。"""
    rc = wintypes.RECT()
    try:
        if user32.GetClipCursor(ctypes.byref(rc)):
            return (rc.left, rc.top, rc.right, rc.bottom)
    except Exception:
        pass
    return None


def get_virtual_screen_rect():
    l = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    t = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return (l, t, l + w, t + h)


SPI_GETWORKAREA = 0x0030


def enable_dpi_awareness():
    """启动最早处调用：优先每显示器 DPI 感知（2），失败回退系统 DPI 感知（1）。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def detect_dpi(root=None):
    """检测当前窗口/主屏 DPI（失败返回 96）。"""
    try:
        if root is not None:
            fn = user32.GetDpiForWindow
            fn.argtypes = [wintypes.HWND]
            fn.restype = wintypes.UINT
            dpi = int(fn(root.winfo_id()))
            if 72 <= dpi <= 480:
                return dpi
    except Exception:
        pass
    try:
        if root is not None:
            dpi = int(round(root.winfo_fpixels("1i")))
            if 72 <= dpi <= 480:
                return dpi
    except Exception:
        pass
    return 96


def get_work_area():
    """主显示器工作区（通常是不含任务栏的区域）；正常裁剪到工作区不算异常。"""
    rc = wintypes.RECT()
    try:
        if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rc), 0):
            return (rc.left, rc.top, rc.right, rc.bottom)
    except Exception:
        pass
    return get_virtual_screen_rect()


def fit_window_to_work_area(win, margin=0):
    """按真实外框（含标题栏与边框）把窗口收进工作区：先按需压缩尺寸，再平移；返回是否调整过。

    Tk 的 geometry() 宽高只算客户区，居中时容易让外框超出工作区（小屏/高分屏更明显），
    这里用 GetWindowRect 取外框后校正。
    """
    adjusted = False
    try:
        wa = get_work_area()
        if not wa:
            return False
        win.update_idletasks()
        wa_x, wa_y, wa_r, wa_b = wa
        avail_w = max(200, (wa_r - wa_x) - 2 * margin)
        avail_h = max(150, (wa_b - wa_y) - 2 * margin)
        hwnd = int(win.wm_frame(), 16)
        for _ in range(2):
            outer = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(outer)):
                return adjusted
            cw, ch = int(win.winfo_width()), int(win.winfo_height())
            extra_w = max(0, (outer.right - outer.left) - cw)
            extra_h = max(0, (outer.bottom - outer.top) - ch)
            new_w = min(cw, max(200, avail_w - extra_w))
            new_h = min(ch, max(150, avail_h - extra_h))
            if new_w != cw or new_h != ch:
                win.geometry("%dx%d" % (new_w, new_h))
                win.update_idletasks()
                adjusted = True
                continue
            dx = dy = 0
            if outer.left < wa_x + margin:
                dx = (wa_x + margin) - outer.left
            elif outer.right > wa_r - margin:
                dx = (wa_r - margin) - outer.right
            if outer.top < wa_y + margin:
                dy = (wa_y + margin) - outer.top
            elif outer.bottom > wa_b - margin:
                dy = (wa_b - margin) - outer.bottom
            if not dx and not dy:
                return adjusted
            win.geometry("+%d+%d" % (int(win.winfo_x() + dx), int(win.winfo_y() + dy)))
            win.update_idletasks()
            return True
    except Exception:
        return adjusted
    return adjusted


def clip_confined(clip, work):
    """裁剪区是否被限制得比工作区还小（被钉在某个窗口/小区域里）。"""
    return (
        clip is not None and clip[2] > clip[0] and clip[3] > clip[1] and (
            clip[0] > work[0] + 2 or clip[1] > work[1] + 2 or
            clip[2] < work[2] - 2 or clip[3] < work[3] - 2
        )
    )


# 看门狗光标异常判定参数（v1.10.2：排除高 DPI 微颤与屏幕边缘正常夹紧导致的误报）
WATCHDOG_WINDOW_SEC = 0.60
WATCHDOG_MIN_SPAN = 0.40
WATCHDOG_MIN_RAW_NET = 300.0  # 采样窗口内方向一致的 Raw 净位移阈值（鼠标计数）
WATCHDOG_EDGE_MARGIN = 2


def cursor_edge_clamp(x, y, raw_dx_net, raw_dy_net, margin=WATCHDOG_EDGE_MARGIN):
    """光标贴屏幕边缘且 Raw 净位移正朝屏幕外推时，属于系统正常夹紧，不判定异常。"""
    try:
        l, t, r, b = get_virtual_screen_rect()
    except Exception:
        return False
    if r <= l or b <= t:
        return False
    at_left = x <= l + margin
    at_right = x >= r - 1 - margin
    at_top = y <= t + margin
    at_bottom = y >= b - 1 - margin
    if not (at_left or at_right or at_top or at_bottom):
        return False
    if at_right and raw_dx_net > 0:
        return True
    if at_left and raw_dx_net < 0:
        return True
    if at_bottom and raw_dy_net > 0:
        return True
    if at_top and raw_dy_net < 0:
        return True
    return False


def analyze_cursor_samples(samples):
    """分析看门狗采样窗口，返回 (异常类型 'stuck'/'jitter'/None, 统计信息)。

    samples 元素为 (time, cursor_x, cursor_y, raw_abs, raw_dx, raw_dy)。
    - 必须存在方向一致的 Raw 净位移且足够大：高 DPI 鼠标手部微颤/来回抖动时
      Raw 绝对位移会累积，但正负抵消、净位移很小，不应判为钉死/抖动；
      若系统光标处于隐藏状态（独占 DirectInput 抓取的典型特征），则只要 Raw 在动
      且光标几乎不动也可判定；
    - 光标确实几乎不动（stuck）或在小范围内高频反向（jitter）；
    - 光标贴在屏幕边缘且 Raw 正朝屏幕外推时视为正常夹紧，不判定；
      若光标贴边但 Raw 正朝屏幕内推却仍不动，则仍按钉死/抖动判定（可能是被锁定）。
    """
    if len(samples) < 8:
        return None, None
    t0, x0, y0, r0, rdx0, rdy0 = samples[0]
    tn, xn, yn, rn, rdxn, rdyn = samples[-1]
    span = tn - t0
    if span < WATCHDOG_MIN_SPAN:
        return None, None
    raw_abs = rn - r0
    raw_dx_net = rdxn - rdx0
    raw_dy_net = rdyn - rdy0
    raw_net = (raw_dx_net ** 2 + raw_dy_net ** 2) ** 0.5
    path = 0.0
    reversals = 0
    last_dir = 0
    prev = samples[0]
    for s in list(samples)[1:]:
        dx = s[1] - prev[1]
        dy = s[2] - prev[2]
        path += abs(dx) + abs(dy)
        if dx:
            d = 1 if dx > 0 else -1
            if last_dir and d != last_dir:
                reversals += 1
            last_dir = d
        prev = s
    net = ((xn - x0) ** 2 + (yn - y0) ** 2) ** 0.5
    showing = cursor_showing()
    stats = {
        "span": span, "raw_delta": raw_abs, "raw_net": raw_net,
        "path": path, "net": net, "reversals": reversals,
        "x": xn, "y": yn,
        "at_edge": cursor_edge_clamp(xn, yn, raw_dx_net, raw_dy_net),
        "cursor_showing": showing,
    }
    if stats["at_edge"]:
        return None, stats
    hidden_pin = (showing is False and raw_abs >= 120)
    if raw_net < WATCHDOG_MIN_RAW_NET and not hidden_pin:
        return None, stats
    if net <= 4 and path <= 60:
        return "stuck", stats
    if reversals >= 8 and net <= 8 and path <= 120:
        return "jitter", stats
    return None, stats


def get_fg_capture_hwnd():
    """前台线程当前 SetCapture 的窗口句柄（0 表示没有抓取）。"""
    try:
        fg = user32.GetForegroundWindow()
        if not fg:
            return 0
        tid = user32.GetWindowThreadProcessId(fg, None)
        if not tid:
            return 0
        gti = GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(GUITHREADINFO)
        if user32.GetGUIThreadInfo(tid, ctypes.byref(gti)):
            return gti.hwndCapture or 0
    except Exception:
        pass
    return 0


def cursor_showing():
    """系统光标当前是否可见（None 表示查询失败）。独占 DirectInput 抓取时通常不可见。"""
    try:
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if user32.GetCursorInfo(ctypes.byref(ci)):
            return bool(ci.flags & 0x00000001)  # CURSOR_SHOWING
    except Exception:
        pass
    return None


def release_window_mouse(hwnd):
    """尝试让外部窗口释放鼠标抓取/独占（仅在检测到光标被锁定时作为恢复手段使用）。"""
    try:
        if user32.IsWindow(hwnd):
            user32.PostMessageW(hwnd, 0x001F, 0, 0)  # WM_CANCELMODE
            user32.PostMessageW(hwnd, 0x001C, 0, 0)  # WM_ACTIVATEAPP(FALSE)
    except Exception:
        pass


def force_foreground_window(hwnd):
    """把指定窗口强制切到前台（仅光标锁定应急恢复用），返回是否成功。"""
    try:
        hwnd = int(hwnd or 0)
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if user32.GetForegroundWindow() == hwnd:
            return True
        fg = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            try:
                attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            except Exception:
                attached = False
        ok = False
        try:
            switch = getattr(user32, "SwitchToThisWindow", None)
            if switch is not None:
                try:
                    switch(hwnd, True)
                    ok = (user32.GetForegroundWindow() == hwnd)
                except Exception:
                    ok = False
            if not ok:
                try:
                    user32.BringWindowToTop(hwnd)
                except Exception:
                    pass
                try:
                    user32.SetForegroundWindow(hwnd)
                except Exception:
                    pass
                ok = (user32.GetForegroundWindow() == hwnd)
        finally:
            if attached:
                try:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
                except Exception:
                    pass
        return ok
    except Exception:
        return False


def describe_hwnd(hwnd):
    """把窗口句柄描述成可读文本（类名/进程/区域），用于诊断日志。"""
    if not hwnd:
        return "无"
    try:
        if not user32.IsWindow(hwnd):
            return "0x%X（已失效）" % hwnd
        cls = _window_text(hwnd, user32.GetClassNameW)
        title = _window_text(hwnd, user32.GetWindowTextW)
        pid = window_pid(hwnd)
        rc = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        return "0x%X class=%s pid=%d title=%s rect=(%d,%d,%d,%d)" % (
            hwnd, cls or "?", pid, title or "?", rc.left, rc.top, rc.right, rc.bottom)
    except Exception:
        return "0x%X" % hwnd


def normalize_vk(vk):
    """低级钩子给的是分左右的具体虚拟键(0xA0~0xA5)，普通窗口消息用的是通用修饰键(0x10~0x12)，
    这里归一化，否则游戏收到 VK_LCONTROL 等值时无法识别为 Ctrl/Shift/Alt。"""
    if vk in (VK_LSHIFT, VK_RSHIFT):
        return VK_SHIFT
    if vk in (VK_LCONTROL, VK_RCONTROL):
        return VK_CONTROL
    if vk in (VK_LMENU, VK_RMENU):
        return VK_MENU
    return vk


def post_key_message(hwnd, vk, scan, ext, sys_key, is_up):
    """PostMessage 向后台窗口投递键盘消息，不抢占焦点。"""
    lparam = 1 | ((scan & 0xFF) << 16)
    if ext:
        lparam |= 1 << 24
    if sys_key:
        lparam |= 1 << 29
    if is_up:
        lparam |= (1 << 30) | (1 << 31)
    if sys_key:
        msg = WM_SYSKEYUP if is_up else WM_SYSKEYDOWN
    else:
        msg = WM_KEYUP if is_up else WM_KEYDOWN
    return bool(user32.PostMessageW(hwnd, msg, normalize_vk(vk), lparam))


def vk_display_name(vk, scan, ext):
    try:
        scan_for_name = user32.MapVirtualKeyW(vk, 0) or scan
        lparam = (scan_for_name & 0xFF) << 16
        if ext:
            lparam |= 1 << 24
        buf = ctypes.create_unicode_buffer(64)
        n = user32.GetKeyNameTextW(lparam, buf, 64)
        if n > 0 and buf.value:
            return buf.value
    except Exception:
        pass
    return "VK_%02X" % vk


# -------------------- 自定义同步快捷键 --------------------
HOTKEY_MOD_CTRL = 1
HOTKEY_MOD_ALT = 2
HOTKEY_MOD_SHIFT = 4
_MOD_VK_BITS = {
    0xA0: HOTKEY_MOD_SHIFT, 0xA1: HOTKEY_MOD_SHIFT, 0x10: HOTKEY_MOD_SHIFT,
    0xA2: HOTKEY_MOD_CTRL, 0xA3: HOTKEY_MOD_CTRL, 0x11: HOTKEY_MOD_CTRL,
    0xA4: HOTKEY_MOD_ALT, 0xA5: HOTKEY_MOD_ALT, 0x12: HOTKEY_MOD_ALT,
}


def hotkey_mod_bit(vk):
    return _MOD_VK_BITS.get(vk, 0)


def format_hotkey(mods, vk):
    parts = []
    if mods & HOTKEY_MOD_CTRL:
        parts.append("Ctrl")
    if mods & HOTKEY_MOD_ALT:
        parts.append("Alt")
    if mods & HOTKEY_MOD_SHIFT:
        parts.append("Shift")
    parts.append(vk_display_name(vk, 0, False))
    return " + ".join(parts)


def format_binding(mods, vk):
    """快捷键/绑定展示：vk 为 0 表示未设置。"""
    if not vk:
        return "未设置"
    return format_hotkey(mods, vk)


def format_wl_entry(mods, vk):
    """跟随放行单键展示：支持单键或 Ctrl/Alt/Shift 组合键。"""
    if not vk:
        return "未设"
    if mods:
        return format_hotkey(mods, vk)
    return vk_display_name(vk, 0, False)


def normalize_wl_entry(entry):
    """把白名单槽位规范化为 (mods, vk)；兼容旧版纯 int vk 格式，0 表示空槽。"""
    mods, vk = 0, 0
    try:
        if isinstance(entry, (list, tuple)):
            if len(entry) >= 2:
                mods = int(entry[0]) & 7
                vk = int(entry[1])
            elif len(entry) == 1:
                vk = int(entry[0])
        else:
            vk = int(entry)
    except Exception:
        return (0, 0)
    if not (1 <= vk <= 0xFF) or hotkey_mod_bit(vk):
        return (0, 0)
    if vk == VK_SPACE and mods == 0:
        return (0, 0)  # 空格单键固定放行，无需占用槽位
    return (mods, vk)


def _valid_hotkey(mods, vk):
    return 0 <= mods <= 7 and 1 <= vk <= 0xFF and not hotkey_mod_bit(vk) and vk != VK_ESCAPE




def get_ui_scale():
    return _UI_SCALE


def get_dpi_scale():
    return _DPI_SCALE


def set_scale_state(dpi_scale=None, ui_scale=None):
    """统一维护界面缩放状态（App 与 scale_px/find_logo_path 共用）。"""
    global _UI_SCALE, _DPI_SCALE
    if dpi_scale is not None:
        _DPI_SCALE = float(dpi_scale)
    if ui_scale is not None:
        _UI_SCALE = float(ui_scale)
