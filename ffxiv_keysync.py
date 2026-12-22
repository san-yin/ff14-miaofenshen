# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# 狒狒猫分身 v2.1.2 —— 作者：三音 & Trae AI & DeepSeek 大肥鱼 & 千问大小姐
"""FF14 双开按键同步与坐标自动校准

同一台电脑双开 FF14 时，把当前最前面的 FF14 窗口收到的键盘按键、鼠标侧键、
以及右键拖动的镜头移动/滚轮缩放同步发送给其他勾选的 FF14 窗口。
- 键盘、组合键、鼠标侧键：通过后台窗口消息发送，不抢焦点；
- 鼠标视角/滚轮：对游戏进程做轻量 DirectInput 注入（只挂 GetDeviceData），
  把前台真实鼠标事件原样转发给后台窗口；关闭同步/退出程序时自动恢复；
- v2.1.2 自动校准：通过只读方式读取各客户端角色坐标/镜头/地图（OpenProcess +
  ReadProcessMemory，不写入游戏内存），偏差超阈值时短暂接管跟随者走位纠偏，
  支持短距直线与远距沿主号轨迹追赶，卡住/无轨迹提示手动；旧版跟随宏模式保留为回退。
纯 Python 标准库实现（ctypes + tkinter），无需安装第三方依赖。
"""

import collections
import ctypes
import ctypes.wintypes as wintypes
import faulthandler
import json
import math
import os
import queue
import re
import struct
import sys
import threading
import traceback
import time
import uuid
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, scrolledtext, ttk

VK_ESCAPE = 0x1B
VK_SPACE = 0x20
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


# -------------------- 程序信息 --------------------
APP_NAME = "狒狒猫分身"
APP_VERSION = "v2.1.2"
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


def copy_follow_macro(widget, button=None, log_func=None, restore_text="复制宏", on_done=None):
    """统一复制跟随宏模板到剪贴板；按钮短暂显示“已复制 ✓”并安全恢复。"""
    try:
        widget.clipboard_clear()
        widget.clipboard_append(FOLLOW_MACRO_TEMPLATE)
        widget.update_idletasks()
    except Exception as e:
        if log_func is not None:
            try:
                log_func("复制跟随宏失败：%s" % e)
            except Exception:
                pass
        return False
    if log_func is not None:
        try:
            log_func(FOLLOW_MACRO_COPY_LOG)
        except Exception:
            pass
    if button is not None:
        try:
            old_job = getattr(button, "_follow_copy_job", None)
            if old_job:
                try:
                    button.after_cancel(old_job)
                except Exception:
                    pass
            button.configure(text="已复制 ✓")

            def _restore():
                try:
                    if button.winfo_exists():
                        button.configure(text=restore_text)
                except Exception:
                    pass
                try:
                    button._follow_copy_job = None
                except Exception:
                    pass

            button._follow_copy_job = button.after(FOLLOW_MACRO_FEEDBACK_MS, _restore)
            if not getattr(button, "_follow_copy_destroy_bound", False):
                def _on_destroy(_e=None):
                    try:
                        job = getattr(button, "_follow_copy_job", None)
                        if job:
                            try:
                                button.after_cancel(job)
                            except Exception:
                                pass
                        button._follow_copy_job = None
                    except Exception:
                        pass

                button.bind("<Destroy>", _on_destroy, add="+")
                button._follow_copy_destroy_bound = True
        except Exception:
            pass
    if on_done is not None:
        try:
            on_done()
        except Exception:
            pass
    return True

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


def sanitize_ui_scale(value):
    try:
        v = float(value)
    except Exception:
        return 1.0
    if v < 0.75 or v > 1.25:
        return 1.0
    return min(UI_SCALE_OPTIONS, key=lambda x: abs(x - v))


def app_dir():
    """程序所在目录（兼容 PyInstaller 打包后的单文件 exe）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resource_dir():
    """打包资源目录（--add-data 解包到 sys._MEIPASS）；源码运行时为脚本所在目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", app_dir())
    return os.path.dirname(os.path.abspath(__file__))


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


def default_config():
    return {
        "hotkey_mods": 0, "hotkey_vk": VK_F9,
        "follow_hotkey_mods": 0, "follow_hotkey_vk": VK_F10,
        "follow_macro_mods": 0, "follow_macro_vk": VK_F12,
        "test_hotkey_mods": 0, "test_hotkey_vk": 0,
        "follow_whitelist": [],
        "move_keys": list(DEFAULT_MOVE_KEYS),
        "auto_resume": True,
        "follow_tip_dismissed": False,
        "ground_macros": [],
        "ui_scale": 1.0,
        "calib_enabled": True,
        "calib_strategy": "hybrid",
        "calib_deviation": 3.0,
        "auto_start_sync": False,
    }


CALIB_STRATEGIES = ("hybrid", "direct")
CALIB_DEFAULT_DEVIATION = 3.0
CALIB_STRATEGY_LABELS = {"hybrid": "智能（远距沿轨迹）", "direct": "仅直线纠偏"}
CALIB_LABEL_TO_STRATEGY = {v: k for k, v in CALIB_STRATEGY_LABELS.items()}


def normalize_calib_strategy(value):
    """距离策略：hybrid=智能（近距直线/远距沿主号轨迹），direct=仅直线纠偏。"""
    return value if value in CALIB_STRATEGIES else "hybrid"


def sanitize_calib_deviation(value):
    try:
        v = float(value)
    except Exception:
        return CALIB_DEFAULT_DEVIATION
    if v < 1.5 or v > 10.0:
        return CALIB_DEFAULT_DEVIATION
    return round(v, 2)


def sanitize_whitelist(values):
    """校验跟随模式白名单：固定最多 5 个槽位，每槽为 (mods, vk)，(0,0) 表示空槽；
    支持单键或 Ctrl/Alt/Shift 组合键（如 Ctrl+Space）；去重（重复槽置空），保留槽位顺序。"""
    out = []
    try:
        for v in list(values)[:FOLLOW_WL_SLOTS]:
            entry = normalize_wl_entry(v)
            if entry in out:
                entry = (0, 0)
            out.append(entry)
    except Exception:
        pass
    return out


def normalize_move_key(value):
    """规范化单个移动键 vk：0 表示空槽；排除修饰键与空格（空格固定放行）。"""
    try:
        vk = int(value)
    except Exception:
        return 0
    if not (1 <= vk <= 0xFF) or hotkey_mod_bit(vk) or vk == VK_SPACE:
        return 0
    return vk


def sanitize_move_keys(values):
    """校验移动键：固定 4 个方向槽位（前/后/左/右），0 表示空槽；去重并保留顺序。"""
    if not isinstance(values, (list, tuple)):
        return list(DEFAULT_MOVE_KEYS)
    out = []
    try:
        for v in list(values)[:MOVE_KEY_SLOTS]:
            vk = normalize_move_key(v)
            if vk and vk in out:
                vk = 0
            out.append(vk)
    except Exception:
        pass
    while len(out) < MOVE_KEY_SLOTS:
        out.append(0)
    return out


def default_ground_slot():
    """单个场地技能宏槽位的默认结构；vk=0 表示空槽（未绑定键位）。"""
    return {
        "label": "",
        "mods": 0,
        "vk": 0,
        "placeholder": DEFAULT_GROUND_PLACEHOLDER,
        "passthrough": True,
    }


def normalize_ground_placeholder(value):
    """规范化占位符：允许 t、attack1~attack8、2~8；兼容 <t>/<attack1> 写法，非法值回退 t。"""
    if not isinstance(value, str):
        return DEFAULT_GROUND_PLACEHOLDER
    s = value.strip().strip("<>").strip().lower()
    return s if s in GROUND_PLACEHOLDERS else DEFAULT_GROUND_PLACEHOLDER


def normalize_ground_slot(entry):
    """把单个场地技能宏槽位规范化为 dict；键位非法时按空槽处理（vk=0）。"""
    slot = default_ground_slot()
    if not isinstance(entry, dict):
        return slot
    label = entry.get("label", "")
    if isinstance(label, str):
        slot["label"] = label.strip().replace('"', "").replace("\n", " ").replace("\r", " ")[:24]
    try:
        mods = int(entry.get("mods", 0)) & 7
        vk = int(entry.get("vk", 0))
    except Exception:
        mods, vk = 0, 0
    if not (1 <= vk <= 0xFF) or hotkey_mod_bit(vk) or vk == VK_ESCAPE:
        mods, vk = 0, 0
    slot["mods"], slot["vk"] = mods, vk
    slot["placeholder"] = normalize_ground_placeholder(entry.get("placeholder", DEFAULT_GROUND_PLACEHOLDER))
    pt = entry.get("passthrough", True)
    slot["passthrough"] = pt if isinstance(pt, bool) else True
    return slot


def sanitize_ground_macros(values):
    """校验场地技能宏槽位：最多 8 个，每槽为 dict；键位重复时后者置空（vk=0），保留顺序。"""
    out = []
    try:
        for v in list(values)[:GROUND_MACRO_SLOTS]:
            slot = normalize_ground_slot(v)
            if slot["vk"]:
                key = (slot["mods"], slot["vk"])
                if any(s["vk"] and (s["mods"], s["vk"]) == key for s in out):
                    slot["mods"], slot["vk"] = 0, 0
            out.append(slot)
    except Exception:
        pass
    return out


def build_ground_macro_text(slot):
    """生成单行施法宏文本（日志用），例如 /ac "庇护所" <t>。"""
    label = str(slot.get("label", "") or "").strip().replace('"', "")
    ph = normalize_ground_placeholder(slot.get("placeholder", DEFAULT_GROUND_PLACEHOLDER))
    return '/ac "%s" <%s>' % (label, ph)


def build_ground_macro_template(slot):
    """生成可粘贴到游戏宏的完整模板：/micon 技能名 + /ac 所选占位符 + /ac <1> 兜底行。"""
    label = str(slot.get("label", "") or "").strip().replace('"', "").replace("\n", " ").replace("\r", " ")
    ph = normalize_ground_placeholder(slot.get("placeholder", DEFAULT_GROUND_PLACEHOLDER))
    return '/micon %s\n/ac "%s" <%s>\n/ac "%s" <1>' % (label, label, ph, label)


def format_ground_slot_brief(idx, slot):
    """场地技能宏槽位摘要（日志/提示用）。"""
    name = slot.get("label") or "未命名"
    key_txt = format_binding(slot.get("mods", 0), slot.get("vk", 0))
    mode = "透传主号" if slot.get("passthrough", True) else "仅转发小号"
    return "槽位%d %s=%s <%s> %s" % (
        idx + 1, name, key_txt,
        normalize_ground_placeholder(slot.get("placeholder", DEFAULT_GROUND_PLACEHOLDER)), mode)


def load_config():
    cfg = default_config()
    try:
        path = os.path.join(app_dir(), "keysync_config.json")
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        vals = {}
        for prefix, mkey, vkey in (
            ("", "hotkey_mods", "hotkey_vk"),
            ("follow_hotkey_", "follow_hotkey_mods", "follow_hotkey_vk"),
            ("follow_macro_", "follow_macro_mods", "follow_macro_vk"),
            ("test_hotkey_", "test_hotkey_mods", "test_hotkey_vk"),
        ):
            mods = int(d.get(mkey, cfg[mkey]))
            vk = int(d.get(vkey, cfg[vkey]))
            if mods == 0 and vk == 0:  # 未设置
                cfg[mkey] = 0
                cfg[vkey] = 0
            elif _valid_hotkey(mods, vk):
                cfg[mkey] = mods
                cfg[vkey] = vk
        if cfg["hotkey_vk"] and (cfg["hotkey_mods"], cfg["hotkey_vk"]) == (
                cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"]):
            cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"] = 0, VK_F10
        wl = d.get("follow_whitelist", [])
        if isinstance(wl, list):
            cfg["follow_whitelist"] = sanitize_whitelist(wl)
        if isinstance(d.get("move_keys"), (list, tuple)):
            cfg["move_keys"] = sanitize_move_keys(d["move_keys"])
        if isinstance(d.get("auto_resume"), bool):
            cfg["auto_resume"] = d["auto_resume"]
        if isinstance(d.get("follow_tip_dismissed"), bool):
            cfg["follow_tip_dismissed"] = d["follow_tip_dismissed"]
        gm = d.get("ground_macros", [])
        if isinstance(gm, list):
            cfg["ground_macros"] = sanitize_ground_macros(gm)
        if "ui_scale" in d:
            cfg["ui_scale"] = sanitize_ui_scale(d.get("ui_scale", 1.0))
        if isinstance(d.get("calib_enabled"), bool):
            cfg["calib_enabled"] = d["calib_enabled"]
        if "calib_strategy" in d:
            cfg["calib_strategy"] = normalize_calib_strategy(d.get("calib_strategy"))
        if "calib_deviation" in d:
            cfg["calib_deviation"] = sanitize_calib_deviation(d.get("calib_deviation"))
        if isinstance(d.get("auto_start_sync"), bool):
            cfg["auto_start_sync"] = d["auto_start_sync"]
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        path = os.path.join(app_dir(), "keysync_config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# -------------------- PE 导入表 / 进程模块辅助（用于 IAT hook） --------------------
def _pe_cstr(data, off):
    end = data.find(b"\x00", off)
    return data[off:end].decode("ascii", "replace") if end > off else ""


def parse_exe_iat(path):
    """解析 exe 的导入表，返回 {(dll_lower, func_name): IAT RVA}（结果按路径缓存）。"""
    cached = _IAT_CACHE.get(path)
    if cached is not None:
        return cached
    data = open(path, "rb").read()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    nsec = struct.unpack_from("<H", data, pe + 6)[0]
    optsz = struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    imp_rva = struct.unpack_from("<I", data, opt + 112 + 8)[0]
    secs = []
    so = opt + optsz
    for i in range(nsec):
        vs, va, rawsz, rawptr = struct.unpack_from("<IIII", data, so + i * 40 + 8)
        secs.append((va, vs, rawptr, rawsz))

    def rva2off(rva):
        for va, vs, rawptr, rawsz in secs:
            if va <= rva < va + max(vs, rawsz):
                return rawptr + (rva - va)
        return None

    out = {}
    off = rva2off(imp_rva)
    while off is not None:
        ilt, ts, fc, name_rva, iat = struct.unpack_from("<IIIII", data, off)
        if not (ilt or name_rva or iat):
            break
        noff = rva2off(name_rva)
        dll = _pe_cstr(data, noff).lower() if noff else "?"
        t = rva2off(ilt) if ilt else rva2off(iat)
        idx = 0
        if t:
            while True:
                val = struct.unpack_from("<Q", data, t)[0]
                if val == 0:
                    break
                if val & (1 << 63):
                    fname = "ord#%d" % (val & 0xFFFF)
                else:
                    fo = rva2off(val & 0x7FFFFFFF)
                    fname = _pe_cstr(data, fo + 2) if fo else "?"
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
        buf = ctypes.create_string_buffer(8)
        n = ctypes.c_size_t()
        if not kernel32.ReadProcessMemory(self.h, addr, buf, 8, ctypes.byref(n)):
            raise RuntimeError("ReadProcessMemory 失败（错误码 %d）" % ctypes.get_last_error())
        return struct.unpack("<Q", buf.raw)[0]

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
        self.rbutton_sent = False
        self.pending_dx = 0
        self.pending_dy = 0
        self.role = role
        self.write_header(enabled=1, valid=0, ofs=0, data=0, capture=0)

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


# -------------------- 同步引擎 --------------------
class SyncEngine:
    """负责全局键盘/鼠标监听、后台消息转发与 DirectInput 原生鼠标同步。"""

    def __init__(self, events):
        self.events = events  # 发往界面线程的事件队列
        self.lock = threading.RLock()
        self.targets = []  # 已勾选的 FF14 窗口句柄列表
        self.enabled = False
        self.verbose = False

        # 鼠标侧键同步
        self.sync_side = True
        self._sent_side = {}  # 已转发给各目标且尚未抬起的侧键：hwnd -> set(1/2)

        # 鼠标视角/滚轮原生同步（外部 Raw Input 捕获前台鼠标 -> 注入后台 GetDeviceData 喂事件）
        self.sync_mouse = True
        self._clients = {}  # hwnd -> InjectedClient（仅鼠标同步工作线程访问）
        self._fg_rbutton_down = False
        self._inject_fail_until = {}
        self._inject_delay_until = {}
        self._raw_events = collections.deque(maxlen=4096)
        self._raw_thread = None
        self._raw_hwnd = None
        self._raw_wp = None
        self._raw_ready = threading.Event()
        self._last_fg = None
        self._raw_move_px = 0  # Raw Input 累计绝对位移量（看门狗诊断用）
        self._raw_dx = 0       # Raw Input 累计水平净位移（区分方向性移动与来回抖动）
        self._raw_dy = 0       # Raw Input 累计垂直净位移
        self._watchdog_thread = None

        self._last_down = {}  # 物理键盘当前按住的键：vk -> (scan, ext, sys_key)
        self._sent_down = {}  # 已转发给各目标且尚未抬起的键：hwnd -> {vk: (scan, ext, sys_key)}
        # 自定义同步开关快捷键（默认 F9）
        self.hotkey_mods = 0
        self.hotkey_vk = VK_F9
        self._hotkey_down = False
        # 跟随模式：快捷键（默认 F10）与小号预设宏键（默认 F12）
        self.follow_hotkey_mods = 0
        self.follow_hotkey_vk = VK_F10
        self.follow_macro_mods = 0
        self.follow_macro_vk = VK_F12
        self.test_hotkey_mods = 0
        self.test_hotkey_vk = 0  # 0 = 未设置
        self._test_down = False
        self.follow_whitelist = []  # 跟随模式下仍转发给后台的白名单 [(mods, vk)]（空格单键固定放行）
        self.move_keys = list(DEFAULT_MOVE_KEYS)  # 跟随模式下不触发自动切回的移动键（默认 W/S/A/D）
        self.auto_resume = True  # 跟随模式下检测到非白名单非移动键的键盘按下时自动切回完全映射
        self.follow_mode = False
        self._follow_down = False
        self.ground_macros = []  # 场地技能宏槽位（最多 8 个，见 sanitize_ground_macros）
        self._ground_swallowed = set()  # 被拦截吞掉按下的键 vk（抬起时对应吞掉，避免主号卡键）
        self._ground_warned = set()  # 已提示过的场地宏槽位号（失败首次提示，避免刷屏）
        self._last_ffxiv_fg = None  # 最近一次处于前台的 FF14 窗口句柄（界面手动触发时识别主号）
        self._capture_target = None
        self._capture_up_vk = None
        self._held_mods = set()
        self._was_active = False

        # 自动校准（只读坐标 + 短暂接管跟随者走位）
        self.calib_enabled = True
        self.calib_strategy = "hybrid"
        self.calib_deviation = CALIB_DEFAULT_DEVIATION
        self.calib_status = ""
        self.calibrating = set()  # 正在被自动校准接管的窗口（仅暂停向这些窗口镜像移动/转向键）
        self.calibrator = None

        self._running = False
        self._hook_thread = None
        self._hook_tid = None
        self._hhook = None
        self._hook_callback = None
        self._mouse_thread = None
        self._mouse_tid = None
        self._mouse_hhook = None
        self._mouse_callback = None
        self._sync_thread = None
        self._last_status_time = 0.0

    # ---------- 生命周期 ----------
    def start(self):
        self._running = True
        if winmm is not None:
            try:
                winmm.timeBeginPeriod(1)  # 提高 sleep 精度，降低鼠标转发延迟
            except Exception:
                pass
        self.calibrator = AutoCalibrator(self)
        self.calibrator.start()
        self._start_raw_listener()
        self._sync_thread = threading.Thread(target=self._sync_worker_loop, name="keysync-mouse-sync", daemon=True)
        self._sync_thread.start()
        self._watchdog_thread = threading.Thread(target=self._watchdog_loop, name="keysync-watchdog", daemon=True)
        self._watchdog_thread.start()
        diag_log("==== 启动 %s %s ====" % (APP_NAME, APP_VERSION))
        self._hook_thread = threading.Thread(target=self._hook_thread_main, name="keysync-hook", daemon=True)
        self._hook_thread.start()
        if self.sync_side:
            self._start_mouse_hook()

    def stop(self):
        self._running = False
        if self.calibrator is not None:
            self.calibrator.stop()
            self.calibrator = None
        self.set_enabled(False)
        self._stop_raw_listener()
        self._stop_mouse_hook()
        tid = self._hook_tid
        th = self._hook_thread
        if tid and th:
            for _ in range(10):
                if not th.is_alive():
                    break
                user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
                th.join(0.1)
        if self._sync_thread:
            self._sync_thread.join(2.0)
            self._sync_thread = None
        if self._watchdog_thread:
            self._watchdog_thread.join(1.0)
            self._watchdog_thread = None
        release_cursor_clip()
        diag_log("==== 停止 ====")
        if winmm is not None:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass

    def set_follow_whitelist(self, vks):
        with self.lock:
            self.follow_whitelist = sanitize_whitelist(vks)

    def set_move_keys(self, vks):
        with self.lock:
            self.move_keys = sanitize_move_keys(vks)

    def set_auto_resume(self, enabled):
        enabled = bool(enabled)
        with self.lock:
            if self.auto_resume == enabled:
                return
            self.auto_resume = enabled
        self.log("跟随中按技能等按键自动切回同步已%s" % ("开启" if enabled else "关闭"))

    def set_calib(self, enabled, strategy, deviation):
        """自动校准配置（界面线程调用）。"""
        with self.lock:
            self.calib_enabled = bool(enabled)
            self.calib_strategy = normalize_calib_strategy(strategy)
            self.calib_deviation = sanitize_calib_deviation(deviation)

    def begin_calibration(self, hwnd):
        """校准线程接管某个跟随者：只释放与走位冲突的移动/转向键，其余按键继续镜像。"""
        to_release = {}
        with self.lock:
            keys = self._sent_down.get(hwnd)
            if keys:
                for vk in list(keys.keys()):
                    if vk in CALIB_BLOCKED_VKS:
                        to_release[vk] = keys.pop(vk)
                if not keys:
                    self._sent_down.pop(hwnd, None)
            self.calibrating.add(hwnd)
        if to_release:
            items = [(hwnd, vk, s, e, sy, True) for vk, (s, e, sy) in to_release.items()]
            self._dispatch_post(items)
            self.log("自动校准接管走位：已释放窗口 PID %d 的 %d 个移动键" % (
                window_pid(hwnd), len(items)))

    def end_calibration(self, hwnd):
        """归还控制：恢复镜像，并补发当前仍按住的键，避免主号按键丢失。"""
        with self.lock:
            self.calibrating.discard(hwnd)
            enabled = self.enabled
            in_targets = hwnd in self.targets
            follow = self.follow_mode
            held = bool(self._last_down)
        # 仅当同步仍有效且该窗口仍为后台目标时补发，避免停止同步/取消勾选/切成主号后误发按键
        if enabled and not follow and in_targets and held and user32.GetForegroundWindow() != hwnd:
            try:
                self._replay_held_keys([hwnd])
            except Exception:
                pass

    def set_ground_macros(self, values):
        with self.lock:
            self.ground_macros = sanitize_ground_macros(values)
            self._ground_swallowed.clear()
            self._ground_warned.clear()

    def set_hotkeys(self, hotkey_mods, hotkey_vk, follow_mods, follow_vk, macro_mods, macro_vk,
                    test_mods=0, test_vk=0):
        with self.lock:
            self.hotkey_mods = hotkey_mods & 7
            self.hotkey_vk = hotkey_vk
            self.follow_hotkey_mods = follow_mods & 7
            self.follow_hotkey_vk = follow_vk
            self.follow_macro_mods = macro_mods & 7
            self.follow_macro_vk = macro_vk
            self.test_hotkey_mods = test_mods & 7
            self.test_hotkey_vk = test_vk
            self._hotkey_down = False
            self._follow_down = False
            self._test_down = False
            self._capture_target = None
            self._capture_up_vk = None

    def begin_hotkey_capture(self, target="toggle"):
        with self.lock:
            self._capture_target = target
            self._capture_up_vk = None
            self._hotkey_down = False
            self._follow_down = False
            self._test_down = False
            self._held_mods.clear()

    def cancel_hotkey_capture(self):
        with self.lock:
            self._capture_target = None
            self._capture_up_vk = None

    def _current_mods(self):
        mods = 0
        for vk in self._held_mods:
            mods |= hotkey_mod_bit(vk)
        return mods

    def _post_key_combo(self, hwnd, mods, vk):
        """向指定后台窗口投递一次按键组合（用于触发小号预设的 /follow 宏）。"""
        if not user32.IsWindow(hwnd):
            return False
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        ext = vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x90, 0x2C, 0x91)
        sys_main = bool(mods & HOTKEY_MOD_ALT)
        mod_list = []
        if mods & HOTKEY_MOD_CTRL:
            mod_list.append((0x11, 0x1D, False, False))
        if mods & HOTKEY_MOD_ALT:
            mod_list.append((0x12, 0x38, False, True))
        if mods & HOTKEY_MOD_SHIFT:
            mod_list.append((0x10, 0x2A, False, False))
        try:
            for mv, ms, me, msy in mod_list:
                post_key_message(hwnd, mv, ms, me, msy, False)
                time.sleep(0.02)
            post_key_message(hwnd, vk, scan, ext, sys_main, False)
            time.sleep(0.03)
            post_key_message(hwnd, vk, scan, ext, sys_main, True)
            time.sleep(0.02)
            for mv, ms, me, msy in reversed(mod_list):
                post_key_message(hwnd, mv, ms, me, msy, True)
                time.sleep(0.02)
            return True
        except Exception:
            return False

    def _send_follow_macro(self, followers, mods, vk):
        txt = format_hotkey(mods, vk)
        for h in followers:
            if not user32.IsWindow(h):
                continue
            pid = window_pid(h)
            ok = self._post_key_combo(h, mods, vk)
            if ok:
                self.log("跟随模式：已向后台窗口 PID %d 发送跟随宏键（%s）" % (pid, txt))
            else:
                self.log("跟随模式：向后台窗口 PID %d 发送跟随宏键失败" % pid)
            time.sleep(0.03)

    def toggle_follow_mode(self):
        self.set_follow_mode(not self.follow_mode)

    def set_follow_mode(self, on):
        followers = []
        with self.lock:
            if on:
                if not self.enabled:
                    hk_tip = format_hotkey(self.hotkey_mods, self.hotkey_vk) if self.hotkey_vk else "主按钮"
                    self.log("提示：请先开启同步（%s），再使用跟随模式" % hk_tip)
                    return
                if self.follow_mode:
                    return
                targets = list(self.targets)
                fg = user32.GetForegroundWindow()
                if fg not in targets:
                    self.log("跟随模式：请先点击主号所在的 FF14 窗口，再按 %s" % format_hotkey(
                        self.follow_hotkey_mods, self.follow_hotkey_vk))
                    return
                followers = [h for h in targets if h != fg and user32.IsWindow(h)]
                if not followers:
                    self.log("跟随模式：没有勾选其他可作为跟随者的 FF14 窗口")
                    return
                self.follow_mode = True
                macro_mods, macro_vk = self.follow_macro_mods, self.follow_macro_vk
            else:
                if not self.follow_mode:
                    return
                self.follow_mode = False
        if on:
            self._release_all("进入跟随模式")
            self._release_side_buttons(None, "进入跟随模式")
            self.events.put(("follow_mode", True))
            self.log("跟随模式已开启：已暂停键盘与侧键转发，鼠标视角/滚轮继续同步；向后台发送跟随宏键 %s；再按 %s 退出并恢复完整同步" % (
                format_hotkey(macro_mods, macro_vk),
                format_hotkey(self.follow_hotkey_mods, self.follow_hotkey_vk) if self.follow_hotkey_vk else "主按钮"))
            threading.Thread(target=self._send_follow_macro, args=(followers, macro_mods, macro_vk),
                             name="keysync-follow-macro", daemon=True).start()
        else:
            self.events.put(("follow_mode", False))
            self.log("跟随模式已关闭：恢复键盘/侧键同步（小号会在下次移动/操作时停止跟随）")

    def trigger_follow_macro(self):
        """手动向当前跟随者重新发送一次跟随宏键（供主界面次级按钮调用）。"""
        with self.lock:
            enabled = self.enabled
            targets = list(self.targets)
            fg = user32.GetForegroundWindow()
            macro_mods, macro_vk = self.follow_macro_mods, self.follow_macro_vk
        if not enabled:
            self.log("提示：请先开启同步，再重发跟随宏")
            return
        if fg not in targets:
            self.log("提示：请先点击主号所在的 FF14 窗口，再重发跟随宏")
            return
        followers = [h for h in targets if h != fg and user32.IsWindow(h)]
        if not followers:
            self.log("提示：没有其他已勾选的 FF14 窗口可接收跟随宏")
            return
        self.log("已手动重发跟随宏：向 %d 个后台窗口发送 %s" % (
            len(followers), format_binding(macro_mods, macro_vk)))
        threading.Thread(target=self._send_follow_macro, args=(followers, macro_mods, macro_vk),
                         name="keysync-follow-macro-manual", daemon=True).start()

    def _send_ground_macro(self, followers, slot, idx):
        """向后台窗口逐个发送场地技能宏键（按下+抬起，供手动触发/测试）。"""
        name = slot.get("label") or "未命名"
        key_txt = format_binding(slot.get("mods", 0), slot.get("vk", 0))
        macro_txt = build_ground_macro_text(slot)
        for h in followers:
            if not user32.IsWindow(h):
                continue
            pid = window_pid(h)
            ok = self._post_key_combo(h, slot.get("mods", 0), slot.get("vk", 0))
            if ok:
                self.log("场地技能宏[槽位 %d %s]：已向后台窗口 PID %d 发送 %s（%s）" % (
                    idx + 1, name, pid, key_txt, macro_txt))
            else:
                self.log("场地技能宏[槽位 %d %s]：向后台窗口 PID %d 发送失败" % (idx + 1, name, pid))
            time.sleep(0.03)

    def trigger_ground_macro(self, slot_index):
        """手动向后台 FF14 窗口触发指定槽位的场地技能宏键（供键位设置弹窗“测试”按钮调用）。"""
        with self.lock:
            enabled = self.enabled
            targets = [h for h in self.targets if user32.IsWindow(h)]
            slots = list(self.ground_macros)
            last_fg = self._last_ffxiv_fg
        if not (0 <= slot_index < len(slots)) or not slots[slot_index].get("vk"):
            self.log("提示：场地技能宏槽位 %d 尚未设置键位" % (slot_index + 1))
            return
        slot = slots[slot_index]
        name = slot.get("label") or "未命名"
        if not enabled:
            self.log("提示：请先开启同步，再手动触发场地技能宏")
            return
        fg = user32.GetForegroundWindow()
        # 从界面按钮触发时前台通常是本程序窗口，回退到最近一次处于前台的 FF14 窗口作为主号
        main = fg if fg in targets else last_fg
        if main not in targets or not user32.IsWindow(main):
            self.log("提示：请先点击主号所在的 FF14 窗口，再触发场地技能宏")
            return
        followers = [h for h in targets if h != main]
        if not followers:
            self.log("提示：没有其他已勾选的 FF14 窗口可接收场地技能宏")
            return
        self.log("已手动触发场地技能宏[槽位 %d %s]：向 %d 个后台窗口发送 %s（%s）" % (
            slot_index + 1, name, len(followers),
            format_binding(slot.get("mods", 0), slot.get("vk", 0)), build_ground_macro_text(slot)))
        threading.Thread(target=self._send_ground_macro, args=(followers, slot, slot_index),
                         name="keysync-ground-macro-manual", daemon=True).start()

    def log(self, msg):
        self.events.put(("log", msg))

    # ---------- 配置接口（界面线程调用） ----------
    def set_targets(self, targets):
        targets = list(targets)
        with self.lock:
            old = set(self.targets)
            self.targets = targets
            removed = old - set(targets)
            self.calibrating.difference_update(removed)
        for h in removed:
            cal = self.calibrator
            if cal is not None:
                try:
                    cal.release_window(h, "目标窗口已取消勾选或已关闭")
                except Exception:
                    pass
            self._release_target(h, "目标窗口已取消勾选或已关闭")

    def set_enabled(self, enabled):
        with self.lock:
            if self.enabled == enabled:
                return
            self.enabled = enabled
            targets = list(self.targets)
            if enabled:
                self._ground_warned.clear()
            else:
                self._ground_swallowed.clear()
        if enabled:
            if len(targets) < 2:
                self.log("提示：需要至少勾选 2 个 FF14 窗口才能互相同步")
            else:
                if self.hotkey_vk:
                    self.log("同步已开启（%s 可关闭）" % format_hotkey(self.hotkey_mods, self.hotkey_vk))
                else:
                    self.log("同步已开启")
        else:
            self.log("同步已关闭")
            with self.lock:
                was_follow = self.follow_mode
                self.follow_mode = False
            if was_follow:
                self.events.put(("follow_mode", False))
            self._was_active = False
            self._release_all("同步关闭")
            self._release_side_buttons(None, "同步关闭")
            release_cursor_clip()
            if self.calibrator is not None:
                self.calibrator.disengage_all("同步关闭")

    def _update_mouse_hook(self):
        with self.lock:
            need = self._running and self.sync_side
        if need:
            self._start_mouse_hook()
        else:
            self._stop_mouse_hook()

    def set_mouse_sync(self, enabled):
        with self.lock:
            if self.sync_mouse == enabled:
                return
            self.sync_mouse = enabled
        if enabled:
            self.log("鼠标视角/滚轮同步已开启（原生同步）")
        else:
            self.log("鼠标视角/滚轮同步已关闭")

    def set_side_sync(self, enabled):
        with self.lock:
            if self.sync_side == enabled:
                return
            self.sync_side = enabled
        if enabled:
            self._update_mouse_hook()
            self.log("鼠标侧键同步已开启（鼠标按键 4 / 5）")
        else:
            self._release_side_buttons(None, "侧键同步关闭")
            self._update_mouse_hook()
            self.log("鼠标侧键同步已关闭")

    # ---------- 键盘钩子线程 ----------
    def _hook_thread_main(self):
        self._hook_callback = HOOKPROC(self._hook_proc)
        self._hook_tid = kernel32.GetCurrentThreadId()
        hhook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_callback, kernel32.GetModuleHandleW(None), 0)
        if not hhook:
            err = ctypes.get_last_error()
            self.log("键盘钩子安装失败（错误码 %d），请尝试以管理员身份运行" % err)
            self.events.put(("hook_failed",))
            return
        self._hhook = hhook
        self.log("键盘监听已启动")
        if not self._running:
            user32.UnhookWindowsHookEx(hhook)
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hhook)
        self._hhook = None

    def _hook_proc(self, nCode, wParam, lParam):
        try:
            if nCode == HC_ACTION:
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                flags = kb.flags
                if not (flags & 0x10):  # 忽略程序注入的按键，避免回环
                    vk = kb.vkCode
                    scan = kb.scanCode & 0xFF
                    ext = bool(flags & 0x01)
                    is_up = bool(flags & 0x80)
                    modbit = hotkey_mod_bit(vk)
                    if modbit:
                        if is_up:
                            self._held_mods.discard(vk)
                        else:
                            self._held_mods.add(vk)
                    if self._capture_target is not None:
                        # 录制新快捷键期间拦截所有物理按键，避免输入到游戏
                        if is_up:
                            if vk == self._capture_up_vk:
                                self._capture_up_vk = None
                                if vk == self.hotkey_vk:
                                    self._hotkey_down = False
                                if vk == self.follow_hotkey_vk:
                                    self._follow_down = False
                            return 1
                        if modbit:
                            return 1
                        target = self._capture_target
                        self._capture_target = None
                        self._capture_up_vk = vk
                        if vk == VK_ESCAPE:
                            self.events.put(("hotkey_cancel", target))
                        elif target.startswith("wl"):
                            # 放行槽位：支持单键或 Ctrl/Alt/Shift 组合键（如 Ctrl+Space）；
                            # 无修饰键时按 Backspace/Delete 清空该槽
                            mods = self._current_mods()
                            if vk in (VK_BACK, VK_DELETE) and mods == 0:
                                self.events.put(("hotkey_captured", target, 0, 0))
                            else:
                                self.events.put(("hotkey_captured", target, mods, vk))
                        elif target.startswith("mv"):
                            # 移动键槽位：只记录单键（忽略修饰键）；无修饰键时 Backspace/Delete 清空该槽
                            mods = self._current_mods()
                            if vk in (VK_BACK, VK_DELETE) and mods == 0:
                                self.events.put(("hotkey_captured", target, 0, 0))
                            else:
                                self.events.put(("hotkey_captured", target, 0, vk))
                        else:
                            # 只上报捕获结果，由界面键位设置弹窗做冲突检测并统一保存
                            mods = self._current_mods()
                            self.events.put(("hotkey_captured", target, mods, vk))
                        return 1
                    if self._capture_up_vk is not None and is_up and vk == self._capture_up_vk:
                        self._capture_up_vk = None
                        if vk == self.hotkey_vk:
                            self._hotkey_down = False
                        if vk == self.follow_hotkey_vk:
                            self._follow_down = False
                        return 1
                    if vk == self.hotkey_vk:
                        if is_up:
                            if self._hotkey_down:
                                self._hotkey_down = False
                                return 1
                        elif not self._hotkey_down and self._current_mods() == self.hotkey_mods:
                            self._hotkey_down = True
                            self.events.put(("toggle",))
                            return 1
                    if vk == self.follow_hotkey_vk:
                        if is_up:
                            if self._follow_down:
                                self._follow_down = False
                                return 1
                        elif not self._follow_down and self._current_mods() == self.follow_hotkey_mods:
                            self._follow_down = True
                            self.events.put(("toggle_follow",))
                            return 1
                    if self.test_hotkey_vk and vk == self.test_hotkey_vk:
                        if is_up:
                            if self._test_down:
                                self._test_down = False
                                return 1
                        elif not self._test_down and self._current_mods() == self.test_hotkey_mods:
                            self._test_down = True
                            self.events.put(("test_key",))
                            return 1
                    sys_key = wParam in (WM_SYSKEYDOWN, WM_SYSKEYUP) or (
                        ext and vk in (VK_RMENU, VK_RCONTROL)
                    )
                    if self._handle_key(vk, scan, ext, sys_key, is_up):
                        return 1
        except Exception as e:
            self.events.put(("log", "钩子处理异常：%s" % e))
        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    # ---------- 按键处理 ----------
    def _handle_key(self, vk, scan, ext, sys_key, is_up):
        """处理单个键盘事件；返回 True 表示吞掉该事件（不传给前台窗口）。"""
        if is_up:
            self._last_down.pop(vk, None)
        else:
            self._last_down[vk] = (scan, ext, sys_key)

        with self.lock:
            enabled = self.enabled
            follow_mode = self.follow_mode
            whitelist = list(self.follow_whitelist)
            move_keys = list(self.move_keys)
            auto_resume = self.auto_resume
            targets = list(self.targets)
            ground_macros = list(self.ground_macros)
        fg = user32.GetForegroundWindow()
        active = enabled and fg in targets and len(targets) >= 2

        # 场地技能宏拦截键：按下被吞掉后，抬起也要对应吞掉，避免主号残留按键
        swallow = False
        if is_up:
            if vk in self._ground_swallowed:
                self._ground_swallowed.discard(vk)
                swallow = True

        # 场地技能宏：仅非修饰键按下时按（当前修饰键 + vk）匹配槽位
        ground_idx = -1
        ground_slot = None
        if (not is_up) and not hotkey_mod_bit(vk):
            mods_now = self._current_mods()
            for idx, slot in enumerate(ground_macros):
                if slot.get("vk") and slot.get("mods") == mods_now and slot.get("vk") == vk:
                    ground_idx, ground_slot = idx, slot
                    break

        did_auto_exit = False
        if follow_mode:
            # 跟随模式期间暂停大部分键盘转发（避免打断 /follow），
            # 但空格键（跳跃）与白名单按键（单键或 Ctrl/Alt/Shift 组合）仍正常转发给后台小号；
            # 组合键所需的修饰键也一并放行，保证后台能识别出组合键。
            wl_mods = 0
            wl_entries = set()
            for m, v in whitelist:
                if v:
                    wl_mods |= m
                    wl_entries.add((m, v))
            modbit = hotkey_mod_bit(vk)
            if modbit:
                if not (wl_mods & modbit):
                    return swallow
            else:
                mods_now = self._current_mods()
                matched = (vk == VK_SPACE) or ((mods_now, vk) in wl_entries)
                if not matched and is_up:
                    # 修饰键先于主键松开时，抬起仍需放行，避免后台按键卡住
                    with self.lock:
                        matched = any(vk in d for d in self._sent_down.values())
                if not matched:
                    # 自动切回完全映射：非白名单、非移动键、非纯修饰键的键盘按下才触发
                    if auto_resume and active and (not is_up) and vk not in move_keys:
                        with self.lock:
                            if self.follow_mode:
                                self.follow_mode = False
                                did_auto_exit = True
                        if did_auto_exit:
                            self.events.put(("follow_mode", False))
                        else:
                            return swallow
                    else:
                        return swallow
        if not active:
            if self._sent_down:
                self._release_all("焦点不在已勾选的游戏窗口")
            if ground_slot is not None:
                self._warn_ground_unavailable(ground_idx, ground_slot, fg, enabled, targets)
            return swallow

        if fg in self._sent_down:
            self._release_target(fg, "切换了前台窗口")

        if did_auto_exit:
            dests = [h for h in targets if h != fg and user32.IsWindow(h)]
            replayed_names = self._replay_held_keys(dests, exclude_vk=vk)
            self.log("跟随模式已自动关闭：检测到按键 %s，已恢复完全映射%s" % (
                vk_display_name(vk, scan, ext),
                ("（已补发按住键：%s）" % "、".join(replayed_names)) if replayed_names else ""))

        if is_up:
            items = []
            with self.lock:
                for h in list(self._sent_down.keys()):
                    info = self._sent_down[h].pop(vk, None)
                    if info:
                        s, e, sy = info
                        items.append((h, vk, s, e, sy, True))
                    if h in self._sent_down and not self._sent_down[h]:
                        self._sent_down.pop(h, None)
            if items:
                self._dispatch_post(items)
                self._debug_log(vk, scan, ext, items, True)
            return swallow

        with self.lock:
            calibrating = set(self.calibrating)
        if vk in CALIB_BLOCKED_VKS:
            dests = [h for h in targets if h != fg and h not in calibrating and user32.IsWindow(h)]
        else:
            # 技能、跳跃、疾跑、修饰键等在校准接管期间仍照常镜像给跟随者
            dests = [h for h in targets if h != fg and user32.IsWindow(h)]
        if not dests:
            if ground_slot is not None:
                name = ground_slot.get("label") or "未命名"
                self._warn_ground_once(ground_idx, "场地技能宏[槽位 %d %s]：没有可用的后台 FF14 窗口，未转发" % (
                    ground_idx + 1, name))
            return swallow

        items = [(h, vk, scan, ext, sys_key, False) for h in dests]
        with self.lock:
            for h in dests:
                self._sent_down.setdefault(h, {})[vk] = (scan, ext, sys_key)
        # 拦截键（透传主号=关闭）：前台不放行，仅转发后台
        if ground_slot is not None and not ground_slot.get("passthrough", True):
            self._ground_swallowed.add(vk)
            swallow = True
        failed = self._dispatch_post(items)
        if ground_slot is not None:
            self._after_ground_forward(ground_idx, ground_slot, failed)
        self._emit_status(vk, scan, ext, dests)
        self._debug_log(vk, scan, ext, items, False)
        return swallow

    def _warn_ground_once(self, idx, msg):
        """场地技能宏失败提示：同一槽位只提示一次，成功转发后重置。"""
        with self.lock:
            if idx in self._ground_warned:
                return
            self._ground_warned.add(idx)
        self.log(msg)

    def _warn_ground_unavailable(self, idx, slot, fg, enabled, targets):
        name = slot.get("label") or "未命名"
        if enabled and fg in targets and len(targets) < 2:
            self._warn_ground_once(idx, "场地技能宏[槽位 %d %s]：需要至少勾选 2 个 FF14 窗口才能转发" % (
                idx + 1, name))
        elif not slot.get("passthrough", True):
            self._warn_ground_once(idx, "场地技能宏[槽位 %d %s]：同步未开启或主号不在前台，本次按普通按键放行（未转发小号）" % (
                idx + 1, name))

    def _after_ground_forward(self, idx, slot, failed):
        name = slot.get("label") or "未命名"
        if failed:
            pids = "、".join(str(window_pid(h)) for h in failed)
            self._warn_ground_once(idx, "场地技能宏[槽位 %d %s]：向后台窗口 PID %s 发送按键失败（首次提示，后续不再重复）" % (
                idx + 1, name, pids))
        else:
            with self.lock:
                self._ground_warned.discard(idx)

    def _replay_held_keys(self, dests, exclude_vk=0):
        """自动切回完全映射时，把主号当前仍按住的物理键补发给后台窗口（修饰键优先）；
        已在 _sent_down 中的键（如跟随模式白名单已转发的键）不会重复发送。"""
        if not dests:
            return []
        items = []
        names = []
        with self.lock:
            held = dict(self._last_down)
            order = [v for v in held if hotkey_mod_bit(v)] + [
                v for v in held if not hotkey_mod_bit(v) and v != exclude_vk]
            for key_vk in order:
                scan, ext, sys_key = held[key_vk]
                sent_any = False
                for h in dests:
                    sent = self._sent_down.get(h)
                    if sent is not None and key_vk in sent:
                        continue
                    self._sent_down.setdefault(h, {})[key_vk] = (scan, ext, sys_key)
                    items.append((h, key_vk, scan, ext, sys_key, False))
                    sent_any = True
                if sent_any:
                    names.append(vk_display_name(key_vk, scan, ext))
        if items:
            self._dispatch_post(items)
        return names

    def _debug_log(self, vk, scan, ext, items, is_up):
        if not self.verbose:
            return
        name = vk_display_name(vk, scan, ext)
        pids = ",".join(str(window_pid(it[0])) for it in items)
        self.log("同步 %s %s → PID %s" % (name, "抬起" if is_up else "按下", pids))

    def _emit_status(self, vk, scan, ext, dests):
        now = time.time()
        if now - self._last_status_time < 0.12:
            return
        self._last_status_time = now
        name = vk_display_name(vk, scan, ext)
        self.events.put(("status", "最近同步：%s → %d 个窗口" % (name, len(dests))))

    def _dispatch_post(self, items):
        """批量投递按键消息，返回发送失败的窗口句柄列表（调用方可不处理返回值）。"""
        failed = []
        for h, vk, s, e, sy, up in items:
            if user32.IsWindow(h):
                if not post_key_message(h, vk, s, e, sy, up):
                    failed.append(h)
        return failed

    def _release_target(self, hwnd, reason):
        self._release_side_buttons(hwnd, reason)
        with self.lock:
            keys = self._sent_down.pop(hwnd, None)
        if not keys:
            return
        items = [(hwnd, vk, s, e, sy, True) for vk, (s, e, sy) in keys.items()]
        self._dispatch_post(items)
        if reason:
            self.log("%s：已释放窗口 PID %d 的 %d 个残留按键" % (reason, window_pid(hwnd), len(items)))

    def _release_all(self, reason):
        with self.lock:
            snapshot = self._sent_down
            self._sent_down = {}
        if not snapshot:
            return
        items = []
        for h, keys in snapshot.items():
            if not user32.IsWindow(h):
                continue
            for vk, (s, e, sy) in keys.items():
                items.append((h, vk, s, e, sy, True))
        if items:
            self.log("%s：已释放 %d 个未抬起的按键" % (reason, len(items)))
            self._dispatch_post(items)

    # ---------- 鼠标侧键钩子（按键 4 / 5） ----------
    def _start_mouse_hook(self):
        th = self._mouse_thread
        if th is not None and th.is_alive():
            return
        self._mouse_thread = threading.Thread(target=self._mouse_hook_thread_main, name="keysync-mouse-hook", daemon=True)
        self._mouse_thread.start()

    def _stop_mouse_hook(self):
        th = self._mouse_thread
        tid = self._mouse_tid
        if th is not None and th.is_alive():
            for _ in range(10):
                if not th.is_alive():
                    break
                if tid:
                    user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
                th.join(0.1)
        self._mouse_thread = None
        self._mouse_tid = None

    def _mouse_hook_thread_main(self):
        self._mouse_callback = HOOKPROC(self._mouse_proc)
        self._mouse_tid = kernel32.GetCurrentThreadId()
        hhook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_callback, kernel32.GetModuleHandleW(None), 0)
        if not hhook:
            err = ctypes.get_last_error()
            self.log("鼠标侧键钩子安装失败（错误码 %d）" % err)
            self.events.put(("mouse_hook_failed",))
            return
        self._mouse_hhook = hhook
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hhook)
        self._mouse_hhook = None
        self._mouse_tid = None

    def _mouse_proc(self, nCode, wParam, lParam):
        try:
            if nCode == HC_ACTION:
                ms = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (ms.flags & LLMHF_INJECTED):
                    self._handle_mouse(wParam, ms)
        except Exception as e:
            self.events.put(("log", "鼠标钩子处理异常：%s" % e))
        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    def _handle_mouse(self, msg, ms):
        with self.lock:
            enabled = self.enabled
            sync_side = self.sync_side
            follow_mode = self.follow_mode
            targets = list(self.targets)
        fg = user32.GetForegroundWindow()
        # 跟随模式只暂停键盘与鼠标侧键（避免打断 /follow），鼠标视角/滚轮由原生同步继续转发
        game_active = enabled and not follow_mode and fg in targets and len(targets) >= 2
        if not game_active:
            if self._sent_side:
                self._release_side_buttons(None, "焦点不在已勾选的游戏窗口")
            return
        # 校准接管期间照常转发鼠标侧键（通常绑定技能）与同步主号鼠标视角/滚轮
        dests = [h for h in targets if h != fg and user32.IsWindow(h)]

        if msg in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            if not sync_side:
                return
            xbutton_id = (ms.mouseData >> 16) & 0xFFFF
            if xbutton_id not in (1, 2):
                return
            is_up = (msg == WM_XBUTTONUP)
            if fg in self._sent_side:
                self._release_side_buttons(fg, "切换了前台窗口")
            if is_up:
                with self.lock:
                    for h in list(self._sent_side.keys()):
                        if xbutton_id in self._sent_side.get(h, set()):
                            self._sent_side[h].discard(xbutton_id)
                            if not self._sent_side[h]:
                                self._sent_side.pop(h, None)
                            if user32.IsWindow(h):
                                self._post_xbutton(h, ms.pt.x, ms.pt.y, xbutton_id, True)
            else:
                if not dests:
                    return
                with self.lock:
                    for h in dests:
                        self._sent_side.setdefault(h, set()).add(xbutton_id)
                for h in dests:
                    self._post_xbutton(h, ms.pt.x, ms.pt.y, xbutton_id, False)
            if self.verbose:
                pids = ",".join(str(window_pid(h)) for h in (self._sent_side.keys() if is_up else dests))
                self.log("同步鼠标侧键 %d %s → PID %s" % (xbutton_id, "抬起" if is_up else "按下", pids))

    def _post_xbutton(self, hwnd, screen_x, screen_y, xbutton_id, is_up):
        pt = wintypes.POINT(screen_x, screen_y)
        user32.ScreenToClient(hwnd, ctypes.byref(pt))
        lparam = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        if is_up:
            wparam = (xbutton_id & 0xFFFF) << 16
            msg = WM_XBUTTONUP
        else:
            flag = MK_XBUTTON1 if xbutton_id == 1 else MK_XBUTTON2
            wparam = ((xbutton_id & 0xFFFF) << 16) | flag
            msg = WM_XBUTTONDOWN
        user32.PostMessageW(hwnd, msg, wparam, lparam)

    def _release_side_buttons(self, hwnd=None, reason=""):
        with self.lock:
            if hwnd is None:
                snapshot = self._sent_side
                self._sent_side = {}
            else:
                keys = self._sent_side.pop(hwnd, None)
                snapshot = {hwnd: keys} if keys else {}
        count = 0
        for h, xids in snapshot.items():
            if not user32.IsWindow(h):
                continue
            for xid in xids:
                self._post_xbutton(h, 0, 0, xid, True)
                count += 1
        if count and reason:
            self.log("%s：已释放 %d 个鼠标侧键" % (reason, count))

    # ---------- 原生鼠标同步：工作线程 ----------
    def _sync_worker_loop(self):
        try:
            while self._running:
                try:
                    self._sync_tick()
                except Exception as e:
                    self.log("鼠标同步异常：%s\n%s" % (e, traceback.format_exc()))
                    try:
                        self._restore_all_clients()
                    except Exception:
                        pass
                time.sleep(0.003)
        finally:
            self._restore_all_clients()

    def _sync_tick(self):
        # 看门狗：Raw Input 监听线程若意外退出则自动重启，避免鼠标同步静默失效
        if self._running and (self._raw_thread is None or not self._raw_thread.is_alive()):
            self.log("Raw Input 监听线程未运行，正在重启")
            self._start_raw_listener()
        fg = user32.GetForegroundWindow()
        if fg != self._last_fg:
            if self._last_fg is not None:
                release_cursor_clip()  # 焦点切换时顺手清掉可能残留的鼠标裁剪
            self._last_fg = fg
            self._fg_rbutton_down = False
            with self.lock:
                self._raw_events.clear()
        with self.lock:
            # 跟随模式期间鼠标视角/滚轮同步保持开启（只暂停键盘与侧键转发）
            enabled = self.enabled and self.sync_mouse
            targets = list(self.targets)
            if fg in targets:
                self._last_ffxiv_fg = fg  # 记录最近前台的 FF14 窗口，供界面手动触发场地宏识别主号
            raws = list(self._raw_events)
            if raws:
                self._raw_events.clear()
        active = enabled and fg in targets and len(targets) >= 2
        if self._was_active and not active:
            release_cursor_clip()  # 离开游戏/停止同步时顺手释放可能残留的鼠标限制
        self._was_active = active
        if not active:
            if self._clients:
                self._restore_all_clients()
            self._fg_rbutton_down = False
            return

        # 只为后台窗口注入（前台完全不注入，鼠标由外部 Raw Input 捕获）
        desired = {}
        for h in targets:
            if h != fg and user32.IsWindow(h):
                desired[h] = "feed"

        # 移除不再需要的客户端（被取消勾选、关闭或变成前台）
        for h in list(self._clients.keys()):
            if h not in desired:
                self._remove_client(h)
                self._inject_delay_until.pop(h, None)
        for h in list(self._inject_delay_until.keys()):
            if h not in desired:
                self._inject_delay_until.pop(h, None)

        # 注入缺少的后台客户端（失败后退避 2 秒重试）
        now = time.perf_counter()
        for h in desired:
            if h in self._clients:
                continue
            if self._inject_fail_until.get(h, 0.0) > now:
                continue
            due = self._inject_delay_until.get(h)
            if due is None:
                # 刚切换前台时，先让刚变成后台的游戏处理失焦并释放 DirectInput 独占鼠标，
                # 稍后再注入伪造前台/伪 Acquire 补丁，避免光标被独占冻结。
                self._inject_delay_until[h] = now + 0.30
                continue
            if now < due:
                continue
            try:
                vt = discover_dinput_vtables()
                c = InjectedClient(h, window_pid(h), vt)
                self._clients[h] = c
                c.set_role("feed")
                self._inject_fail_until.pop(h, None)
                self._inject_delay_until.pop(h, None)
                patch_txt = "，".join("%s %d 项" % it for it in getattr(c, "iat_summary", [])) or "无"
                self.log("原生鼠标同步：已注入后台窗口 PID %d（IAT 补丁：%s）" % (c.pid, patch_txt))
                diag_log("注入后台窗口 PID %d：IAT 补丁 %s；前台=%s" % (
                    c.pid, patch_txt, describe_hwnd(fg)))
            except Exception as e:
                self._inject_fail_until[h] = now + 2.0
                self._inject_delay_until.pop(h, None)
                self.log("鼠标视角同步注入失败（窗口 PID %d）：%s" % (window_pid(h), e))

        # 校准接管期间仍同步主号鼠标视角/滚轮与鼠标侧键（与方向键闭环同时工作，先实测是否冲突）
        feeds = [c for c in self._clients.values() if c.role == "feed"]
        if raws:
            self._consume_raw(raws, feeds)
        # 把队列中的事件按游戏轮询节奏喂给后台
        for c in feeds:
            self._feed_client(c)

    @staticmethod
    def _flush_pending_axes(feeds):
        for c in feeds:
            if c.pending_dx:
                c.queue.append((0, c.pending_dx & 0xFFFFFFFF, None, None))
                c.pending_dx = 0
            if c.pending_dy:
                c.queue.append((4, c.pending_dy & 0xFFFFFFFF, None, None))
                c.pending_dy = 0

    def _consume_raw(self, raws, feeds):
        """把外部 Raw Input 捕获到的鼠标事件转换为后台要喂的 DirectInput 事件。"""
        for us_flags, dx, dy, wheel, bflags in raws:
            # 右键按下
            if bflags & 0x0004:
                if not self._fg_rbutton_down:
                    self._fg_rbutton_down = True
                    for c in feeds:
                        c.queue.append((13, 0x80, "rbuttondown", None))
                        c.rbutton_sent = True
            # 相对位移（仅右键按住时用于转镜头）
            if self._fg_rbutton_down and (dx or dy) and not (us_flags & 0x01):
                for c in feeds:
                    c.pending_dx += dx
                    c.pending_dy += dy
            # 滚轮
            if (bflags & 0x0400) and wheel:
                for c in feeds:
                    c.queue.append((8, wheel & 0xFFFFFFFF, "wheel", None))
            # 右键抬起：先把还没发出的位移放进队列，再发抬起事件
            if bflags & 0x0008:
                if self._fg_rbutton_down:
                    self._fg_rbutton_down = False
                    self._flush_pending_axes(feeds)
                    for c in feeds:
                        c.queue.append((13, 0x00, None, "rbuttonup"))
                        c.rbutton_sent = False

    def _remove_client(self, hwnd, release_msg=True):
        c = self._clients.pop(hwnd, None)
        if c is None:
            return
        if release_msg and c.rbutton_sent:
            self._release_client_rbutton(c)
        try:
            c.restore()
        except Exception:
            pass
        if self.verbose:
            self.log("原生鼠标同步：已恢复窗口 PID %d 的 DirectInput" % c.pid)

    def _restore_all_clients(self):
        for h in list(self._clients.keys()):
            self._remove_client(h, release_msg=True)
        self._fg_rbutton_down = False
        self._inject_fail_until.clear()
        self._inject_delay_until.clear()

    # ---------- 鼠标异常看门狗（检测光标被钉死/抖动/裁剪并抓取诊断快照） ----------
    def _diag_dump(self, reason):
        try:
            lines = ["---- 诊断快照：%s ----" % reason]
            fg = user32.GetForegroundWindow()
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            clip = get_clip_rect()
            with self.lock:
                enabled = self.enabled
                sync_mouse = self.sync_mouse
                sync_side = self.sync_side
                follow_mode = self.follow_mode
                targets = list(self.targets)
            lines.append("前台窗口: %s" % describe_hwnd(fg))
            lines.append("前台抓取窗口: %s" % describe_hwnd(get_fg_capture_hwnd()))
            lines.append("光标位置: (%d,%d)  光标可见: %s  裁剪区: %s  工作区: %s  虚拟屏幕: %s" % (
                pt.x, pt.y, cursor_showing(), clip, get_work_area(), get_virtual_screen_rect()))
            lines.append("引擎状态: 同步=%s 跟随模式=%s 鼠标视角同步=%s 侧键同步=%s 键盘钩子=%s 鼠标钩子=%s Raw监听=%s" % (
                enabled, follow_mode, sync_mouse, sync_side,
                bool(self._hhook), bool(self._mouse_hhook),
                bool(self._raw_thread and self._raw_thread.is_alive())))
            lines.append("目标窗口: %s" % ("; ".join(describe_hwnd(h) for h in targets) if targets else "无"))
            try:
                clients = list(self._clients.items())
            except Exception:
                clients = []
            if clients:
                for h, c in clients:
                    lines.append("注入客户端: hwnd=0x%X pid=%d 角色=%s 已发右键=%s 补丁=%s" % (
                        c.hwnd, c.pid, c.role, c.rbutton_sent, getattr(c, "iat_summary", [])))
            else:
                lines.append("注入客户端: 无")
            for h, pid, title in enumerate_ffxiv_windows():
                rc = wintypes.RECT()
                user32.GetWindowRect(h, ctypes.byref(rc))
                lines.append("FF14窗口: 0x%X pid=%d rect=(%d,%d,%d,%d) title=%s" % (
                    h, pid, rc.left, rc.top, rc.right, rc.bottom, title))
            for line in lines:
                diag_log(line)
        except Exception as e:
            diag_log("诊断快照异常：%s" % e)

    def _watchdog_loop(self):
        """每 ~15ms 采样光标/裁剪区/Raw 位移；发现钉子或抖动时写 keysync_diag.log 并自动解除裁剪。"""
        samples = collections.deque(maxlen=80)
        last_clip = None
        clip_bad_since = 0.0
        last_clip_heal = 0.0
        last_clip_log = 0.0
        jitter_episode = False
        last_jitter_log = 0.0
        while self._running:
            time.sleep(0.015)
            try:
                if not self._running:
                    break
                pt = wintypes.POINT()
                if not user32.GetCursorPos(ctypes.byref(pt)):
                    continue
                now = time.perf_counter()
                with self.lock:
                    raw_px = self._raw_move_px
                    raw_dx = self._raw_dx
                    raw_dy = self._raw_dy
                samples.append((now, pt.x, pt.y, raw_px, raw_dx, raw_dy))
                while samples and now - samples[0][0] > WATCHDOG_WINDOW_SEC:
                    samples.popleft()
                clip = get_clip_rect()
                work = get_work_area()
                confined = clip_confined(clip, work)
                if clip != last_clip:
                    if confined:
                        clip_bad_since = now
                        last_clip_log = now
                        last_clip_heal = 0.0
                        diag_log("检测到系统鼠标裁剪区异常：clip=%s 工作区=%s 虚拟屏幕=%s" % (
                            clip, work, get_virtual_screen_rect()))
                        self._diag_dump("检测到鼠标裁剪区异常")
                        self.log("异常检测：鼠标被限制在区域 %s 内，正在尝试自动解除" % (clip,))
                    elif last_clip is not None:
                        diag_log("鼠标裁剪区已变化/恢复：clip=%s" % (clip,))
                        if clip_bad_since:
                            self.log("异常检测：鼠标窗口限制已解除")
                        clip_bad_since = 0.0
                    last_clip = clip
                if confined:
                    if not clip_bad_since:
                        clip_bad_since = now
                    # 裁剪区持续异常超过 0.15s 就自动调用 ClipCursor(NULL) 解除，并记录结果
                    if now - clip_bad_since >= 0.15 and now - last_clip_heal >= 0.5:
                        last_clip_heal = now
                        release_cursor_clip()
                        time.sleep(0.02)
                        after = get_clip_rect()
                        diag_log("已尝试解除鼠标裁剪：之前=%s 之后=%s 前台=%s 抓取窗口=%s" % (
                            clip, after, describe_hwnd(user32.GetForegroundWindow()),
                            describe_hwnd(get_fg_capture_hwnd())))
                        if after != clip:
                            self.log("异常检测：已自动解除鼠标窗口限制")
                        elif now - last_clip_log >= 3.0:
                            last_clip_log = now
                            diag_log("鼠标裁剪仍存在：clip=%s" % (after,))
                else:
                    clip_bad_since = 0.0

                # 光标抖动/钉死检测：用户确实在朝某方向移动鼠标（Raw 净位移足够大），
                # 但光标几乎不动或来回抖。高 DPI 鼠标手部微颤、光标贴屏幕边缘被夹紧时
                # Raw 绝对位移也会累积，但方向抵消或属正常夹紧，由 analyze_cursor_samples 排除。
                # 仅在同步开启且未按住左右键（游戏内拖动镜头会正常隐藏/锁定光标）时检测，避免把正常鼠标视角当成钉死。
                try:
                    rbutton_down = bool(user32.GetAsyncKeyState(0x02) & 0x8000)
                except Exception:
                    rbutton_down = False
                try:
                    lbutton_down = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
                except Exception:
                    lbutton_down = False
                if not self.enabled or rbutton_down or lbutton_down:
                    samples.clear()
                    jitter_episode = False
                elif len(samples) >= 8:
                    kind, st = analyze_cursor_samples(samples)
                    if st is not None:
                        if kind and not jitter_episode and now - last_jitter_log >= 1.5:
                            jitter_episode = True
                            last_jitter_log = now
                            label = "光标钉死" if kind == "stuck" else "光标抖动"
                            diag_log("检测到%s迹象：Raw位移=%d(净=%.0f) 光标净位移=%.1f 路径=%.1f 反向=%d 采样时长=%.2fs cursor=(%d,%d) 光标可见=%s clip=%s" % (
                                label, st["raw_delta"], st["raw_net"], st["net"], st["path"],
                                st["reversals"], st["span"], st["x"], st["y"],
                                st.get("cursor_showing"), clip))
                            self._diag_dump("疑似%s" % label)
                            self.log("异常检测：检测到%s，正在自动恢复（停止同步并还原后台进程；如仍无法移动鼠标请按 Ctrl+Alt+Del）" % label)
                            self._recover_from_cursor_lock()
                        elif not kind and (
                                st["at_edge"] or st["raw_net"] < WATCHDOG_MIN_RAW_NET * 0.5
                                or st["net"] > 12):
                            jitter_episode = False
            except Exception as e:
                diag_log("看门狗异常：%s" % e)

    def _recover_from_cursor_lock(self):
        """看门狗确认光标被锁定/抖动时自动恢复：停止同步、还原后台注入并尝试让外部窗口释放鼠标。"""
        try:
            with self.lock:
                targets = list(self.targets)
            self.set_enabled(False)
            fg = user32.GetForegroundWindow()
            for h in targets:
                if h != fg:
                    release_window_mouse(h)
            release_cursor_clip()
            self.events.put(("sync_auto_stopped",))
            diag_log("已执行光标锁定自动恢复：停止同步并还原后台注入")
        except Exception as e:
            diag_log("光标锁定自动恢复异常：%s" % e)

    def _release_client_rbutton(self, c):
        """结束该后台窗口上可能残留的右键拖动（发抬起消息 + 喂抬起事件）。"""
        try:
            if user32.IsWindow(c.hwnd):
                c.write_header(enabled=1, valid=1, ofs=13, data=0, capture=0)
                t0 = time.perf_counter()
                while time.perf_counter() - t0 < 0.15:
                    v = c.read_valid()
                    if v is None or v == 0:
                        break
                    time.sleep(0.002)
            if user32.IsWindow(c.hwnd):
                self._post_rbutton_msg(c.hwnd, up=True)
        except Exception:
            pass
        c.rbutton_sent = False
        c.queue.clear()
        c.inflight = None
        c.pending_dx = 0
        c.pending_dy = 0

    # ---------- 外部 Raw Input 鼠标捕获（自己的隐藏窗口，不注入游戏） ----------
    def _start_raw_listener(self):
        th = self._raw_thread
        if th is not None and th.is_alive():
            return
        self._raw_ready.clear()
        self._raw_thread = threading.Thread(target=self._raw_loop, name="keysync-raw-mouse", daemon=True)
        self._raw_thread.start()
        self._raw_ready.wait(1.0)

    def _stop_raw_listener(self):
        th = self._raw_thread
        if th is not None and th.is_alive():
            hwnd = self._raw_hwnd
            if hwnd:
                try:
                    user32.PostMessageW(hwnd, WM_QUIT, 0, 0)
                except Exception:
                    pass
            th.join(0.5)
        self._raw_thread = None
        self._raw_hwnd = None
        self._raw_wp = None

    def _raw_loop(self):
        try:
            hinst = kernel32.GetModuleHandleW(None)
            self._raw_wp = WNDPROC(self._raw_wndproc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._raw_wp
            wc.hInstance = hinst
            wc.lpszClassName = "FFXIVKeysyncRawMouse"
            atom = user32.RegisterClassExW(ctypes.byref(wc))
            if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                self.log("Raw Input 窗口类注册失败（错误码 %d）" % ctypes.get_last_error())
            hwnd = user32.CreateWindowExW(0, "FFXIVKeysyncRawMouse", "keysync-raw", 0,
                                          0, 0, 0, 0, HWND_MESSAGE, None, hinst, None)
            if not hwnd:
                self.log("Raw Input 隐藏窗口创建失败（错误码 %d）" % ctypes.get_last_error())
                return
            self._raw_hwnd = hwnd
            rid = RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK, hwnd)  # 通用桌面 / 鼠标
            ok = user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE))
            if not ok:
                self.log("Raw Input 鼠标注册失败（错误码 %d）" % ctypes.get_last_error())
            self._raw_ready.set()
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            self.log("Raw Input 监听异常：%s" % e)
        finally:
            if self._running:
                self.log("Raw Input 监听线程意外退出")
            self._raw_ready.set()
            self._raw_hwnd = None

    def _raw_wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                buf = (ctypes.c_ubyte * 48)()
                size = wintypes.UINT(48)
                n = user32.GetRawInputData(lparam, RID_INPUT, buf, ctypes.byref(size), 24)
                if n == 48:
                    raw = bytes(buf)
                    if struct.unpack_from("<I", raw, 0)[0] == 0:  # RIM_TYPEMOUSE
                        us_flags = struct.unpack_from("<H", raw, 24)[0]
                        bflags = struct.unpack_from("<H", raw, 28)[0]
                        bdata = struct.unpack_from("<h", raw, 30)[0]
                        dx, dy = struct.unpack_from("<ii", raw, 36)
                        if self._running:
                            with self.lock:
                                self._raw_move_px += abs(dx) + abs(dy)
                                self._raw_dx += dx
                                self._raw_dy += dy
                                if len(self._raw_events) < 4000:
                                    self._raw_events.append((us_flags, dx, dy, bdata, bflags))
            except Exception:
                pass
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _feed_client(self, c):
        if not user32.IsWindow(c.hwnd):
            return
        # 上一帧事件已被游戏消费后，再执行它的收尾动作/发下一条
        if c.inflight is not None:
            v = c.read_valid()
            if v is None or v != 0:
                return
            item = c.inflight
            c.inflight = None
            if item[3] == "rbuttonup":
                self._post_rbutton_msg(c.hwnd, up=True)
        if c.queue:
            item = c.queue.popleft()
        else:
            # 队列空时发累积的鼠标位移（拖动镜头期间）
            if not self._fg_rbutton_down:
                c.pending_dx = 0
                c.pending_dy = 0
                return
            if c.pending_dx:
                val = c.pending_dx
                c.pending_dx = 0
                item = (0, val & 0xFFFFFFFF, None, None)
            elif c.pending_dy:
                val = c.pending_dy
                c.pending_dy = 0
                item = (4, val & 0xFFFFFFFF, None, None)
            else:
                return
        ofs, data, pre, post = item
        if pre == "rbuttondown":
            self._post_rbutton_msg(c.hwnd, up=False)
        elif pre == "wheel":
            self._post_wheel_msg(c.hwnd, data)
        try:
            c.write_header(enabled=1, valid=1, ofs=ofs, data=data, capture=0)
            c._write_fail_logged = False
        except Exception as e:
            if not getattr(c, "_write_fail_logged", False):
                c._write_fail_logged = True
                self.log("鼠标同步写入后台事件失败（PID %d）：%s" % (c.pid, e))
            c.queue.clear()
            c.inflight = None
            c.pending_dx = 0
            c.pending_dy = 0
            return
        c.inflight = item

    def _post_rbutton_msg(self, hwnd, up):
        rc = wintypes.RECT()
        if user32.GetClientRect(hwnd, ctypes.byref(rc)):
            cx, cy = (rc.right - rc.left) // 2, (rc.bottom - rc.top) // 2
            lparam = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
        else:
            lparam = 0
        if up:
            user32.PostMessageW(hwnd, WM_RBUTTONUP, 0, lparam)
        else:
            user32.PostMessageW(hwnd, WM_RBUTTONDOWN, MK_RBUTTON, lparam)

    def _post_wheel_msg(self, hwnd, data):
        rc = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            sx, sy = (rc.left + rc.right) // 2, (rc.top + rc.bottom) // 2
            lparam = ((sy & 0xFFFF) << 16) | (sx & 0xFFFF)
        else:
            lparam = 0
        wparam = ((data & 0xFFFF) << 16)
        user32.PostMessageW(hwnd, WM_MOUSEWHEEL, wparam, lparam)

    # ---------- 测试按键 ----------
    def test_key(self):
        vk, scan, ext, sys_key = 0x70, 0x3B, False, False  # F1
        with self.lock:
            targets = [h for h in self.targets if user32.IsWindow(h)]
        if not targets:
            self.log("没有勾选任何 FF14 窗口，无法测试")
            return
        self.log("发送测试键 F1 → %d 个窗口" % len(targets))
        for h in targets:
            post_key_message(h, vk, scan, ext, sys_key, False)
            time.sleep(0.02)
            post_key_message(h, vk, scan, ext, sys_key, True)


# -------------------- 图形界面 --------------------
_log_fp = None
_mutex_handle = None


# -------------------- 界面主题、通用组件与使用说明 --------------------
UI_BG = "#eef2f7"
UI_CARD = "#ffffff"
UI_BORDER = "#dfe6ee"
UI_TEXT = "#14213d"
UI_MUTED = "#64748b"
UI_FAINT = "#94a3b8"
UI_PRIMARY = "#1d4ed8"
UI_PRIMARY_DARK = "#1e40af"
UI_PRIMARY_SOFT = "#e8efff"
UI_FOLLOW = "#6d28d9"          # 跟随模式独立状态色（紫）
UI_FOLLOW_DARK = "#5b21b6"
UI_FOLLOW_SOFT = "#f1ecff"
UI_TIP_BG = "#eef4ff"
UI_TIP_BORDER = "#c7d7fe"
UI_SUCCESS = "#0f8a5f"
UI_SUCCESS_SOFT = "#e3f6ee"
UI_WARN = "#b45309"
UI_WARN_SOFT = "#fef3c7"
UI_DANGER = "#c0392b"
UI_FONT = "Microsoft YaHei UI"
UI_MONO = "Consolas"


# -------------------- 坐标读取（外部只读内存，不写游戏内存） --------------------
# 特征码与偏移基于 FFXIVClientStructs main，已用当前国服 ffxiv_dx11.exe 实测唯一命中。
# 游戏更新后若命中数异常，程序会提示并回退为纯镜像同步，不会尝试写入或猜测地址。
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400

SIG_CHARACTER_MANAGER = "8B D0 48 8D 0D ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 85 C0 0F 84 ?? ?? ?? ?? 48 8B D0"
SIG_GAME_MAIN = "48 8D 0D ?? ?? ?? ?? 0F 28 F2 48 89 44 24 ??"
SIG_CONTROL = "4C 8D 35 ?? ?? ?? ?? 48 8B 09"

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
        _h1, self.character_manager = self.resolve(SIG_CHARACTER_MANAGER, 2)
        _h2, self.game_main = self.resolve(SIG_GAME_MAIN, 0)
        _h3, self.control = self.resolve(SIG_CONTROL, 0)
        territory = self.u32(self.game_main + OFF_GAME_MAIN_TERRITORY)
        if not (0 < territory < 100000):
            raise RuntimeError("地图 ID 校验失败（读到 %d）" % territory)
        self._ready = True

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
            "dir_h": dir_h,
            "camera": bool(cam),
            "territory": territory,
            "map_id": map_id,
            "loaded": load_state == 2,
        }


class AutoCalibrator:
    """自动校准：读取主号与跟随者坐标，偏差超阈值时短暂接管跟随者走位纠偏。"""

    def __init__(self, engine):
        self.engine = engine
        self._thread = None
        self._stop = threading.Event()
        self._memory = {}   # pid -> FF14Memory
        self._states = {}   # hwnd -> 状态字典
        self._trail = collections.deque(maxlen=400)  # 主号轨迹 (t, x, z)
        self._last_trail = 0.0
        self._last_msg = 0.0
        self._last_msg_text = ""
        self._last_fail = 0.0
        self._last_fail_text = ""
        self._last_fg = None       # 上一轮前台窗口，用于切换主号时重置校准状态
        self._fail_until = {}      # pid -> 连接/读取失败后的下次重试时间
        self._fail_reason = {}     # pid -> 最近一次失败原因
        self._blocked = set()      # 已释放的窗口（禁止再向其发送校准按键）
        self._grace_until = 0.0    # 切换主号后的稳定期截止时间
        self._main_pos = None      # 主号上一帧坐标（判断主号是否在移动）
        self._main_move_t = 0.0
        self._main_stationary = False

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="keysync-calibrator", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        th = self._thread
        if th is not None:
            th.join(1.5)
        self._thread = None
        self.disengage_all("")
        for mem in list(self._memory.values()):
            try:
                mem.close()
            except Exception:
                pass
        self._memory.clear()
        self._states.clear()
        self._fail_until.clear()
        self._fail_reason.clear()
        self._blocked.clear()
        self._last_fg = None

    # ---------- 主循环 ----------
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                self._log_throttle("自动校准异常：%s" % e)
            self._stop.wait(CALIB_TICK)

    def _tick(self):
        eng = self.engine
        with eng.lock:
            enabled = bool(eng.enabled and eng.calib_enabled)
            targets = [h for h in eng.targets if user32.IsWindow(h)]
            strategy = eng.calib_strategy
            limit = eng.calib_deviation
            follow = eng.follow_mode
        self._blocked.clear()
        fg = user32.GetForegroundWindow()
        if fg != self._last_fg:
            prev_fg = self._last_fg
            self._last_fg = fg
            switched_main = prev_fg is not None and prev_fg in targets and fg in targets
            self.disengage_all("")
            self._main_pos = None
            self._main_move_t = 0.0
            self._main_stationary = False
            if switched_main:
                self._grace_until = time.perf_counter() + CALIB_SWITCH_GRACE
                self._log("自动校准：主号切换为 PID %d，已重置校准状态" % window_pid(fg), force=True)
        if not enabled or follow or fg not in targets or len(targets) < 2:
            self.disengage_all("条件不满足")
            self._set_status("")
            return
        main = self._snapshot(fg)
        if not main or not main.get("ok") or not main.get("loaded") or not main.get("camera"):
            self.disengage_all("读取主号坐标失败")
            self._set_status("自动校准不可用：无法读取游戏内存或镜头未就绪（请以管理员身份运行；游戏更新后特征码可能失效）")
            return
        now = time.perf_counter()
        self._update_main_motion(main, now)
        if now < self._grace_until:
            self._set_status("")
            return
        self._record_trail(main)
        status = ""
        for h in targets:
            if h == fg:
                continue
            if user32.IsIconic(h):
                self._disengage(h, "跟随者窗口已最小化")
                continue
            snap = self._snapshot(h)
            if not snap or not snap.get("ok"):
                self._disengage(h, "读取跟随者坐标失败")
                continue
            if not snap.get("camera"):
                self._disengage(h, "跟随者镜头未就绪")
                continue
            if not snap.get("loaded") or snap["territory"] != main["territory"]:
                self._disengage(h, "不在同一地图")
                continue
            dist = math.hypot(snap["pos"][0] - main["pos"][0],
                              snap["pos"][2] - main["pos"][2])
            st = self._state(h)
            resume_dist = max(1.2, limit * 0.4)
            if not st["engaged"]:
                if dist <= limit:
                    if dist <= resume_dist:
                        st["cooldown"] = 0.0
                    continue
                if now < st["cooldown"]:
                    continue
                self._engage(h)
            elif dist <= resume_dist:
                self._disengage(h, "已回到阈值内")
                continue
            target = (main["pos"][0], main["pos"][2])
            if strategy == "hybrid" and dist > 10.0:
                wp = self._waypoint(snap["pos"])
                if wp is not None:
                    target = wp
            self._correct(h, snap, target, now)
            status = "自动校准中：跟随者偏差 %.1f 码" % dist
        self._set_status(status)

    def _update_main_motion(self, main, now):
        """记录主号是否在移动，用于区分“跟着主号跑”和“主号站定时原地打转”。"""
        p = (main["pos"][0], main["pos"][2])
        if self._main_pos is None or math.hypot(
                p[0] - self._main_pos[0], p[1] - self._main_pos[1]) > 0.2:
            self._main_pos = p
            self._main_move_t = now
        self._main_stationary = (now - self._main_move_t) > 0.8

    def _record_trail(self, main):
        now = time.perf_counter()
        if now - self._last_trail < CALIB_TRAIL_GAP:
            return
        self._last_trail = now
        p = main["pos"]
        if self._trail:
            _t, lx, lz = self._trail[-1]
            if abs(p[0] - lx) + abs(p[2] - lz) < 0.05:
                return
        self._trail.append((now, p[0], p[2]))
        while self._trail and now - self._trail[0][0] > CALIB_TRAIL_MAX_AGE:
            self._trail.popleft()

    # ---------- 纠偏动作 ----------
    def _correct(self, hwnd, snap, target, now):
        st = self._state(hwnd)
        if now < st["cooldown"]:
            self._stop_motion(hwnd, st)
            self._disengage(hwnd, "")
            return
        x, z = snap["pos"][0], snap["pos"][2]
        dx, dz = target[0] - x, target[1] - z
        remain = math.hypot(dx, dz)
        if remain <= CALIB_STOP_DIST:
            self._stop_motion(hwnd, st)
            return
        # 主号站定时，若持续无法靠近目标（被挡、原地打转、视角被外部输入干扰），中止接管避免无限“左右看”
        last_target = st.get("last_target")
        if last_target is None or math.hypot(target[0] - last_target[0],
                                             target[1] - last_target[1]) > 0.5:
            st["last_target"] = (target[0], target[1])
            st["best_dist"] = remain
            st["best_dist_t"] = now
        elif remain < st["best_dist"] - 0.25:
            st["best_dist"] = remain
            st["best_dist_t"] = now
        if self._main_stationary and now - st["best_dist_t"] > 2.5:
            self._stop_motion(hwnd, st)
            st["cooldown"] = now + 4.0
            self._disengage(hwnd, "")
            self._log("自动校准：长时间无法靠近目标（可能被地形或其他输入干扰），已归还控制并暂停自动走位 4 秒；请手动挪一下或稍等",
                      force=True)
            return
        desired = math.atan2(-dx, -dz)  # 实测：W 位移方向 = (-sin(DirH), -cos(DirH))
        err = _wrap_pi(desired - snap["dir_h"])

        # 方向键转向使用滞回阈值，并允许在按住 W 行走时同时微调方向（边走边转）
        cur_turn = st["turn_key"]
        if cur_turn:
            need = 0 if abs(err) <= CALIB_TURN_STOP else (VK_LEFT if err > 0 else VK_RIGHT)
        else:
            need = (VK_LEFT if err > 0 else VK_RIGHT) if abs(err) > CALIB_TURN_START else 0
        if need != cur_turn:
            if cur_turn:
                self._key(hwnd, cur_turn, False)
            if need:
                self._key(hwnd, need, True)
            st["turn_key"] = need

        # 只有大角度偏差才停下原地转；小偏差保持 W 连续按住，避免“走一下停一下”
        if st["w"]:
            want_walk = abs(err) <= CALIB_TURN_PIVOT
        else:
            want_walk = abs(err) <= CALIB_TURN_WALK_ON
        if want_walk and not st["w"]:
            self._key(hwnd, VK_W, True)
            st["w"] = True
            st["progress_t"] = now
            st["progress_pos"] = (x, z)
        elif not want_walk and st["w"]:
            self._stop_walk(hwnd, st)

        if st["w"] and now - st["progress_t"] >= 1.0:
            if math.hypot(x - st["progress_pos"][0], z - st["progress_pos"][1]) < 0.30:
                self._stop_motion(hwnd, st)
                st["cooldown"] = now + 4.0
                # 先归还控制（恢复键盘镜像），冷却结束后再由偏差重新触发接管
                self._disengage(hwnd, "")
                self._log("自动校准：跟随者被地形挡住，已归还控制并暂停自动走位 4 秒；请手动挪一下或稍等",
                          force=True)
            else:
                st["progress_t"] = now
                st["progress_pos"] = (x, z)

    def _stop_turn(self, hwnd, st):
        vk = st.get("turn_key")
        if vk:
            self._key(hwnd, vk, False)
            st["turn_key"] = 0

    def _stop_motion(self, hwnd, st):
        self._stop_walk(hwnd, st)
        self._stop_turn(hwnd, st)

    def _stop_walk(self, hwnd, st):
        if st["w"]:
            self._key(hwnd, VK_W, False)
            st["w"] = False

    def _key(self, hwnd, vk, down):
        if down and hwnd in self._blocked:
            return
        if not user32.IsWindow(hwnd):
            return
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        ext = vk in (VK_LEFT, VK_RIGHT, 0x26, 0x28)
        try:
            post_key_message(hwnd, vk, scan, ext, False, not down)
        except Exception:
            pass

    # ---------- 接管/归还 ----------
    def _engage(self, hwnd):
        st = self._state(hwnd)
        if st["engaged"]:
            return
        st["engaged"] = True
        st["best_dist"] = None
        st["best_dist_t"] = time.perf_counter()
        st["last_target"] = None
        self.engine.begin_calibration(hwnd)
        self._log("自动校准：跟随者偏差超出阈值，开始短暂接管走位", force=True)

    def _disengage(self, hwnd, reason=""):
        st = self._state(hwnd)
        if not st["engaged"]:
            return
        self._stop_motion(hwnd, st)
        st["engaged"] = False
        self.engine.end_calibration(hwnd)
        if reason:
            self._log("自动校准：已归还控制（%s）" % reason, force=True)

    def disengage_all(self, reason=""):
        for hwnd in list(self._states.keys()):
            try:
                self._disengage(hwnd, reason)
            except Exception:
                pass
        self._trail.clear()

    def release_window(self, hwnd, reason=""):
        """目标窗口被取消勾选或关闭时，立即释放校准按键并移除接管状态。"""
        self._blocked.add(hwnd)
        st = self._states.pop(hwnd, None)
        if st is None:
            self.engine.end_calibration(hwnd)
            return
        self._stop_motion(hwnd, st)
        was_engaged = st["engaged"]
        st["engaged"] = False
        self.engine.end_calibration(hwnd)
        if was_engaged and reason:
            self._log("自动校准：已归还控制（%s）" % reason, force=True)

    def _state(self, hwnd):
        st = self._states.get(hwnd)
        if st is None:
            st = {
                "engaged": False, "w": False, "turn_key": 0,
                "cooldown": 0.0, "progress_t": 0.0, "progress_pos": (0.0, 0.0),
                "best_dist": None, "best_dist_t": 0.0, "last_target": None,
            }
            self._states[hwnd] = st
        return st

    # ---------- 读取 ----------
    def _snapshot(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.snapshot()
        except Exception as e:
            self._log_fail("自动校准：读取坐标失败：%s" % e)
            try:
                mem.close()
            except Exception:
                pass
            pid = getattr(mem, "pid", None)
            if pid:
                self._memory.pop(pid, None)
                self._fail_until[pid] = time.perf_counter() + CALIB_READ_BACKOFF
                self._fail_reason[pid] = str(e)
            return None

    def _memory_for(self, hwnd):
        pid = window_pid(hwnd)
        if not pid:
            return None
        mem = self._memory.get(pid)
        if mem is not None:
            return mem
        now = time.perf_counter()
        until = self._fail_until.get(pid)
        if until is not None:
            if now < until:
                return None
            self._fail_until.pop(pid, None)
            self._fail_reason.pop(pid, None)
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            self._memory[pid] = mem
            self._fail_until.pop(pid, None)
            self._fail_reason.pop(pid, None)
            self.engine.log("自动校准：已连接游戏进程 PID %d（只读坐标，不写游戏内存）" % pid)
            return mem
        except Exception as e:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
            self._fail_until[pid] = time.perf_counter() + CALIB_CONNECT_BACKOFF
            self._fail_reason[pid] = str(e)
            self._log_fail("自动校准：连接 PID %d 失败：%s（%.0f 秒后重试）" % (
                pid, e, CALIB_CONNECT_BACKOFF))
            return None

    def _waypoint(self, pos):
        """沿主号最近走过的轨迹取一个前方航点，避免远距离直线撞墙。"""
        if len(self._trail) < 3:
            return None
        x, z = pos[0], pos[2]
        best_i, best_d = 0, 1e9
        for i, (_t, tx, tz) in enumerate(self._trail):
            d = math.hypot(tx - x, tz - z)
            if d < best_d:
                best_i, best_d = i, d
        for j in range(best_i, len(self._trail)):
            _t, tx, tz = self._trail[j]
            if math.hypot(tx - x, tz - z) >= 4.0:
                return (tx, tz)
        _t, tx, tz = self._trail[-1]
        return (tx, tz)

    # ---------- 输出 ----------
    def _set_status(self, text):
        try:
            if text == getattr(self.engine, "calib_status", None):
                return
            self.engine.calib_status = text
            self.engine.events.put(("calib", text))
        except Exception:
            pass

    def _log(self, msg, force=False):
        now = time.perf_counter()
        if not force and msg == self._last_msg_text and now - self._last_msg < 3.0:
            return
        self._last_msg = now
        self._last_msg_text = msg
        self.engine.log(msg)

    def _log_throttle(self, msg):
        self._log(msg, force=False)

    def _log_fail(self, msg):
        """失败日志：同一错误 15 秒内不重复刷屏。"""
        now = time.perf_counter()
        if msg == self._last_fail_text and now - self._last_fail < 15.0:
            return
        self._last_fail = now
        self._last_fail_text = msg
        self.engine.log(msg)


def guide_text():
    return """【基本用法】
1. 打开两个 FF14 客户端，程序会自动识别窗口并默认全部勾选。
2. 开始前先把两个窗口的镜头朝向手动对齐一次。
3. 点击“开始同步”（或按快捷键）后，点击你要操作的 FF14 窗口：最前面的窗口为主控，其余勾选窗口同步接收键盘、组合键、鼠标侧键、右键拖动镜头与滚轮缩放。
4. 运行日志同时写入程序目录 keysync.log；遇到问题可直接提供该文件。

【跟随模式】
1. 在主界面跟随模式引导条点击“复制跟随宏”，或打开“⚙ 键位设置 → 基础快捷键 → 跟随宏键”点击“复制宏”，得到三行模板：/micon 跟随 pet、/follow <2>、/follow <t>；粘贴到小号客户端新建的宏并拖到小号热键栏绑定一个快捷键（如 F12）；再回到“⚙ 键位设置 → 基础快捷键”，把“跟随宏键”录制为与游戏里该宏相同的按键（默认 F12；主号不要绑这个宏）。<1> 指向自己，/follow <2> 需按队伍中主号所在位次选择 <2>~<8>；/follow <t> 需小号先选中主号；跟随模式仍会进行多人测试、后续可能调整。
2. 同步开启且主号在前台时按“跟随模式”快捷键（主界面按钮显示同一快捷键），或点击主界面“跟随模式”按钮（未同步时点击会提示先开始同步）：程序暂停键盘与鼠标侧键转发（避免打断 /follow），但鼠标视角与滚轮继续同步；同时向后台小号发送一次跟随宏键。跟随模式的多人与不同队伍位次场景仍在测试中，引导中的 <2> 仅为举例，请按实际队伍位次选择。
3. 到达目的地后再按一次跟随模式快捷键恢复完整同步；小号会在收到移动/技能输入时自然停止跟随。
4. 跟随放行单键：空格（跳跃）固定继续同步；另有 5 个自定义槽位（可在“键位设置 → 跟随放行单键”中绑定疾跑等不打断跟随的技能键），支持单键或 Ctrl/Alt/Shift 组合键（例如 Ctrl+Space）。
5. 自动切回同步：主界面“同步选项”中的“跟随中按技能等按键自动切回同步”默认开启。跟随模式下按非白名单、非移动键的键盘按键（如技能/交互键）会自动退出跟随并恢复完全映射，同时补发当前按住的移动键/修饰键；移动键（默认 W/S/A/D，可在“键位设置 → 移动键”自定义）与纯修饰键不会触发自动切回，仍只由主号用于移动/组合键预备。

【自动校准（v2.1.2）】
1. 原理：程序以只读方式读取各客户端的内存（OpenProcess + ReadProcessMemory，不写入任何游戏内存），拿到角色坐标、镜头水平朝向与地图 ID；偏差超过阈值时，短暂接管跟随者的方向键与 W 键把它拉回，回到阈值内立刻交还。
2. 使用条件：同步已开启、两个客户端在同一地图且地图已加载、跟随模式未启动；坐骑/飞行/潜水/读图/过场时不建议依赖它（此时请在“同步选项 → 自动校准”里临时关闭）。
3. 主从判定：当前位于最前面的 FF14 窗口为主号，其余勾选窗口为跟随者；切换前台窗口时校准状态自动重置，不会反向拉扯旧主号。
4. 阈值与策略：“偏差阈值”默认 3 码（1.5～10 可调）；“距离策略”选“智能（远距沿轨迹）”时，距离较远会沿主号最近走过的轨迹取航点追赶，选“仅直线纠偏”则始终直线走向主号。
5. 接管期间：只暂停向该跟随者镜像移动/转向键（W/A/S/D 与方向键，避免与自动走位冲突），技能、跳跃、疾跑、修饰键和鼠标侧键仍照常镜像，鼠标视角/滚轮同步继续；程序单独发送方向键/W 控制走位。主号输入照旧镜像给其他跟随者。跟随者被地形挡住或长时间无法靠近目标时会归还控制并暂停走位 4 秒，并在日志提示，请手动挪一下。
6. 安全：需要管理员权限；游戏更新后特征码失效会明确提示并自动回退为纯镜像同步；关闭同步（含 F9）会立即释放所有校准按键。

【场地技能宏（v1.8.0）】
1. 原理：场地目标技能（如庇护所等需要选落点的技能）的落点由各客户端自己的光标世界坐标决定，无法靠输入镜像同步；因此改为“小号预设 /ac 宏 + 主号按槽位键时程序把同一按键转发给小号触发宏”，不读写游戏内存、不新增注入点。
2. 设置步骤：① 打开“⚙ 键位设置 → 场地技能宏”或主界面“同步选项 → 场地技能宏 → 设置”，最多配置 8 个槽位：官方技能名（如 庇护所/野战治疗阵/地星，不要填玩家昵称）、键位（支持单键或 Ctrl/Alt/Shift 组合键）、占位符（默认 <t>）、“透传主号”复选框；② 点击“复制宏”生成完整宏模板并复制到剪贴板（默认占位符 <t> 时为 /micon 技能名 + /ac "技能名" <t> + /ac "技能名" <1> 兜底；若选了 <attackN>/<2>~<8>，第二行换成所选占位符并保留 <1> 兜底行）；③ 在小号客户端新建宏粘贴该模板，拖到小号热键栏并绑定到与槽位相同的按键（主号按需绑定普通技能或留空）。
3. 占位符说明：<t> 最常用（选中目标放目标脚下，未选目标由 <1> 兜底放自己脚下）；<attack1>～<attack8> 需先给敌人打对应攻击标记，否则会报“指定的目标名不正确”；<2>～<8> 为队伍成员位次。
4. 透传主号：勾选=主号正常收到并执行该键，同时转发给小号；取消=拦截主号（主号不执行），仅转发小号。拦截仅在“同步开启且主号 FF14 在前台”时生效，关闭同步时该键完全按普通按键处理；失败提示每个槽位只提示一次，避免刷屏。
5. 与跟随模式：跟随中按透传场地宏键，若未加入“跟随放行单键”白名单，会沿用自动切回同步逻辑（退出跟随并恢复完全映射后转发）；若已加入放行白名单，则照常转发且不退出跟随。拦截键同样遵循白名单/自动切回规则，区别只是主号是否被拦截。
6. 手动测试：键位设置弹窗中每个槽位行内有“测试”按钮（需先开启同步并保存应用），通过程序向后台小号发送一次槽位键；结果见主界面日志。
7. 已知局限：忍者“缩地”等位移类技能的落点依赖各自客户端的位置/朝向，不保证两边落点精确一致；带身位/目标要求的技能需两边状态一致才能生效。

【鼠标视角 / 滚轮同步原理（高级）】
- 键盘、组合键、鼠标侧键：WH_KEYBOARD_LL / WH_MOUSE_LL 监听 + PostMessage 投递到后台窗口，不抢焦点。
- 鼠标视角 / 滚轮：程序用外部 Raw Input 在自己的隐藏窗口捕获前台物理鼠标，前台游戏零注入；仅对后台 FF14 进程注入 DirectInput GetDeviceData hook 转发鼠标事件，并为其 ffxiv_dx11.exe 与 dinput8.dll 打 IAT 补丁（GetForegroundWindow/GetActiveWindow 伪造前台；ClipCursor/SetCursorPos/SetCapture/ReleaseCapture 置空），防止后台游戏裁剪、移动或捕获真实鼠标。停止同步或退出程序时自动恢复。
- 需要管理员权限；无法获取时部分同步功能会失败，请使用“启动.cmd”或右键以管理员身份运行。

【鼠标异常与排查】
- 内置看门狗每 15ms 采样光标与鼠标裁剪区，发现异常会自动调用 ClipCursor(NULL) 解除，并把现场写入 keysync_diag.log。
- 复现“鼠标钉死/抖动”时可另外以管理员身份运行 鼠标卡死检测.py（加 --no-autofix 只记录不自动解除），日志写入 鼠标卡死检测.log。

【作者与协议】
作者：三音 & Trae AI & DeepSeek 大肥鱼 & 千问大小姐    开源协议：MIT License"""


def rounded_rect_points(x1, y1, x2, y2, r):
    r = max(0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def make_flat_button(parent, text, command, kind="secondary", font=None, padx=12, pady=5, **kw):
    styles = {
        "primary": (UI_PRIMARY, "#ffffff", UI_PRIMARY_DARK, UI_PRIMARY),
        "secondary": ("#f8fafc", UI_TEXT, "#e2e8f0", "#cbd5e1"),
        "ghost": (UI_CARD, UI_PRIMARY, "#eef2f7", UI_CARD),
    }
    bg, fg, active_bg, border = styles.get(kind, styles["secondary"])
    btn = tk.Button(
        parent, text=text, command=command, font=font or (UI_FONT, 10),
        bg=bg, fg=fg, activebackground=active_bg, activeforeground=fg,
        relief="flat", bd=0, highlightthickness=1 if kind == "secondary" else 0,
        highlightbackground=border, highlightcolor=border,
        padx=scale_px(padx), pady=scale_px(pady), cursor="hand2", takefocus=0, **kw
    )

    def on_enter(_e):
        try:
            btn.configure(bg=active_bg)
        except Exception:
            pass

    def on_leave(_e):
        try:
            btn.configure(bg=bg)
        except Exception:
            pass

    btn.bind("<Enter>", on_enter)
    btn.bind("<Leave>", on_leave)
    return btn


class Card(tk.Canvas):
    """圆角卡片容器：Canvas 画圆角背景，body 放实际内容并自动撑高。"""

    def __init__(self, parent, padx=16, pady=12, radius=14, bg=UI_CARD, border=UI_BORDER, parent_bg=UI_BG):
        super().__init__(parent, bg=parent_bg, highlightthickness=0, bd=0, height=scale_px(20))
        self._padx = scale_px(padx)
        self._pady = scale_px(pady)
        self._radius = scale_px(radius)
        padx, pady = self._padx, self._pady
        self._card_bg = bg
        self._border = border
        self.body = tk.Frame(self, bg=bg)
        self._win = self.create_window(padx, pady, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._sync_height)
        self.bind("<Configure>", self._on_resize)
        try:
            self.after_idle(lambda: self._apply_body_width())
        except Exception:
            pass

    def _apply_body_width(self, canvas_width=None):
        """强制内部 body 宽度跟随 Canvas 可视宽度，不让长文本按请求宽度横向撑出卡片。"""
        try:
            w = canvas_width if canvas_width is not None else self.winfo_width()
            if w > 1:
                self.itemconfigure(self._win, width=max(1, w - 2 * self._padx))
        except Exception:
            pass

    def _sync_height(self, _e=None):
        try:
            self._apply_body_width()
            h = self.body.winfo_reqheight() + 2 * self._pady
            if int(str(self.cget("height"))) != h:
                self.configure(height=h)
        except Exception:
            pass
        self._redraw()

    def _on_resize(self, e):
        self._apply_body_width(e.width)
        self._redraw()

    def _redraw(self):
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 12 or h < 12:
            return
        self.delete("card_bg")
        pts = rounded_rect_points(1, 1, w - 1, h - 1, self._radius)
        self.create_polygon(pts, smooth=True, splinesteps=12, fill=self._card_bg,
                            outline=self._border, width=1, tags="card_bg")
        self.tag_lower("card_bg")


class Pill(tk.Canvas):
    """胶囊徽章（圆角底色 + 文本）。"""

    def __init__(self, parent, bg=UI_CARD, font=(UI_FONT, 10, "bold"), height=26):
        height = scale_px(height)
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0, height=height, width=scale_px(60))
        self._font = tkfont.Font(family=font[0], size=font[1],
                                 weight=font[2] if len(font) > 2 else "normal")
        self._h = height

    def set(self, text, fg="#ffffff", fill=UI_FAINT):
        self.delete("all")
        w = max(scale_px(40), self._font.measure(text) + scale_px(24))
        h = self._h
        self.configure(width=w, height=h)
        pts = rounded_rect_points(1, 1, w - 1, h - 1, h / 2.0)
        self.create_polygon(pts, smooth=True, splinesteps=10, fill=fill, outline="")
        self.create_text(w / 2.0, h / 2.0, text=text, fill=fg, font=self._font)


class Toggle(tk.Canvas):
    """现代开关控件，绑定 BooleanVar。"""

    def __init__(self, parent, variable, bg=UI_CARD, width=44, height=24):
        width, height = scale_px(width), scale_px(height)
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0, width=width, height=height, cursor="hand2")
        self.var = variable
        self._tw = width
        self._th = height
        self._pad = max(2, scale_px(4))
        self.bind("<Button-1>", self._click)
        self._trace = variable.trace_add("write", lambda *a: self._draw())
        self.bind("<Destroy>", self._on_destroy)
        self._draw()

    def _on_destroy(self, e):
        try:
            if e.widget is self and self._trace:
                self.var.trace_remove("write", self._trace)
                self._trace = None
        except Exception:
            pass

    def _click(self, _e):
        self.var.set(not bool(self.var.get()))

    def _draw(self):
        try:
            self.delete("all")
        except Exception:
            return
        w, h = self._tw, self._th
        on = bool(self.var.get())
        track = UI_PRIMARY if on else "#cbd5e1"
        self.create_polygon(rounded_rect_points(1, 1, w - 1, h - 1, h / 2.0),
                            smooth=True, splinesteps=12, fill=track, outline="")
        pad = self._pad
        d = max(scale_px(8), h - 2 * pad)
        x = (w - d - pad) if on else pad
        self.create_oval(x, pad, x + d, h - pad, fill="#ffffff", outline="")


def bind_wraplength(label, container, margin=0, initial=None, cap_container=None, cap_margin=0):
    """让 label 的 wraplength 随容器宽度变化，窄窗口下自动换行不截断。

    - cget("wraplength") 在部分 Python/Tk 版本返回 Tcl_Obj，必须用 str() 再转数值，
      否则旧实现会静默异常导致 wraplength 一直为 0（长文本被裁剪的根因）；
    - initial：初始安全换行宽度（缺省 scale_px(180)）；
    - cap_container/cap_margin：可选的可视宽度上限，避免容器宽度异常撑大时不收敛。
    """
    def _safe_int(v):
        try:
            return int(float(str(v).strip() or 0))
        except Exception:
            return 0

    def _update(_e=None):
        try:
            if not label.winfo_exists():
                return
            cur = _safe_int(label.cget("wraplength"))
            if cur <= 0:
                label.configure(wraplength=scale_px(180) if initial is None else initial)
            cw = container.winfo_width()
            if cw <= 1:
                return
            w = cw - scale_px(margin)
            if cap_container is not None:
                try:
                    cap_w = cap_container.winfo_width()
                    if cap_w > 1:
                        w = min(w, cap_w - scale_px(cap_margin))
                except Exception:
                    pass
            if w > scale_px(40):
                label.configure(wraplength=w)
        except Exception:
            pass
    try:
        container.bind("<Configure>", _update, add="+")
        label.after_idle(_update)
        label.after(30, _update)
    except Exception:
        pass


class ScrollFrame(tk.Frame):
    """带右侧细滚动条的垂直滚动容器，内容放在 .body (Frame)。"""

    def __init__(self, parent, bg=UI_BG):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, takefocus=0)
        self.vbar = tk.Scrollbar(
            self, orient="vertical", command=self.canvas.yview,
            width=max(6, scale_px(10)), bg=UI_BORDER, troughcolor=bg,
            activebackground=UI_MUTED, relief="flat", bd=0, highlightthickness=0)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vbar.pack(side="right", fill="y")
        self.body = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Enter>", lambda e: self.canvas.focus_set())

    def _on_body_configure(self, _e=None):
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        except Exception:
            pass

    def _on_canvas_configure(self, e):
        try:
            self.canvas.itemconfigure(self._win, width=max(10, e.width))
        except Exception:
            pass

    def handle_wheel(self, event):
        """鼠标滚轮滚动；文本/下拉/列表控件保留自身滚动。"""
        try:
            w = self.winfo_containing(event.x_root, event.y_root)
            if w is None:
                return
            if isinstance(w, (tk.Text, tk.Listbox, ttk.Combobox)):
                return
            # 只在指针位于本滚动容器内时滚动
            cur = w
            while cur is not None and cur is not self:
                cur = cur.master
            if cur is None:
                return
            delta = getattr(event, "delta", 0)
            if delta == 0:
                return
            step = int(-delta / 120) * 3
            if step == 0:
                step = -1 if delta > 0 else 1
            self.canvas.yview_scroll(step, "units")
            return "break"
        except Exception:
            return


class KeySettingsDialog:
    """模态键位设置弹窗：基础快捷键 + 跟随放行单键 + 移动键 + 场地技能宏，保存前只改草稿。"""

    TAB_HEIGHTS = {"basic": 660, "whitelist": 630, "move": 610, "ground": 780}

    HOTKEYS = [
        ("toggle", "开始/停止同步", "开启或关闭按键与鼠标同步。"),
        ("follow", "跟随模式", "主号按此键进入/退出跟随模式；主界面主按钮显示同一快捷键。"),
        ("macro", "跟随宏键", "先在游戏里用小号建宏并绑定按键，点「复制宏」可直接粘贴；再把这里录制为与游戏内宏相同的按键（主号不要绑该宏）。"),
        ("test", "发送测试键", "未绑定显示“未设置”；绑定后按下会向所有已勾选窗口发送一次 F1 测试键。"),
    ]

    def __init__(self, app, initial_tab="basic"):
        self.app = app
        self.engine = app.engine
        self.draft = {
            "toggle": [app.hotkey_mods, app.hotkey_vk],
            "follow": [app.follow_hotkey_mods, app.follow_hotkey_vk],
            "macro": [app.follow_macro_mods, app.follow_macro_vk],
            "test": [app.test_hotkey_mods, app.test_hotkey_vk],
            "wl": self._pad_wl(app.follow_whitelist),
            "move": self._pad_move(app.move_keys),
            "ground": self._pad_ground(app.ground_macros),
        }
        self.recording_target = None
        self.active_tab = initial_tab
        self.value_labels = {}
        self.record_btns = {}
        self.follow_copy_btn = None
        self.follow_copy_hint_lbl = None
        self.wl_buttons = {}
        self.move_buttons = {}
        self.ground_buttons = {}
        self.ground_label_vars = []
        self.ground_ph_vars = []
        self.ground_pt_vars = []
        self.tab_frames = {}
        self.tab_btns = {}

        self.top = tk.Toplevel(app.root)
        self.top.title("键位设置")
        self.top.configure(bg=UI_BG)
        self.top.resizable(True, True)
        self.top.transient(app.root)
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self._build()
        self._refresh()
        self._switch_tab(initial_tab)
        self.top.grab_set()
        self.top.update_idletasks()
        self._fit_dialog(initial_tab)

    def _fit_dialog(self, key):
        """按工作区限高并居中键位设置弹窗，小屏/高 DPI 下不超出屏幕。"""
        try:
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                wa_w, wa_h = wa_r - wa_x, wa_b - wa_y
            else:
                wa_x = wa_y = 0
                wa_w, wa_h = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
            margin = scale_px(24)
            max_w = max(scale_px(480), wa_w - margin)
            max_h = max(scale_px(400), wa_h - margin)
            w = min(scale_px(780), max_w)
            h = min(scale_px(self.TAB_HEIGHTS.get(key, 620)), max_h)
            min_w = min(scale_px(620), max_w)
            min_h = min(scale_px(420), max_h)
            try:
                self.top.minsize(min_w, min_h)
                self.top.maxsize(max_w, max_h)
            except Exception:
                pass
            try:
                rx, ry = self.app.root.winfo_rootx(), self.app.root.winfo_rooty()
                rw, rh = self.app.root.winfo_width(), self.app.root.winfo_height()
                x = rx + (rw - w) // 2
                y = ry + (rh - h) // 2
            except Exception:
                x = wa_x + (wa_w - w) // 2
                y = wa_y + (wa_h - h) // 2
            x = min(max(wa_x, x), wa_x + max(0, wa_w - w))
            y = min(max(wa_y, y), wa_y + max(0, wa_h - h))
            self.top.geometry("%dx%d+%d+%d" % (w, h, x, y))
            self.top.update_idletasks()
        except Exception:
            pass

    @staticmethod
    def _pad_wl(values):
        out = [normalize_wl_entry(v) for v in list(values)[:FOLLOW_WL_SLOTS]]
        while len(out) < FOLLOW_WL_SLOTS:
            out.append((0, 0))
        return out

    @staticmethod
    def _pad_move(values):
        out = [normalize_move_key(v) for v in list(values)[:MOVE_KEY_SLOTS]]
        while len(out) < MOVE_KEY_SLOTS:
            out.append(0)
        return out

    @staticmethod
    def _pad_ground(values):
        out = sanitize_ground_macros(values)[:GROUND_MACRO_SLOTS]
        while len(out) < GROUND_MACRO_SLOTS:
            out.append(default_ground_slot())
        return out

    def _build(self):
        top = self.top
        footer = tk.Frame(top, bg=UI_BG)
        footer.pack(side="bottom", fill="x", padx=scale_px(20), pady=(scale_px(8), scale_px(14)))
        make_flat_button(footer, "恢复默认键位", self._restore_defaults, "ghost",
                         font=(UI_FONT, 9), padx=8, pady=6).pack(side="left")
        make_flat_button(footer, "保存并应用", self._save, "primary",
                         font=(UI_FONT, 10, "bold"), padx=16, pady=7).pack(side="right")
        make_flat_button(footer, "取消", self._on_cancel, "secondary",
                         font=(UI_FONT, 10), padx=14, pady=7).pack(side="right", padx=(0, 8))
        self.scroll = ScrollFrame(top, bg=UI_BG)
        self.scroll.pack(fill="both", expand=True)
        try:
            top.bind("<MouseWheel>", self.scroll.handle_wheel)
        except Exception:
            pass
        content = self.scroll.body
        tk.Label(content, text="键位设置", bg=UI_BG, fg=UI_TEXT, font=(UI_FONT, 15, "bold")).pack(
            anchor="w", padx=scale_px(20), pady=(scale_px(16), scale_px(2)))
        tk.Label(content, text="录制新快捷键并统一保存；同步运行中请先停止同步再保存。", bg=UI_BG, fg=UI_MUTED,
                 font=(UI_FONT, 9)).pack(anchor="w", padx=scale_px(20), pady=(0, scale_px(10)))

        tabs = tk.Frame(content, bg=UI_BG)
        tabs.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(8)))
        for key, label in (("basic", "基础快捷键"), ("whitelist", "跟随放行单键"), ("move", "移动键"),
                           ("ground", "场地技能宏")):
            btn = tk.Button(tabs, text=label, command=lambda k=key: self._switch_tab(k),
                            font=(UI_FONT, 10, "bold"), relief="flat", bd=0, highlightthickness=0,
                            padx=scale_px(14), pady=scale_px(6), cursor="hand2", takefocus=0)
            btn.pack(side="left", padx=(0, scale_px(6)))
            self.tab_btns[key] = btn

        card = Card(content, padx=16, pady=12)
        card.pack(fill="x", padx=scale_px(20))

        basic = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["basic"] = basic
        basic.grid_columnconfigure(0, weight=1)
        for row_idx, (key, title, sub) in enumerate(self.HOTKEYS):
            left = tk.Frame(basic, bg=UI_CARD)
            left.grid(row=row_idx, column=0, sticky="ew", padx=(0, scale_px(8)), pady=5)
            tk.Label(left, text=title, bg=UI_CARD, fg=UI_TEXT, font=(UI_FONT, 10)).pack(anchor="w")
            if sub:
                sub_lbl = tk.Label(left, text=sub, bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9),
                                   justify="left", anchor="w", wraplength=scale_px(180))
                sub_lbl.pack(fill="x", anchor="w")
                bind_wraplength(sub_lbl, left, margin=4)
            val = tk.Label(basic, text="", bg=UI_CARD, fg=UI_TEXT, font=(UI_FONT, 10, "bold"),
                           width=18, anchor="e")
            val.grid(row=row_idx, column=1, sticky="e", padx=(scale_px(8), scale_px(8)), pady=5)
            self.value_labels[key] = val
            if key == "macro":
                copy_btn = make_flat_button(basic, "复制宏", self._copy_follow_macro,
                                            "secondary", font=(UI_FONT, 9), padx=8, pady=4)
                copy_btn.grid(row=row_idx, column=2, sticky="e", padx=(0, scale_px(4)), pady=5)
                self.follow_copy_btn = copy_btn
            else:
                tk.Frame(basic, bg=UI_CARD, width=scale_px(64), height=1).grid(
                    row=row_idx, column=2, sticky="e", padx=(0, scale_px(4)))
            b = make_flat_button(basic, "录制", lambda k=key: self._begin_record(k),
                                 "secondary", font=(UI_FONT, 9), padx=10, pady=4)
            b.grid(row=row_idx, column=3, sticky="e", padx=(0, scale_px(4)), pady=5)
            self.record_btns[key] = b
            clear_btn = make_flat_button(basic, "清除", lambda k=key: self._clear_binding(k),
                                         "ghost", font=(UI_FONT, 9), padx=8, pady=4)
            clear_btn.grid(row=row_idx, column=4, sticky="e", pady=5)
        self.follow_copy_hint_lbl = tk.Label(basic, text="", bg=UI_CARD, fg=UI_SUCCESS,
                                             font=(UI_FONT, 9), justify="left", anchor="w")
        self.follow_copy_hint_lbl.grid(row=len(self.HOTKEYS), column=0, columnspan=5, sticky="ew",
                                       pady=(scale_px(2), 0))
        bind_wraplength(self.follow_copy_hint_lbl, basic, margin=4)

        wl_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["whitelist"] = wl_tab
        fx = tk.Frame(wl_tab, bg=UI_CARD)
        fx.pack(fill="x", pady=4)
        tk.Label(fx, text="空格（跳跃）", bg=UI_CARD, fg=UI_TEXT, font=(UI_FONT, 10)).pack(side="left")
        p_fix = Pill(fx, bg=UI_CARD, font=(UI_FONT, 9, "bold"), height=24)
        p_fix.set("固定放行", "#065f46", "#d1fae5")
        p_fix.pack(side="right")
        tk.Label(wl_tab, text="自定义槽位（1~5）", bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9, "bold")).pack(anchor="w", pady=(8, 2))
        for i in range(FOLLOW_WL_SLOTS):
            r = tk.Frame(wl_tab, bg=UI_CARD)
            r.pack(fill="x", pady=3)
            tk.Label(r, text="槽位 %d" % (i + 1), bg=UI_CARD, fg=UI_TEXT, font=(UI_FONT, 10),
                     width=7, anchor="w").pack(side="left")
            b = make_flat_button(r, "未设", lambda idx=i: self._begin_record("wl%d" % idx),
                                 "secondary", font=(UI_FONT, 9), padx=10, pady=4, width=18)
            b.pack(side="left", padx=(8, 8))
            self.wl_buttons[i] = b
            make_flat_button(r, "清除", lambda idx=i: self._clear_slot(idx),
                             "ghost", font=(UI_FONT, 9), padx=8, pady=4).pack(side="left")
        wl_hint = tk.Label(wl_tab,
                 text="点击槽位后按任意单键或 Ctrl/Alt/Shift 组合键加入白名单（例如 Ctrl + Space）；录制时按 Delete/Backspace 清空该槽，Esc 取消。\n这些白名单键在跟随模式下也会同步给后台小号（空格单键已固定放行）。",
                 bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        wl_hint.pack(fill="x", pady=(scale_px(8), 0))
        bind_wraplength(wl_hint, wl_tab, margin=4)

        move_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["move"] = move_tab
        mv_hint = tk.Label(move_tab,
                 text="跟随模式下这些键只用于主号移动：不会触发自动切回完全映射，也不会转发给小号。",
                 bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        mv_hint.pack(fill="x", pady=(0, scale_px(6)))
        bind_wraplength(mv_hint, move_tab, margin=4)
        dir_names = ("向前移动", "向后移动", "向左移动", "向右移动")
        for i in range(MOVE_KEY_SLOTS):
            r = tk.Frame(move_tab, bg=UI_CARD)
            r.pack(fill="x", pady=3)
            tk.Label(r, text=dir_names[i], bg=UI_CARD, fg=UI_TEXT, font=(UI_FONT, 10),
                     width=8, anchor="w").pack(side="left")
            b = make_flat_button(r, "未设", lambda idx=i: self._begin_record("mv%d" % idx),
                                 "secondary", font=(UI_FONT, 9), padx=10, pady=4, width=18)
            b.pack(side="left", padx=(8, 8))
            self.move_buttons[i] = b
            make_flat_button(r, "清除", lambda idx=i: self._clear_move(idx),
                             "ghost", font=(UI_FONT, 9), padx=8, pady=4).pack(side="left")
        mv_hint2 = tk.Label(move_tab,
                 text="点击槽位后按任意单键录制（仅单键，不支持组合键）；录制时按 Delete/Backspace 清空该槽，Esc 取消。\n默认 W / S / A / D；使用方向键或 ESDF 等自定义移动方式的玩家可在此修改。",
                 bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        mv_hint2.pack(fill="x", pady=(scale_px(8), 0))
        bind_wraplength(mv_hint2, move_tab, margin=4)

        ground_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["ground"] = ground_tab
        gm_hint = tk.Label(ground_tab,
                 text="小号预设宏（点击“复制宏”生成 /micon + /ac 模板）并绑定到小号热键栏同一按键；主号按槽位键时程序把该键发给后台小号触发宏。最多 8 个槽位。",
                 bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        gm_hint.pack(fill="x", pady=(0, scale_px(4)))
        bind_wraplength(gm_hint, ground_tab, margin=4)
        tk.Label(ground_tab,
                 text="官方技能名（如 庇护所/野战治疗阵/地星），不要填玩家昵称",
                 bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 8, "bold"), anchor="w").pack(fill="x", pady=(0, 2))
        ph_values = ["<%s>" % p for p in GROUND_PLACEHOLDERS]
        for i in range(GROUND_MACRO_SLOTS):
            slot = self.draft["ground"][i]
            r = tk.Frame(ground_tab, bg=UI_CARD)
            r.pack(fill="x", pady=2)
            tk.Label(r, text="槽位 %d" % (i + 1), bg=UI_CARD, fg=UI_TEXT, font=(UI_FONT, 9),
                     width=6, anchor="w").pack(side="left")
            lv = tk.StringVar(value=slot.get("label", ""))
            self.ground_label_vars.append(lv)
            tk.Entry(r, textvariable=lv, width=10, font=(UI_FONT, 9), relief="solid", bd=1,
                     highlightthickness=0).pack(side="left", padx=(0, 4))
            b = make_flat_button(r, "未设", lambda idx=i: self._begin_record("gm%d" % idx),
                                 "secondary", font=(UI_FONT, 9), padx=8, pady=4, width=14)
            b.pack(side="left", padx=(0, 4))
            self.ground_buttons[i] = b
            pv = tk.StringVar(value="<%s>" % normalize_ground_placeholder(slot.get("placeholder")))
            self.ground_ph_vars.append(pv)
            ttk.Combobox(r, textvariable=pv, values=ph_values, state="readonly", width=9,
                         font=(UI_FONT, 9)).pack(side="left", padx=(0, 4))
            ptv = tk.BooleanVar(value=bool(slot.get("passthrough", True)))
            self.ground_pt_vars.append(ptv)
            tk.Checkbutton(r, text="透传主号", variable=ptv, bg=UI_CARD, fg=UI_TEXT,
                           activebackground=UI_CARD, activeforeground=UI_TEXT, selectcolor="#ffffff",
                           highlightthickness=0, bd=0, font=(UI_FONT, 9), takefocus=0).pack(
                               side="left", padx=(0, 2))
            make_flat_button(r, "复制宏", lambda idx=i: self._copy_ground_macro(idx),
                             "ghost", font=(UI_FONT, 9), padx=6, pady=3).pack(side="left", padx=(0, 2))
            make_flat_button(r, "测试", lambda idx=i: self._test_ground(idx),
                             "ghost", font=(UI_FONT, 9), padx=6, pady=3).pack(side="left")
        gm_hint2 = tk.Label(ground_tab,
                 text="<t> 最常用（选中目标放目标脚下，未选目标由 <1> 兜底放自己脚下）；<attack1>～<attack8> 需先给敌人打对应攻击标记，否则会报“指定的目标名不正确”；<2>～<8> 为队伍成员位次。\n"
                      "透传主号：勾选=主号正常执行并转发小号；取消=拦截主号、仅转发小号（仅在同步开启且主号在前台时生效）。\n"
                      "点击槽位键位按钮录制（支持单键或 Ctrl/Alt/Shift 组合键），录制时按 Delete/Backspace 清空该槽，Esc 取消。\n"
                      "跟随模式中：未加入放行白名单的透传键会触发自动切回同步；已加入白名单则照常转发且不退出跟随。忍者“缩地”等位移落点不保证精确。",
                 bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        gm_hint2.pack(fill="x", pady=(scale_px(8), 0))
        bind_wraplength(gm_hint2, ground_tab, margin=4)

        self.status_lbl = tk.Label(content, text="", bg=UI_BG, fg=UI_MUTED, font=(UI_FONT, 9),
                                   anchor="w", justify="left")
        self.status_lbl.pack(fill="x", padx=scale_px(20), pady=(scale_px(10), 0))
        bind_wraplength(self.status_lbl, content, margin=40)
        tk.Label(content, text="提示：鼠标侧键 4/5 请在游戏内绑定为对应快捷键（不属于软件键位）。",
                 bg=UI_BG, fg=UI_FAINT, font=(UI_FONT, 9), anchor="w").pack(
                     fill="x", padx=scale_px(20), pady=(scale_px(4), scale_px(10)))

    def _switch_tab(self, key):
        self.active_tab = key
        for k, frame in self.tab_frames.items():
            if k == key:
                frame.pack(fill="x")
            else:
                frame.pack_forget()
        for k, btn in self.tab_btns.items():
            if k == key:
                btn.configure(bg=UI_PRIMARY, fg="#ffffff", activebackground=UI_PRIMARY_DARK,
                              activeforeground="#ffffff")
            else:
                btn.configure(bg="#ffffff", fg=UI_MUTED, activebackground="#eef2f7",
                              activeforeground=UI_TEXT)
        try:
            self._fit_dialog(key)
        except Exception:
            pass

    def _set_status(self, text, color=UI_MUTED):
        try:
            self.status_lbl.configure(text=text, fg=color)
        except Exception:
            pass

    def _name(self, target):
        if target.startswith("wl"):
            return "槽位 %d" % (int(target[2:]) + 1)
        if target.startswith("gm"):
            return "场地技能宏槽位 %d" % (int(target[2:]) + 1)
        if target.startswith("mv"):
            names = ("向前移动", "向后移动", "向左移动", "向右移动")
            idx = int(target[2:])
            return names[idx] if 0 <= idx < len(names) else "移动键"
        for key, title, _sub in self.HOTKEYS:
            if key == target:
                return title
        return target

    def _refresh(self):
        for key, _title, _sub in self.HOTKEYS:
            mods, vk = self.draft[key]
            lbl = self.value_labels[key]
            if self.recording_target == key:
                lbl.configure(text="请按快捷键…", fg=UI_PRIMARY)
                self.record_btns[key].configure(text="录制中…")
            else:
                lbl.configure(text=format_binding(mods, vk), fg=UI_TEXT if vk else UI_FAINT)
                self.record_btns[key].configure(text="录制")
        for i in range(FOLLOW_WL_SLOTS):
            entry = self.draft["wl"][i] if i < len(self.draft["wl"]) else (0, 0)
            m, vk = entry
            rec = (self.recording_target == "wl%d" % i)
            self.wl_buttons[i].configure(
                text="请按键…" if rec else format_wl_entry(m, vk),
                fg=UI_PRIMARY if rec else (UI_TEXT if vk else UI_FAINT),
            )
        for i in range(MOVE_KEY_SLOTS):
            vk = self.draft["move"][i] if i < len(self.draft["move"]) else 0
            rec = (self.recording_target == "mv%d" % i)
            self.move_buttons[i].configure(
                text="请按键…" if rec else (vk_display_name(vk, 0, False) if vk else "未设"),
                fg=UI_PRIMARY if rec else (UI_TEXT if vk else UI_FAINT),
            )
        for i in range(GROUND_MACRO_SLOTS):
            slot = self.draft["ground"][i] if i < len(self.draft["ground"]) else default_ground_slot()
            rec = (self.recording_target == "gm%d" % i)
            vk = slot.get("vk", 0)
            self.ground_buttons[i].configure(
                text="请按键…" if rec else format_wl_entry(slot.get("mods", 0), vk),
                fg=UI_PRIMARY if rec else (UI_TEXT if vk else UI_FAINT),
            )

    def _other_bindings(self, exclude=None):
        out = []
        for key, _title, _sub in self.HOTKEYS:
            if key == exclude:
                continue
            mods, vk = self.draft[key]
            if vk:
                out.append((key, mods, vk))
        return out

    def _check_hotkey_conflict(self, target, mods, vk):
        mods &= 7
        if mods == 0 and vk == VK_SPACE:
            return "空格在跟随模式下固定放行，不能设为快捷键"
        if mods == 0 and vk in self.draft["move"]:
            return "该按键是移动键，不能设为快捷键（可在“移动键”分页修改）"
        for key, m, v in self._other_bindings(target):
            if (m, v) == (mods, vk):
                return "快捷键冲突：%s 已被“%s”占用，请更换或先清除" % (format_hotkey(mods, vk), self._name(key))
        for m, v in self.draft["wl"]:
            if v and (m, v) == (mods, vk):
                return "快捷键冲突：%s 已在跟随放行单键槽位中" % format_hotkey(mods, vk)
        for i, slot in enumerate(self.draft["ground"]):
            if slot.get("vk") and (slot.get("mods", 0), slot.get("vk")) == (mods, vk):
                return "快捷键冲突：%s 已在场地技能宏槽位 %d 中" % (format_hotkey(mods, vk), i + 1)
        return None

    def _check_wl_conflict(self, idx, mods, vk):
        if mods == 0 and vk == VK_SPACE:
            return "空格已固定放行，无需占用槽位（可录制 Ctrl + Space 等组合键）"
        if mods == 0 and vk in self.draft["move"]:
            return "该按键是移动键，不能作为放行单键"
        for i, (m, v) in enumerate(self.draft["wl"]):
            if i != idx and (m, v) == (mods, vk):
                return "该按键已在槽位 %d 中" % (i + 1)
        for key, m, v in self._other_bindings(None):
            if (m, v) == (mods, vk):
                return "该按键与“%s”快捷键冲突" % self._name(key)
        for i, slot in enumerate(self.draft["ground"]):
            if slot.get("vk") and (slot.get("mods", 0), slot.get("vk")) == (mods, vk):
                return "该按键与场地技能宏槽位 %d 冲突" % (i + 1)
        return None

    def _check_move_conflict(self, idx, vk):
        if vk == VK_SPACE:
            return "空格已固定放行，不能设为移动键"
        for i, v in enumerate(self.draft["move"]):
            if i != idx and v == vk:
                return "该按键已在移动键槽位 %d 中" % (i + 1)
        for m, v in self.draft["wl"]:
            if v and m == 0 and v == vk:
                return "该按键与跟随放行单键冲突"
        for key, m, v in self._other_bindings(None):
            if v and m == 0 and v == vk:
                return "该按键与“%s”快捷键冲突" % self._name(key)
        for i, slot in enumerate(self.draft["ground"]):
            if slot.get("vk") and slot.get("mods", 0) == 0 and slot.get("vk") == vk:
                return "该按键与场地技能宏槽位 %d 冲突" % (i + 1)
        return None

    def _check_ground_conflict(self, idx, mods, vk):
        mods &= 7
        if mods == 0 and vk == VK_SPACE:
            return "空格在跟随模式下固定放行，不能设为场地技能宏键（可录制 Ctrl + Space 等组合键）"
        if mods == 0 and vk in self.draft["move"]:
            return "该按键是移动键，不能设为场地技能宏键（可在“移动键”分页修改）"
        for i, slot in enumerate(self.draft["ground"]):
            if i != idx and slot.get("vk") and (slot.get("mods", 0), slot.get("vk")) == (mods, vk):
                return "该按键已在场地技能宏槽位 %d 中" % (i + 1)
        for key, m, v in self._other_bindings(None):
            if (m, v) == (mods, vk):
                return "该按键与“%s”快捷键冲突" % self._name(key)
        for i, (m, v) in enumerate(self.draft["wl"]):
            if v and (m, v) == (mods, vk):
                return "该按键与跟随放行单键槽位 %d 冲突" % (i + 1)
        return None

    def _begin_record(self, target):
        self.recording_target = target
        self.engine.begin_hotkey_capture(target)
        self._refresh()
        self._set_status("正在录制“%s”：请按新快捷键…（Esc 取消）" % self._name(target), UI_PRIMARY)

    def _clear_binding(self, key):
        if self.recording_target == key:
            self._stop_recording()
        self.draft[key] = [0, 0]
        self._refresh()
        self._set_status("%s 已清除（尚未保存）" % self._name(key), UI_MUTED)

    def _clear_slot(self, idx):
        if self.recording_target == "wl%d" % idx:
            self._stop_recording()
        self.draft["wl"][idx] = (0, 0)
        self._refresh()
        self._set_status("槽位 %d 已清空（尚未保存）" % (idx + 1), UI_MUTED)

    def _clear_move(self, idx):
        if self.recording_target == "mv%d" % idx:
            self._stop_recording()
        self.draft["move"][idx] = 0
        self._refresh()
        self._set_status("%s 已清空（尚未保存）" % self._name("mv%d" % idx), UI_MUTED)

    def handle_capture(self, ev):
        kind = ev[0]
        target = ev[1] if len(ev) > 1 else None
        if target != self.recording_target:
            return
        if kind == "hotkey_cancel":
            self.recording_target = None
            self._refresh()
            self._set_status("已取消录制", UI_MUTED)
            return
        if kind != "hotkey_captured":
            return
        mods, vk = ev[2], ev[3]
        self.recording_target = None
        if target.startswith("wl"):
            idx = int(target[2:])
            if vk == 0:
                self.draft["wl"][idx] = (0, 0)
                self._set_status("槽位 %d 已清空（尚未保存）" % (idx + 1), UI_MUTED)
            else:
                mods &= 7
                err = self._check_wl_conflict(idx, mods, vk)
                if err:
                    self._set_status(err, UI_WARN)
                else:
                    self.draft["wl"][idx] = (mods, vk)
                    self._set_status("槽位 %d 已录制为：%s（尚未保存）" % (
                        idx + 1, format_wl_entry(mods, vk)), UI_SUCCESS)
        elif target.startswith("mv"):
            idx = int(target[2:])
            if vk == 0:
                self.draft["move"][idx] = 0
                self._set_status("%s 已清空（尚未保存）" % self._name(target), UI_MUTED)
            else:
                err = self._check_move_conflict(idx, vk)
                if err:
                    self._set_status(err, UI_WARN)
                else:
                    self.draft["move"][idx] = vk
                    self._set_status("%s 已录制为：%s（尚未保存）" % (
                        self._name(target), vk_display_name(vk, 0, False)), UI_SUCCESS)
        elif target.startswith("gm"):
            idx = int(target[2:])
            if vk == 0 or ((mods & 7) == 0 and vk in (VK_BACK, VK_DELETE)):
                self.draft["ground"][idx]["mods"] = 0
                self.draft["ground"][idx]["vk"] = 0
                self._set_status("场地技能宏槽位 %d 键位已清空（尚未保存）" % (idx + 1), UI_MUTED)
            else:
                mods &= 7
                err = self._check_ground_conflict(idx, mods, vk)
                if err:
                    self._set_status(err, UI_WARN)
                else:
                    self.draft["ground"][idx]["mods"] = mods
                    self.draft["ground"][idx]["vk"] = vk
                    self._set_status("场地技能宏槽位 %d 已录制为：%s（尚未保存）" % (
                        idx + 1, format_wl_entry(mods, vk)), UI_SUCCESS)
        else:
            err = self._check_hotkey_conflict(target, mods, vk)
            if err:
                self._set_status(err, UI_WARN)
            else:
                self.draft[target] = [mods & 7, vk]
                self._set_status("%s 已录制为：%s（尚未保存）" % (
                    self._name(target), format_hotkey(mods & 7, vk)), UI_SUCCESS)
        self._refresh()

    def _stop_recording(self):
        if self.recording_target is not None:
            self.recording_target = None
            try:
                self.engine.cancel_hotkey_capture()
            except Exception:
                pass

    def _sync_ground_draft_from_vars(self, idx=None):
        """把场地技能宏分页的输入框/下拉框/复选框同步回草稿（仅未保存状态）。"""
        idxs = range(GROUND_MACRO_SLOTS) if idx is None else (idx,)
        for i in idxs:
            slot = self.draft["ground"][i]
            slot["label"] = self.ground_label_vars[i].get().strip()
            slot["placeholder"] = normalize_ground_placeholder(self.ground_ph_vars[i].get())
            slot["passthrough"] = bool(self.ground_pt_vars[i].get())

    def _sync_ground_vars_from_draft(self):
        for i in range(GROUND_MACRO_SLOTS):
            slot = self.draft["ground"][i] if i < len(self.draft["ground"]) else default_ground_slot()
            self.ground_label_vars[i].set(slot.get("label", ""))
            self.ground_ph_vars[i].set("<%s>" % normalize_ground_placeholder(slot.get("placeholder")))
            self.ground_pt_vars[i].set(bool(slot.get("passthrough", True)))

    def _copy_follow_macro(self):
        def done():
            try:
                if self.follow_copy_hint_lbl is not None and self.follow_copy_hint_lbl.winfo_exists():
                    self.follow_copy_hint_lbl.configure(text=FOLLOW_MACRO_COPY_HINT)
            except Exception:
                pass
            self._set_status(FOLLOW_MACRO_COPY_HINT, UI_SUCCESS)
        copy_follow_macro(self.top, self.follow_copy_btn, self.app._append_log,
                          restore_text="复制宏", on_done=done)

    def _copy_ground_macro(self, idx):
        self._sync_ground_draft_from_vars(idx)
        slot = self.draft["ground"][idx]
        if not (slot.get("label") or "").strip():
            self._set_status("请先填写槽位 %d 的官方技能名（如 庇护所/野战治疗阵/地星），再复制宏" % (idx + 1), UI_WARN)
            return
        text = build_ground_macro_template(slot)
        try:
            self.top.clipboard_clear()
            self.top.clipboard_append(text)
            self.top.update_idletasks()
        except Exception as e:
            self._set_status("复制宏失败：%s" % e, UI_WARN)
            return
        self._set_status("已复制槽位 %d 的宏模板到剪贴板（/micon + /ac 两行）" % (idx + 1), UI_SUCCESS)

    def _test_ground(self, idx):
        self._sync_ground_draft_from_vars(idx)
        cur = self.draft["ground"][idx]
        if not cur.get("vk"):
            self._set_status("槽位 %d 尚未设置键位" % (idx + 1), UI_WARN)
            return
        applied = self.app.ground_macros[idx] if idx < len(self.app.ground_macros) else None
        if applied is None or applied.get("vk") != cur.get("vk") or applied.get("mods", 0) != cur.get("mods", 0):
            self._set_status("槽位 %d 的键位尚未保存，请先点击“保存并应用”再测试" % (idx + 1), UI_WARN)
            return
        if not self.engine.enabled:
            self._set_status("请先开启同步，再测试场地技能宏（详见主界面日志）", UI_WARN)
            return
        self.engine.trigger_ground_macro(idx)
        self._set_status("已发送测试请求：槽位 %d（结果见主界面日志）" % (idx + 1), UI_PRIMARY)

    def _restore_defaults(self):
        self._stop_recording()
        dc = default_config()
        self.draft["toggle"] = [dc["hotkey_mods"], dc["hotkey_vk"]]
        self.draft["follow"] = [dc["follow_hotkey_mods"], dc["follow_hotkey_vk"]]
        self.draft["macro"] = [dc["follow_macro_mods"], dc["follow_macro_vk"]]
        self.draft["test"] = [dc["test_hotkey_mods"], dc["test_hotkey_vk"]]
        self.draft["wl"] = self._pad_wl(dc.get("follow_whitelist", []))
        self.draft["move"] = self._pad_move(dc.get("move_keys", DEFAULT_MOVE_KEYS))
        self.draft["ground"] = self._pad_ground(dc.get("ground_macros", []))
        self._sync_ground_vars_from_draft()
        self._refresh()
        self._set_status("已恢复默认键位（点击“保存并应用”后生效）", UI_MUTED)

    def _save(self):
        self._stop_recording()
        if self.app.engine.enabled:
            messagebox.showwarning("请先停止同步", "同步正在运行，请先停止同步后再保存键位。", parent=self.top)
            return
        self._sync_ground_draft_from_vars()
        self.app.apply_key_settings({
            "hotkey_mods": self.draft["toggle"][0], "hotkey_vk": self.draft["toggle"][1],
            "follow_hotkey_mods": self.draft["follow"][0], "follow_hotkey_vk": self.draft["follow"][1],
            "follow_macro_mods": self.draft["macro"][0], "follow_macro_vk": self.draft["macro"][1],
            "test_hotkey_mods": self.draft["test"][0], "test_hotkey_vk": self.draft["test"][1],
            "follow_whitelist": sanitize_whitelist(self.draft["wl"]),
            "move_keys": sanitize_move_keys(self.draft["move"]),
            "ground_macros": sanitize_ground_macros(self.draft["ground"]),
        })
        self._close()

    def _on_cancel(self):
        self._stop_recording()
        self._close()

    def _close(self):
        self.app.key_dialog = None
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass


class App:
    def __init__(self):
        global _UI_SCALE, _DPI_SCALE
        self.root = tk.Tk()
        # 创建后立即隐藏，确保构建界面与布局适配过程完全不可见
        self.root.withdraw()
        try:
            icon_path = find_icon_path()
            if icon_path:
                self.root.iconbitmap(icon_path)
                self.root.iconbitmap(default=icon_path)
        except Exception:
            pass
        cfg = load_config()
        # DPI 感知已由 main() 在创建 Tk 前开启；这里按实际 DPI 设置 tk scaling 与像素缩放
        self._dpi = detect_dpi(self.root)
        _DPI_SCALE = self._dpi / 96.0
        _UI_SCALE = sanitize_ui_scale(cfg.get("ui_scale", 1.0))
        self._scale_factor = _DPI_SCALE * _UI_SCALE
        try:
            self.root.tk.call("tk", "scaling", (self._dpi / 72.0) * _UI_SCALE)
        except Exception:
            pass
        self.root.title("%s %s" % (APP_NAME, APP_VERSION))
        self.root.configure(bg=UI_BG)
        self.root.resizable(True, True)
        self._min_w = scale_px(640)
        self._min_h = scale_px(520)
        self.root.minsize(self._min_w, self._min_h)
        self.log_path = os.path.join(app_dir(), "keysync.log")
        global _log_fp
        try:
            _log_fp = open(self.log_path, "a", encoding="utf-8", buffering=1)
            _log_fp.write("\n===== %s 启动 =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            faulthandler.enable(file=_log_fp)
        except Exception:
            _log_fp = None
        self.font = (UI_FONT, 10)
        self.logo_img = None  # 主界面顶部 LOGO（需保留引用，避免被垃圾回收）
        try:
            self.root.option_add("*Font", self.font)
        except Exception:
            pass

        self.events = queue.Queue()
        self.engine = SyncEngine(self.events)
        self.hotkey_mods = cfg["hotkey_mods"]
        self.hotkey_vk = cfg["hotkey_vk"]
        self.follow_hotkey_mods = cfg["follow_hotkey_mods"]
        self.follow_hotkey_vk = cfg["follow_hotkey_vk"]
        self.follow_macro_mods = cfg["follow_macro_mods"]
        self.follow_macro_vk = cfg["follow_macro_vk"]
        self.test_hotkey_mods = cfg.get("test_hotkey_mods", 0)
        self.test_hotkey_vk = cfg.get("test_hotkey_vk", 0)
        self.follow_whitelist = sanitize_whitelist(cfg.get("follow_whitelist", []))
        self.move_keys = sanitize_move_keys(cfg.get("move_keys", DEFAULT_MOVE_KEYS))
        self.ground_macros = sanitize_ground_macros(cfg.get("ground_macros", []))
        self.auto_resume_default = bool(cfg.get("auto_resume", True))
        self.calib_enabled_default = bool(cfg.get("calib_enabled", True))
        self.calib_strategy_default = normalize_calib_strategy(cfg.get("calib_strategy", "hybrid"))
        self.calib_deviation_default = sanitize_calib_deviation(
            cfg.get("calib_deviation", CALIB_DEFAULT_DEVIATION))
        self.auto_start_sync = bool(cfg.get("auto_start_sync", False))
        self._auto_started = False
        self._auto_start_job = None
        self.follow_tip_dismissed = bool(cfg.get("follow_tip_dismissed", False))
        self._tip_hidden_session = False
        self._tip_shown = False
        self._follow_tip_copied = False
        self.engine.set_hotkeys(
            self.hotkey_mods, self.hotkey_vk,
            self.follow_hotkey_mods, self.follow_hotkey_vk,
            self.follow_macro_mods, self.follow_macro_vk,
            self.test_hotkey_mods, self.test_hotkey_vk,
        )
        self.engine.set_follow_whitelist(self.follow_whitelist)
        self.engine.set_move_keys(self.move_keys)
        self.engine.set_ground_macros(self.ground_macros)
        self.engine.set_auto_resume(self.auto_resume_default)
        self.engine.set_calib(self.calib_enabled_default, self.calib_strategy_default,
                              self.calib_deviation_default)

        self.key_dialog = None
        self._guide_modal = None
        self.win_vars = {}
        self.marker_labels = {}
        self.checked = {}
        self._last_hwnds = None
        self._hook_failed = False
        self._pill_warn_until = 0.0
        self._pill_sig = None
        self._log_records = []
        self._last_log_norm = None
        self._last_log_ts = 0.0
        self._log_collapsed = False
        self._guide_open = False
        self._compact_mode = False
        self._compact_labels = []
        self._full_req_h = scale_px(900)
        self._compact_job = None
        self._dialog_open_guard = False

        self.side_var = tk.BooleanVar(value=True)
        self.mouse_var = tk.BooleanVar(value=True)
        self.auto_resume_var = tk.BooleanVar(value=self.auto_resume_default)
        self.auto_start_var = tk.BooleanVar(value=self.auto_start_sync)
        self.calib_var = tk.BooleanVar(value=self.calib_enabled_default)
        self.calib_dev_var = tk.StringVar(value="%.1f" % self.calib_deviation_default)
        self.calib_strategy_var = tk.StringVar(
            value=CALIB_STRATEGY_LABELS.get(self.calib_strategy_default, "智能（远距沿轨迹）"))
        self.calib_status_var = tk.StringVar(value="")
        self.verbose_var = tk.BooleanVar(value=False)
        self.last_sync_var = tk.StringVar(value="最近同步：暂无")
        self.window_count_var = tk.StringVar(value="已选窗口 0/0")
        self.wl_summary_var = tk.StringVar(value="")
        self.ground_summary_var = tk.StringVar(value="")
        self.state_hint_var = tk.StringVar(value="")
        self.follow_tip_text_var = tk.StringVar(value="")
        self.follow_tip_status_var = tk.StringVar(value="")
        self.follow_tip_next_var = tk.StringVar(value="")
        self._refresh_wl_summary()
        self._refresh_ground_summary()

        self._build_ui()
        self._bind_vars()
        self._refresh_pill()
        self._update_toggle_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<MouseWheel>", self._on_root_mousewheel)
        self.root.bind("<Control-MouseWheel>", self._on_ctrl_mousewheel)
        self.root.bind("<Configure>", self._on_root_configure)
        self._fit_window_height()
        self._show_splash()

    def _show_splash(self):
        """开场动画：黑底白字，显示程序名/版本/作者/协议，共 3 秒淡入淡出。"""
        splash = tk.Toplevel(self.root)
        splash.overrideredirect(True)
        splash.configure(bg="#000000")
        wa = get_work_area()
        if wa:
            wa_x, wa_y, wa_r, wa_b = wa
            wa_w, wa_h = wa_r - wa_x, wa_b - wa_y
        else:
            wa_x = wa_y = 0
            wa_w, wa_h = splash.winfo_screenwidth(), splash.winfo_screenheight()
        w = min(scale_px(600), max(scale_px(320), wa_w - scale_px(40)))
        h = min(scale_px(340), max(scale_px(240), wa_h - scale_px(40)))
        sx = wa_x + max(0, (wa_w - w) // 2)
        sy = wa_y + max(0, (wa_h - h) // 2)
        splash.geometry("%dx%d+%d+%d" % (w, h, sx, sy))
        try:
            splash.attributes("-topmost", True)
        except Exception:
            pass
        splash.attributes("-alpha", 0.0)
        tk.Label(splash, text=APP_NAME, bg="#000000", fg="#ffffff",
                 font=(UI_FONT, 30, "bold")).pack(pady=(82, 14))
        tk.Label(splash, text=APP_VERSION, bg="#000000", fg="#ffffff",
                 font=(UI_FONT, 15)).pack(pady=5)
        tk.Label(splash, text="作者：%s" % APP_AUTHORS, bg="#000000", fg="#ffffff",
                 font=(UI_FONT, 12)).pack(pady=5)
        tk.Label(splash, text="开源协议：%s" % APP_LICENSE, bg="#000000", fg="#ffffff",
                 font=(UI_FONT, 12)).pack(pady=5)
        try:
            splash.update_idletasks()
        except Exception:
            pass

        # 在黑屏动画背后以 alpha=0 映射主窗口，完成字体换行/紧凑模式/限高等布局适配，
        # 用户全程只能看到启动动画，不会看到窗口从空白或中间状态闪出。
        def _prepare_main_hidden():
            try:
                self.root.attributes("-alpha", 0.0)
                self.root.deiconify()
                self.root.update()
                self._fit_window_height()
                self.root.update_idletasks()
                self.root.attributes("-alpha", 0.0)
                self.root.after(120, self._refit_main_hidden)
                self.root.after(240, self._refit_main_hidden)
            except Exception:
                pass

        def _refit_main_hidden():
            try:
                if not self.root.winfo_exists():
                    return
                self.root.attributes("-alpha", 0.0)
                self._fit_window_height()
            except Exception:
                pass

        self.root.after(80, _prepare_main_hidden)

        t0 = time.monotonic()
        fade = 0.6
        total = 3.0

        def tick():
            t = time.monotonic() - t0
            if t >= total:
                try:
                    # 显示主窗口前做最后一次隐藏适配，避免出现可见跳动
                    self.root.attributes("-alpha", 0.0)
                    self._fit_window_height()
                    self.root.update_idletasks()
                    splash.destroy()
                    self.root.deiconify()
                    self.root.attributes("-alpha", 1.0)
                    self.root.lift()
                    self.root.focus_force()
                    self._start_engine()
                    self.root.after(50, self._poll_events)
                except Exception:
                    try:
                        splash.destroy()
                    except Exception:
                        pass
                    try:
                        self.root.deiconify()
                        self.root.attributes("-alpha", 1.0)
                        self._start_engine()
                        self.root.after(50, self._poll_events)
                    except Exception:
                        pass
                return
            if t < fade:
                alpha = t / fade
            elif t > total - fade:
                alpha = max(0.0, (total - t) / fade)
            else:
                alpha = 1.0
            try:
                splash.attributes("-alpha", alpha)
            except Exception:
                pass
            self.root.after(25, tick)

        tick()

    def _on_root_mousewheel(self, event):
        try:
            if not hasattr(self, "scroll"):
                return
            return self.scroll.handle_wheel(event)
        except Exception:
            return

    def _on_ctrl_mousewheel(self, event):
        try:
            delta = getattr(event, "delta", 0)
            if delta == 0:
                return "break"
            idx = UI_SCALE_OPTIONS.index(_UI_SCALE) if _UI_SCALE in UI_SCALE_OPTIONS else 0
            if delta > 0:
                new_idx = max(0, idx - 1)
            else:
                new_idx = min(len(UI_SCALE_OPTIONS) - 1, idx + 1)
            if new_idx != idx:
                self._apply_ui_scale(UI_SCALE_OPTIONS[new_idx])
            return "break"
        except Exception:
            return "break"

    def _on_root_configure(self, event):
        if event.widget is not self.root:
            return
        try:
            if self._compact_job is not None:
                self.root.after_cancel(self._compact_job)
        except Exception:
            pass
        try:
            self._compact_job = self.root.after(160, self._check_compact_by_height)
        except Exception:
            self._compact_job = None

    def _check_compact_by_height(self):
        self._compact_job = None
        try:
            if self.root.state() == "withdrawn":
                return
            h = self.root.winfo_height()
            if h <= 1:
                return
            compact = h < self._full_req_h
            if compact != self._compact_mode:
                self._set_compact_mode(compact)
        except Exception:
            pass

    def _set_compact_mode(self, compact):
        compact = bool(compact)
        if compact == self._compact_mode and hasattr(self, "log_text"):
            return
        self._compact_mode = compact
        for lbl, kwargs in getattr(self, "_compact_labels", []):
            try:
                if compact:
                    lbl.pack_forget()
                elif lbl.winfo_manager() != "pack":
                    lbl.pack(**kwargs)
            except Exception:
                pass
        try:
            if hasattr(self, "log_text") and not self._log_collapsed:
                self.log_text.configure(height=3 if compact else 5)
        except Exception:
            pass
        if compact and self._guide_open:
            self._guide_open = False
            try:
                self.guide_body.pack_forget()
                self.guide_arrow.configure(text="▸")
                self.guide_btn.configure(text="展开")
            except Exception:
                pass
        try:
            self._refresh_follow_tip()
        except Exception:
            pass
        try:
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
        except Exception:
            pass

    def _apply_ui_scale(self, new_scale):
        global _UI_SCALE
        new_scale = sanitize_ui_scale(new_scale)
        if abs(new_scale - _UI_SCALE) < 1e-6:
            return
        try:
            if self.key_dialog is not None:
                self.key_dialog._on_cancel()
        except Exception:
            pass
        _UI_SCALE = new_scale
        try:
            self.root.tk.call("tk", "scaling", (self._dpi / 72.0) * _UI_SCALE)
        except Exception:
            pass
        self._save_config()
        self._rebuild_ui()
        self._append_log("界面缩放已切换为 %d%%" % int(round(_UI_SCALE * 100)))

    def _cycle_ui_scale(self):
        try:
            idx = UI_SCALE_OPTIONS.index(_UI_SCALE) if _UI_SCALE in UI_SCALE_OPTIONS else 0
        except Exception:
            idx = 0
        self._apply_ui_scale(UI_SCALE_OPTIONS[(idx + 1) % len(UI_SCALE_OPTIONS)])

    def _rebuild_ui(self):
        try:
            if getattr(self, "scroll", None) is not None:
                self.scroll.destroy()
        except Exception:
            pass
        self.logo_img = None
        self._compact_mode = False
        self._compact_labels = []
        self._build_ui()
        self._refresh_pill()
        self._update_toggle_ui()
        self._render_logs()
        self._last_hwnds = None
        try:
            self._scan_windows(False)
        except Exception:
            pass
        self._fit_window_height()

    def _fit_window_height(self):
        try:
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                wa_w, wa_h = wa_r - wa_x, wa_b - wa_y
            else:
                wa_x = wa_y = 0
                wa_w, wa_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            margin_h = scale_px(40)
            margin_w = scale_px(32)
            max_h = max(scale_px(420), wa_h - margin_h)
            max_w = max(scale_px(560), wa_w - margin_w)
            min_w = min(scale_px(640), max_w)
            min_h = min(scale_px(520), max_h)
            self._min_w, self._min_h = min_w, min_h
            try:
                self.root.minsize(min_w, min_h)
                self.root.maxsize(max_w, max_h)
            except Exception:
                pass
            # 先按完整布局测量内容高度，再决定是否进入紧凑模式
            self._set_compact_mode(False)
            self.root.update_idletasks()
            body = getattr(self, "scroll", None)
            full_req = body.body.winfo_reqheight() if body is not None else self.root.winfo_reqheight()
            self._full_req_h = full_req
            compact = max_h < full_req + scale_px(4)
            self._set_compact_mode(compact)
            self.root.update_idletasks()
            req = body.body.winfo_reqheight() if body is not None else self.root.winfo_reqheight()
            target_w = min(max(scale_px(740), min_w), max_w)
            target_h = min(max(req + scale_px(4), min_h), max_h)
            x = wa_x + max(0, (wa_w - target_w) // 2)
            y = wa_y + max(0, (wa_h - target_h) // 2)
            self.root.geometry("%dx%d+%d+%d" % (target_w, target_h, x, y))
            self.root.update_idletasks()
            try:
                if body is not None:
                    body._on_body_configure()
            except Exception:
                pass
        except Exception:
            pass

    def _on_header_configure(self, event):
        """窄窗口时把顶部右侧按钮换到标题下方，避免挤压/截断。"""
        try:
            if event.widget is not self._hdr:
                return
            narrow = event.width < scale_px(620)
            if narrow == self._hdr_narrow:
                return
            self._hdr_narrow = narrow
            if narrow:
                self._hdr_right.grid_configure(row=1, column=0, sticky="w", pady=(scale_px(8), 0))
            else:
                self._hdr_right.grid_configure(row=0, column=1, sticky="ne", pady=0)
        except Exception:
            pass

    # ---------- 界面搭建 ----------
    def _build_ui(self):
        root = self.root
        self._compact_labels = []
        self._hdr_narrow = False
        self.scroll = ScrollFrame(root, bg=UI_BG)
        self.scroll.pack(fill="both", expand=True)
        container = self.scroll.body

        # ---------- 顶部状态栏 ----------
        top_card = Card(container)
        top_card.pack(fill="x", padx=scale_px(16), pady=(scale_px(14), scale_px(8)))
        hdr = top_card.body
        self._hdr = hdr
        hdr.grid_columnconfigure(0, weight=1)
        left = tk.Frame(hdr, bg=UI_CARD)
        left.grid(row=0, column=0, sticky="w")
        self._hdr_left = left
        title_row = tk.Frame(left, bg=UI_CARD)
        title_row.pack(anchor="w")
        try:
            logo_path = find_logo_path()
            if logo_path:
                self.logo_img = tk.PhotoImage(file=logo_path)
                tk.Label(title_row, image=self.logo_img, bg=UI_CARD).pack(
                    side="left", padx=(0, scale_px(8)))
        except Exception:
            self.logo_img = None
        tk.Label(title_row, text=APP_NAME, bg=UI_CARD, fg=UI_TEXT,
                 font=(UI_FONT, 16, "bold")).pack(side="left")
        tk.Label(title_row, text=APP_VERSION, bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9)).pack(side="left", padx=(scale_px(8), scale_px(10)),
                                          pady=(scale_px(5), 0))
        self.status_pill = Pill(title_row, bg=UI_CARD)
        self.status_pill.pack(side="left", padx=(0, scale_px(6)))
        self.admin_pill = Pill(title_row, bg=UI_CARD)
        self.admin_pill.pack(side="left")
        right = tk.Frame(hdr, bg=UI_CARD)
        right.grid(row=0, column=1, sticky="ne")
        self._hdr_right = right
        make_flat_button(right, "⚙ 键位设置", lambda: self._open_key_settings("basic"),
                         "secondary", font=(UI_FONT, 9), padx=10, pady=5).pack(
                             side="left", padx=(0, scale_px(6)))
        make_flat_button(right, "? 使用说明", self._show_guide, "ghost",
                         font=(UI_FONT, 9), padx=8, pady=5).pack(
                             side="left", padx=(0, scale_px(6)))
        self.scale_btn = make_flat_button(
            right, "缩放 %d%%" % int(round(_UI_SCALE * 100)), self._cycle_ui_scale, "ghost",
            font=(UI_FONT, 9), padx=8, pady=5)
        self.scale_btn.pack(side="left")
        try:
            hdr.bind("<Configure>", self._on_header_configure, add="+")
        except Exception:
            pass
        if not is_admin():
            warn_lbl = tk.Label(
                left, text="未获取管理员权限：部分功能可能失败，请关闭后右键“以管理员身份运行”。",
                bg=UI_CARD, fg=UI_WARN, font=(UI_FONT, 9), justify="left", anchor="w")
            warn_lbl.pack(anchor="w", pady=(scale_px(4), 0))
            bind_wraplength(warn_lbl, left, margin=4)

        # ---------- 跟随模式引导条（首次启动/未同步时显示，可关闭） ----------
        self.follow_tip_card = Card(container, pady=10, bg=UI_TIP_BG, border=UI_TIP_BORDER)
        tip = self.follow_tip_card.body
        tip_top = tk.Frame(tip, bg=UI_TIP_BG)
        tip_top.pack(fill="x")
        tip_icon = tk.Label(tip_top, text="ⓘ", bg=UI_TIP_BG, fg=UI_PRIMARY,
                            font=(UI_FONT, 11, "bold"))
        tip_icon.pack(side="left", padx=(0, scale_px(6)), anchor="n", pady=(scale_px(1), 0))
        tip_mid = tk.Frame(tip_top, bg=UI_TIP_BG)
        tip_mid.pack(side="left", fill="x", expand=True)
        tk.Label(tip_mid, text="跟随模式引导", bg=UI_TIP_BG, fg=UI_PRIMARY,
                 font=(UI_FONT, 10, "bold")).pack(anchor="w")
        # 初始安全 wraplength 避免长文本在首次布局前把 Card.body / tip_mid 请求宽度撑大；
        # 绑定到 tip（Card.body，宽度由 Card 强制等于卡片可视宽度）并预留 ⓘ 图标与边距。
        tip_wrap_init = scale_px(300)
        tip_text_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_text_var, bg=UI_TIP_BG, fg=UI_TEXT,
                                font=(UI_FONT, 9), justify="left", anchor="w",
                                wraplength=tip_wrap_init)
        tip_text_lbl.pack(fill="x", anchor="w", pady=(scale_px(1), 0))
        bind_wraplength(tip_text_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        tip_status_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_status_var, bg=UI_TIP_BG,
                                  fg=UI_PRIMARY, font=(UI_FONT, 9, "bold"), justify="left", anchor="w",
                                  wraplength=tip_wrap_init)
        tip_status_lbl.pack(fill="x", anchor="w", pady=(scale_px(4), 0))
        bind_wraplength(tip_status_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        tip_next_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_next_var, bg=UI_TIP_BG,
                                fg=UI_PRIMARY_DARK, font=(UI_FONT, 9, "bold"), justify="left", anchor="w",
                                wraplength=tip_wrap_init)
        bind_wraplength(tip_next_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        self.follow_tip_text_lbl = tip_text_lbl
        self.follow_tip_status_lbl = tip_status_lbl
        self.follow_tip_next_lbl = tip_next_lbl
        tip_btns = tk.Frame(tip, bg=UI_TIP_BG)
        tip_btns.pack(fill="x", pady=(scale_px(6), 0))
        self.follow_copy_btn = tk.Button(
            tip_btns, text="复制跟随宏", command=self._copy_follow_macro_from_tip,
            font=(UI_FONT, 9), bg="#ffffff", fg=UI_PRIMARY, activebackground="#f1f5f9",
            activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=1,
            highlightbackground="#bfdbfe", padx=scale_px(10), pady=scale_px(4), cursor="hand2",
            takefocus=0)
        self.follow_copy_btn.grid(row=0, column=0, sticky="w", padx=(0, scale_px(4)))
        self.follow_settings_btn = tk.Button(
            tip_btns, text="打开键位设置", command=lambda: self._open_key_settings("basic"),
            font=(UI_FONT, 9), bg="#ffffff", fg=UI_PRIMARY, activebackground="#f1f5f9",
            activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=1,
            highlightbackground="#bfdbfe", padx=scale_px(10), pady=scale_px(4), cursor="hand2",
            takefocus=0)
        self.follow_settings_btn.grid(row=0, column=1, sticky="w", padx=(0, scale_px(4)))
        tk.Button(tip_btns, text="知道了", command=lambda: self._dismiss_follow_tip(False),
                  font=(UI_FONT, 9), bg="#ffffff", fg=UI_TEXT, activebackground="#f1f5f9",
                  activeforeground=UI_TEXT, relief="flat", bd=0, highlightthickness=1,
                  highlightbackground="#bfdbfe", padx=scale_px(10), pady=scale_px(4), cursor="hand2",
                  takefocus=0).grid(row=0, column=2, sticky="w", padx=(0, scale_px(4)))
        tk.Button(tip_btns, text="不再提示", command=lambda: self._dismiss_follow_tip(True),
                  font=(UI_FONT, 9), bg=UI_TIP_BG, fg=UI_PRIMARY, activebackground="#dbeafe",
                  activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=0,
                  padx=scale_px(8), pady=scale_px(4), cursor="hand2", takefocus=0).grid(
                      row=0, column=3, sticky="w")

        # ---------- 核心操作区 ----------
        self.act_card = Card(container)
        self.act_card.pack(fill="x", padx=scale_px(16), pady=scale_px(8))
        act_card = self.act_card
        row = tk.Frame(act_card.body, bg=UI_CARD)
        row.pack(fill="x")
        self.toggle_btn = make_flat_button(row, self._toggle_btn_text(), self._toggle, "primary",
                                           font=(UI_FONT, 12, "bold"), padx=22, pady=10)
        self.toggle_btn.grid(row=0, column=0, sticky="w")
        self.follow_btn = make_flat_button(row, self._follow_btn_text(), self._toggle_follow, "secondary",
                                           font=(UI_FONT, 11, "bold"), padx=16, pady=10)
        self.follow_btn.grid(row=0, column=1, sticky="w", padx=(scale_px(10), 0))
        self.btn_test = make_flat_button(row, "发送测试键 F1", self.engine.test_key, "secondary",
                                         font=(UI_FONT, 10), padx=14, pady=10)
        self.btn_test.grid(row=0, column=2, sticky="w", padx=(scale_px(10), 0))
        meta = tk.Frame(act_card.body, bg=UI_CARD)
        meta.pack(fill="x", pady=(scale_px(10), 0))
        tk.Label(meta, textvariable=self.last_sync_var, bg=UI_CARD, fg=UI_SUCCESS,
                 font=(UI_FONT, 9)).pack(side="left")
        tk.Label(meta, text="·", bg=UI_CARD, fg=UI_FAINT).pack(side="left", padx=scale_px(6))
        tk.Label(meta, textvariable=self.window_count_var, bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9)).pack(side="left")
        self.state_hint_lbl = tk.Label(act_card.body, textvariable=self.state_hint_var, bg=UI_CARD,
                                       fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        self.state_hint_lbl.pack(fill="x", anchor="w", pady=(scale_px(6), 0))
        bind_wraplength(self.state_hint_lbl, act_card.body, margin=4)

        # ---------- 窗口选择 ----------
        win_card = Card(container)
        win_card.pack(fill="x", padx=scale_px(16), pady=scale_px(8))
        win_hdr = tk.Frame(win_card.body, bg=UI_CARD)
        win_hdr.pack(fill="x")
        tk.Label(win_hdr, text="窗口选择", bg=UI_CARD, fg=UI_TEXT,
                 font=(UI_FONT, 11, "bold")).pack(side="left")
        make_flat_button(win_hdr, "刷新窗口", self._manual_refresh_windows, "ghost",
                         font=(UI_FONT, 9), padx=8, pady=3).pack(side="right")
        win_desc_wrap = tk.Frame(win_card.body, bg=UI_CARD)
        win_desc_wrap.pack(fill="x")
        win_desc = tk.Label(
            win_desc_wrap, text="自动识别 FF14 窗口；最前面的窗口为主控，其余勾选窗口接收同步。",
            bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        win_desc.pack(fill="x", pady=(scale_px(2), scale_px(4)))
        bind_wraplength(win_desc, win_desc_wrap, margin=4)
        self._compact_labels.append((win_desc, {"fill": "x", "pady": (scale_px(2), scale_px(4))}))
        self.win_container = tk.Frame(win_card.body, bg=UI_CARD)
        self.win_container.pack(fill="x")

        # ---------- 同步选项 ----------
        opt_card = Card(container)
        opt_card.pack(fill="x", padx=scale_px(16), pady=scale_px(8))
        tk.Label(opt_card.body, text="同步选项", bg=UI_CARD, fg=UI_TEXT,
                 font=(UI_FONT, 11, "bold")).pack(anchor="w", pady=(0, scale_px(4)))

        def option_row(title, sub, var):
            r = tk.Frame(opt_card.body, bg=UI_CARD)
            r.pack(fill="x", pady=scale_px(5))
            t = tk.Frame(r, bg=UI_CARD)
            t.pack(side="left", fill="x", expand=True)
            tk.Label(t, text=title, bg=UI_CARD, fg=UI_TEXT, font=(UI_FONT, 10)).pack(anchor="w")
            sub_lbl = tk.Label(t, text=sub, bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9),
                               justify="left", anchor="w")
            sub_lbl.pack(anchor="w")
            bind_wraplength(sub_lbl, r, margin=70)
            self._compact_labels.append((sub_lbl, {"anchor": "w"}))
            Toggle(r, var, bg=UI_CARD).pack(side="right", anchor="center")

        option_row("同步鼠标侧键", "按键 4 / 5 · 需在游戏内绑定为快捷键", self.side_var)
        option_row("同步鼠标视角与滚轮", "右键拖动转镜头 · 滚轮缩放", self.mouse_var)
        option_row("启动时自动开始同步（延迟 5 秒）",
                   "默认关闭；开启后识别到 2 个 FF14 窗口再等约 5 秒自动开启，期间可随时手动开始或停止",
                   self.auto_start_var)
        tk.Frame(opt_card.body, bg=UI_BORDER, height=1).pack(fill="x", pady=scale_px(6))
        opt_info_wrap = tk.Frame(opt_card.body, bg=UI_CARD)
        opt_info_wrap.pack(fill="x")
        opt_info = tk.Label(opt_info_wrap, text="ⓘ 开始前请将两个窗口镜头朝向对齐一致",
                            bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9))
        opt_info.pack(anchor="w")
        self._compact_labels.append((opt_info, {"anchor": "w"}))
        sub_hdr = tk.Frame(opt_card.body, bg=UI_CARD)
        sub_hdr.pack(fill="x", pady=(scale_px(10), scale_px(2)))
        tk.Label(sub_hdr, text="跟随模式相关", bg=UI_CARD, fg=UI_FOLLOW,
                 font=(UI_FONT, 10, "bold")).pack(side="left")
        sub_hdr_sub = tk.Label(sub_hdr, text="主号前台操作，小号执行跟随宏与移动键", bg=UI_CARD, fg=UI_MUTED,
                               font=(UI_FONT, 9))
        sub_hdr_sub.pack(side="left", padx=(scale_px(8), 0))
        self._compact_labels.append((sub_hdr_sub, {"side": "left", "padx": (scale_px(8), 0)}))
        option_row("跟随中按技能等按键自动切回同步", "移动键、空格与放行单键除外；纯修饰键不触发", self.auto_resume_var)
        wl_row = tk.Frame(opt_card.body, bg=UI_CARD, cursor="hand2")
        wl_row.pack(fill="x", pady=(scale_px(4), 0))
        wl_text = tk.Frame(wl_row, bg=UI_CARD, cursor="hand2")
        wl_text.pack(side="left")
        wl_title = tk.Label(wl_text, text="跟随放行单键", bg=UI_CARD, fg=UI_TEXT,
                            font=(UI_FONT, 10), cursor="hand2")
        wl_title.pack(anchor="w")
        wl_sub = tk.Label(wl_text, textvariable=self.wl_summary_var, bg=UI_CARD, fg=UI_MUTED,
                          font=(UI_FONT, 9), cursor="hand2")
        wl_sub.pack(anchor="w")
        wl_btn = make_flat_button(wl_row, "设置 ›", lambda: self._open_key_settings("whitelist"),
                                  "ghost", font=(UI_FONT, 9), padx=8, pady=4)
        wl_btn.pack(side="right", anchor="center")
        for w in (wl_row, wl_text, wl_title, wl_sub):
            w.bind("<Button-1>", lambda e: self._open_key_settings("whitelist"))

        tk.Frame(opt_card.body, bg=UI_BORDER, height=1).pack(fill="x", pady=(scale_px(8), scale_px(6)))
        gm_hdr = tk.Frame(opt_card.body, bg=UI_CARD)
        gm_hdr.pack(fill="x", pady=(0, scale_px(2)))
        tk.Label(gm_hdr, text="场地技能宏", bg=UI_CARD, fg=UI_TEXT,
                 font=(UI_FONT, 10, "bold")).pack(side="left")
        gm_hdr_sub = tk.Label(gm_hdr, text="小号预设 /ac 宏 · 主号按槽位键转发宏键", bg=UI_CARD, fg=UI_MUTED,
                              font=(UI_FONT, 9))
        gm_hdr_sub.pack(side="left", padx=(scale_px(8), 0))
        self._compact_labels.append((gm_hdr_sub, {"side": "left", "padx": (scale_px(8), 0)}))
        gm_row = tk.Frame(opt_card.body, bg=UI_CARD, cursor="hand2")
        gm_row.pack(fill="x", pady=(scale_px(2), 0))
        gm_text = tk.Frame(gm_row, bg=UI_CARD, cursor="hand2")
        gm_text.pack(side="left")
        gm_title = tk.Label(gm_text, text="场地技能宏槽位", bg=UI_CARD, fg=UI_TEXT,
                            font=(UI_FONT, 10), cursor="hand2")
        gm_title.pack(anchor="w")
        gm_sub = tk.Label(gm_text, textvariable=self.ground_summary_var, bg=UI_CARD, fg=UI_MUTED,
                          font=(UI_FONT, 9), cursor="hand2")
        gm_sub.pack(anchor="w")
        gm_btn = make_flat_button(gm_row, "设置 ›", lambda: self._open_key_settings("ground"),
                                  "ghost", font=(UI_FONT, 9), padx=8, pady=4)
        gm_btn.pack(side="right", anchor="center")
        for w in (gm_row, gm_text, gm_title, gm_sub):
            w.bind("<Button-1>", lambda e: self._open_key_settings("ground"))

        tk.Frame(opt_card.body, bg=UI_BORDER, height=1).pack(fill="x", pady=(scale_px(8), scale_px(6)))
        cl_hdr = tk.Frame(opt_card.body, bg=UI_CARD)
        cl_hdr.pack(fill="x")
        tk.Label(cl_hdr, text="自动校准（坐标纠偏）", bg=UI_CARD, fg=UI_TEXT,
                 font=(UI_FONT, 10, "bold")).pack(side="left")
        Toggle(cl_hdr, self.calib_var, bg=UI_CARD).pack(side="right", anchor="center")
        cl_sub = tk.Label(opt_card.body,
                          text="只读游戏内存获取坐标；偏差超阈值时短暂接管跟随者走位，回到阈值内自动交还",
                          bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        cl_sub.pack(anchor="w", pady=(scale_px(2), 0))
        bind_wraplength(cl_sub, opt_card.body, margin=8)
        self._compact_labels.append((cl_sub, {"anchor": "w"}))
        cl_row = tk.Frame(opt_card.body, bg=UI_CARD)
        cl_row.pack(fill="x", pady=(scale_px(6), 0))
        tk.Label(cl_row, text="偏差阈值", bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9)).pack(side="left")
        cl_dev = tk.Spinbox(cl_row, from_=1.5, to=10.0, increment=0.5, width=4,
                            textvariable=self.calib_dev_var, font=(UI_FONT, 9),
                            command=self._apply_calib)
        cl_dev.pack(side="left", padx=(scale_px(4), scale_px(2)))
        cl_dev.bind("<FocusOut>", lambda e: self._apply_calib())
        tk.Label(cl_row, text="码", bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9)).pack(side="left")
        tk.Label(cl_row, text="距离策略", bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9)).pack(side="left", padx=(scale_px(12), 0))
        cl_combo = ttk.Combobox(cl_row, textvariable=self.calib_strategy_var, width=16,
                                state="readonly", font=(UI_FONT, 9),
                                values=tuple(CALIB_STRATEGY_LABELS.values()))
        cl_combo.pack(side="left", padx=(scale_px(4), 0))
        cl_combo.bind("<<ComboboxSelected>>", lambda e: self._apply_calib())
        cl_state = tk.Label(opt_card.body, textvariable=self.calib_status_var, bg=UI_CARD,
                            fg=UI_MUTED, font=(UI_FONT, 9), justify="left", anchor="w")
        cl_state.pack(anchor="w", pady=(scale_px(4), 0))
        bind_wraplength(cl_state, opt_card.body, margin=8)
        self._compact_labels.append((cl_state, {"anchor": "w"}))

        # ---------- 运行日志 ----------
        log_card = Card(container)
        log_card.pack(fill="x", padx=scale_px(16), pady=scale_px(8))
        log_hdr = tk.Frame(log_card.body, bg=UI_CARD)
        log_hdr.pack(fill="x")
        tk.Label(log_hdr, text="运行日志", bg=UI_CARD, fg=UI_TEXT,
                 font=(UI_FONT, 11, "bold")).pack(side="left")
        self.btn_log_toggle = make_flat_button(log_hdr, "收起", self._toggle_log_panel, "ghost",
                                               font=(UI_FONT, 9), padx=6, pady=2)
        self.btn_log_toggle.pack(side="right")
        make_flat_button(log_hdr, "复制", self._copy_logs, "ghost",
                         font=(UI_FONT, 9), padx=6, pady=2).pack(side="right")
        make_flat_button(log_hdr, "清空", self._clear_logs, "ghost",
                         font=(UI_FONT, 9), padx=6, pady=2).pack(side="right")
        vf = tk.Frame(log_hdr, bg=UI_CARD)
        vf.pack(side="right", padx=(0, scale_px(8)))
        tk.Label(vf, text="详细日志", bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9)).pack(side="left", padx=(0, scale_px(4)))
        Toggle(vf, self.verbose_var, bg=UI_CARD, width=34, height=18).pack(side="left")
        self.log_text = tk.Text(
            log_card.body, height=5, bg="#0f172a", fg="#e2e8f0", insertbackground="#e2e8f0",
            relief="flat", bd=0, highlightthickness=0, font=(UI_MONO, 9), wrap="word",
            state="disabled", padx=scale_px(10), pady=scale_px(8), spacing1=1)
        self.log_text.tag_configure("ts", foreground="#64748b")
        self.log_text.tag_configure("info", foreground="#e2e8f0")
        self.log_text.tag_configure("ok", foreground="#86efac")
        self.log_text.tag_configure("warn", foreground="#fbbf24")
        self.log_text.tag_configure("count", foreground="#fb923c")
        if not self._log_collapsed:
            self.log_text.pack(fill="x", pady=(scale_px(8), 0))
        else:
            self.btn_log_toggle.configure(text="展开")

        # ---------- 高级说明折叠面板 ----------
        guide_card = Card(container)
        guide_card.pack(fill="x", padx=scale_px(16), pady=(scale_px(8), scale_px(6)))
        gh = tk.Frame(guide_card.body, bg=UI_CARD, cursor="hand2")
        gh.pack(fill="x")
        self.guide_arrow = tk.Label(gh, text="▸", bg=UI_CARD, fg=UI_PRIMARY,
                                    font=(UI_FONT, 10, "bold"), cursor="hand2")
        self.guide_arrow.pack(side="left")
        g_title = tk.Label(gh, text="高级说明 / 使用指南", bg=UI_CARD, fg=UI_TEXT,
                           font=(UI_FONT, 10, "bold"), cursor="hand2")
        g_title.pack(side="left", padx=(scale_px(4), scale_px(8)))
        g_sub = tk.Label(gh, text="Raw Input · DirectInput · 跟随模式 · 场地技能宏 · 权限与排查", bg=UI_CARD,
                         fg=UI_MUTED, font=(UI_FONT, 9), cursor="hand2", justify="left", anchor="w")
        g_sub.pack(side="left")
        bind_wraplength(g_sub, gh, margin=170)
        self._compact_labels.append((g_sub, {"side": "left"}))
        self.guide_btn = make_flat_button(gh, "展开", self._toggle_guide_panel, "ghost",
                                          font=(UI_FONT, 9), padx=6, pady=2)
        self.guide_btn.pack(side="right")
        for w in (gh, self.guide_arrow, g_title, g_sub):
            w.bind("<Button-1>", lambda e: self._toggle_guide_panel())
        self.guide_body = tk.Frame(guide_card.body, bg=UI_CARD)
        self.guide_text = tk.Text(
            self.guide_body, height=11, bg="#f8fafc", fg=UI_TEXT, relief="flat", bd=0,
            highlightthickness=0, font=(UI_FONT, 9), wrap="word", padx=scale_px(10), pady=scale_px(8))
        self.guide_text.insert("1.0", guide_text())
        self.guide_text.config(state="disabled")
        self.guide_text.pack(fill="x")
        if self._guide_open:
            self.guide_body.pack(fill="x", pady=(scale_px(8), 0))
            self.guide_arrow.configure(text="▾")
            self.guide_btn.configure(text="收起")

        footer_lbl = tk.Label(container, text="作者：%s  ·  开源协议：%s" % (APP_AUTHORS, APP_LICENSE),
                              bg=UI_BG, fg=UI_FAINT, font=(UI_FONT, 9))
        footer_pack = {"pady": (scale_px(2), scale_px(10))}
        footer_lbl.pack(**footer_pack)
        self._compact_labels.append((footer_lbl, footer_pack))
        self._refresh_shortcut_texts()
        self._refresh_follow_tip()

    def _bind_vars(self):
        self.side_var.trace_add("write", lambda *a: self._apply_side_sync())
        self.mouse_var.trace_add("write", lambda *a: self._apply_mouse_sync())
        self.auto_resume_var.trace_add("write", lambda *a: self._apply_auto_resume())
        self.auto_start_var.trace_add("write", lambda *a: self._apply_auto_start())
        self.calib_var.trace_add("write", lambda *a: self._apply_calib())
        self.verbose_var.trace_add("write", lambda *a: setattr(self.engine, "verbose", bool(self.verbose_var.get())))

    def _apply_side_sync(self):
        self.engine.set_side_sync(bool(self.side_var.get()))

    def _apply_mouse_sync(self):
        self.engine.set_mouse_sync(bool(self.mouse_var.get()))

    def _apply_auto_resume(self):
        self.engine.set_auto_resume(bool(self.auto_resume_var.get()))
        self._save_config()

    def _apply_auto_start(self):
        self.auto_start_sync = bool(self.auto_start_var.get())
        self._save_config()
        if self.auto_start_sync:
            self._auto_started = False  # 用户主动开启开关，允许本次运行内重新调度
            self._schedule_auto_start()
        else:
            self._cancel_auto_start()

    def _apply_calib(self):
        """应用自动校准设置：阈值与策略保存到配置，开关即时生效。"""
        strategy = CALIB_LABEL_TO_STRATEGY.get(self.calib_strategy_var.get(),
                                               self.calib_strategy_default)
        dev = sanitize_calib_deviation(self.calib_dev_var.get())
        self.calib_dev_var.set("%.1f" % dev)
        self.engine.set_calib(bool(self.calib_var.get()), strategy, dev)
        self._save_config()

    # ---------- 状态与文案 ----------
    @staticmethod
    def _hk_suffix(mods, vk):
        return (" (%s)" % format_hotkey(mods, vk)) if vk else ""

    def _toggle_btn_text(self):
        if self.engine.enabled:
            return "停止同步" + self._hk_suffix(self.hotkey_mods, self.hotkey_vk)
        return "开始同步" + self._hk_suffix(self.hotkey_mods, self.hotkey_vk)

    def _follow_btn_text(self):
        if self.engine.follow_mode:
            return "退出跟随模式" + self._hk_suffix(self.follow_hotkey_mods, self.follow_hotkey_vk)
        return "跟随模式" + self._hk_suffix(self.follow_hotkey_mods, self.follow_hotkey_vk)

    def _main_slot_label(self):
        try:
            fg = user32.GetForegroundWindow()
            for i, h in enumerate(self.win_vars.keys(), start=1):
                if h == fg:
                    return "%d号位" % i
        except Exception:
            pass
        return "当前前台"

    def _update_state_hint(self):
        try:
            hk_sync = format_binding(self.hotkey_mods, self.hotkey_vk)
            hk_follow = format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk)
            slot = self._main_slot_label()
            if self.engine.enabled and self.engine.follow_mode:
                text = "当前：跟随中（主控 %s，已暂停键盘/侧键转发） · %s 退出跟随模式 · %s 停止同步" % (
                    slot, hk_follow, hk_sync)
                color = UI_FOLLOW
            elif self.engine.enabled:
                text = "当前：同步中（主控 %s，完整映射） · %s 开启跟随模式 · %s 停止同步" % (
                    slot, hk_follow, hk_sync)
                color = UI_MUTED
            else:
                tip_visible = (not self.follow_tip_dismissed) and (not self._tip_hidden_session)
                if tip_visible:
                    text = "当前：未开启同步 · 开始同步后按 %s 或点上方“跟随模式”按钮开启。" % hk_follow
                    color = UI_MUTED
                else:
                    text = "跟随模式：主号前台正常操作，小号只执行跟随宏与移动键。开始同步后按 %s 或点上方“跟随模式”按钮开启。" % hk_follow
                    color = UI_PRIMARY_DARK
            self.state_hint_var.set(text)
            if hasattr(self, "state_hint_lbl"):
                self.state_hint_lbl.configure(fg=color)
        except Exception:
            pass

    def _refresh_follow_tip_text(self):
        hk_follow = format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk)
        hk_macro = format_binding(self.follow_macro_mods, self.follow_macro_vk)
        # 拆成两行短句，避免超长 → 串在窄卡片里换行后糊成一团
        steps = ("① 复制跟随宏 → ② 小号粘贴到游戏宏并绑定热键 → ③ 在「键位设置」录制跟随宏键\n"
                 "④ 设置「跟随模式」快捷键 → ⑤ 开启同步后按跟随模式键")
        macro_set = bool(self.follow_macro_vk)
        follow_set = bool(self.follow_hotkey_vk)
        if not macro_set:
            status = "当前尚未设置「跟随宏键」：请先复制宏并在小号游戏内绑定，再回来录制「跟随宏键」。"
        elif not follow_set:
            status = "当前跟随宏键：%s；下一步请设置「跟随模式」快捷键。" % hk_macro
        else:
            status = "已就绪：跟随宏键 %s，跟随模式键 %s。开启同步后按跟随模式键即可进入跟随模式。" % (
                hk_macro, hk_follow)
        self.follow_tip_text_var.set(steps)
        self.follow_tip_status_var.set(status)
        # 下一步提示为空时隐藏 Label，避免空行占位与正文/状态行粘连
        try:
            next_lbl = getattr(self, "follow_tip_next_lbl", None)
            if self._follow_tip_copied:
                self.follow_tip_next_var.set(FOLLOW_MACRO_TIP_NEXT)
                if next_lbl is not None and next_lbl.winfo_manager() != "pack":
                    next_lbl.pack(fill="x", anchor="w", pady=(scale_px(4), 0))
            else:
                self.follow_tip_next_var.set("")
                if next_lbl is not None and next_lbl.winfo_manager() == "pack":
                    next_lbl.pack_forget()
        except Exception:
            pass
        try:
            if hasattr(self, "follow_copy_btn"):
                if macro_set:
                    self.follow_copy_btn.grid_remove()
                else:
                    self.follow_copy_btn.grid()
            # “打开键位设置”始终保留：已就绪时也方便进入修改键位，避免按钮行残缺
            if hasattr(self, "follow_settings_btn"):
                self.follow_settings_btn.grid()
        except Exception:
            pass

    def _copy_follow_macro_from_tip(self):
        def done():
            self._follow_tip_copied = True
            self._refresh_follow_tip_text()
        copy_follow_macro(self.root, self.follow_copy_btn, self._append_log,
                          restore_text="复制跟随宏", on_done=done)

    def _refresh_follow_tip(self):
        show = ((not self.follow_tip_dismissed) and (not self._tip_hidden_session)
                and (not self.engine.enabled) and (not self._compact_mode))
        try:
            if show and not self._tip_shown:
                self._refresh_follow_tip_text()
                self.follow_tip_card.pack(fill="x", padx=scale_px(16),
                                          pady=(0, scale_px(8)), before=self.act_card)
                self._tip_shown = True
            elif (not show) and self._tip_shown:
                self.follow_tip_card.pack_forget()
                self._tip_shown = False
        except Exception:
            pass

    def _dismiss_follow_tip(self, permanent=False):
        if permanent:
            self.follow_tip_dismissed = True
            self._save_config()
        else:
            self._tip_hidden_session = True
        self._follow_tip_copied = False
        self._refresh_follow_tip_text()
        self._refresh_follow_tip()
        self._update_state_hint()

    def _refresh_wl_summary(self):
        count = sum(1 for e in self.follow_whitelist if normalize_wl_entry(e)[1])
        self.wl_summary_var.set("已设 %d/%d · 空格固定放行" % (count, FOLLOW_WL_SLOTS))

    def _refresh_ground_summary(self):
        count = sum(1 for s in self.ground_macros if s.get("vk"))
        if count:
            self.ground_summary_var.set("已配置 %d/%d · 默认占位符 <t>（选中目标放目标脚下）" % (
                count, GROUND_MACRO_SLOTS))
        else:
            self.ground_summary_var.set("未配置 · 最多 %d 个槽位 · 默认占位符 <t>" % GROUND_MACRO_SLOTS)

    def _refresh_shortcut_texts(self):
        self._refresh_wl_summary()
        self._refresh_ground_summary()
        self._refresh_follow_tip_text()
        try:
            if hasattr(self, "scale_btn"):
                self.scale_btn.configure(text="缩放 %d%%" % int(round(_UI_SCALE * 100)))
        except Exception:
            pass
        self._update_toggle_ui()

    def _set_btn_style(self, b, bg, active_bg, fg="#ffffff", border=None):
        border = border or bg
        try:
            b.configure(bg=bg, activebackground=active_bg, fg=fg, activeforeground=fg,
                        highlightbackground=border, highlightcolor=border)
        except Exception:
            pass

        def on_enter(_e):
            try:
                b.configure(bg=active_bg)
            except Exception:
                pass

        def on_leave(_e):
            try:
                b.configure(bg=bg)
            except Exception:
                pass

        b.bind("<Enter>", on_enter)
        b.bind("<Leave>", on_leave)

    def _refresh_pill(self):
        warn = time.monotonic() < self._pill_warn_until
        sig = (is_admin(), self._hook_failed, warn, self.engine.enabled, self.engine.follow_mode)
        if sig == self._pill_sig:
            return
        self._pill_sig = sig
        if is_admin():
            self.admin_pill.set("管理员：已获取", "#ffffff", UI_SUCCESS)
        else:
            self.admin_pill.set("管理员：未获取", "#92400e", "#fde68a")
        if self._hook_failed:
            self.status_pill.set("异常", "#ffffff", UI_DANGER)
        elif warn:
            self.status_pill.set("异常", "#ffffff", UI_WARN)
        elif self.engine.enabled and self.engine.follow_mode:
            self.status_pill.set("跟随模式", "#ffffff", UI_FOLLOW)
        elif self.engine.enabled:
            self.status_pill.set("同步中", "#ffffff", UI_SUCCESS)
        elif not is_admin():
            self.status_pill.set("权限不足", "#92400e", "#fde68a")
        else:
            self.status_pill.set("未开启", "#ffffff", UI_FAINT)

    def _update_toggle_ui(self):
        e = self.engine
        try:
            self.toggle_btn.configure(text=self._toggle_btn_text())
            self.follow_btn.configure(text=self._follow_btn_text())
            sec = ("#f8fafc", "#e2e8f0", UI_TEXT, "#cbd5e1")
            if e.enabled:
                # 同步中：停止同步降为次级按钮，主操作是“跟随模式”
                self._set_btn_style(self.toggle_btn, *sec)
                if e.follow_mode:
                    self._set_btn_style(self.follow_btn, UI_FOLLOW, UI_FOLLOW_DARK, "#ffffff")
                else:
                    self._set_btn_style(self.follow_btn, UI_PRIMARY, UI_PRIMARY_DARK, "#ffffff")
            else:
                # 未同步：开始同步为主按钮；跟随模式按钮常驻，点击会提示先开始同步
                self._set_btn_style(self.toggle_btn, UI_PRIMARY, UI_PRIMARY_DARK, "#ffffff")
                self._set_btn_style(self.follow_btn, *sec)
        except Exception:
            pass
        self._update_state_hint()
        self._refresh_follow_tip()
        self._refresh_pill()

    def _update_window_count(self):
        total = len(self.win_vars)
        sel = sum(1 for v in self.win_vars.values() if v.get())
        self.window_count_var.set("已选窗口 %d/%d" % (sel, total))
        self._update_state_hint()

    # ---------- 日志（聚合/高亮） ----------
    @staticmethod
    def _classify_log(text):
        if "已自动解除" in text or "已解除" in text or "已尝试解除" in text or "已保存" in text:
            return "ok"
        if text.startswith("异常检测") or any(k in text for k in ("失败", "异常", "错误", "冲突", "崩溃")):
            return "warn"
        if text.startswith("提示") or "请先" in text or "未检测到" in text:
            return "warn"
        return "info"

    def _render_logs(self):
        if not hasattr(self, "log_text"):
            return
        try:
            self.log_text.config(state="normal")
            self.log_text.delete("1.0", "end")
            for rec in self._log_records:
                self.log_text.insert("end", "[%s] " % rec["t"], ("ts",))
                self.log_text.insert("end", rec["text"], (rec["level"],))
                if rec["count"] > 1:
                    self.log_text.insert("end", "  ×%d" % rec["count"], ("count",))
                if rec.get("resolved"):
                    self.log_text.insert("end", "（已自动解除）", ("ok",))
                self.log_text.insert("end", "\n")
            self.log_text.config(state="disabled")
            self.log_text.see("end")
        except Exception:
            pass

    def _append_log(self, text):
        stamp = time.strftime("%H:%M:%S")
        if _log_fp is not None:
            try:
                _log_fp.write("[%s] %s\n" % (stamp, text))
            except Exception:
                pass
        level = self._classify_log(text)
        now = time.time()
        norm = re.sub(r"\d+", "#", text)
        merged = False
        if level != "info" and self._last_log_norm == norm and now - self._last_log_ts <= 4.0 and self._log_records:
            rec = self._log_records[-1]
            rec["count"] += 1
            rec["t"] = stamp
            rec["ts"] = now
            merged = True
        if not merged:
            if ("已自动解除" in text or "已解除" in text or "已恢复" in text) and self._log_records:
                for rec in reversed(self._log_records[-5:]):
                    if rec["level"] == "warn" and not rec.get("resolved") and now - rec.get("ts", now) <= 5.0:
                        rec["resolved"] = True
                        break
            self._log_records.append({
                "t": stamp, "ts": now, "text": text, "level": level,
                "count": 1, "resolved": False,
            })
            if len(self._log_records) > 300:
                self._log_records.pop(0)
            self._last_log_norm = norm if level != "info" else None
        self._last_log_ts = now
        self._render_logs()

    def _clear_logs(self):
        self._log_records = []
        self._last_log_norm = None
        self._render_logs()

    def _copy_logs(self):
        lines = []
        for rec in self._log_records:
            line = "[%s] %s" % (rec["t"], rec["text"])
            if rec["count"] > 1:
                line += " ×%d" % rec["count"]
            if rec.get("resolved"):
                line += "（已自动解除）"
            lines.append(line)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(lines))
            self.root.update()
        except Exception:
            pass

    def _toggle_log_panel(self):
        self._log_collapsed = not self._log_collapsed
        try:
            if self._log_collapsed:
                self.log_text.pack_forget()
                self.btn_log_toggle.configure(text="展开")
            else:
                self.log_text.pack(fill="x", pady=(scale_px(8), 0))
                self.log_text.configure(height=3 if self._compact_mode else 5)
                self.btn_log_toggle.configure(text="收起")
        except Exception:
            pass

    def _toggle_guide_panel(self):
        self._guide_open = not self._guide_open
        try:
            if self._guide_open:
                self.guide_body.pack(fill="x", pady=(scale_px(8), 0))
                self.guide_arrow.configure(text="▾")
                self.guide_btn.configure(text="收起")
            else:
                self.guide_body.pack_forget()
                self.guide_arrow.configure(text="▸")
                self.guide_btn.configure(text="展开")
        except Exception:
            pass

    # ---------- 弹窗 ----------
    def _show_guide(self):
        if self._guide_modal is not None:
            try:
                if self._guide_modal.winfo_exists():
                    self._guide_modal.lift()
                    self._guide_modal.focus_force()
                    return
            except Exception:
                pass
            self._guide_modal = None
        top = tk.Toplevel(self.root)
        top.title("使用说明")
        top.configure(bg=UI_BG)
        top.geometry("620x620")
        top.minsize(520, 460)
        top.transient(self.root)
        self._guide_modal = top
        tk.Label(top, text="使用说明 / 高级说明", bg=UI_BG, fg=UI_TEXT,
                 font=(UI_FONT, 14, "bold")).pack(anchor="w", padx=20, pady=(16, 2))
        tk.Label(top, text="主界面只保留精简提示，完整说明集中在这里。", bg=UI_BG,
                 fg=UI_MUTED, font=(UI_FONT, 9)).pack(anchor="w", padx=20, pady=(0, 8))
        card = tk.Frame(top, bg=UI_CARD, highlightthickness=1, highlightbackground=UI_BORDER)
        card.pack(fill="both", expand=True, padx=16, pady=(0, 8))
        txt = tk.Text(card, bg="#f8fafc", fg=UI_TEXT, relief="flat", bd=0, highlightthickness=0,
                      font=(UI_FONT, 9), wrap="word", padx=10, pady=8)
        sb = tk.Scrollbar(card, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        txt.insert("1.0", guide_text())
        txt.config(state="disabled")
        make_flat_button(top, "关闭", top.destroy, "primary", font=(UI_FONT, 10, "bold"),
                         padx=20, pady=7).pack(pady=(0, 14))

    def _open_key_settings(self, tab="basic"):
        if self.key_dialog is not None:
            try:
                self.key_dialog.top.lift()
                self.key_dialog._switch_tab(tab)
                self.key_dialog.top.focus_force()
            except Exception:
                self.key_dialog = None
            if self.key_dialog is not None:
                return
        self.key_dialog = KeySettingsDialog(self, tab)

    def apply_key_settings(self, cfg):
        self.hotkey_mods = int(cfg["hotkey_mods"])
        self.hotkey_vk = int(cfg["hotkey_vk"])
        self.follow_hotkey_mods = int(cfg["follow_hotkey_mods"])
        self.follow_hotkey_vk = int(cfg["follow_hotkey_vk"])
        self.follow_macro_mods = int(cfg["follow_macro_mods"])
        self.follow_macro_vk = int(cfg["follow_macro_vk"])
        self.test_hotkey_mods = int(cfg.get("test_hotkey_mods", 0))
        self.test_hotkey_vk = int(cfg.get("test_hotkey_vk", 0))
        self.follow_whitelist = sanitize_whitelist(cfg.get("follow_whitelist", []))
        self.move_keys = sanitize_move_keys(cfg.get("move_keys", self.move_keys))
        self.ground_macros = sanitize_ground_macros(cfg.get("ground_macros", self.ground_macros))
        self.engine.set_hotkeys(
            self.hotkey_mods, self.hotkey_vk,
            self.follow_hotkey_mods, self.follow_hotkey_vk,
            self.follow_macro_mods, self.follow_macro_vk,
            self.test_hotkey_mods, self.test_hotkey_vk,
        )
        self.engine.set_follow_whitelist(self.follow_whitelist)
        self.engine.set_move_keys(self.move_keys)
        self.engine.set_ground_macros(self.ground_macros)
        self._save_config()
        self._follow_tip_copied = False
        self._refresh_shortcut_texts()
        wl_desc = "、".join(format_wl_entry(m, v) for m, v in self.follow_whitelist if v) or "无"
        move_desc = "/".join(vk_display_name(v, 0, False) for v in self.move_keys if v) or "无"
        gm_count = sum(1 for s in self.ground_macros if s.get("vk"))
        self._append_log("键位设置已更新：开始/停止=%s，跟随模式=%s，跟随宏=%s，发送测试键=%s，放行单键=空格+%s，移动键=%s，场地技能宏=%d 个" % (
            format_binding(self.hotkey_mods, self.hotkey_vk),
            format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk),
            format_binding(self.follow_macro_mods, self.follow_macro_vk),
            format_binding(self.test_hotkey_mods, self.test_hotkey_vk),
            wl_desc,
            move_desc,
            gm_count,
        ))
        if gm_count:
            self._append_log("场地技能宏已更新：%s" % "；".join(
                format_ground_slot_brief(i, s) for i, s in enumerate(self.ground_macros) if s.get("vk")))

    # ---------- 引擎启动与事件轮询 ----------
    def _start_engine(self):
        self.engine.set_side_sync(bool(self.side_var.get()))
        self.engine.set_mouse_sync(bool(self.mouse_var.get()))
        self.engine.start()
        self._append_log("程序已启动，正在监听键盘（%s 开关同步，%s 跟随模式）" % (
            format_binding(self.hotkey_mods, self.hotkey_vk),
            format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk)))
        if not is_admin():
            self._append_log("提示：当前不是管理员身份；若按键发不出去或鼠标同步注入失败，请关闭后用“启动.cmd”重新打开")
        self._refresh_pill()
        self._refresh_windows()
        # 启动时自动开始同步：默认关闭；只有用户在“同步选项”中主动开启才生效，并等待窗口稳定后再开始
        if self.auto_start_sync:
            self._schedule_auto_start()

    def _cancel_auto_start(self):
        job = self._auto_start_job
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
            self._auto_start_job = None

    def _schedule_auto_start(self):
        if not self.auto_start_sync or self._auto_started or self.engine.enabled:
            return
        if self._auto_start_job is not None:
            return
        targets = [h for h, v in self.win_vars.items() if v.get()]
        if len(targets) < 2:
            return
        self._auto_start_job = self.root.after(AUTO_START_DELAY_MS, self._try_auto_start)

    def _try_auto_start(self):
        self._auto_start_job = None
        if not self.auto_start_sync or self._auto_started or self.engine.enabled:
            return
        targets = [h for h, v in self.win_vars.items() if v.get()]
        if len(targets) < 2:
            return
        self._auto_started = True
        self._append_log("自动模式：已等待 %d 秒并确认 %d 个 FF14 窗口，现自动开启同步与坐标校准（可随时手动停止）"
                         % (AUTO_START_DELAY_MS // 1000, len(targets)))
        self.engine.set_enabled(True)
        self._update_toggle_ui()

    def _poll_events(self):
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "toggle":
                    self._toggle()
                elif kind == "toggle_follow":
                    self._toggle_follow()
                elif kind == "follow_mode":
                    self._update_toggle_ui()
                elif kind == "calib":
                    self.calib_status_var.set(ev[1])
                elif kind == "sync_auto_stopped":
                    self._auto_started = True
                    self._cancel_auto_start()
                    self._update_toggle_ui()
                elif kind in ("hotkey_captured", "hotkey_cancel", "hotkey_conflict"):
                    dlg = self.key_dialog
                    if dlg is not None:
                        try:
                            dlg.handle_capture(ev)
                        except Exception as e:
                            self._append_log("键位录制处理异常：%s" % e)
                elif kind == "test_key":
                    self.engine.test_key()
                elif kind == "log":
                    text = ev[1]
                    if text.startswith("异常检测"):
                        self._pill_warn_until = time.monotonic() + 4.0
                        self._refresh_pill()
                    self._append_log(text)
                elif kind == "status":
                    msg = ev[1]
                    if msg.startswith("最近同步："):
                        rest = msg[len("最近同步："):]
                        self.last_sync_var.set("最近同步：%s  %s" % (time.strftime("%H:%M:%S"), rest))
                    else:
                        self.last_sync_var.set(msg)
                elif kind == "hook_failed":
                    self._hook_failed = True
                    self._refresh_pill()
        except queue.Empty:
            pass
        try:
            self._refresh_pill()
        except Exception:
            pass
        self.root.after(40, self._poll_events)

    # ---------- 同步开关 ----------
    def _toggle(self):
        # 用户手动开关后，不再执行启动自动开始（避免停止后又自动弹回）
        self._auto_started = True
        self._cancel_auto_start()
        new_state = not self.engine.enabled
        self.engine.set_enabled(new_state)
        self._update_toggle_ui()

    def _toggle_follow(self):
        self.engine.toggle_follow_mode()
        self._update_toggle_ui()

    def _save_config(self):
        save_config({
            "hotkey_mods": self.hotkey_mods, "hotkey_vk": self.hotkey_vk,
            "follow_hotkey_mods": self.follow_hotkey_mods, "follow_hotkey_vk": self.follow_hotkey_vk,
            "follow_macro_mods": self.follow_macro_mods, "follow_macro_vk": self.follow_macro_vk,
            "test_hotkey_mods": self.test_hotkey_mods, "test_hotkey_vk": self.test_hotkey_vk,
            "follow_whitelist": list(self.follow_whitelist),
            "move_keys": list(self.move_keys),
            "auto_resume": bool(self.auto_resume_var.get()),
            "calib_enabled": bool(self.calib_var.get()),
            "calib_strategy": CALIB_LABEL_TO_STRATEGY.get(
                self.calib_strategy_var.get(), self.calib_strategy_default),
            "calib_deviation": sanitize_calib_deviation(self.calib_dev_var.get()),
            "auto_start_sync": bool(self.auto_start_var.get()),
            "follow_tip_dismissed": bool(self.follow_tip_dismissed),
            "ground_macros": [dict(s) for s in self.ground_macros],
            "ui_scale": float(_UI_SCALE),
        })

    # ---------- 窗口识别 ----------
    def _refresh_windows(self):
        self._scan_windows(False)
        self.root.after(800, self._refresh_windows)

    def _manual_refresh_windows(self):
        self._scan_windows(True)

    def _scan_windows(self, manual=False):
        try:
            wins = enumerate_ffxiv_windows()
            hwnds = [w[0] for w in wins]
            if hwnds != self._last_hwnds:
                self._rebuild_window_rows(wins)
                self._last_hwnds = hwnds
                if wins:
                    self._append_log("检测到 %d 个 FF14 窗口：%s" % (
                        len(wins), "、".join("PID %d" % w[1] for w in wins)))
                else:
                    self._append_log("未检测到 FF14 窗口（class=%s）" % FFXIV_CLASS)
            elif manual:
                self._append_log("已刷新窗口列表：当前 %d 个 FF14 窗口" % len(wins))
            fg = user32.GetForegroundWindow()
            for hwnd, label in self.marker_labels.items():
                label.configure(text="当前前台" if hwnd == fg else "")
            self._update_window_count()
            if self.auto_start_sync:
                self._schedule_auto_start()
        except Exception as e:
            self._append_log("刷新窗口列表异常：%s" % e)

    def _rebuild_window_rows(self, wins):
        for child in self.win_container.winfo_children():
            child.destroy()
        self.win_vars.clear()
        self.marker_labels.clear()
        if not wins:
            tk.Label(self.win_container, text="未检测到 FF14 窗口，请先启动游戏客户端。",
                     bg=UI_CARD, fg=UI_MUTED, font=(UI_FONT, 9)).pack(anchor="w", pady=4)
            self.engine.set_targets([])
            self._update_window_count()
            return
        for idx, (hwnd, pid, title) in enumerate(wins, start=1):
            row = tk.Frame(self.win_container, bg=UI_CARD)
            row.pack(fill="x", pady=scale_px(2))
            var = tk.BooleanVar(value=self.checked.get(hwnd, True))
            self.win_vars[hwnd] = var
            cb = tk.Checkbutton(
                row, variable=var, command=lambda h=hwnd: self._on_check_toggled(h),
                bg=UI_CARD, activebackground=UI_CARD, selectcolor="#ffffff",
                highlightthickness=0, bd=0, cursor="hand2")
            cb.pack(side="left")
            tk.Label(row, text="%d号位" % idx, bg=UI_CARD, fg=UI_TEXT,
                     font=(UI_FONT, 10, "bold")).pack(side="left", padx=(scale_px(2), scale_px(10)))
            tk.Label(row, text="PID %d" % pid, bg=UI_CARD, fg=UI_TEXT,
                     font=(UI_FONT, 9)).pack(side="left", padx=(0, scale_px(12)))
            tk.Label(row, text="句柄 0x%X" % hwnd, bg=UI_CARD, fg=UI_MUTED,
                     font=(UI_FONT, 9)).pack(side="left")
            mark = tk.Label(row, text="", bg=UI_CARD, fg=UI_SUCCESS,
                            font=(UI_FONT, 9, "bold"))
            mark.pack(side="right", padx=(scale_px(6), scale_px(4)))
            self.marker_labels[hwnd] = mark
        self._apply_targets()

    def _on_check_toggled(self, hwnd):
        var = self.win_vars.get(hwnd)
        if var is not None:
            self.checked[hwnd] = bool(var.get())
        self._apply_targets()

    def _apply_targets(self):
        targets = [h for h, v in self.win_vars.items() if v.get()]
        self.engine.set_targets(targets)
        self._update_window_count()

    # ---------- 退出 ----------
    def _on_close(self):
        try:
            if self.key_dialog is not None:
                self.key_dialog._on_cancel()
        except Exception:
            pass
        try:
            self.engine.stop()
        except Exception:
            pass
        release_cursor_clip()
        try:
            self.root.destroy()
        except Exception:
            pass


def main():
    global _mutex_handle
    # 启动最早处开启高 DPI 感知（创建任何 Tk 窗口之前）
    enable_dpi_awareness()
    _mutex_handle = kernel32.CreateMutexW(None, False, "Global\\FFXIVKeysync_SingleInstance")
    if not _mutex_handle or ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showinfo(APP_NAME, "%s 已经在运行，请勿重复打开。" % APP_NAME)
            root.destroy()
        except Exception:
            pass
        return
    app = App()
    app.root.mainloop()


if __name__ == "__main__":
    main()
