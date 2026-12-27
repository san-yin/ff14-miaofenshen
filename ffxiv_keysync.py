# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# 狒狒猫分身 v2.6.1 —— 作者：三音 & Trae AI & DeepSeek 大肥鱼 & 千问大小姐
"""FF14 双开按键同步与坐标自动校准

同一台电脑双开 FF14 时，把当前最前面的 FF14 窗口收到的键盘按键、鼠标侧键、
以及右键拖动的镜头移动/滚轮缩放同步发送给其他勾选的 FF14 窗口。
- 键盘、组合键、鼠标侧键：通过后台窗口消息发送，不抢焦点；
- 鼠标视角/滚轮：对游戏进程做轻量 DirectInput 注入（只挂 GetDeviceData），
  把前台真实鼠标事件原样转发给后台窗口；关闭同步/退出程序时自动恢复；
- v2.1.2 自动校准：通过只读方式读取各客户端角色坐标/镜头/地图（OpenProcess +
  ReadProcessMemory，不写入游戏内存），偏差超阈值时短暂接管跟随者走位纠偏，
  支持短距直线与远距沿主号轨迹追赶，卡住/无轨迹提示手动；旧版跟随宏模式保留为回退。
- v2.2.0 跨图自动传送：只读检测主号与小号不同地图后，暂停向该跟随者转发并暂停校准，
  打开后台传送界面按小号可见列表序号选择目标、确认并落地校验，成功后恢复同步。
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


# -------------------- 程序信息 --------------------
APP_NAME = "狒狒猫分身"
APP_VERSION = "v2.6.1"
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
        "park_hotkey_mods": 0, "park_hotkey_vk": VK_G,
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
        "teleport_auto": False,
        "teleport_mods": 0,
        "teleport_vk": 0,
        "teleport_unlocked": [],
        "teleport_housing": [],
        "teleport_profiles": {},
        "teleport_main_name": "",
        "teleport_alt_name": "",
        "teleport_bidirectional": True,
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


# -------------------- 跨图自动传送：国服以太之光目录与列表解析 --------------------
# 数据来源：国服数据表 Aetheryte / Map / PlaceName，按游戏内 Order 字段排序；
# 元组字段：(排序, 目录ID, 以太之光名, 地区, 所在地图名, MapId, TerritoryTypeId)。
AETHERITE_CATALOG = [
    (1, 8, '利姆萨·罗敏萨下层甲板', '拉诺西亚', '利姆萨·罗敏萨下层甲板', 12, 129),
    (2, 52, '盛夏农庄', '拉诺西亚', '中拉诺西亚', 15, 134),
    (3, 10, '莫拉比造船厂', '拉诺西亚', '拉诺西亚低地', 16, 135),
    (4, 11, '太阳海岸', '拉诺西亚', '东拉诺西亚', 17, 137),
    (5, 12, '葡萄酒港', '拉诺西亚', '东拉诺西亚', 17, 137),
    (6, 13, '雨燕塔殖民地', '拉诺西亚', '西拉诺西亚', 18, 138),
    (7, 14, '小麦酒港', '拉诺西亚', '西拉诺西亚', 18, 138),
    (8, 15, '石绿湖营地', '拉诺西亚', '拉诺西亚高地', 19, 139),
    (9, 16, '瞭望阵营地', '拉诺西亚', '拉诺西亚外地', 30, 180),
    (10, 55, '狼狱停船场', '拉诺西亚', '狼狱停船场', 51, 250),
    (21, 2, '格里达尼亚新街', '黑衣森林', '格里达尼亚新街', 2, 132),
    (22, 3, '弯枝牧场', '黑衣森林', '黑衣森林中央林区', 4, 148),
    (23, 4, '霍桑山寨', '黑衣森林', '黑衣森林东部林区', 5, 152),
    (24, 5, '石场水车', '黑衣森林', '黑衣森林南部林区', 6, 153),
    (25, 6, '恬静路营地', '黑衣森林', '黑衣森林南部林区', 6, 153),
    (26, 7, '秋瓜浮村', '黑衣森林', '黑衣森林北部林区', 7, 154),
    (41, 9, '乌尔达哈现世回廊', '萨纳兰', '乌尔达哈现世回廊', 13, 130),
    (42, 17, '地平关', '萨纳兰', '西萨纳兰', 20, 140),
    (43, 53, '黑尘驿站', '萨纳兰', '中萨纳兰', 21, 141),
    (44, 18, '枯骨营地', '萨纳兰', '东萨纳兰', 22, 145),
    (45, 19, '小阿拉米格', '萨纳兰', '南萨纳兰', 23, 146),
    (46, 20, '遗忘绿洲', '萨纳兰', '南萨纳兰', 23, 146),
    (47, 21, '蓝雾营地', '萨纳兰', '北萨纳兰', 24, 147),
    (48, 22, '青磷精炼所', '萨纳兰', '北萨纳兰', 24, 147),
    (49, 62, '金碟游乐场', '萨纳兰', '金碟游乐场', 196, 144),
    (61, 70, '伊修加德基础层', '库尔札斯', '伊修加德基础层', 218, 418),
    (62, 23, '巨龙首营地', '库尔札斯', '库尔札斯中央高地', 53, 155),
    (63, 71, '隼巢', '库尔札斯', '库尔札斯西部高地', 211, 397),
    (81, 72, '云顶营地', '阿巴拉提亚', '阿巴拉提亚云海', 215, 401),
    (82, 73, '尊杜集落', '阿巴拉提亚', '阿巴拉提亚云海', 215, 401),
    (83, 74, '螺旋港', '阿巴拉提亚', '魔大陆阿济兹拉', 216, 402),
    (84, 75, '田园郡', '龙堡', '田园郡', 257, 478),
    (85, 76, '尾羽集落', '龙堡', '龙堡参天高地', 212, 398),
    (86, 77, '不洁三塔', '龙堡', '龙堡参天高地', 212, 398),
    (87, 78, '莫古力之家', '龙堡', '翻云雾海', 214, 400),
    (88, 79, '天极白垩宫', '龙堡', '翻云雾海', 214, 400),
    (101, 104, '神拳痕', '基拉巴尼亚', '神拳痕', 366, 635),
    (102, 98, '帝国东方堡', '基拉巴尼亚', '基拉巴尼亚边区', 367, 612),
    (103, 99, '对等石', '基拉巴尼亚', '基拉巴尼亚边区', 367, 612),
    (104, 100, '阿拉加纳', '基拉巴尼亚', '基拉巴尼亚山区', 368, 620),
    (105, 101, '阿拉基利', '基拉巴尼亚', '基拉巴尼亚山区', 368, 620),
    (106, 102, '天营门', '基拉巴尼亚', '基拉巴尼亚湖区', 369, 621),
    (107, 103, '阿拉米格人居住区', '基拉巴尼亚', '基拉巴尼亚湖区', 369, 621),
    (121, 111, '黄金港', '远东之国', '黄金港', 370, 628),
    (122, 105, '碧玉水', '奥萨德', '红玉海', 371, 613),
    (123, 106, '自凝岛', '奥萨德', '红玉海', 371, 613),
    (124, 107, '茨菰村', '奥萨德', '延夏', 354, 614),
    (125, 108, '烈士庵', '奥萨德', '延夏', 354, 614),
    (126, 109, '重逢集市', '奥萨德', '太阳神草原', 372, 622),
    (127, 110, '晨曦王座', '奥萨德', '太阳神草原', 372, 622),
    (128, 128, '朵洛衣楼', '奥萨德', '太阳神草原', 372, 622),
    (129, 127, '多玛飞地', '奥萨德', '多玛飞地', 463, 759),
    (141, 183, '拉札罕', '伊尔萨巴德', '拉札罕', 694, 963),
    (142, 169, '新港', '伊尔萨巴德', '萨维奈岛', 696, 957),
    (143, 170, '代米尔遗烈乡', '伊尔萨巴德', '萨维奈岛', 696, 957),
    (144, 171, '波洛伽护法村', '伊尔萨巴德', '萨维奈岛', 696, 957),
    (145, 172, '碎璃营地', '伊尔萨巴德', '加雷马', 697, 958),
    (146, 173, '第三站', '伊尔萨巴德', '加雷马', 697, 958),
    (161, 216, '图莱尤拉', '尤卡图拉尔', '图莱尤拉', 855, 1185),
    (162, 200, '瓦丘恩佩洛', '尤卡图拉尔', '奥阔帕恰山', 857, 1187),
    (163, 201, '沃拉的回响', '尤卡图拉尔', '奥阔帕恰山', 857, 1187),
    (164, 202, '哈努聚落', '尤卡图拉尔', '克扎玛乌卡湿地', 858, 1188),
    (165, 203, '朋友的灯火', '尤卡图拉尔', '克扎玛乌卡湿地', 858, 1188),
    (166, 204, '土陶郡', '尤卡图拉尔', '克扎玛乌卡湿地', 858, 1188),
    (167, 238, '水果码头', '尤卡图拉尔', '克扎玛乌卡湿地', 858, 1188),
    (168, 205, '红豹村', '尤卡图拉尔', '亚克特尔树海', 859, 1189),
    (169, 206, '玛穆克', '尤卡图拉尔', '亚克特尔树海', 859, 1189),
    (170, 217, '九号解决方案', '萨卡图拉尔', '九号解决方案', 856, 1186),
    (171, 207, '胡萨塔伊驿镇', '萨卡图拉尔', '夏劳尼荒野', 860, 1190),
    (172, 208, '谢申内青磷泉', '萨卡图拉尔', '夏劳尼荒野', 860, 1190),
    (173, 209, '美花黑泽恩', '萨卡图拉尔', '夏劳尼荒野', 860, 1190),
    (174, 210, '亚斯拉尼站', '萨卡图拉尔', '遗产之地', 861, 1191),
    (175, 211, '边郊镇', '萨卡图拉尔', '遗产之地', 861, 1191),
    (176, 212, '雷转质矿场', '萨卡图拉尔', '遗产之地', 861, 1191),
    (201, 133, '水晶都', '诺弗兰特', '水晶都', 497, 819),
    (202, 134, '游末邦', '诺弗兰特', '游末邦', 555, 820),
    (203, 132, '乔布要塞', '诺弗兰特', '雷克兰德', 491, 813),
    (204, 136, '奥斯塔尔严命城', '诺弗兰特', '雷克兰德', 491, 813),
    (205, 137, '滞潮村', '诺弗兰特', '珂露西亚岛', 492, 814),
    (206, 138, '工匠村', '诺弗兰特', '珂露西亚岛', 492, 814),
    (207, 139, '图姆拉村', '诺弗兰特', '珂露西亚岛', 492, 814),
    (208, 140, '鼹灵集市', '诺弗兰特', '安穆·艾兰', 493, 815),
    (209, 161, '上路客店', '诺弗兰特', '安穆·艾兰', 493, 815),
    (210, 141, '络尾聚落', '诺弗兰特', '安穆·艾兰', 493, 815),
    (211, 144, '群花馆', '诺弗兰特', '伊尔美格', 494, 816),
    (212, 145, '普拉恩尼茸洞', '诺弗兰特', '伊尔美格', 494, 816),
    (213, 146, '云村', '诺弗兰特', '伊尔美格', 494, 816),
    (214, 142, '蛇行枝', '诺弗兰特', '拉凯提卡大森林', 495, 817),
    (215, 143, '法诺村', '诺弗兰特', '拉凯提卡大森林', 495, 817),
    (216, 147, '鳍人潮池', '诺弗兰特', '黑风海', 496, 818),
    (217, 148, '马克连萨斯广场', '诺弗兰特', '黑风海', 496, 818),
    (221, 24, '丧灵钟', '摩杜纳', '摩杜纳', 25, 156),
    (222, 182, '旧萨雷安', '北洋地域', '旧萨雷安', 693, 962),
    (223, 166, '公堂保管院', '北洋地域', '迷津', 695, 956),
    (224, 167, '小萨雷安', '北洋地域', '迷津', 695, 956),
    (225, 168, '无路总部', '北洋地域', '迷津', 695, 956),
    (226, 174, '泪湾', '星外天域', '叹息海', 698, 959),
    (227, 175, '最佳威兔洞', '星外天域', '叹息海', 698, 959),
    (228, 179, '半途终旅', '星外天域', '天外天垓', 699, 960),
    (229, 180, '异亚村落', '星外天域', '天外天垓', 699, 960),
    (230, 181, '奥密克戎基地', '星外天域', '天外天垓', 699, 960),
    (231, 176, '醒悟天测园', '古代世界', '厄尔庇斯', 700, 961),
    (232, 177, '十二奇园', '古代世界', '厄尔庇斯', 700, 961),
    (233, 178, '创作者之家', '古代世界', '厄尔庇斯', 700, 961),
    (234, 213, '地场节点·忆', '无失世界', '活着的记忆', 862, 1192),
    (235, 214, '地场节点·火', '无失世界', '活着的记忆', 862, 1192),
    (236, 215, '地场节点·风', '无失世界', '活着的记忆', 862, 1192),
]
AETHERITE_BY_ID = {item[1]: item for item in AETHERITE_CATALOG}
AETHERITE_MAP_IDS = {item[5] for item in AETHERITE_CATALOG}
# 静态以太之光在地图上的位置近似值（目录ID -> (地图 SizeFactor, Aetherstream X, Aetherstream Y)）；
# 用于同地图有多个以太之光时挑离主号最近的一个；新版本部分条目数据为 0，此时退回列表顺序第一个。
AETHERITE_COORDS = {
    2: (200, 1560, 720), 3: (100, 1540, 820), 4: (100, 1700, 820), 5: (100, 1580, 920), 6: (100, 1520, 980), 7: (100, 1400, 720),
    8: (200, 640, 1200), 9: (200, 1260, 1380), 10: (100, 780, 1220), 11: (100, 820, 1120), 12: (100, 780, 1040), 13: (100, 600, 1100),
    14: (100, 540, 1100), 15: (100, 760, 1000), 16: (100, 680, 960), 17: (100, 1120, 1260), 18: (100, 1360, 1210), 19: (100, 1360, 1340),
    20: (100, 1360, 1440), 21: (100, 1280, 1160), 22: (100, 1260, 1100), 23: (100, 1180, 580), 24: (100, 1240, 860), 52: (100, 700, 1170),
    53: (100, 1290, 1230), 55: (400, 600, 1240), 62: (400, 1320, 1480), 70: (200, 1150, 450), 71: (95, 1000, 400), 72: (95, 1450, 300),
    73: (95, 1450, 260), 74: (95, 1300, 230), 75: (400, 550, 430), 76: (95, 700, 400), 77: (95, 650, 400), 78: (95, 600, 350),
    79: (95, 580, 340), 98: (100, 1984, 777), 99: (100, 2116, 870), 100: (100, 2323, 768), 101: (100, 2270, 952), 102: (100, 2459, 829),
    103: (100, 2632, 925), 104: (200, 2171, 745), 105: (100, 10501, 388), 106: (100, 10463, 358), 107: (100, 10231, 460), 108: (100, 10207, 420),
    109: (100, 10357, 234), 110: (100, 10291, 174), 111: (200, 10900, 630), 127: (400, 10231, 460), 128: (100, 10291, 174), 132: (100, 554, 10487),
    133: (200, 623, 10560), 134: (200, 170, 10562), 136: (100, 347, 10462), 137: (100, 254, 10430), 138: (100, 126, 10440), 139: (100, 100, 10303),
    140: (100, 696, 10737), 141: (100, 589, 10740), 142: (100, 475, 10224), 143: (100, 544, 10157), 144: (100, 717, 10344), 145: (100, 755, 10152),
    146: (100, 818, 10176), 147: (100, 333, 10723), 148: (100, 202, 10776), 161: (100, 713, 10772),
}
HOUSING_WARDS = (
    ("海雾村", 72),
    ("薰衣草苗圃", 82),
    ("高脚孤丘", 83),
    ("白银乡", 364),
    ("穹顶皓天", 679),
)
HOUSING_WARD_TO_MAP = {name: map_id for name, map_id in HOUSING_WARDS}
HOUSING_MAP_NAMES = {map_id: name for name, map_id in HOUSING_WARDS}
# 冒险者住宅区分组固定 5 个槽位（公寓 / 个人房屋 / 部队房屋 / 共享房屋 1 / 共享房屋 2），
# 按游戏内列表从上到下排列；槽位 key 同时作为配置里的 type。
HOUSING_SLOTS = (
    ("apartment", "公寓", "公寓"),
    ("personal", "个人房屋", "个人房屋"),
    ("fc", "部队房屋", "部队房屋"),
    ("shared1", "共享房屋 1", "共享房屋"),
    ("shared2", "共享房屋 2", "共享房屋"),
)
HOUSING_SLOT_KEYS = tuple(item[0] for item in HOUSING_SLOTS)
HOUSING_TYPE_LABELS = {item[0]: item[2] for item in HOUSING_SLOTS}


def format_aetherite_entry(entry):
    """把可见列表条目格式化为界面/日志文本。"""
    label = entry.get("label") or entry.get("name") or "?"
    zone = entry.get("zone") or ""
    region = entry.get("region") or ""
    if entry.get("custom"):
        return "%s（住宅条目%s）" % (label, (" · 地图 %s" % entry.get("map_id")) if entry.get("map_id") else "")
    if zone and zone != label:
        return "%s（%s）" % (label, zone)
    return label


def build_teleport_visible_list(unlocked_ids, housing):
    """按游戏内顺序生成小号可见传送列表：冒险者住宅区自定义条目在前，静态目录按 Order 排列。"""
    out = []
    for idx, h in enumerate(housing or []):
        if not isinstance(h, dict):
            continue
        label = str(h.get("label", "") or "").strip()
        if not label:
            continue
        try:
            map_id = int(h.get("map_id", 0) or 0)
        except Exception:
            map_id = 0
        out.append({
            "key": "H%d" % idx,
            "label": label,
            "type": h.get("type", ""),
            "ward": h.get("ward", ""),
            "zone": "",
            "region": "冒险者住宅区",
            "map_id": map_id,
            "territory": 0,
            "order": -100000 + idx,
            "custom": True,
        })
    unlocked = set()
    try:
        unlocked = {int(v) for v in (unlocked_ids or [])}
    except Exception:
        pass
    for order, aid, name, region, zone, map_id, territory in AETHERITE_CATALOG:
        if aid in unlocked:
            coord = AETHERITE_COORDS.get(aid)
            out.append({
                "key": aid,
                "id": aid,
                "label": name,
                "zone": zone,
                "region": region,
                "map_id": map_id,
                "territory": territory,
                "order": order,
                "size_factor": coord[0] if coord else 100,
                "aether_x": coord[1] if coord else 0,
                "aether_y": coord[2] if coord else 0,
                "custom": False,
            })
    return out


def _teleport_entry_matches_main(entry, main_map, main_terr):
    try:
        e_map = int(entry.get("map_id") or 0)
        e_terr = int(entry.get("territory") or 0)
    except Exception:
        return False
    return bool((e_map and e_map == main_map) or (e_terr and e_terr == main_terr))


def resolve_teleport_target(main_snap, unlocked_ids, housing):
    """根据主号地图在主号附近找小号可见的传送目标；返回 (条目, 序号, 可见列表, 失败原因)。"""
    visible = build_teleport_visible_list(unlocked_ids, housing)
    if not visible:
        return None, -1, visible, "自动传送不可用：小号传送列表为空（请先在自动传送设置中勾选已解锁以太之光/填写住宅条目）"
    try:
        main_map = int(main_snap.get("map_id") or 0)
        main_terr = int(main_snap.get("territory") or 0)
    except Exception:
        return None, -1, visible, "自动传送暂停：无法读取主号地图信息"
    matches = [(idx, entry) for idx, entry in enumerate(visible)
               if _teleport_entry_matches_main(entry, main_map, main_terr)]
    if matches:
        if len(matches) > 1:
            pos = main_snap.get("pos")
            scored = []
            if pos and len(pos) >= 3:
                for idx, entry in matches:
                    dist = _teleport_entry_distance(entry, pos)
                    if dist is not None:
                        scored.append((dist, idx, entry))
            if scored:
                scored.sort(key=lambda item: (item[0], item[1]))
                _dist, idx, entry = scored[0]
                return entry, idx, visible, ""
        idx, entry = matches[0]
        return entry, idx, visible, ""
    if main_map in HOUSING_MAP_NAMES:
        return None, -1, visible, "自动传送暂停：主号在住宅区（%s，地图 ID %d），小号可见列表中没有对应住宅条目" % (
            HOUSING_MAP_NAMES.get(main_map, "住宅区"), main_map)
    if main_map not in AETHERITE_MAP_IDS:
        return None, -1, visible, "自动传送暂停：主号所在地图 ID %d 没有可用以太之光（可能在副本内）" % main_map
    return None, -1, visible, "自动传送暂停：主号地图 ID %d 有以太之光，但小号可见列表未勾选对应条目" % main_map


def describe_teleport_housing_info(info):
    """把 TeleportInfo（住宅条目）解析为住宅区/类型/地图 ID；非住宅返回 None。"""
    if not isinstance(info, dict):
        return None
    try:
        terr = int(info.get("territory") or 0)
        estate = int(info.get("estate_type") or 0)
        ward_num = int(info.get("ward") or 0)
        plot = int(info.get("plot") or 0)
        sub = int(info.get("sub_index") or 0)
    except Exception:
        return None
    ward_info = HOUSING_TERRITORY_WARDS.get(terr)
    if not ward_info:
        return None
    ward, map_id = ward_info
    if sub == 128 or estate == 6:
        base, type_label = "apartment", "公寓"
    elif estate == 2:
        base, type_label = "personal", "个人房屋"
    elif estate == 0:
        base, type_label = "fc", "部队房屋"
    elif estate == 4 or (ward_num > 0 and plot > 0):
        base, type_label = "shared", "共享房屋"
    else:
        return None
    label = "%s %s" % (ward, type_label)
    if base == "shared" and ward_num > 0 and plot > 0:
        label += "（第%d区%d号）" % (ward_num, plot)
    return {
        "base": base, "slot_key": base, "label": label, "ward": ward,
        "map_id": map_id, "territory": terr, "estate_type": estate,
        "ward_num": ward_num, "plot": plot, "sub_index": sub,
    }


def build_housing_from_teleport_list(entries):
    """从 Telepo 传送列表提取住宅条目，转换为固定 5 槽位的配置结构（用于自动填入/回退）。"""
    by_slot = {}
    shared_idx = 0
    for info in entries or []:
        if not isinstance(info, dict):
            continue
        if info.get("aetheryte_id") in AETHERITE_BY_ID:
            continue
        h = describe_teleport_housing_info(info)
        if not h:
            continue
        if h["base"] == "shared":
            shared_idx += 1
            if shared_idx > 2:
                continue
            slot_key = "shared1" if shared_idx == 1 else "shared2"
        else:
            slot_key = h["base"]
        if slot_key in by_slot:
            continue
        by_slot[slot_key] = {
            "label": h["label"], "map_id": h["map_id"],
            "type": slot_key, "ward": h["ward"],
        }
    return [by_slot[key] for key, _title, _type_label in HOUSING_SLOTS if key in by_slot]


def resolve_teleport_target_from_teleport_list(controller_snap, entries):
    """使用 Telepo 完整可见列表直接定位目标条目与索引（索引与游戏传送界面一致）。"""
    if not entries:
        return None, -1, 0, "自动传送暂停：未读取到被传送角色的传送列表"
    try:
        main_map = int(controller_snap.get("map_id") or 0)
        main_terr = int(controller_snap.get("territory") or 0)
    except Exception:
        return None, -1, len(entries), "自动传送暂停：无法读取控制角色地图信息"
    static_candidates = []
    housing_candidates = []
    pos = controller_snap.get("pos")
    for info in entries:
        try:
            idx = int(info.get("index") or 0)
            aid = int(info.get("aetheryte_id") or 0)
            terr = int(info.get("territory") or 0)
        except Exception:
            continue
        cat = AETHERITE_BY_ID.get(aid)
        if cat:
            order, _aid, name, region, zone, map_id, catalog_terr = cat
            if (map_id == main_map) or (catalog_terr == main_terr):
                coord = AETHERITE_COORDS.get(aid)
                entry = {
                    "key": aid, "id": aid, "label": name, "zone": zone, "region": region,
                    "map_id": map_id, "territory": catalog_terr, "order": order,
                    "size_factor": coord[0] if coord else 100,
                    "aether_x": coord[1] if coord else 0,
                    "aether_y": coord[2] if coord else 0,
                    "custom": False,
                }
                dist = _teleport_entry_distance(entry, pos) if pos and len(pos) >= 3 else None
                static_candidates.append((dist if dist is not None else 1e18, idx, entry))
        else:
            h = describe_teleport_housing_info(info)
            if h and (h["territory"] == main_terr or h["map_id"] == main_map):
                entry = {
                    "key": "L%d" % idx, "label": h["label"], "zone": "",
                    "region": "冒险者住宅区", "map_id": h["map_id"], "territory": h["territory"],
                    "order": -100000 + idx, "custom": True, "type": h["slot_key"], "ward": h["ward"],
                }
                housing_candidates.append((0.0, idx, entry))
    if static_candidates:
        static_candidates.sort(key=lambda item: (item[0], item[1]))
        _d, idx, entry = static_candidates[0]
        return entry, idx, len(entries), ""
    if housing_candidates:
        housing_candidates.sort(key=lambda item: item[1])
        _d, idx, entry = housing_candidates[0]
        return entry, idx, len(entries), ""
    if main_map in HOUSING_MAP_NAMES:
        return None, -1, len(entries), "自动传送暂停：控制角色在住宅区（%s，地图 ID %d），被传送角色传送列表中没有对应住宅条目" % (
            HOUSING_MAP_NAMES.get(main_map, "住宅区"), main_map)
    if main_map not in AETHERITE_MAP_IDS:
        return None, -1, len(entries), "自动传送暂停：控制角色所在地图 ID %d 没有可用以太之光（可能在副本内）" % main_map
    return None, -1, len(entries), "自动传送暂停：被传送角色传送列表中未找到地图 ID %d 的对应条目" % main_map


def _teleport_entry_distance(entry, pos):
    """按 Aetherstream 地图坐标近似换算，返回主号到静态以太之光的相对距离（仅用于同地图内排序）。"""
    if entry.get("custom"):
        return None
    try:
        ax = int(entry.get("aether_x") or 0)
        ay = int(entry.get("aether_y") or 0)
        if not ax and not ay:
            return None
        scale = float(entry.get("size_factor") or 100) / 100.0
        ex = ax * scale / 50.0
        ez = ay * scale / 50.0
        return math.hypot(float(pos[0]) - ex, float(pos[2]) - ez)
    except Exception:
        return None


def _infer_housing_slot(label):
    """从旧版手填文本推断住宅槽位类型（兼容“个人小屋”等叫法）。"""
    txt = str(label or "")
    if "公寓" in txt:
        return "apartment"
    if "个人" in txt:
        return "personal"
    if "部队" in txt:
        return "fc"
    if "共享" in txt:
        return "shared"
    return ""


def sanitize_teleport_housing(values):
    """校验小号住宅区条目：固定 5 个槽位（公寓/个人房屋/部队房屋/共享1/共享2），
    兼容新版 {label,map_id,type,ward} 与旧版手填文本；自动补全地区名和地图 ID，并按槽位顺序输出。"""
    slots = {}
    try:
        items = list(values)[:80]
    except Exception:
        items = []
    for item in items:
        label = ""
        ward = ""
        slot_key = ""
        map_id = 0
        if isinstance(item, dict):
            label = str(item.get("label", "") or "").strip().replace("\n", " ").replace("\r", " ")
            ward = str(item.get("ward", "") or "").strip()
            slot_key = str(item.get("type", "") or item.get("slot", "") or "").strip()
            try:
                map_id = int(item.get("map_id", 0) or 0)
            except Exception:
                map_id = 0
        elif isinstance(item, str):
            raw = item.strip()
            if "|" in raw:
                raw_label, raw_map = raw.rsplit("|", 1)
                label = raw_label.strip()
                try:
                    map_id = int(raw_map.strip())
                except Exception:
                    map_id = 0
            else:
                label = raw
        else:
            continue
        if not label and not ward:
            continue
        if ward not in HOUSING_WARD_TO_MAP:
            if map_id in HOUSING_MAP_NAMES:
                ward = HOUSING_MAP_NAMES[map_id]
            else:
                for wname in HOUSING_WARD_TO_MAP:
                    if wname and wname in label:
                        ward = wname
                        break
        if ward not in HOUSING_WARD_TO_MAP:
            continue
        map_id = HOUSING_WARD_TO_MAP[ward]
        if slot_key not in HOUSING_SLOT_KEYS:
            slot_key = _infer_housing_slot(label)
        if slot_key == "shared":
            if "shared1" not in slots:
                slot_key = "shared1"
            elif "shared2" not in slots:
                slot_key = "shared2"
            else:
                continue
        if slot_key not in HOUSING_SLOT_KEYS:
            continue
        if slot_key in slots:
            if slot_key in ("shared1", "shared2"):
                other = "shared2" if slot_key == "shared1" else "shared1"
                if other in slots:
                    continue
                slot_key = other
            else:
                continue
        type_label = HOUSING_TYPE_LABELS.get(slot_key, "住宅")
        slots[slot_key] = {
            "label": "%s %s" % (ward, type_label),
            "map_id": map_id,
            "type": slot_key,
            "ward": ward,
        }
    out = []
    for key, _title, _type_label in HOUSING_SLOTS:
        if key in slots:
            out.append(slots[key])
    return out


def sanitize_character_name(value):
    """规范化绑定的角色名。"""
    if not isinstance(value, str):
        return ""
    return value.strip().replace("\n", " ").replace("\r", " ")[:64]


def sanitize_teleport_unlocked(values):
    """校验小号已解锁的静态以太之光目录 ID：去重、按目录顺序排列。"""
    try:
        wanted = set(int(v) for v in list(values))
    except Exception:
        wanted = set()
    valid = {item[1] for item in AETHERITE_CATALOG}
    wanted &= valid
    return [item[1] for item in AETHERITE_CATALOG if item[1] in wanted]


def sanitize_teleport_profile(profile):
    """校验单个角色的传送配置（住宅条目 + 静态回退列表）。"""
    if not isinstance(profile, dict):
        return {"unlocked": [], "housing": []}
    return {
        "unlocked": sanitize_teleport_unlocked(profile.get("unlocked", []) or []),
        "housing": sanitize_teleport_housing(profile.get("housing", []) or []),
    }


def sanitize_teleport_profiles(values):
    """校验按角色名保存的传送配置字典：{角色名: {unlocked, housing}}。"""
    out = {}
    if not isinstance(values, dict):
        return out
    try:
        items = list(values.items())[:20]
    except Exception:
        items = []
    for raw_name, raw_prof in items:
        name = sanitize_character_name(raw_name)
        if not name:
            continue
        out[name] = sanitize_teleport_profile(raw_prof)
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
            ("park_hotkey_", "park_hotkey_mods", "park_hotkey_vk"),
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
        if isinstance(d.get("teleport_auto"), bool):
            cfg["teleport_auto"] = d["teleport_auto"]
        tp_mods = int(d.get("teleport_mods", 0) or 0)
        tp_vk = int(d.get("teleport_vk", 0) or 0)
        if (tp_mods == 0 and tp_vk == 0) or _valid_hotkey(tp_mods, tp_vk):
            cfg["teleport_mods"], cfg["teleport_vk"] = tp_mods, tp_vk
        if isinstance(d.get("teleport_unlocked"), list):
            cfg["teleport_unlocked"] = sanitize_teleport_unlocked(d.get("teleport_unlocked"))
        if isinstance(d.get("teleport_housing"), list):
            cfg["teleport_housing"] = sanitize_teleport_housing(d.get("teleport_housing"))
        if "teleport_main_name" in d:
            cfg["teleport_main_name"] = sanitize_character_name(d.get("teleport_main_name"))
        if "teleport_alt_name" in d:
            cfg["teleport_alt_name"] = sanitize_character_name(d.get("teleport_alt_name"))
        if isinstance(d.get("teleport_bidirectional"), bool):
            cfg["teleport_bidirectional"] = d["teleport_bidirectional"]
        if isinstance(d.get("teleport_profiles"), dict):
            cfg["teleport_profiles"] = sanitize_teleport_profiles(d.get("teleport_profiles"))
        # 旧版配置迁移：把全局 teleport_unlocked/teleport_housing 归到绑定小号角色的 profile
        legacy_unlocked = cfg.get("teleport_unlocked", []) or []
        legacy_housing = cfg.get("teleport_housing", []) or []
        legacy_key = cfg.get("teleport_alt_name") or cfg.get("teleport_main_name") or ""
        if legacy_key and (legacy_unlocked or legacy_housing) and legacy_key not in cfg["teleport_profiles"]:
            cfg["teleport_profiles"][legacy_key] = sanitize_teleport_profile({
                "unlocked": legacy_unlocked, "housing": legacy_housing})
        # 定点留守默认 G：若与已配置的其他快捷键/放行键/移动键冲突则自动停用，避免抢键
        park_m, park_v = cfg["park_hotkey_mods"], cfg["park_hotkey_vk"]
        if park_v:
            others = [
                (cfg["hotkey_mods"], cfg["hotkey_vk"]),
                (cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"]),
                (cfg["follow_macro_mods"], cfg["follow_macro_vk"]),
                (cfg["test_hotkey_mods"], cfg["test_hotkey_vk"]),
                (cfg["teleport_mods"], cfg["teleport_vk"]),
            ]
            others += [(0, vk) for vk in cfg["move_keys"] if vk]
            others += [(m, v) for m, v in cfg["follow_whitelist"] if v]
            others += [(s.get("mods", 0), s.get("vk", 0)) for s in cfg["ground_macros"] if s.get("vk")]
            if (park_m, park_v) in others:
                cfg["park_hotkey_mods"], cfg["park_hotkey_vk"] = 0, 0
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
        self._raw_rbutton_down = False  # Raw Input 捕获的物理右键状态（看门狗豁免用，不依赖 GetAsyncKeyState）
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
        self.park_hotkey_mods = 0
        self.park_hotkey_vk = VK_G
        self._park_down = False
        self.parked = set()  # 定点留守：被冻结的跟随窗口
        self._park_main_hwnd = None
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
        # 跨图自动传送：对正在传送的跟随者暂停键鼠转发与校准，传送完成/失败后恢复
        self.auto_teleport_enabled = False
        self.teleport_mods = 0
        self.teleport_vk = 0
        self.teleport_profiles = {}
        self.teleport_main_name = ""
        self.teleport_alt_name = ""
        self.teleport_bidirectional = False
        self._teleport_hold = set()
        self.auto_teleporter = None
        self.teleport_status = ""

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
        self.auto_teleporter = AutoTeleporter(self)
        self.auto_teleporter.start()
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
        if self.auto_teleporter is not None:
            self.auto_teleporter.stop()
            self.auto_teleporter = None
        with self.lock:
            self._teleport_hold.clear()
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

    def set_auto_teleport(self, enabled, mods, vk, profiles, main_name="", alt_name="", bidirectional=False):
        """跨图自动传送配置（界面线程调用）。profiles 为按角色名保存的配置字典。"""
        with self.lock:
            self.auto_teleport_enabled = bool(enabled)
            self.teleport_mods = int(mods) & 7
            self.teleport_vk = int(vk)
            self.teleport_profiles = sanitize_teleport_profiles(profiles)
            self.teleport_main_name = sanitize_character_name(main_name)
            self.teleport_alt_name = sanitize_character_name(alt_name)
            self.teleport_bidirectional = bool(bidirectional)

    def begin_teleport_hold(self, hwnd):
        """自动传送开始：暂停向该跟随者转发键盘/侧键/鼠标，并释放已按住的键。"""
        with self.lock:
            if not user32.IsWindow(hwnd):
                return False
            self._teleport_hold.add(hwnd)
            self.calibrating.discard(hwnd)
            # 传送期间不沿用旧的右键拖动状态/原始事件，避免恢复同步后补发悬空位移
            self._fg_rbutton_down = False
            self._raw_events.clear()
        self._release_target(hwnd, "自动传送暂停转发")
        self._release_side_buttons(hwnd, "自动传送暂停转发")
        return True

    def end_teleport_hold(self, hwnd):
        with self.lock:
            self._teleport_hold.discard(hwnd)

    def is_teleport_held(self, hwnd):
        with self.lock:
            return hwnd in self._teleport_hold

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
                    test_mods=0, test_vk=0, park_mods=0, park_vk=VK_G):
        with self.lock:
            self.hotkey_mods = hotkey_mods & 7
            self.hotkey_vk = hotkey_vk
            self.follow_hotkey_mods = follow_mods & 7
            self.follow_hotkey_vk = follow_vk
            self.park_hotkey_mods = park_mods & 7
            self.park_hotkey_vk = park_vk
            self.follow_macro_mods = macro_mods & 7
            self.follow_macro_vk = macro_vk
            self.test_hotkey_mods = test_mods & 7
            self.test_hotkey_vk = test_vk
            self._hotkey_down = False
            self._follow_down = False
            self._park_down = False
            self._test_down = False
            self._capture_target = None
            self._capture_up_vk = None

    def begin_hotkey_capture(self, target="toggle"):
        with self.lock:
            self._capture_target = target
            self._capture_up_vk = None
            self._hotkey_down = False
            self._follow_down = False
            self._park_down = False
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
            was_parked = False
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
                was_parked = bool(self.parked)
                self.parked.clear()
                self._park_main_hwnd = None
                self.follow_mode = True
                macro_mods, macro_vk = self.follow_macro_mods, self.follow_macro_vk
            else:
                if not self.follow_mode:
                    return
                self.follow_mode = False
        if on:
            self._release_all("进入跟随模式")
            self._release_side_buttons(None, "进入跟随模式")
            if was_parked:
                self.events.put(("park_mode", False))
            self.events.put(("follow_mode", True))
            self.log("跟随模式已开启：已暂停键盘与侧键转发，鼠标视角/滚轮继续同步；向后台发送跟随宏键 %s；再按 %s 退出并恢复完整同步" % (
                format_hotkey(macro_mods, macro_vk),
                format_hotkey(self.follow_hotkey_mods, self.follow_hotkey_vk) if self.follow_hotkey_vk else "主按钮"))
            threading.Thread(target=self._send_follow_macro, args=(followers, macro_mods, macro_vk),
                             name="keysync-follow-macro", daemon=True).start()
        else:
            self.events.put(("follow_mode", False))
            self.log("跟随模式已关闭：恢复键盘/侧键同步（小号会在下次移动/操作时停止跟随）")

    def toggle_park(self):
        self.set_park(not bool(self.parked))

    def set_park(self, on):
        """定点留守：冻结所有非前台跟随窗口（键鼠转发、侧键、鼠标视角、自动校准），主号照常操作。"""
        with self.lock:
            if on:
                if not self.enabled:
                    hk = format_hotkey(self.park_hotkey_mods, self.park_hotkey_vk) if self.park_hotkey_vk else "定点留守键"
                    self.log("提示：请先开启同步（%s），再使用定点留守" % (
                        format_hotkey(self.hotkey_mods, self.hotkey_vk) if self.hotkey_vk else "主按钮"))
                    return
                targets = [h for h in self.targets if user32.IsWindow(h)]
                fg = user32.GetForegroundWindow()
                if fg not in targets:
                    self.log("定点留守：请先点击主号所在的 FF14 窗口，再按 %s" % (
                        format_hotkey(self.park_hotkey_mods, self.park_hotkey_vk) if self.park_hotkey_vk else "定点留守键"))
                    return
                followers = [h for h in targets if h != fg]
                if not followers:
                    self.log("定点留守：没有勾选其他可作为跟随者的 FF14 窗口")
                    return
                was_follow = self.follow_mode
                if was_follow:
                    self.follow_mode = False
                self.parked.clear()
                self.parked.update(followers)
                self._park_main_hwnd = fg
                self.calibrating.difference_update(followers)
                self._fg_rbutton_down = False
                self._raw_events.clear()
                count = len(followers)
            else:
                if not self.parked:
                    return
                was_follow = False
                count = len(self.parked)
                self.parked.clear()
                self._park_main_hwnd = None
                self._fg_rbutton_down = False
                self._raw_events.clear()
        if on:
            at = self.auto_teleporter
            if at is not None:
                try:
                    at.cancel_current("进入定点留守")
                except Exception:
                    pass
            if was_follow:
                self.events.put(("follow_mode", False))
            self._release_all("进入定点留守")
            self._release_side_buttons(None, "进入定点留守")
            release_cursor_clip()
            self.events.put(("park_mode", True))
            self.log("定点留守已开启：已冻结 %d 个跟随窗口的键鼠转发与自动校准；主号照常操作，再按 %s 恢复同步" % (
                count,
                format_hotkey(self.park_hotkey_mods, self.park_hotkey_vk) if self.park_hotkey_vk else "定点留守键"))
        else:
            self.events.put(("park_mode", False))
            self.log("定点留守已关闭：已恢复全部跟随窗口的同步与自动校准")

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
            parked = set(self.parked)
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
        followers = [h for h in targets if h != main and h not in parked]
        if not followers:
            self.log("提示：没有其他可接收场地技能宏的 FF14 窗口（定点留守中的窗口已冻结）"
                     if parked else "提示：没有其他已勾选的 FF14 窗口可接收场地技能宏")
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
            self._teleport_hold.difference_update(removed)
            if self.parked.intersection(removed):
                self.parked.difference_update(removed)
                if not self.parked:
                    self._park_main_hwnd = None
                    self.events.put(("park_mode", False))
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
            at = self.auto_teleporter
            if at is not None:
                try:
                    at.cancel_current("同步关闭")
                except Exception:
                    pass
            with self.lock:
                was_follow = self.follow_mode
                self.follow_mode = False
                self._teleport_hold.clear()
                was_parked = bool(self.parked)
                self.parked.clear()
                self._park_main_hwnd = None
            if was_follow:
                self.events.put(("follow_mode", False))
            if was_parked:
                self.events.put(("park_mode", False))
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
                                if vk == self.park_hotkey_vk:
                                    self._park_down = False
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
                        if vk == self.park_hotkey_vk:
                            self._park_down = False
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
                    if self.park_hotkey_vk and vk == self.park_hotkey_vk:
                        if is_up:
                            if self._park_down:
                                self._park_down = False
                                return 1
                        else:
                            fg_now = user32.GetForegroundWindow()
                            with self.lock:
                                can_park = (self.enabled and len(self.targets) >= 2
                                            and fg_now in self.targets)
                            if (not self._park_down and can_park
                                    and self._current_mods() == self.park_hotkey_mods):
                                self._park_down = True
                                self.events.put(("toggle_park",))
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
            parked = set(self.parked)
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
            with self.lock:
                held = set(self._teleport_hold) | set(self.parked)
            dests = [h for h in targets if h != fg and h not in held and user32.IsWindow(h)]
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
            held = set(self._teleport_hold)
        if vk in CALIB_BLOCKED_VKS:
            dests = [h for h in targets if h != fg and h not in calibrating
                     and h not in held and h not in parked and user32.IsWindow(h)]
        else:
            # 技能、跳跃、疾跑、修饰键等在校准接管期间仍照常镜像给跟随者
            dests = [h for h in targets if h != fg and h not in held
                     and h not in parked and user32.IsWindow(h)]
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
            held = set(self._teleport_hold) | set(self.parked)
        fg = user32.GetForegroundWindow()
        # 跟随模式只暂停键盘与鼠标侧键（避免打断 /follow），鼠标视角/滚轮由原生同步继续转发
        game_active = enabled and not follow_mode and fg in targets and len(targets) >= 2
        if not game_active:
            if self._sent_side:
                self._release_side_buttons(None, "焦点不在已勾选的游戏窗口")
            return
        # 校准接管期间照常转发鼠标侧键（通常绑定技能）与同步主号鼠标视角/滚轮
        dests = [h for h in targets if h != fg and h not in held and user32.IsWindow(h)]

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
        with self.lock:
            # 只有前台切到另一个已勾选的 FF14 窗口（主从互换）时才解除留守；
            # 临时切到浏览器/聊天窗口等不解除，避免回到游戏后跟随者被自动校准拉走。
            need_unpark = bool(self.parked and self._park_main_hwnd
                               and fg in self.targets and fg != self._park_main_hwnd)
        if need_unpark:
            self.set_park(False)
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
            held = set(self._teleport_hold) | set(self.parked)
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
            if h != fg and h not in held and user32.IsWindow(h):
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
            if feeds:
                self._consume_raw(raws, feeds)
            else:
                # 自动传送暂停转发期间不喂鼠标事件，也不保留旧的右键按住状态
                self._fg_rbutton_down = False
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
                    raw_rbutton = self._raw_rbutton_down
                    teleport_hold = bool(self._teleport_hold)
                    parked = bool(self.parked)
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
                if not self.enabled or rbutton_down or raw_rbutton or lbutton_down or teleport_hold or parked:
                    # 右键拖动镜头时 Raw 位移累积但光标会被游戏固定；自动传送暂停键鼠期间也跳过看门狗，
                    # 避免把正常镜头拖动误判成光标钉死/抖动并中止自动传送。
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
                                if bflags & 0x0004:
                                    self._raw_rbutton_down = True
                                if bflags & 0x0008:
                                    self._raw_rbutton_down = False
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
# UI 规范见 维护说明.txt《UI 设计与样式规范》；新增/修改界面必须复用本区 token 与组件。
UI_BG = "#eef2f7"
UI_CARD = "#ffffff"
UI_BORDER = "#dfe6ee"
UI_TEXT = "#14213d"
UI_MUTED = "#64748b"
UI_FAINT = "#94a3b8"              # 仅装饰用途；需要阅读的小字不得使用
UI_MUTED_STRONG = "#475569"       # 浅灰蓝底/白底上的可读次要文字
UI_PRIMARY = "#1d4ed8"
UI_PRIMARY_DARK = "#1e40af"
UI_PRIMARY_SOFT = "#e8efff"
UI_PRIMARY_SOFT_HOVER = "#dbe7ff"
UI_FOLLOW = "#6d28d9"          # 跟随模式独立状态色（紫）
UI_FOLLOW_DARK = "#5b21b6"
UI_FOLLOW_SOFT = "#f1ecff"
UI_FOLLOW_SOFT_HOVER = "#e4d8ff"
UI_FOLLOW_BORDER = "#c4b5fd"
UI_TIP_BG = "#eef4ff"
UI_TIP_BORDER = "#c7d7fe"
UI_SUCCESS = "#0f8a5f"
UI_SUCCESS_TEXT = "#0b6e4f"       # 白底小字/文字链成功色
UI_SUCCESS_PILL = "#0e7a53"       # 实心成功胶囊底色（白字可读）
UI_SUCCESS_SOFT = "#e3f6ee"
UI_WARN = "#b45309"
UI_WARN_DARK = "#92400e"
UI_WARN_SOFT = "#fef3c7"
UI_DANGER = "#c0392b"
UI_SURFACE_ALT = "#f8fafc"
UI_SURFACE_HOVER = "#eef2f7"
UI_SURFACE_PRESSED = "#e2e8f0"
UI_BORDER_STRONG = "#cbd5e1"
UI_INPUT_BG = "#ffffff"
UI_ON_PRIMARY = "#ffffff"
UI_DISABLED_BG = "#f1f5f9"
UI_DISABLED_FG = "#475569"
UI_TOGGLE_ON = "#4472d8"
UI_LOG_BG = "#0f172a"
UI_LOG_TEXT = "#e2e8f0"
UI_LOG_TS = "#94a3b8"
UI_LOG_OK = "#86efac"
UI_LOG_WARN = "#fbbf24"
UI_LOG_COUNT = "#fb923c"
UI_FONT = "Microsoft YaHei UI"
UI_MONO = "Consolas"
UI_FONT_TITLE = (UI_FONT, 15, "bold")
UI_FONT_CARD_TITLE = (UI_FONT, 10, "bold")
UI_FONT_BODY = (UI_FONT, 10)
UI_FONT_SMALL = (UI_FONT, 9)
UI_FONT_MONO_SMALL = (UI_MONO, 9)
UI_FONT_BUTTON = (UI_FONT, 10, "bold")
UI_SPACE_XS = 4
UI_SPACE_SM = 6
UI_SPACE_MD = 8
UI_SPACE_LG = 12
UI_SPACE_XL = 16
UI_SPACE_XXL = 20
UI_SPACE_XXXL = 24
UI_CARD_PADX = 16
UI_CARD_PADY = 10
UI_CARD_RADIUS = 14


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
HOUSING_TERRITORY_WARDS = {
    339: ("海雾村", 72),
    340: ("薰衣草苗圃", 82),
    341: ("高脚孤丘", 83),
    641: ("白银乡", 364),
    979: ("穹顶皓天", 679),
}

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
            parked = set(eng.parked)
            teleport_held = set(eng._teleport_hold)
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
            if h in teleport_held:
                self._disengage(h, "自动传送中")
                continue
            if h in parked:
                self._disengage(h, "定点留守中")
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


TELEPORT_TICK = 0.25             # 自动传送轮询周期（秒）
TELEPORT_STABLE = 1.5            # 跨图状态持续多久才触发（秒）
TELEPORT_FAIL_COOLDOWN = 30.0    # 传送失败后的冷却（秒），避免重复打开菜单
TELEPORT_OPEN_WAIT = 0.6         # 无法读取 AgentTeleport 时，打开传送菜单后的固定等待（秒）
TELEPORT_CLOSE_WAIT = 0.4        # 无法读取 AgentTeleport 时，ESC 关闭传送菜单后的固定等待（秒）
TELEPORT_MENU_TIMEOUT = 1.8      # 有 AgentTeleport 状态时，等待菜单打开/关闭的上限（秒）
TELEPORT_NAV_HOLD = 0.012        # 导航键按下时长（秒）
TELEPORT_NAV_GAP = 0.016         # 导航键间隔（秒）
TELEPORT_CONFIRM_WAIT = 1.0      # 第一次确认后观察是否开始传送的等待（秒）
TELEPORT_RETRY_GRACE = 10.0      # 未观察到读图/地图变化时，等待多久才补按一次确认（兼容费用/使用券弹窗，避开传送咏唱期）
TELEPORT_LAND_TIMEOUT = 30.0     # 等待落地校验超时（秒）
TELEPORT_NAV_DOWN_VK = 0x62      # 小键盘 2
TELEPORT_NAV_OK_VK = 0x60        # 小键盘 0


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
    return out


def read_character_teleport_data(character_name):
    """按角色名只读读取（解锁位图, Telepo 传送列表）；失败返回 (None, None)。"""
    want = sanitize_character_name(character_name)
    if not want:
        return None, None
    for _hwnd, pid, _title in enumerate_ffxiv_windows():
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


def read_unlocked_aetherytes_for_character(character_name):
    """按角色名只读读取其 UIState 以太之光解锁位图，返回 Aetheryte 行号集合；失败返回 None。"""
    ids, _entries = read_character_teleport_data(character_name)
    return ids


class AutoTeleporter:
    """跨图自动传送：按角色名绑定主/小号 → 暂停转发 → 打开/ESC/重开归位到列表首行 → 下移序号 → 确认 → 落地校验 → 恢复同步。"""

    def __init__(self, engine):
        self.engine = engine
        self._thread = None
        self._stop = threading.Event()
        self._abort = threading.Event()
        self._memory = {}
        self._fail_until = {}
        self._mismatch = {}
        self._cooldowns = {}   # hwnd -> (mismatch key, cooldown_until)
        self._cooldown_until = 0.0
        self._cooldown_key = None
        self._active_hwnd = None
        self._main_hwnd = None
        self._last_fail_log = 0.0
        self._last_fail_text = ""
        self._status_hold_until = 0.0

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._abort.clear()
        self._thread = threading.Thread(target=self._loop, name="keysync-autoteleport", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.cancel_current("程序退出")
        th = self._thread
        if th is not None:
            th.join(2.0)
        self._thread = None
        for mem in list(self._memory.values()):
            try:
                mem.close()
            except Exception:
                pass
        self._memory.clear()
        self._fail_until.clear()
        self._mismatch.clear()
        h = self._active_hwnd
        if h is not None:
            try:
                self.engine.end_teleport_hold(h)
            except Exception:
                pass
        self._active_hwnd = None

    def cancel_current(self, reason=""):
        self._abort.set()
        h = self._active_hwnd
        if h is not None:
            try:
                self.engine.end_teleport_hold(h)
            except Exception:
                pass
        if reason:
            diag_log("自动传送取消：%s" % reason)

    # ---------- 主循环 ----------
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                self._log_fail("自动传送异常：%s" % e)
            self._stop.wait(TELEPORT_TICK)

    def _tick(self):
        eng = self.engine
        with eng.lock:
            enabled = bool(eng.enabled)
            auto = bool(eng.auto_teleport_enabled)
            targets = [h for h in eng.targets if user32.IsWindow(h)]
            follow = eng.follow_mode
            tp_mods, tp_vk = eng.teleport_mods, eng.teleport_vk
            profiles = sanitize_teleport_profiles(getattr(eng, "teleport_profiles", {}) or {})
            main_name = eng.teleport_main_name
            alt_name = eng.teleport_alt_name
            bidirectional = bool(getattr(eng, "teleport_bidirectional", False))
            parked = bool(getattr(eng, "parked", None))
        if not enabled or not auto:
            self._mismatch.clear()
            self._cooldowns.clear()
            self._cooldown_until = 0.0
            self._cooldown_key = None
            self._set_status("")
            return
        if follow or len(targets) < 2:
            self._mismatch.clear()
            self._set_status("自动传送暂停：跟随模式中" if follow else "")
            return
        if parked:
            self._mismatch.clear()
            self._set_status("自动传送暂停：定点留守中")
            return
        if not main_name or not alt_name:
            self._mismatch.clear()
            self._set_status("自动传送不可用：请先在自动传送设置中绑定主号与小号角色名")
            return
        group_names = []
        for nm in [main_name, alt_name] + list(profiles.keys()):
            nm = sanitize_character_name(nm)
            if nm and nm not in group_names:
                group_names.append(nm)
        fg = user32.GetForegroundWindow()
        win_by_name = {}
        h_to_name = {}
        for h in targets:
            snap = self._snapshot(h)
            if not snap or not snap.get("ok"):
                continue
            nm = str(snap.get("name") or "").strip()
            if nm in group_names and nm not in win_by_name:
                win_by_name[nm] = (h, snap)
                h_to_name[h] = nm
        if main_name not in win_by_name or alt_name not in win_by_name:
            self._mismatch.clear()
            missing = []
            if main_name not in win_by_name:
                missing.append("主号 %s" % main_name)
            if alt_name not in win_by_name:
                missing.append("小号 %s" % alt_name)
            self._set_status("自动传送待命：未找到绑定角色（%s；请确认已登录并勾选对应窗口）" % "、".join(missing))
            return
        main_h, main_snap = win_by_name[main_name]
        alt_h, alt_snap = win_by_name[alt_name]
        if bidirectional:
            if fg not in h_to_name:
                self._mismatch.clear()
                self._set_status("自动传送待命：请将前台切到已绑定/已配置的角色（%s）" % " / ".join(group_names))
                return
            controller_name = h_to_name[fg]
            controller_h, controller_snap = win_by_name[controller_name]
        else:
            controller_name = main_name
            controller_h, controller_snap = main_h, main_snap
            if fg != main_h:
                self._mismatch.clear()
                if fg in h_to_name:
                    self._set_status("自动传送暂停：当前前台是 %s，请切回主号 %s（或开启双向模式）" % (
                        h_to_name[fg], main_name))
                else:
                    self._set_status("自动传送待命：请切回绑定主号 %s 的窗口" % main_name)
                return
        if not controller_snap or not controller_snap.get("loaded"):
            self._mismatch.clear()
            self._set_status("自动传送待命：控制角色地图尚未就绪")
            return
        if controller_snap.get("teleporting"):
            self._mismatch.clear()
            self._set_status("自动传送暂停：控制角色 %s 正在传送/读图中…" % controller_name)
            return
        if controller_snap.get("dead"):
            self._mismatch.clear()
            self._set_status("自动传送暂停：控制角色 %s 已死亡，等待复活…" % controller_name)
            return
        if controller_snap.get("in_combat"):
            self._mismatch.clear()
            self._set_status("自动传送暂停：控制角色 %s 正在战斗中，等待脱战…" % controller_name)
            return
        cand_names = [nm for nm in group_names if nm != controller_name] if bidirectional else [
            nm for nm in group_names if nm != main_name]
        candidate_items = []
        busy_reason = ""
        for nm in cand_names:
            item = win_by_name.get(nm)
            if not item:
                continue
            th, ts = item
            if not ts or not ts.get("loaded"):
                busy_reason = "自动传送待命：传送角色 %s 地图尚未就绪" % nm
                continue
            if ts.get("teleporting"):
                busy_reason = "自动传送暂停：传送角色 %s 正在传送/读图中，稍后自动接管" % nm
                continue
            if ts.get("dead"):
                busy_reason = "自动传送暂停：传送角色 %s 已死亡，等待复活" % nm
                continue
            if ts.get("in_combat"):
                busy_reason = "自动传送暂停：传送角色 %s 正在战斗中，等待脱战" % nm
                continue
            candidate_items.append((nm, th, ts))
        if not candidate_items:
            self._mismatch.clear()
            self._set_status(busy_reason or "自动传送待命：没有可传送的角色窗口")
            return
        now = time.perf_counter()
        chosen = None
        confirming = cooling = same_any = False
        for nm, th, ts in candidate_items:
            same_map = (ts.get("map_id") == controller_snap.get("map_id")
                        and ts.get("territory") == controller_snap.get("territory"))
            if same_map:
                self._mismatch.pop(th, None)
                self._cooldowns.pop(th, None)
                same_any = True
                continue
            key = (controller_snap.get("map_id"), controller_snap.get("territory"),
                   ts.get("map_id"), ts.get("territory"), nm)
            rec = self._mismatch.get(th)
            if rec is None or rec[0] != key:
                self._mismatch[th] = (key, now)
                confirming = True
                continue
            if now - rec[1] < TELEPORT_STABLE:
                confirming = True
                continue
            cd = self._cooldowns.get(th)
            if cd and cd[0] == key and now < cd[1]:
                cooling = True
                continue
            chosen = (nm, th, ts, key)
            break
        if chosen is None:
            if confirming:
                self._set_status("自动传送检测：控制与传送角色不同地图，确认中…")
            elif cooling:
                self._set_status("自动传送冷却中：上次失败，稍后自动重试或请手动处理")
            elif same_any and time.perf_counter() >= self._status_hold_until:
                self._set_status("自动传送待命：两个角色同图" if len(candidate_items) == 1 else "自动传送待命：所有跟随角色同图")
            return
        target_name, h, snap, key = chosen
        if not tp_vk:
            self._set_status("自动传送不可用：未设置传送菜单键（键位设置 → 传送菜单键）")
            return
        list_entries = self._teleport_list_for(h)
        if list_entries:
            # 优先直接用 Telepo 完整可见列表（住宅条目 + 静态条目，索引与游戏界面完全一致）
            entry, idx, total, reason = resolve_teleport_target_from_teleport_list(controller_snap, list_entries)
        else:
            profile = profiles.get(target_name) or {}
            unlocked = list(profile.get("unlocked") or [])
            housing = list(profile.get("housing") or [])
            live_ids = self._unlocked_for(h)
            if live_ids is not None:
                live_unlocked = [item[1] for item in AETHERITE_CATALOG if item[1] in live_ids]
                if set(live_unlocked) != set(unlocked):
                    self._log("自动传送：已按 %s 实时解锁状态校准传送列表（%d 个静态以太之光，配置为 %d 个）" % (
                        target_name, len(live_unlocked), len(unlocked)), force=True)
                unlocked = live_unlocked
            entry, idx, _visible, reason = resolve_teleport_target(controller_snap, unlocked, housing)
            total = len(_visible) if _visible else 0
        if entry is None:
            self._set_status(reason)
            return
        self._active_hwnd = h
        self._main_hwnd = controller_h
        self._abort.clear()
        self.engine.begin_teleport_hold(h)
        ok = False
        msg = "自动传送已取消"
        try:
            ok, msg = self._run_teleport(h, entry, idx, total, tp_mods, tp_vk, controller_snap, snap)
        finally:
            try:
                self.engine.end_teleport_hold(h)
            except Exception:
                pass
            self._active_hwnd = None
            self._main_hwnd = None
            self._mismatch.pop(h, None)
        self._status_hold_until = time.perf_counter() + 5.0
        if ok:
            self._cooldowns.pop(h, None)
            self._cooldown_until = 0.0
            self._cooldown_key = None
            self._set_status(msg)
            self._log(msg, force=True)
        else:
            until = time.perf_counter() + TELEPORT_FAIL_COOLDOWN
            self._cooldowns[h] = (key, until)
            self._cooldown_until = until
            self._cooldown_key = key
            self._set_status(msg)
            self._log(msg, force=True)

    # ---------- 执行序列 ----------
    def _run_teleport(self, hwnd, entry, idx, total, mods, vk, main_snap, follower_snap):
        target_name = format_aetherite_entry(entry)
        self._set_status("自动传送中：正在打开发送角色的传送菜单…")
        self._log("自动传送：控制 %s（地图 ID %s）→ 传送 %s（地图 ID %s），目标 %s（可见列表第 %d/%d 项）" % (
            main_snap.get("name") or "?", main_snap.get("map_id"),
            follower_snap.get("name") or "?", follower_snap.get("map_id"),
            target_name, idx + 1, total), force=True)
        # 先打开一次；随后 ESC 关闭再用快捷键重开，强制回到键盘导航的列表首行状态，
        # 避免首次打开时 A（鼠标模式）/B（列表首行）不确定导致向下次数差一行。
        if not self.engine._post_key_combo(hwnd, mods, vk):
            return False, "自动传送失败：向小号窗口发送传送菜单键失败"
        if not self._wait_menu_state(hwnd, True, TELEPORT_OPEN_WAIT):
            return False, "自动传送失败：传送菜单未能打开（请检查传送快捷键或游戏焦点）" if not self._aborted() else "自动传送已取消"
        self._set_status("自动传送中：正在重置传送列表焦点…")
        if not self._tap(hwnd, VK_ESCAPE):
            return False, "自动传送失败：向小号发送 ESC 关闭传送界面失败"
        if not self._wait_menu_state(hwnd, False, TELEPORT_CLOSE_WAIT):
            return False, "自动传送失败：传送菜单未能关闭" if not self._aborted() else "自动传送已取消"
        if not self.engine._post_key_combo(hwnd, mods, vk):
            return False, "自动传送失败：向小号窗口发送传送菜单键失败"
        if not self._wait_menu_state(hwnd, True, TELEPORT_OPEN_WAIT):
            return False, "自动传送失败：传送菜单未能重新打开" if not self._aborted() else "自动传送已取消"
        self._set_status("自动传送中：正在选择目的地…")
        for _ in range(max(0, idx)):
            if self._aborted():
                return False, "自动传送已取消"
            if not self._tap(hwnd, TELEPORT_NAV_DOWN_VK):
                return False, "自动传送失败：向小号发送导航键失败"
        self._set_status("自动传送中：正在确认并等待落地校验…")
        if self._aborted():
            return False, "自动传送已取消"
        if not self._tap(hwnd, TELEPORT_NAV_OK_VK):
            return False, "自动传送失败：向小号发送确认键失败"
        started = False
        deadline = time.perf_counter() + TELEPORT_CONFIRM_WAIT
        while time.perf_counter() < deadline:
            if self._aborted():
                return False, "自动传送已取消"
            snap = self._snapshot(hwnd)
            if snap and snap.get("ok"):
                if snap.get("teleporting") or (not snap.get("loaded")) or _teleport_entry_matches_main(
                        entry, int(snap.get("map_id") or 0), int(snap.get("territory") or 0)):
                    started = True
                    break
            time.sleep(0.08)
        # 传送有咏唱/读条时间，期间地图与 loaded 可能暂未变化；不能立刻补按 0，
        # 否则会在咏唱中多触发按键（日志里的“咏唱状态下无法进行该操作”）。
        # 只有等待一段咏唱宽限期仍无任何变化时，才补按一次确认以兼容费用/使用券弹窗。
        return self._wait_landing(hwnd, entry, target_name, allow_retry=not started)

    def _wait_landing(self, hwnd, entry, target_name, allow_retry=False):
        now = time.perf_counter()
        deadline = now + TELEPORT_LAND_TIMEOUT
        retry_at = (now + TELEPORT_RETRY_GRACE) if allow_retry else None
        retried = False
        last_map = None
        while time.perf_counter() < deadline:
            if self._hard_aborted():
                return False, "自动传送已取消（同步关闭/程序退出）"
            snap = self._snapshot(hwnd)
            if snap and snap.get("ok"):
                last_map = snap.get("map_id")
                loaded = bool(snap.get("loaded"))
                if loaded and _teleport_entry_matches_main(
                        entry, int(snap.get("map_id") or 0), int(snap.get("territory") or 0)):
                    return True, "自动传送完成：传送角色已到达 %s（地图 ID %s），已恢复同步" % (
                        target_name, snap.get("map_id"))
                if not loaded or snap.get("teleporting"):
                    retry_at = None  # 已进入咏唱/读图/传送流程，不再补确认
            now = time.perf_counter()
            if retry_at is not None and not retried and now >= retry_at:
                retried = True
                retry_at = None
                if not self._aborted():
                    self._tap(hwnd, TELEPORT_NAV_OK_VK)
            time.sleep(0.18)
        return False, "自动传送失败：等待落地校验超时（目标 %s，小号当前地图 ID %s）" % (
            target_name, last_map if last_map is not None else "?")

    def _tap(self, hwnd, vk):
        if not user32.IsWindow(hwnd):
            return False
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        ext = vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x90, 0x2C, 0x91)
        try:
            ok = post_key_message(hwnd, vk, scan, ext, False, False)
            time.sleep(TELEPORT_NAV_HOLD)
            post_key_message(hwnd, vk, scan, ext, False, True)
            time.sleep(TELEPORT_NAV_GAP)
            return bool(ok)
        except Exception:
            return False

    def _sleep_checked(self, seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            if self._aborted():
                return False
            time.sleep(min(0.05, max(0.0, end - time.perf_counter())))
        return not self._aborted()

    def _hard_aborted(self):
        if self._stop.is_set() or self._abort.is_set():
            return True
        if not self.engine.enabled:
            return True
        return False

    def _aborted(self):
        if self._hard_aborted():
            return True
        if self._main_hwnd is not None and user32.GetForegroundWindow() != self._main_hwnd:
            return True
        return False

    # ---------- 只读内存快照 ----------
    def _wait_menu_state(self, hwnd, want_open, fallback_wait):
        """菜单打开/关闭等待；AgentTeleport 的 AetheryteCount 是总条目数而非开关标志，这里使用固定等待。"""
        return self._sleep_checked(fallback_wait)

    def _agent_teleport_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.agent_teleport_state()
        except Exception:
            return None

    def _teleport_list_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.teleport_list()
        except Exception:
            return None

    def _unlocked_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.unlocked_aetheryte_ids()
        except Exception:
            return None

    def _snapshot(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.snapshot()
        except Exception as e:
            self._log_fail("自动传送：读取地图/坐标失败：%s" % e)
            try:
                mem.close()
            except Exception:
                pass
            pid = getattr(mem, "pid", None)
            if pid:
                self._memory.pop(pid, None)
                self._fail_until[pid] = time.perf_counter() + 3.0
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
        if until is not None and now < until:
            return None
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            self._memory[pid] = mem
            self._fail_until.pop(pid, None)
            self.engine.log("自动传送：已连接游戏进程 PID %d（只读地图/坐标，不写游戏内存）" % pid)
            return mem
        except Exception as e:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
            self._fail_until[pid] = time.perf_counter() + 15.0
            self._log_fail("自动传送：连接 PID %d 失败：%s（15 秒后重试）" % (pid, e))
            return None

    # ---------- 输出 ----------
    def _set_status(self, text):
        try:
            if text == getattr(self.engine, "teleport_status", None):
                return
            self.engine.teleport_status = text
            self.engine.events.put(("teleport", text))
        except Exception:
            pass

    def _log(self, msg, force=False):
        self.engine.log(msg)

    def _log_fail(self, msg):
        now = time.perf_counter()
        if msg == self._last_fail_text and now - self._last_fail_log < 15.0:
            return
        self._last_fail_log = now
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

【定点留守（默认 G）】
1. 用途：踩塔等需要“主号去别处、小号留在原地”的场景。同步开启且主号 FF14 窗口在前台时按 G（可在“⚙ 键位设置 → 基础快捷键 → 定点留守”修改）：程序释放已按住的键与侧键，冻结所有其他勾选窗口的键盘/侧键/鼠标视角/滚轮转发，停止自动校准并取消进行中的自动传送；主号照常操作，状态胶囊显示“定点留守”。
2. 恢复：回到主号 FF14 窗口再按一次 G 恢复完整同步；若前台切到另一个已勾选的 FF14 窗口（主从互换）、关闭同步或退出程序也会自动解除留守。临时切到浏览器/聊天窗口不会解除。
3. 注意：G 仅在“同步开启且前台是已勾选的 FF14 窗口”且“至少勾选 2 个窗口”时被程序拦截作为留守键，其他时候按 G 仍正常输入游戏；若游戏内 G 绑定了常用技能，建议把定点留守改到其他不常用按键（例如 Alt+G 或鼠标侧键之外的单键）。

【自动校准（v2.1.2）】
1. 原理：程序以只读方式读取各客户端的内存（OpenProcess + ReadProcessMemory，不写入任何游戏内存），拿到角色坐标、镜头水平朝向与地图 ID；偏差超过阈值时，短暂接管跟随者的方向键与 W 键把它拉回，回到阈值内立刻交还。
2. 使用条件：同步已开启、两个客户端在同一地图且地图已加载、跟随模式未启动；坐骑/飞行/潜水/读图/过场时不建议依赖它（此时请在“同步选项 → 自动校准”里临时关闭）。
3. 主从判定：当前位于最前面的 FF14 窗口为主号，其余勾选窗口为跟随者；切换前台窗口时校准状态自动重置，不会反向拉扯旧主号。
4. 阈值与策略：“偏差阈值”默认 3 码（1.5～10 可调）；“距离策略”选“智能（远距沿轨迹）”时，距离较远会沿主号最近走过的轨迹取航点追赶，选“仅直线纠偏”则始终直线走向主号。
5. 接管期间：只暂停向该跟随者镜像移动/转向键（W/A/S/D 与方向键，避免与自动走位冲突），技能、跳跃、疾跑、修饰键和鼠标侧键仍照常镜像，鼠标视角/滚轮同步继续；程序单独发送方向键/W 控制走位。主号输入照旧镜像给其他跟随者。跟随者被地形挡住或长时间无法靠近目标时会归还控制并暂停走位 4 秒，并在日志提示，请手动挪一下。
6. 安全：需要管理员权限；游戏更新后特征码失效会明确提示并自动回退为纯镜像同步；关闭同步（含 F9）会立即释放所有校准按键。

【自动传送（跨图）】
1. 原理：只读读取各窗口角色名与地图 ID/角色坐标；按角色名绑定主号/小号（只读 Character+0x30），支持单向与双向（谁在前台控制，另一个传送到它身边）。当控制角色与传送角色持续不在同一地图且控制角色所在地图有以太之光时，暂停向传送角色转发键鼠并暂停自动校准；向后台传送角色发送传送菜单键打开界面，ESC 关闭后再用快捷键重开（强制回到列表首行），按该角色可见列表序号按小键盘 2 下移 N 次、小键盘 0 确认一次（若 10 秒内既未读图也未变图，再补按一次以兼容费用/使用券弹窗，避免传送咏唱期间多按 0），轮询读图并按地图 ID 校验，成功恢复同步。执行期间看门狗会豁免右键镜头拖动并跳过暂停转发状态，避免误判光标抖动而中止传送。
2. 游戏内准备：将通用技能「传送」拖到小号热键栏并绑定一个按键，然后在「⚙ 键位设置 → 基础快捷键 → 传送菜单键」录制同一按键；传送界面标签页选「全部」，分类方式选「以地区为单位划分」；传送网使用券/费用确认弹窗建议自行调整，否则自动确认可能失败。自动传送执行期间不要右键拖动镜头（会切换焦点状态）。
3. 角色列表配置：主界面「同步选项 → 自动传送（跨图）→ 设置」中绑定主号/小号角色名，用角色标签页切换要编辑的角色；默认界面显示实时解锁摘要 + 自动识别的住宅条目摘要；住宅槽位与静态 107 项都收在「高级/回退设置」折叠区。打开弹窗/切换角色时只读读取角色的完整传送列表 Telepo.TeleportList（含住宅条目）与 UIState 解锁位图：顶部汇总如 三音 107/107 · 希伊·珂琳娜 105/107（缺 2），住宅条目自动从 Telepo 列表识别并填入回退槽位；实际传送时直接使用该角色真实传送列表的索引选点（住宅/静态都不再依赖手填顺序，读取失败才回退配置）。静态 107 项和住宅槽位仍可手动编辑作为回退。已配置过住宅/列表的其他角色会自动加入自动传送队伍（支持多个小号依次传送）。
4. 双向模式（默认开启）：两个绑定角色中谁在前台控制，谁留在原地，另一个角色传送到它所在的地图（使用被传送角色自己的住宅与解锁配置）；取消勾选「允许双向自动传送」则退回单向，只允许主号在前台把绑定小号传过来。双向模式下点击切换窗口会被视为切换控制角色，需注意不要误切。
5. 使用前提与限制：角色名绑定优先于窗口顺序；单向模式当前前台不是绑定主号时暂停并提示切回；双向模式要求前台是绑定角色之一。控制角色在副本内/地图无可用以太之光、战斗中/死亡/传送读图中、被传送角色在副本内或住宅区无对应住宅条目时不会执行；停止同步、开启跟随模式会取消本次传送。传送确认后通过 Telepo.ActiveTeleportRequest 识别咏唱/读图状态，避免多按确认；失败进入 30 秒冷却并写日志；传送只到以太之光，落地后仍需同图自动校准走过去。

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


FLAT_BUTTON_STYLES = {
    "primary": (UI_PRIMARY, UI_ON_PRIMARY, UI_PRIMARY_DARK, UI_PRIMARY, UI_PRIMARY_DARK),
    "secondary": (UI_SURFACE_ALT, UI_TEXT, UI_SURFACE_PRESSED, UI_BORDER_STRONG, UI_PRIMARY),
    "ghost": (UI_CARD, UI_PRIMARY, UI_SURFACE_HOVER, UI_CARD, UI_PRIMARY),
    "quiet": (UI_INPUT_BG, UI_TEXT, UI_SURFACE_HOVER, UI_BORDER_STRONG, UI_PRIMARY),
    "recording": (UI_PRIMARY_SOFT, UI_PRIMARY_DARK, UI_PRIMARY_SOFT_HOVER, UI_PRIMARY, UI_PRIMARY_DARK),
}


def _flat_button_style(kind):
    return FLAT_BUTTON_STYLES.get(kind, FLAT_BUTTON_STYLES["secondary"])


def make_flat_button(parent, text, command, kind="secondary", font=None, padx=12, pady=5, **kw):
    bg, fg, active_bg, border, focus_color = _flat_button_style(kind)
    btn = tk.Button(
        parent, text=text, command=command, font=font or UI_FONT_BODY,
        bg=bg, fg=fg, activebackground=active_bg, activeforeground=fg,
        disabledforeground=UI_DISABLED_FG,
        relief="flat", bd=0, highlightthickness=1 if kind in ("secondary", "quiet") else 0,
        highlightbackground=border, highlightcolor=focus_color,
        padx=scale_px(padx), pady=scale_px(pady), cursor="hand2", takefocus=0, **kw
    )
    btn._ui_kind = kind
    btn._ui_base_kind = kind
    btn._ui_style = {"bg": bg, "fg": fg, "active_bg": active_bg,
                     "border": border, "focus": focus_color}
    btn._ui_enabled = True

    def on_enter(_e):
        try:
            if str(btn.cget("state")) == "disabled":
                return
            st = getattr(btn, "_ui_style", None)
            if st:
                btn.configure(bg=st["active_bg"])
        except Exception:
            pass

    def on_leave(_e):
        try:
            if str(btn.cget("state")) == "disabled":
                return
            st = getattr(btn, "_ui_style", None)
            if st:
                btn.configure(bg=st["bg"])
        except Exception:
            pass

    btn.bind("<Enter>", on_enter)
    btn.bind("<Leave>", on_leave)
    return btn


def set_button_kind(btn, kind):
    """切换按钮的展示风格（不改变 command/state 语义；供录制态、动态主次样式复用）。"""
    try:
        bg, fg, active_bg, border, focus_color = _flat_button_style(kind)
        btn._ui_kind = kind
        btn._ui_style = {"bg": bg, "fg": fg, "active_bg": active_bg,
                         "border": border, "focus": focus_color}
        if str(btn.cget("state")) != "disabled":
            btn.configure(bg=bg, fg=fg, activebackground=active_bg, activeforeground=fg,
                          highlightbackground=border if int(str(btn.cget("highlightthickness"))) > 0 else bg,
                          highlightcolor=focus_color, cursor="hand2")
    except Exception:
        pass


def set_button_enabled(btn, enabled):
    """统一按钮可用/禁用外观：禁用时保持文字可读、无手型光标、不响应 hover。"""
    try:
        enabled = bool(enabled)
        btn._ui_enabled = enabled
        if enabled:
            st = getattr(btn, "_ui_style", None) or {}
            bg = st.get("bg", UI_SURFACE_ALT)
            fg = st.get("fg", UI_TEXT)
            active_bg = st.get("active_bg", UI_SURFACE_PRESSED)
            border = st.get("border", UI_BORDER_STRONG)
            focus_color = st.get("focus", UI_PRIMARY)
            btn.configure(state="normal", bg=bg, fg=fg,
                          activebackground=active_bg, activeforeground=fg,
                          highlightbackground=border if int(str(btn.cget("highlightthickness"))) > 0 else bg,
                          highlightcolor=focus_color, cursor="hand2")
        else:
            btn.configure(state="disabled", bg=UI_DISABLED_BG, fg=UI_DISABLED_FG,
                          activebackground=UI_DISABLED_BG, activeforeground=UI_DISABLED_FG,
                          disabledforeground=UI_DISABLED_FG,
                          highlightbackground=UI_DISABLED_BG, cursor="arrow")
    except Exception:
        pass


def _ui_button_can_invoke(widget):
    try:
        if str(widget.cget("state")) == "disabled":
            return False
    except Exception:
        return False
    guard = getattr(widget, "_ui_activate_guard", None)
    if callable(guard):
        try:
            return bool(guard())
        except Exception:
            return False
    return True


def set_activation_guard(widget, guard):
    """为纯展示键盘激活设置守卫（例如键位录制期间不触发普通按钮）。"""
    try:
        widget._ui_activate_guard = guard
    except Exception:
        pass


def make_focusable(widget, base_bg=None, focus_color=UI_PRIMARY, bind_return=True):
    """统一 Tab 焦点、可见焦点圈、Enter/空格触发；保持原 command/invoke 流程。"""
    try:
        widget.configure(takefocus=1)
        if base_bg is None:
            st = getattr(widget, "_ui_style", None)
            if st:
                base_bg = st.get("border") if str(widget.cget("state")) != "disabled" else UI_DISABLED_BG
            else:
                base_bg = widget.cget("bg")
        widget.configure(highlightthickness=2, highlightbackground=base_bg,
                         highlightcolor=focus_color)
    except Exception:
        pass
    if bind_return:
        try:
            widget.bind("<Return>", lambda e, w=widget: (
                w.invoke() if _ui_button_can_invoke(w) else None, "break")[1])
        except Exception:
            pass
        try:
            # 禁用/录制守卫时拦截空格，避免默认 Button 类绑定触发 invoke；正常时交给默认绑定
            widget.bind("<Key-space>", lambda e, w=widget: "break" if not _ui_button_can_invoke(w) else None)
            widget.bind("<KeyRelease-space>", lambda e, w=widget: "break" if not _ui_button_can_invoke(w) else None)
        except Exception:
            pass
    return widget


PILL_STYLES = {
    "neutral": (UI_TEXT, UI_SURFACE_PRESSED),
    "success": (UI_ON_PRIMARY, UI_SUCCESS_PILL),
    "warning": (UI_ON_PRIMARY, UI_WARN),
    "danger": (UI_ON_PRIMARY, UI_DANGER),
    "follow": (UI_ON_PRIMARY, UI_FOLLOW),
    "quiet_success": (UI_SUCCESS_TEXT, UI_SUCCESS_SOFT),
    "quiet_warn": (UI_WARN_DARK, UI_WARN_SOFT),
}


def set_pill(pill, semantic, text):
    fg, fill = PILL_STYLES.get(semantic, PILL_STYLES["neutral"])
    try:
        pill.set(text, fg, fill)
    except Exception:
        pass


def make_keycap(parent, text="", bg=UI_INPUT_BG, font=None, fg=UI_TEXT, **kw):
    """中性描边键帽：用于显示快捷键/键位，不使用主色实心或可点击蓝色。"""
    return tk.Label(
        parent, text=text, bg=bg, fg=fg, font=font or (UI_FONT, 9, "bold"),
        padx=scale_px(UI_SPACE_SM), pady=scale_px(1),
        highlightthickness=1, highlightbackground=UI_BORDER_STRONG,
        highlightcolor=UI_BORDER_STRONG, **kw)


def make_info_block(parent, text, bg=UI_SURFACE_ALT, fg=UI_MUTED_STRONG, font=None):
    """轻量说明块：浅底 + 细边框 + 9pt 可读文案，替代低对比小字墙。"""
    box = tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=UI_BORDER,
                   highlightcolor=UI_BORDER)
    lbl = tk.Label(box, text=text, bg=bg, fg=fg, font=font or UI_FONT_SMALL,
                   justify="left", anchor="w")
    lbl.pack(fill="x", padx=scale_px(UI_SPACE_LG), pady=scale_px(UI_SPACE_MD))
    bind_wraplength(lbl, box, margin=UI_SPACE_LG * 2 + 2, initial=scale_px(280))
    return box, lbl


def make_form_row(parent, title, sub=None, bg=UI_CARD, title_width=None, sub_var=None,
                  compact_sub=False, compact_labels=None):
    """统一表单行：左侧标题/说明（自动换行）+ 右侧固定动作列。"""
    row = tk.Frame(parent, bg=bg)
    row.grid_columnconfigure(0, weight=1)
    row.grid_columnconfigure(1, weight=0, minsize=scale_px(64))
    left = tk.Frame(row, bg=bg)
    left.grid(row=0, column=0, sticky="ew", padx=(0, scale_px(UI_SPACE_MD)))
    right = tk.Frame(row, bg=bg)
    right.grid(row=0, column=1, sticky="e")
    if title_width:
        tk.Label(left, text=title, bg=bg, fg=UI_TEXT, font=UI_FONT_BODY,
                 width=title_width, anchor="w").pack(side="left")
    else:
        tk.Label(left, text=title, bg=bg, fg=UI_TEXT, font=UI_FONT_BODY).pack(anchor="w")
    sub_lbl = None
    if sub is not None or sub_var is not None:
        kw = {"textvariable": sub_var} if sub_var is not None else {"text": sub}
        sub_lbl = tk.Label(left, bg=bg, fg=UI_MUTED, font=UI_FONT_SMALL,
                           justify="left", anchor="w", **kw)
        sub_lbl.pack(anchor="w", pady=(scale_px(1), 0))
        bind_wraplength(sub_lbl, row, margin=88)
        if compact_sub and compact_labels is not None:
            compact_labels.append((sub_lbl, {"anchor": "w"}))
    return row, left, right


def style_tab_button(btn, active, indicator=None, indicator_bg=UI_CARD):
    """页签次级选中态：浅蓝底深蓝字 + 底部蓝线；未选中浅中性底深灰字。"""
    try:
        btn.configure(
            bg=UI_PRIMARY_SOFT if active else UI_SURFACE_ALT,
            fg=UI_PRIMARY_DARK if active else UI_MUTED_STRONG,
            activebackground=UI_PRIMARY_SOFT_HOVER if active else UI_SURFACE_HOVER,
            activeforeground=UI_PRIMARY_DARK if active else UI_TEXT,
            font=(UI_FONT, 10, "bold" if active else "normal"),
            highlightbackground=UI_TIP_BORDER if active else UI_BORDER,
            highlightcolor=UI_PRIMARY, cursor="hand2")
    except Exception:
        pass
    if indicator is not None:
        try:
            indicator.configure(bg=UI_PRIMARY if active else indicator_bg)
        except Exception:
            pass


def bind_accordion_header(header, widgets, arrow_label, on_toggle, base_bg=UI_CARD,
                          hover_bg=UI_SURFACE_HOVER, focus_color=UI_PRIMARY):
    """统一手风琴头：整行 hover 浅底、单箭头、Tab 焦点、Enter/Space 切换。"""
    try:
        header.configure(takefocus=1, highlightthickness=2,
                         highlightbackground=base_bg, highlightcolor=focus_color,
                         cursor="hand2")
    except Exception:
        pass
    for w in widgets:
        try:
            w.configure(cursor="hand2")
        except Exception:
            pass

    def _hover(on):
        bg = hover_bg if on else base_bg
        for w in widgets:
            try:
                w.configure(bg=bg)
            except Exception:
                pass
        try:
            header.configure(highlightbackground=bg)
        except Exception:
            pass

    def _activate(_e=None):
        try:
            header.focus_set()
        except Exception:
            pass
        try:
            on_toggle()
        except Exception:
            pass
        return "break"

    for w in widgets:
        w.bind("<Button-1>", _activate)
        w.bind("<Enter>", lambda e: _hover(True))
        w.bind("<Leave>", lambda e: _hover(False))
    header.bind("<Return>", _activate)
    header.bind("<space>", _activate)
    header.bind("<Key-space>", _activate)
    return header


def make_dialog_header(parent, title, subtitle=None, bg=UI_BG, padx=20, top_pad=14,
                       bottom_pad=6, initial_wrap=None):
    """弹窗统一标题区：15bold 主标题 + 10 normal 副标题；返回 (frame, subtitle_label)。"""
    head = tk.Frame(parent, bg=bg)
    head.pack(fill="x", padx=scale_px(padx), pady=(scale_px(top_pad), scale_px(bottom_pad)))
    tk.Label(head, text=title, bg=bg, fg=UI_TEXT, font=UI_FONT_TITLE).pack(anchor="w")
    sub_lbl = None
    if subtitle:
        sub_fg = UI_MUTED_STRONG if bg == UI_BG else UI_MUTED
        sub_lbl = tk.Label(head, text=subtitle, bg=bg, fg=sub_fg, font=UI_FONT_BODY,
                           justify="left", anchor="w")
        sub_lbl.pack(anchor="w", pady=(scale_px(2), 0))
        if initial_wrap is None:
            initial_wrap = max(scale_px(160), scale_px(740) - scale_px(padx * 2 + 4))
        sub_lbl.configure(wraplength=initial_wrap)
        bind_wraplength(sub_lbl, parent, margin=padx * 2 + 4, initial=initial_wrap)
    return head, sub_lbl


def make_dialog_footer(parent, padx=20, top_pad=8, bottom_pad=14, before=None):
    """固定底部操作栏容器（由调用方继续放置按钮，保持原有回调顺序）。"""
    footer = tk.Frame(parent, bg=UI_BG)
    kw = {"side": "bottom", "fill": "x", "padx": scale_px(padx),
          "pady": (scale_px(top_pad), scale_px(bottom_pad))}
    if before is not None:
        kw["before"] = before
    footer.pack(**kw)
    return footer


def setup_ttk_styles(root):
    """集中配置统一输入控件主题；保留 Main.* / Teleport.* 旧样式名兼容映射。"""
    try:
        style = ttk.Style(root)
        pad = (scale_px(UI_SPACE_SM), scale_px(UI_SPACE_XS))
        for name in ("Shared.TCombobox", "Shared.TSpinbox",
                     "Main.TCombobox", "Main.TSpinbox", "Teleport.TCombobox"):
            style.configure(
                name, font=UI_FONT_BODY, padding=pad,
                fieldbackground=UI_INPUT_BG, background=UI_SURFACE_ALT, foreground=UI_TEXT,
                arrowcolor=UI_MUTED, bordercolor=UI_BORDER, lightcolor=UI_BORDER,
                darkcolor=UI_BORDER, relief="flat")
            style.map(
                name,
                fieldbackground=[("readonly", UI_INPUT_BG), ("disabled", UI_DISABLED_BG)],
                foreground=[("readonly", UI_TEXT), ("disabled", UI_DISABLED_FG)],
                selectbackground=[("readonly", UI_INPUT_BG)],
                selectforeground=[("readonly", UI_TEXT)],
                bordercolor=[("focus", UI_PRIMARY), ("hover", UI_MUTED)],
                lightcolor=[("focus", UI_PRIMARY), ("hover", UI_MUTED)],
                darkcolor=[("focus", UI_PRIMARY), ("hover", UI_MUTED)],
                arrowcolor=[("hover", UI_TEXT), ("focus", UI_PRIMARY)])
        root.option_add("*TCombobox*Listbox.font", UI_FONT_BODY)
        root.option_add("*TCombobox*Listbox.background", UI_INPUT_BG)
        root.option_add("*TCombobox*Listbox.foreground", UI_TEXT)
        root.option_add("*TCombobox*Listbox.selectBackground", UI_PRIMARY_SOFT)
        root.option_add("*TCombobox*Listbox.selectForeground", UI_TEXT)
    except Exception:
        pass


GUIDE_HEADING_RE = re.compile(r"^【[^】]+】$")


def populate_guide_text(widget, text=None):
    """使用说明/内置指南统一正文填充与标题加粗（不改 guide_text 内容语义）。"""
    content = guide_text() if text is None else text
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    try:
        widget.tag_configure("heading", font=(UI_FONT, 10, "bold"), foreground=UI_TEXT)
        widget.tag_configure("body", foreground=UI_TEXT)
    except Exception:
        pass
    for line in content.splitlines():
        if GUIDE_HEADING_RE.match(line.strip()):
            widget.insert("end", "%s\n" % line.strip(), ("heading",))
        else:
            widget.insert("end", "%s\n" % line, ("body",))
    widget.configure(state="disabled")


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

    def set(self, text, fg=UI_TEXT, fill=UI_SURFACE_PRESSED):
        self.delete("all")
        w = max(scale_px(40), self._font.measure(text) + scale_px(24))
        h = self._h
        self.configure(width=w, height=h)
        pts = rounded_rect_points(1, 1, w - 1, h - 1, h / 2.0)
        self.create_polygon(pts, smooth=True, splinesteps=10, fill=fill, outline="")
        self.create_text(w / 2.0, h / 2.0, text=text, fill=fg, font=self._font)


class Toggle(tk.Canvas):
    """现代开关控件，绑定 BooleanVar。"""

    def __init__(self, parent, variable, bg=UI_CARD, width=44, height=24, on_color=UI_TOGGLE_ON):
        width, height = scale_px(width), scale_px(height)
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0, width=width, height=height,
                         cursor="hand2", takefocus=1)
        self.var = variable
        self._tw = width
        self._th = height
        self._pad = max(2, scale_px(4))
        self._on_color = on_color
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._key_toggle)
        self.bind("<Key-space>", self._key_toggle)
        self.bind("<FocusIn>", lambda e: self._draw())
        self.bind("<FocusOut>", lambda e: self._draw())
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

    def _key_toggle(self, _e=None):
        self.var.set(not bool(self.var.get()))
        return "break"

    def _draw(self):
        try:
            self.delete("all")
        except Exception:
            return
        w, h = self._tw, self._th
        on = bool(self.var.get())
        track = self._on_color if on else UI_BORDER_STRONG
        self.create_polygon(rounded_rect_points(1, 1, w - 1, h - 1, h / 2.0),
                            smooth=True, splinesteps=12, fill=track, outline="")
        pad = self._pad
        d = max(scale_px(8), h - 2 * pad)
        x = (w - d - pad) if on else pad
        self.create_oval(x, pad, x + d, h - pad, fill=UI_ON_PRIMARY, outline="")
        try:
            if self.focus_get() is self:
                self.create_polygon(rounded_rect_points(1.5, 1.5, w - 1.5, h - 1.5, h / 2.0),
                                    smooth=True, splinesteps=12, fill="", outline=UI_TEXT, width=2)
        except Exception:
            pass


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

    def __init__(self, parent, bg=UI_BG, autohide_vbar=False):
        super().__init__(parent, bg=bg)
        self._autohide_vbar = bool(autohide_vbar)
        self._vbar_job = None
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
        self.body.bind("<Configure>", lambda e: self._schedule_vbar_sync(), add="+")
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Configure>", lambda e: self._schedule_vbar_sync(), add="+")
        self.canvas.bind("<Enter>", lambda e: self.canvas.focus_set())
        if self._autohide_vbar:
            self._schedule_vbar_sync()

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

    def _schedule_vbar_sync(self):
        if not self._autohide_vbar:
            return
        try:
            if self._vbar_job is not None:
                self.after_cancel(self._vbar_job)
        except Exception:
            pass
        try:
            self._vbar_job = self.after(30, self.sync_scrollbar)
        except Exception:
            self._vbar_job = None

    def sync_scrollbar(self):
        """内容未超出时隐藏滚动条；仅在正文确实需要滚动时显示。"""
        self._vbar_job = None
        if not self._autohide_vbar:
            return
        try:
            self.canvas.update_idletasks()
            self.body.update_idletasks()
            for _ in range(2):
                need = self.body.winfo_reqheight() > max(1, self.canvas.winfo_height()) + 1
                mapped = bool(self.vbar.winfo_ismapped())
                if need == mapped:
                    break
                if need:
                    self.vbar.pack(side="right", fill="y")
                else:
                    self.vbar.pack_forget()
                    self.canvas.yview_moveto(0.0)
                self.canvas.update_idletasks()
                self.body.update_idletasks()
            self._on_body_configure()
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

    HOTKEYS = [
        ("toggle", "开始/停止同步", "开启或关闭按键与鼠标同步。"),
        ("follow", "跟随模式", "主号按此键进入/退出跟随模式；主界面主按钮显示同一快捷键。"),
        ("park", "定点留守", "主号在前台按此键冻结/恢复所有跟随窗口：冻结期间不转发键鼠与鼠标视角、不自动校准、不自动传送，主号照常操作。默认 G。"),
        ("macro", "跟随宏键", "先在游戏里用小号建宏并绑定按键，点「复制宏」可直接粘贴；再把这里录制为与游戏内宏相同的按键（主号不要绑该宏）。"),
        ("test", "发送测试键", "未绑定显示“未设置”；绑定后按下会向所有已勾选窗口发送一次 F1 测试键。"),
        ("teleport", "传送菜单键", "先在游戏里把通用技能「传送」拖到小号热键栏并绑定一个按键，再在这里录制相同按键；跨图自动传送时用它打开小号传送界面。"),
    ]

    def __init__(self, app, initial_tab="basic"):
        self.app = app
        self.engine = app.engine
        self.draft = {
            "toggle": [app.hotkey_mods, app.hotkey_vk],
            "follow": [app.follow_hotkey_mods, app.follow_hotkey_vk],
            "park": [getattr(app, "park_hotkey_mods", 0), getattr(app, "park_hotkey_vk", VK_G)],
            "macro": [app.follow_macro_mods, app.follow_macro_vk],
            "test": [app.test_hotkey_mods, app.test_hotkey_vk],
            "teleport": [getattr(app, "teleport_mods", 0), getattr(app, "teleport_vk", 0)],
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
        try:
            self.top.after(50, self._settle_fit)
            self.top.after(140, self._settle_fit)
        except Exception:
            pass

    def _settle_fit(self):
        try:
            if self.top.winfo_exists():
                self._fit_dialog(self.active_tab)
        except Exception:
            pass

    def _fit_dialog(self, key=None):
        """按当前页签真实内容高度自适应并限制在工作区内；隐藏页签不参与测量。"""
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
            min_w = min(scale_px(620), max_w)
            min_h = min(scale_px(360), max_h)
            try:
                self.top.minsize(min_w, min_h)
                self.top.maxsize(max_w, max_h)
            except Exception:
                pass

            def _center(h):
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
                return x, y

            cur_w = self.top.winfo_width()
            if cur_w != w:
                x, y = _center(min_h)
                self.top.geometry("%dx%d+%d+%d" % (w, min_h, x, y))
            self.top.update_idletasks()
            try:
                self.scroll.sync_scrollbar()
            except Exception:
                pass
            self.top.update_idletasks()
            footer_h = 0
            if getattr(self, "footer", None) is not None:
                footer_h = self.footer.winfo_reqheight() + scale_px(8) + scale_px(14) + 1
            h = min_h
            for _ in range(2):
                content_h = self.scroll.body.winfo_reqheight()
                desired = content_h + footer_h + scale_px(4)
                h = min(max(desired, min_h), max_h)
                x, y = _center(h)
                self.top.geometry("%dx%d+%d+%d" % (w, h, x, y))
                self.top.update_idletasks()
                try:
                    self.scroll.sync_scrollbar()
                except Exception:
                    pass
                self.top.update_idletasks()
        except Exception:
            pass

    def _focus_btn(self, btn, base_bg=None, focus_color=UI_PRIMARY):
        make_focusable(btn, base_bg=base_bg, focus_color=focus_color)
        set_activation_guard(btn, lambda: self.recording_target is None)
        return btn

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
        setup_ttk_styles(top)
        self.scroll = ScrollFrame(top, bg=UI_BG, autohide_vbar=True)
        self.scroll.pack(fill="both", expand=True)
        try:
            top.bind("<MouseWheel>", self.scroll.handle_wheel)
        except Exception:
            pass
        content = self.scroll.body
        make_dialog_header(content, "键位设置",
                           "录制键位后统一保存；同步运行中请先停止同步再保存。",
                           bg=UI_BG, padx=20, top_pad=14, bottom_pad=8)

        tabs = tk.Frame(content, bg=UI_BG)
        tabs.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(8)))
        self.tab_indicators = {}
        for key, label in (("basic", "基础快捷键"), ("whitelist", "跟随放行单键"),
                           ("move", "移动键"), ("ground", "场地技能宏")):
            holder = tk.Frame(tabs, bg=UI_BG)
            holder.pack(side="left", padx=(0, scale_px(UI_SPACE_SM)))
            btn = tk.Button(holder, text=label, command=lambda k=key: self._switch_tab(k),
                            font=(UI_FONT, 10), relief="flat", bd=0, highlightthickness=1,
                            highlightbackground=UI_BORDER, highlightcolor=UI_PRIMARY,
                            padx=scale_px(14), pady=scale_px(6), cursor="hand2", takefocus=1)
            btn.pack()
            self._focus_btn(btn, base_bg=UI_BORDER_STRONG)
            ind = tk.Frame(holder, bg=UI_BG, height=scale_px(2))
            ind.pack(fill="x")
            self.tab_btns[key] = btn
            self.tab_indicators[key] = ind

        card = Card(content, padx=UI_CARD_PADX, pady=UI_CARD_PADY)
        card.pack(fill="x", padx=scale_px(20))

        # ---------- 基础快捷键 ----------
        basic = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["basic"] = basic
        basic.grid_columnconfigure(0, weight=1)
        basic.grid_columnconfigure(2, minsize=scale_px(66))
        self.clear_btns = {}
        for row_idx, (key, title, sub) in enumerate(self.HOTKEYS):
            left = tk.Frame(basic, bg=UI_CARD)
            left.grid(row=row_idx, column=0, sticky="ew", padx=(0, scale_px(8)), pady=scale_px(5))
            tk.Label(left, text=title, bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_BODY).pack(anchor="w")
            if sub:
                sub_lbl = tk.Label(left, text=sub, bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                   justify="left", anchor="w", wraplength=scale_px(180))
                sub_lbl.pack(fill="x", anchor="w")
                bind_wraplength(sub_lbl, left, margin=4)
            val = make_keycap(basic, "未设置", width=18, anchor="center", font=(UI_FONT, 9, "bold"))
            val.grid(row=row_idx, column=1, sticky="e", padx=(scale_px(8), scale_px(8)),
                     pady=scale_px(5))
            self.value_labels[key] = val
            if key == "macro":
                copy_btn = make_flat_button(basic, "复制宏", self._copy_follow_macro,
                                            "secondary", font=UI_FONT_SMALL, padx=8, pady=4,
                                            width=6)
                copy_btn.grid(row=row_idx, column=2, sticky="e", padx=(0, scale_px(4)),
                              pady=scale_px(5))
                self._focus_btn(copy_btn)
                self.follow_copy_btn = copy_btn
            else:
                tk.Frame(basic, bg=UI_CARD, width=1, height=1).grid(
                    row=row_idx, column=2, sticky="e", padx=(0, scale_px(4)))
            b = make_flat_button(basic, "录制", lambda k=key: self._begin_record(k),
                                 "secondary", font=UI_FONT_SMALL, padx=10, pady=4, width=9)
            b.grid(row=row_idx, column=3, sticky="e", padx=(0, scale_px(4)), pady=scale_px(5))
            self._focus_btn(b)
            self.record_btns[key] = b
            clear_btn = make_flat_button(basic, "清除", lambda k=key: self._clear_binding(k),
                                         "ghost", font=UI_FONT_SMALL, padx=8, pady=4, width=5)
            clear_btn.grid(row=row_idx, column=4, sticky="e", pady=scale_px(5))
            self._focus_btn(clear_btn)
            self.clear_btns[key] = clear_btn
        self.follow_copy_hint_lbl = tk.Label(basic, text="", bg=UI_CARD, fg=UI_SUCCESS_TEXT,
                                             font=UI_FONT_SMALL, justify="left", anchor="w")
        self.follow_copy_hint_lbl.grid(row=len(self.HOTKEYS), column=0, columnspan=5, sticky="ew",
                                       pady=(scale_px(2), 0))
        bind_wraplength(self.follow_copy_hint_lbl, basic, margin=4)

        # ---------- 跟随放行单键 ----------
        wl_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["whitelist"] = wl_tab
        fx = tk.Frame(wl_tab, bg=UI_CARD)
        fx.pack(fill="x", pady=scale_px(4))
        tk.Label(fx, text="空格（跳跃）", bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_BODY).pack(side="left")
        p_fix = Pill(fx, bg=UI_CARD, font=(UI_FONT, 9), height=22)
        set_pill(p_fix, "quiet_success", "固定放行")
        p_fix.pack(side="right")
        tk.Label(wl_tab, text="自定义槽位（1~5）", bg=UI_CARD, fg=UI_TEXT,
                 font=(UI_FONT, 10, "bold")).pack(anchor="w", pady=(scale_px(8), scale_px(2)))
        self.wl_clear_btns = {}
        for i in range(FOLLOW_WL_SLOTS):
            r, _left, right = make_form_row(wl_tab, "槽位 %d" % (i + 1), title_width=7)
            r.pack(fill="x", pady=scale_px(3))
            b = make_flat_button(right, "未设置", lambda idx=i: self._begin_record("wl%d" % idx),
                                 "secondary", font=UI_FONT_SMALL, padx=10, pady=4, width=16)
            b.pack(side="left", padx=(0, scale_px(8)))
            self._focus_btn(b)
            self.wl_buttons[i] = b
            clr = make_flat_button(right, "清除", lambda idx=i: self._clear_slot(idx),
                                   "ghost", font=UI_FONT_SMALL, padx=8, pady=4, width=5)
            clr.pack(side="left")
            self._focus_btn(clr)
            self.wl_clear_btns[i] = clr
        wl_box, _ = make_info_block(
            wl_tab,
            "点击槽位后按任意单键或 Ctrl/Alt/Shift 组合键加入白名单（例如 Ctrl + Space）；录制时按 Delete/Backspace 清空该槽，Esc 取消。\n"
            "这些白名单键在跟随模式下也会同步给后台小号（空格单键已固定放行）。")
        wl_box.pack(fill="x", pady=(scale_px(8), 0))

        # ---------- 移动键 ----------
        move_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["move"] = move_tab
        mv_box, _ = make_info_block(
            move_tab, "跟随模式下这些键只用于主号移动：不会触发自动切回完全映射，也不会转发给小号。")
        mv_box.pack(fill="x", pady=(0, scale_px(6)))
        dir_names = ("向前移动", "向后移动", "向左移动", "向右移动")
        self.move_clear_btns = {}
        for i in range(MOVE_KEY_SLOTS):
            r, _left, right = make_form_row(move_tab, dir_names[i], title_width=8)
            r.pack(fill="x", pady=scale_px(3))
            b = make_flat_button(right, "未设置", lambda idx=i: self._begin_record("mv%d" % idx),
                                 "secondary", font=UI_FONT_SMALL, padx=10, pady=4, width=16)
            b.pack(side="left", padx=(0, scale_px(8)))
            self._focus_btn(b)
            self.move_buttons[i] = b
            clr = make_flat_button(right, "清除", lambda idx=i: self._clear_move(idx),
                                   "ghost", font=UI_FONT_SMALL, padx=8, pady=4, width=5)
            clr.pack(side="left")
            self._focus_btn(clr)
            self.move_clear_btns[i] = clr
        mv_box2, _ = make_info_block(
            move_tab,
            "点击槽位后按任意单键录制（仅单键，不支持组合键）；录制时按 Delete/Backspace 清空该槽，Esc 取消。\n"
            "默认 W / S / A / D；使用方向键或 ESDF 等自定义移动方式的玩家可在此修改。")
        mv_box2.pack(fill="x", pady=(scale_px(8), 0))

        # ---------- 场地技能宏（两行紧凑子卡，不折叠隐藏字段） ----------
        ground_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["ground"] = ground_tab
        gm_box, _ = make_info_block(
            ground_tab,
            "小号预设宏（点击“复制宏”生成 /micon + /ac 模板）并绑定到小号热键栏同一按键；主号按槽位键时程序把该键发给后台小号触发宏。最多 8 个槽位。")
        gm_box.pack(fill="x", pady=(0, scale_px(4)))
        tk.Label(ground_tab,
                 text="官方技能名（如 庇护所/野战治疗阵/地星），不要填玩家昵称",
                 bg=UI_CARD, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL, anchor="w").pack(
                     fill="x", pady=(0, scale_px(4)))
        ph_values = ["<%s>" % p for p in GROUND_PLACEHOLDERS]
        for i in range(GROUND_MACRO_SLOTS):
            slot = self.draft["ground"][i]
            slot_card = tk.Frame(ground_tab, bg=UI_INPUT_BG, highlightthickness=1,
                                 highlightbackground=UI_BORDER, highlightcolor=UI_BORDER,
                                 padx=scale_px(10), pady=scale_px(8))
            slot_card.pack(fill="x", pady=scale_px(4))
            row1 = tk.Frame(slot_card, bg=UI_INPUT_BG)
            row1.pack(fill="x")
            tk.Label(row1, text="槽位 %d" % (i + 1), bg=UI_INPUT_BG, fg=UI_TEXT,
                     font=UI_FONT_BODY, width=6, anchor="w").pack(side="left")
            lv = tk.StringVar(value=slot.get("label", ""))
            self.ground_label_vars.append(lv)
            entry = tk.Entry(row1, textvariable=lv, width=22, font=UI_FONT_BODY,
                             relief="flat", bd=0, highlightthickness=1,
                             highlightbackground=UI_BORDER_STRONG, highlightcolor=UI_PRIMARY,
                             bg=UI_INPUT_BG, fg=UI_TEXT, insertbackground=UI_TEXT)
            entry.pack(side="left", padx=(0, scale_px(8)), ipady=scale_px(3))
            b = make_flat_button(row1, "未设置", lambda idx=i: self._begin_record("gm%d" % idx),
                                 "secondary", font=UI_FONT_SMALL, padx=8, pady=4, width=14)
            b.pack(side="left")
            self._focus_btn(b)
            self.ground_buttons[i] = b
            row2 = tk.Frame(slot_card, bg=UI_INPUT_BG)
            row2.pack(fill="x", pady=(scale_px(6), 0))
            tk.Label(row2, text="占位符", bg=UI_INPUT_BG, fg=UI_MUTED_STRONG,
                     font=UI_FONT_SMALL).pack(side="left")
            pv = tk.StringVar(value="<%s>" % normalize_ground_placeholder(slot.get("placeholder")))
            self.ground_ph_vars.append(pv)
            ttk.Combobox(row2, textvariable=pv, values=ph_values, state="readonly", width=11,
                         font=UI_FONT_BODY, style="Shared.TCombobox",
                         takefocus=1).pack(side="left", padx=(scale_px(4), scale_px(10)))
            ptv = tk.BooleanVar(value=bool(slot.get("passthrough", True)))
            self.ground_pt_vars.append(ptv)
            chk = tk.Checkbutton(row2, text="透传主号", variable=ptv, bg=UI_INPUT_BG, fg=UI_TEXT,
                                 activebackground=UI_INPUT_BG, activeforeground=UI_TEXT,
                                 selectcolor=UI_INPUT_BG, highlightthickness=1,
                                 highlightbackground=UI_INPUT_BG, highlightcolor=UI_PRIMARY,
                                 bd=0, font=UI_FONT_SMALL, takefocus=1)
            chk.pack(side="left")
            make_focusable(chk, base_bg=UI_INPUT_BG)
            set_activation_guard(chk, lambda: self.recording_target is None)
            right_btn = tk.Frame(row2, bg=UI_INPUT_BG)
            right_btn.pack(side="right")
            copy_btn = make_flat_button(right_btn, "复制宏", lambda idx=i: self._copy_ground_macro(idx),
                                        "ghost", font=UI_FONT_SMALL, padx=8, pady=3)
            copy_btn.pack(side="left", padx=(0, scale_px(2)))
            self._focus_btn(copy_btn, base_bg=UI_INPUT_BG)
            test_btn = make_flat_button(right_btn, "测试", lambda idx=i: self._test_ground(idx),
                                        "ghost", font=UI_FONT_SMALL, padx=8, pady=3)
            test_btn.pack(side="left")
            self._focus_btn(test_btn, base_bg=UI_INPUT_BG)
        gm_box2, _ = make_info_block(
            ground_tab,
            "<t> 最常用（选中目标放目标脚下，未选目标由 <1> 兜底放自己脚下）；<attack1>～<attack8> 需先给敌人打对应攻击标记，否则会报“指定的目标名不正确”；<2>～<8> 为队伍成员位次。\n"
            "透传主号：勾选=主号正常执行并转发小号；取消=拦截主号、仅转发小号（仅在同步开启且主号在前台时生效）。\n"
            "点击槽位键位按钮录制（支持单键或 Ctrl/Alt/Shift 组合键），录制时按 Delete/Backspace 清空该槽，Esc 取消。\n"
            "跟随模式中：未加入放行白名单的透传键会触发自动切回同步；已加入白名单则照常转发且不退出跟随。忍者“缩地”等位移落点不保证精确。")
        gm_box2.pack(fill="x", pady=(scale_px(8), 0))

        self.status_lbl = tk.Label(content, text="", bg=UI_BG, fg=UI_MUTED_STRONG,
                                   font=UI_FONT_SMALL, anchor="w", justify="left")
        self.status_lbl.pack(fill="x", padx=scale_px(20), pady=(scale_px(10), 0))
        bind_wraplength(self.status_lbl, content, margin=40)
        tk.Label(content, text="提示：鼠标侧键 4/5 请在游戏内绑定为对应快捷键（不属于软件键位）。",
                 bg=UI_BG, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL, anchor="w").pack(
                     fill="x", padx=scale_px(20), pady=(scale_px(4), scale_px(10)))

        # 固定底部操作栏（内容创建后布局，保证 Tab 顺序与焦点）
        self.footer = make_dialog_footer(top, before=self.scroll)
        restore_btn = make_flat_button(self.footer, "恢复默认键位", self._restore_defaults, "quiet",
                                       font=UI_FONT_BODY, padx=10, pady=6)
        restore_btn.pack(side="left")
        self._focus_btn(restore_btn)
        save_btn = make_flat_button(self.footer, "保存并应用", self._save, "primary",
                                    font=UI_FONT_BUTTON, padx=16, pady=7)
        save_btn.pack(side="right")
        self._focus_btn(save_btn, focus_color=UI_PRIMARY_DARK)
        cancel_btn = make_flat_button(self.footer, "取消", self._on_cancel, "secondary",
                                      font=UI_FONT_BODY, padx=14, pady=7)
        cancel_btn.pack(side="right", padx=(0, 8))
        self._focus_btn(cancel_btn)
        tk.Frame(top, bg=UI_BORDER, height=1).pack(side="bottom", fill="x",
                                                    padx=scale_px(20), before=self.scroll)

    def _switch_tab(self, key):
        self.active_tab = key
        for k, frame in self.tab_frames.items():
            if k == key:
                frame.pack(fill="x")
            else:
                frame.pack_forget()
        indicators = getattr(self, "tab_indicators", {})
        for k, btn in self.tab_btns.items():
            style_tab_button(btn, k == key, indicators.get(k), indicator_bg=UI_BG)
        try:
            self.top.update_idletasks()
            self._fit_dialog(key)
        except Exception:
            pass

    def _set_status(self, text, color=UI_MUTED):
        try:
            if color == UI_MUTED:
                color = UI_MUTED_STRONG
            elif color == UI_SUCCESS:
                color = UI_SUCCESS_TEXT
            elif color == UI_WARN:
                color = UI_WARN_DARK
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
            rec = (self.recording_target == key)
            if rec:
                lbl.configure(text="请按快捷键…", bg=UI_PRIMARY_SOFT, fg=UI_PRIMARY_DARK,
                              highlightbackground=UI_PRIMARY)
                set_button_kind(self.record_btns[key], "recording")
                self.record_btns[key].configure(text="按下按键…")
            else:
                if vk:
                    lbl.configure(text=format_binding(mods, vk), bg=UI_INPUT_BG, fg=UI_TEXT,
                                  highlightbackground=UI_BORDER_STRONG)
                else:
                    lbl.configure(text="未设置", bg=UI_INPUT_BG, fg=UI_MUTED_STRONG,
                                  highlightbackground=UI_BORDER_STRONG)
                rb = self.record_btns[key]
                set_button_kind(rb, getattr(rb, "_ui_base_kind", "secondary"))
                rb.configure(text="录制")
            set_button_enabled(self.clear_btns[key], bool(vk))
        for i in range(FOLLOW_WL_SLOTS):
            entry = self.draft["wl"][i] if i < len(self.draft["wl"]) else (0, 0)
            m, vk = entry
            rec = (self.recording_target == "wl%d" % i)
            b = self.wl_buttons[i]
            if rec:
                set_button_kind(b, "recording")
                b.configure(text="请按按键…")
            else:
                set_button_kind(b, getattr(b, "_ui_base_kind", "secondary"))
                if vk:
                    b.configure(text=format_wl_entry(m, vk), fg=UI_TEXT)
                else:
                    b.configure(text="未设置", fg=UI_MUTED_STRONG)
            set_button_enabled(self.wl_clear_btns[i], bool(vk))
        for i in range(MOVE_KEY_SLOTS):
            vk = self.draft["move"][i] if i < len(self.draft["move"]) else 0
            rec = (self.recording_target == "mv%d" % i)
            b = self.move_buttons[i]
            if rec:
                set_button_kind(b, "recording")
                b.configure(text="请按按键…")
            else:
                set_button_kind(b, getattr(b, "_ui_base_kind", "secondary"))
                if vk:
                    b.configure(text=vk_display_name(vk, 0, False), fg=UI_TEXT)
                else:
                    b.configure(text="未设置", fg=UI_MUTED_STRONG)
            set_button_enabled(self.move_clear_btns[i], bool(vk))
        for i in range(GROUND_MACRO_SLOTS):
            slot = self.draft["ground"][i] if i < len(self.draft["ground"]) else default_ground_slot()
            rec = (self.recording_target == "gm%d" % i)
            vk = slot.get("vk", 0)
            b = self.ground_buttons[i]
            if rec:
                set_button_kind(b, "recording")
                b.configure(text="请按按键…")
            else:
                set_button_kind(b, getattr(b, "_ui_base_kind", "secondary"))
                if vk:
                    b.configure(text=format_wl_entry(slot.get("mods", 0), vk), fg=UI_TEXT)
                else:
                    b.configure(text="未设置", fg=UI_MUTED_STRONG)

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
        self.draft["park"] = [dc["park_hotkey_mods"], dc["park_hotkey_vk"]]
        self.draft["macro"] = [dc["follow_macro_mods"], dc["follow_macro_vk"]]
        self.draft["test"] = [dc["test_hotkey_mods"], dc["test_hotkey_vk"]]
        self.draft["teleport"] = [dc.get("teleport_mods", 0), dc.get("teleport_vk", 0)]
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
            "park_hotkey_mods": self.draft["park"][0], "park_hotkey_vk": self.draft["park"][1],
            "follow_macro_mods": self.draft["macro"][0], "follow_macro_vk": self.draft["macro"][1],
            "test_hotkey_mods": self.draft["test"][0], "test_hotkey_vk": self.draft["test"][1],
            "teleport_mods": self.draft["teleport"][0], "teleport_vk": self.draft["teleport"][1],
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


class TeleportSettingsDialog:
    """自动传送设置弹窗：配置小号可见的住宅条目与已解锁静态以太之光。"""

    def __init__(self, app):
        self.app = app
        self.top = tk.Toplevel(app.root)
        self.top.title("自动传送设置")
        self.top.configure(bg=UI_BG)
        self.top.resizable(True, True)
        self.top.transient(app.root)
        self.top.protocol("WM_DELETE_WINDOW", self._close)
        self.draft_profiles = sanitize_teleport_profiles(getattr(app, "teleport_profiles", {}) or {})
        self.detected_names = []
        try:
            for _hwnd, _pid, nm in detect_ffxiv_character_names():
                nm = sanitize_character_name(nm)
                if nm and nm not in self.detected_names:
                    self.detected_names.append(nm)
        except Exception:
            self.detected_names = []
        self.main_cur = sanitize_character_name(getattr(app, "teleport_main_name", "")) or "未绑定"
        self.alt_cur = sanitize_character_name(getattr(app, "teleport_alt_name", "")) or "未绑定"
        self.name_values = ["未绑定"] + list(self.detected_names)
        for cur in (self.main_cur, self.alt_cur):
            if cur != "未绑定" and cur not in self.name_values:
                self.name_values.append(cur)
        if self.main_cur not in self.name_values:
            self.main_cur = "未绑定"
        if self.alt_cur not in self.name_values:
            self.alt_cur = "未绑定"
        profile_names = []
        for nm in list(self.detected_names) + [self.main_cur, self.alt_cur] + list(self.draft_profiles.keys()):
            nm = sanitize_character_name(nm)
            if nm and nm != "未绑定" and nm not in profile_names:
                profile_names.append(nm)
        if not profile_names:
            profile_names = ["未绑定"]
        self.profile_values = profile_names
        default_profile = self.alt_cur if self.alt_cur in profile_names else (
            self.main_cur if self.main_cur in profile_names else profile_names[0])
        self.profile_cur = default_profile
        self.profile_var = tk.StringVar(value=default_profile)
        self.main_name_var = tk.StringVar(value=self.main_cur)
        self.alt_name_var = tk.StringVar(value=self.alt_cur)
        self.bidirectional_var = tk.BooleanVar(value=bool(getattr(app, "teleport_bidirectional", False)))
        self.vars = {}
        for _order, aid, _name, _region, _zone, _mid, _terr in AETHERITE_CATALOG:
            self.vars[aid] = tk.BooleanVar(value=False)
        self.housing_vars = {slot_key: tk.StringVar(value="未设置")
                             for slot_key, _slot_title, _type_label in HOUSING_SLOTS}
        self.verify_var = tk.StringVar(value="实时解锁：等待读取…")
        self.live_summary_var = tk.StringVar(value="实时读取：等待读取…")
        self.profile_title_var = tk.StringVar(value="")
        self.housing_status_var = tk.StringVar(value="自动识别住宅：等待读取…")
        self.live_status = {}
        self.advanced_open = False
        self.profile_tabs = {}
        self.profile_tab_indicators = {}
        self._scroll_job = None
        self._auto_fit_job = None
        self._auto_size = None
        self._auto_sizes = set()
        self._user_resized = False
        self._swap_tip_win = None
        self._swap_tip_job = None
        self._load_profile_into_ui(default_profile)
        self._build()
        self._fit()
        try:
            self.top.bind("<Configure>", self._on_top_configure, add="+")
        except Exception:
            pass
        try:
            self.top.grab_set()
        except Exception:
            pass
        try:
            self.top.after(70, self._settle_layout)
        except Exception:
            pass
        try:
            self.top.after(150, self._refresh_live_statuses)
        except Exception:
            pass

    def _load_profile_into_ui(self, name):
        name = sanitize_character_name(name)
        self.profile_cur = name
        try:
            self.profile_var.set(name)
        except Exception:
            pass
        prof = self.draft_profiles.get(name) or {"unlocked": [], "housing": []}
        uset = set(prof.get("unlocked", []) or [])
        for aid, var in self.vars.items():
            var.set(aid in uset)
        by_type = {h.get("type"): h for h in sanitize_teleport_housing(prof.get("housing", []))
                   if isinstance(h, dict)}
        for slot_key, _slot_title, _type_label in HOUSING_SLOTS:
            cur = str((by_type.get(slot_key) or {}).get("ward", "") or "未设置")
            if cur not in HOUSING_WARD_TO_MAP:
                cur = "未设置"
            var = self.housing_vars.get(slot_key)
            if var is not None:
                var.set(cur)
        try:
            self.profile_title_var.set("当前角色：%s" % (name or "未绑定"))
            self.housing_status_var.set(self._housing_summary_text(prof))
        except Exception:
            pass
        try:
            self._refresh_profile_tabs()
        except Exception:
            pass

    def _housing_summary_text(self, prof):
        housing = sanitize_teleport_housing((prof or {}).get("housing", []))
        by_type = {h.get("type"): h for h in housing if isinstance(h, dict)}
        parts = []
        for slot_key, slot_title, _type_label in HOUSING_SLOTS:
            h = by_type.get(slot_key)
            if not h:
                continue
            label = str(h.get("label") or "").strip()
            if not label:
                label = "%s %s" % (h.get("ward", ""), slot_title)
            parts.append("%s：%s" % (slot_title, label))
        if parts:
            return "自动识别住宅：" + "；".join(parts)
        return "自动识别住宅：未检测到住宅条目"

    def _refresh_profile_tabs(self):
        indicators = getattr(self, "profile_tab_indicators", {})
        for name, btn in getattr(self, "profile_tabs", {}).items():
            active = (name == self.profile_cur)
            style_tab_button(btn, active, indicators.get(name), indicator_bg=UI_CARD)

    def _select_profile(self, name):
        name = sanitize_character_name(name)
        if not name or name == self.profile_cur:
            return
        self._flush_ui_to_draft()
        self._load_profile_into_ui(name)
        if name not in self.live_status:
            self._auto_verify()
        else:
            self._apply_live_status_to_current()

    def _collect_ui_profile(self):
        unlocked = [item[1] for item in AETHERITE_CATALOG if self.vars[item[1]].get()]
        housing = []
        for slot_key, _slot_title, type_label in HOUSING_SLOTS:
            var = self.housing_vars.get(slot_key)
            ward = str((var.get() if var is not None else "") or "").strip()
            if ward in HOUSING_WARD_TO_MAP:
                housing.append({
                    "label": "%s %s" % (ward, type_label),
                    "map_id": HOUSING_WARD_TO_MAP[ward],
                    "type": slot_key,
                    "ward": ward,
                })
        return {"unlocked": unlocked, "housing": housing}

    def _flush_ui_to_draft(self):
        name = self.profile_cur
        if name and name != "未绑定":
            self.draft_profiles[name] = self._collect_ui_profile()

    def _on_profile_changed(self, _event=None):
        new = str(self.profile_var.get() or "").strip()
        if new == self.profile_cur:
            return
        self._flush_ui_to_draft()
        self._load_profile_into_ui(new)
        self._auto_verify()

    # ---------- 纯展示辅助（不改业务数据与保存逻辑） ----------
    def _make_focusable(self, widget, primary=False, base_bg=None):
        return make_focusable(widget, base_bg=base_bg,
                              focus_color=(UI_PRIMARY_DARK if primary else UI_PRIMARY))

    def _bind_return_invoke(self, widget):
        return make_focusable(widget)

    def _make_keycap(self, parent, text, bg=UI_INPUT_BG):
        return make_keycap(parent, text, bg=bg)

    def _swap_roles(self):
        """互换主号/小号两个下拉框当前选中的角色名（仅调整界面选择）。"""
        self._hide_swap_tip()
        try:
            main_n = str(self.main_name_var.get() or "")
            alt_n = str(self.alt_name_var.get() or "")
            if main_n == alt_n:
                return
            self.main_name_var.set(alt_n)
            self.alt_name_var.set(main_n)
        except Exception:
            pass

    def _schedule_swap_tip(self, delay=260):
        try:
            if self._swap_tip_job is not None:
                self.top.after_cancel(self._swap_tip_job)
        except Exception:
            pass
        try:
            self._swap_tip_job = self.top.after(delay, self._show_swap_tip)
        except Exception:
            self._swap_tip_job = None

    def _show_swap_tip(self):
        self._swap_tip_job = None
        try:
            if not self.top.winfo_exists() or not self.swap_btn.winfo_exists():
                return
            tw = self._swap_tip_win
            if tw is not None and tw.winfo_exists():
                return
            tw = tk.Toplevel(self.top)
            tw.withdraw()
            tw.overrideredirect(True)
            try:
                tw.transient(self.top)
            except Exception:
                pass
            tk.Label(tw, text="互换主号与小号", bg=UI_TEXT, fg=UI_ON_PRIMARY,
                     font=UI_FONT_SMALL, padx=scale_px(8), pady=scale_px(4)).pack()
            tw.update_idletasks()
            bx = self.swap_btn.winfo_rootx()
            by = self.swap_btn.winfo_rooty()
            bw = max(1, self.swap_btn.winfo_width())
            bh = max(1, self.swap_btn.winfo_height())
            w = tw.winfo_reqwidth()
            h = tw.winfo_reqheight()
            x = bx + bw // 2 - w // 2
            y = by + bh + scale_px(4)
            sw = self.top.winfo_screenwidth()
            sh = self.top.winfo_screenheight()
            x = max(scale_px(4), min(x, sw - w - scale_px(4)))
            if y + h > sh - scale_px(4):
                y = by - h - scale_px(4)
            tw.geometry("+%d+%d" % (x, max(scale_px(4), y)))
            tw.deiconify()
            self._swap_tip_win = tw
        except Exception:
            try:
                self._swap_tip_win = None
            except Exception:
                pass

    def _hide_swap_tip(self):
        try:
            if self._swap_tip_job is not None:
                self.top.after_cancel(self._swap_tip_job)
        except Exception:
            pass
        self._swap_tip_job = None
        try:
            tw = self._swap_tip_win
            if tw is not None and tw.winfo_exists():
                tw.destroy()
        except Exception:
            pass
        self._swap_tip_win = None

    def _setup_ttk_style(self):
        setup_ttk_styles(self.top)

    def _refresh_binding_hint(self):
        try:
            lbl = getattr(self, "binding_hint_lbl", None)
            if lbl is None or not lbl.winfo_exists():
                return
            detected = list(self.detected_names or [])
            main_n = str(self.main_name_var.get() or "").strip()
            alt_n = str(self.alt_name_var.get() or "").strip()
            main_n = "" if main_n == "未绑定" else main_n
            alt_n = "" if alt_n == "未绑定" else alt_n
            msg = ""
            color = UI_WARN
            if not detected:
                msg = "未检测到角色：请登录游戏并以管理员身份运行后，点「重新读取」。"
            else:
                invalid = []
                unbound = []
                for label, nm in (("主号", main_n), ("小号", alt_n)):
                    if not nm:
                        unbound.append(label)
                    elif nm not in detected:
                        invalid.append("%s「%s」" % (label, nm))
                if invalid:
                    msg = "绑定的%s当前未检测到，请从下拉框重新选择。" % "、".join(invalid)
                elif unbound:
                    msg = "%s尚未绑定，请从下拉框选择角色。" % "、".join(unbound)
            if msg:
                lbl.configure(text=msg, fg=color)
                if lbl.winfo_manager() != "pack":
                    lbl.pack(anchor="w", after=self.role_row, pady=(scale_px(4), 0))
            else:
                if lbl.winfo_manager() == "pack":
                    lbl.pack_forget()
        except Exception:
            pass

    def _refresh_direction_ui(self):
        try:
            val = bool(self.bidirectional_var.get())
            labels = ((self.bidir_btn, val, "双向：谁在前台谁留下，另一个传过来（默认）"),
                      (self.uni_btn, not val, "仅单向：只有主号在前台时才传送小号"))
            for btn, active, label in labels:
                btn.configure(
                    text=("● " if active else "○ ") + label,
                    bg=UI_PRIMARY_SOFT if active else UI_SURFACE_ALT,
                    fg=UI_PRIMARY_DARK if active else UI_MUTED_STRONG,
                    activebackground=UI_PRIMARY_SOFT_HOVER if active else UI_SURFACE_HOVER,
                    activeforeground=UI_PRIMARY_DARK if active else UI_TEXT,
                    font=(UI_FONT, 10, "bold" if active else "normal"),
                    highlightbackground=UI_TIP_BORDER if active else UI_BORDER,
                    highlightcolor=UI_PRIMARY)
        except Exception:
            pass

    def _sync_direction_wrap(self, width=None):
        try:
            w = width if width and width > 1 else self.dir_seg.winfo_width()
            if w <= 1:
                return
            each = max(scale_px(120), (w - scale_px(8)) // 2 - scale_px(22))
            for btn in (self.bidir_btn, self.uni_btn):
                btn.configure(wraplength=each)
        except Exception:
            pass

    def _add_read_line(self, text, color, suffix_text=None, suffix_color=UI_MUTED):
        row = tk.Frame(self.read_status_box, bg=UI_CARD)
        row.pack(fill="x", pady=(0, scale_px(1)))
        tk.Label(row, text=text, bg=UI_CARD, fg=color, font=(UI_FONT, 10),
                 justify="left", anchor="w").pack(side="left")
        if suffix_text:
            tk.Label(row, text=suffix_text, bg=UI_CARD, fg=suffix_color,
                     font=(UI_FONT, 10)).pack(side="left")
        return row

    def _layout_read_status_cells(self, width=None):
        try:
            flow = getattr(self, "_read_status_flow", None)
            cells = getattr(self, "_read_status_cells", [])
            if flow is None or not cells:
                return
            w = width if width and width > 1 else flow.winfo_width()
            if w <= 1:
                w = scale_px(660)
            gap = scale_px(18)
            total = sum(c.winfo_reqwidth() for c in cells) + gap * max(0, len(cells) - 1)
            cols = len(cells) if total <= w else 1
            for idx, cell in enumerate(cells):
                cell.grid_forget()
                cell.grid(row=idx // cols, column=idx % cols, sticky="w",
                          padx=(0, gap if (idx % cols) < cols - 1 else 0),
                          pady=(0, scale_px(1)))
        except Exception:
            pass

    def _refresh_read_status(self):
        try:
            box = getattr(self, "read_status_box", None)
            if box is None or not box.winfo_exists():
                return
            for child in list(box.winfo_children()):
                child.destroy()
            self._read_status_cells = []
            self._read_status_flow = None
            names = [n for n in self.profile_values if n and n != "未绑定"]
            raw = str(self.live_summary_var.get() or "")
            busy = ("等待读取" in raw or "正在读取" in raw)
            try:
                if hasattr(self, "reload_btn"):
                    set_button_enabled(self.reload_btn, not busy)
                    self.reload_btn.configure(text="↻ 正在读取…" if busy else "↻ 重新读取")
            except Exception:
                pass
            if not names or "未检测到可绑定角色" in raw:
                self._add_read_line("⚠ 未检测到可绑定角色", UI_WARN_DARK)
                return
            if busy:
                self._add_read_line("正在读取角色传送信息…", UI_MUTED)
                return
            failed = []
            for name in names:
                if name not in self.live_status:
                    self._add_read_line("… %s · 等待读取" % name, UI_MUTED)
                    continue
                status = self.live_status.get(name)
                if status is None:
                    failed.append(name)
                    self._add_read_line("⚠ %s · 读取失败" % name, UI_WARN)
                    continue
                if not isinstance(status, dict):
                    self._add_read_line("… %s · 尚未读取" % name, UI_MUTED)
                    continue
                count = len(status.get("unlocked", set()))
                total = len(AETHERITE_CATALOG)
                missing = status.get("missing", []) or []
                if self._read_status_flow is None:
                    self._read_status_flow = tk.Frame(box, bg=UI_CARD)
                    self._read_status_flow.pack(fill="x")
                cell = tk.Frame(self._read_status_flow, bg=UI_CARD)
                if not missing:
                    tk.Label(cell, text="✓ %s · 已解锁 %d/%d" % (name, count, total), bg=UI_CARD,
                             fg=UI_SUCCESS_TEXT, font=UI_FONT_BODY, justify="left", anchor="w").pack(side="left")
                else:
                    tk.Label(cell, text="•", bg=UI_CARD, fg=UI_MUTED,
                             font=UI_FONT_BODY, justify="left", anchor="w").pack(
                                 side="left", padx=(0, scale_px(4)))
                    tk.Label(cell, text="%s · 已解锁 %d/%d" % (name, count, total), bg=UI_CARD,
                             fg=UI_TEXT, font=UI_FONT_BODY, justify="left", anchor="w").pack(side="left")
                    tk.Label(cell, text="（%d 个尚未解锁）" % len(missing), bg=UI_CARD,
                             fg=UI_MUTED, font=UI_FONT_BODY).pack(side="left")
                self._read_status_cells.append(cell)
            if self._read_status_cells:
                self._layout_read_status_cells()
            if failed:
                hint = tk.Label(box,
                                text="可点右上角「重新读取」重试，或展开下方「高级 / 回退设置」手动填写。",
                                bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
                hint.pack(fill="x", pady=(scale_px(2), 0))
                bind_wraplength(hint, box, margin=4)
            self._schedule_auto_height_fit()
        except Exception:
            pass

    def _housing_location_text(self, slot_key, raw, by_type):
        h = by_type.get(slot_key)
        if isinstance(h, dict):
            try:
                h_ward = str(h.get("ward") or "").strip()
                label = str(h.get("label") or "").strip()
            except Exception:
                h_ward, label = "", ""
            if label and (not h_ward or h_ward == raw):
                loc = label
                for word in ("公寓", "个人房屋", "部队房屋", "共享房屋"):
                    loc = loc.replace(word, "")
                loc = " ".join(loc.split()).replace(" （", "（").strip(" ·-")
                if loc:
                    return loc
        return raw

    def _refresh_housing_view(self):
        try:
            if not hasattr(self, "housing_grid"):
                return
            prof = self.draft_profiles.get(self.profile_cur) or {}
            by_type = {h.get("type"): h for h in sanitize_teleport_housing(prof.get("housing", []))
                       if isinstance(h, dict)}
            count = 0
            for slot_key, _slot_title, _type_label in HOUSING_SLOTS:
                info = self.housing_cells.get(slot_key)
                if not info:
                    continue
                _cell, type_lbl, dot_lbl, place_lbl = info
                var = self.housing_vars.get(slot_key)
                raw = str((var.get() if var is not None else "") or "").strip()
                if raw in HOUSING_WARD_TO_MAP:
                    count += 1
                    loc = self._housing_location_text(slot_key, raw, by_type)
                    type_lbl.configure(fg=UI_MUTED)
                    dot_lbl.configure(fg=UI_FAINT)
                    place_lbl.configure(text=loc or raw, fg=UI_TEXT)
                else:
                    type_lbl.configure(fg=UI_MUTED)
                    dot_lbl.configure(fg=UI_BORDER_STRONG)
                    place_lbl.configure(text="—", fg=UI_MUTED)
            failed = False
            try:
                failed = str(self.housing_status_var.get() or "").startswith("自动识别住宅：读取失败")
            except Exception:
                failed = False
            if self.profile_cur == "未绑定":
                self.housing_title_lbl.configure(text="住宅（自动识别）", fg=UI_MUTED)
            elif failed:
                self.housing_title_lbl.configure(text="住宅 · 自动读取失败", fg=UI_WARN)
            else:
                self.housing_title_lbl.configure(text="住宅 %d 处（自动识别）" % count, fg=UI_TEXT)
            self._relayout_housing()
            self._schedule_auto_height_fit()
        except Exception:
            pass

    def _relayout_housing(self, width=None):
        try:
            grid = getattr(self, "housing_grid", None)
            if grid is None:
                return
            w = width if width and width > 1 else grid.winfo_width()
            if w <= 1:
                w = scale_px(660)
            gap = scale_px(16)
            cols = 3 if w >= scale_px(560) else (2 if w >= scale_px(360) else 1)
            col_w = max(scale_px(120), (w - gap * (cols - 1)) // max(1, cols))
            for col in range(3):
                grid.grid_columnconfigure(col, weight=(1 if col < cols else 0),
                                          uniform=("hcol" if col < cols else ""))
            for idx, (slot_key, _slot_title, _type_label) in enumerate(HOUSING_SLOTS):
                info = self.housing_cells.get(slot_key)
                if not info:
                    continue
                cell, type_lbl, dot_lbl, place_lbl = info
                cell.grid_forget()
                cell.grid(row=idx // cols, column=idx % cols, sticky="w",
                          padx=(0, gap if (idx % cols) < cols - 1 else 0),
                          pady=(0, scale_px(3)))
                wrap = max(scale_px(72), col_w - type_lbl.winfo_reqwidth()
                           - dot_lbl.winfo_reqwidth() - scale_px(8))
                place_lbl.configure(wraplength=wrap)
        except Exception:
            pass

    def _schedule_scrollbar_sync(self):
        try:
            if self._scroll_job is not None:
                self.top.after_cancel(self._scroll_job)
        except Exception:
            pass
        try:
            self._scroll_job = self.top.after(30, self._run_scrollbar_sync)
        except Exception:
            self._scroll_job = None

    def _run_scrollbar_sync(self):
        self._scroll_job = None
        self._sync_scrollbar()

    def _on_top_configure(self, event):
        try:
            if event.widget is not self.top:
                return
            if event.width <= 1 or event.height <= 1:
                return
            size = (event.width, event.height)
            if self._auto_size == size or size in self._auto_sizes:
                return
            if self._auto_size is not None:
                self._user_resized = True
        except Exception:
            pass

    def _schedule_auto_height_fit(self):
        try:
            if self._auto_fit_job is not None:
                self.top.after_cancel(self._auto_fit_job)
        except Exception:
            pass
        try:
            self._auto_fit_job = self.top.after(30, self._run_auto_height_fit)
        except Exception:
            self._auto_fit_job = None

    def _run_auto_height_fit(self):
        self._auto_fit_job = None
        self._auto_fit_height()

    def _auto_fit_height(self):
        """状态行变化时仅调整窗口高度（保持顶部位置不动），避免默认状态下出现滚动条。"""
        try:
            if self._user_resized or self.advanced_open:
                return
            if not self.top.winfo_exists():
                return
            cur_w, cur_h = self.top.winfo_width(), self.top.winfo_height()
            if cur_w <= 1 or cur_h <= 1:
                return
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                work_h = wa_b - wa_y
            else:
                work_h = self.top.winfo_screenheight()
            max_h = max(scale_px(420), work_h - scale_px(40))
            self.top.update_idletasks()
            body_h = self.scroll.body.winfo_reqheight()
            footer_h = self.footer.winfo_reqheight() + scale_px(22)
            desired = min(max(scale_px(380), body_h + footer_h + scale_px(4)), max_h)
            if abs(desired - cur_h) < 2:
                self._sync_scrollbar()
                return
            x, y = self.top.winfo_x(), self.top.winfo_y()
            self._auto_size = (cur_w, desired)
            self._auto_sizes.add((cur_w, desired))
            self.top.geometry("%dx%d+%d+%d" % (cur_w, desired, x, y))
            self.top.update_idletasks()
            self._sync_scrollbar()
        except Exception:
            pass

    def _sync_scrollbar(self):
        """内容未超出可视区域时隐藏滚动条，展开高级或小屏放不下时再显示。"""
        try:
            canvas = self.scroll.canvas
            body = self.scroll.body
            vbar = self.scroll.vbar
            if not canvas.winfo_exists() or not body.winfo_exists():
                return
            canvas.update_idletasks()
            body.update_idletasks()
            for _ in range(2):
                need = body.winfo_reqheight() > max(1, canvas.winfo_height()) + 1
                mapped = bool(vbar.winfo_ismapped())
                if need == mapped:
                    break
                if need:
                    vbar.pack(side="right", fill="y")
                else:
                    vbar.pack_forget()
                    canvas.yview_moveto(0.0)
                canvas.update_idletasks()
                body.update_idletasks()
            self.scroll._on_body_configure()
        except Exception:
            pass

    def _fit(self):
        try:
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                wa_w, wa_h = wa_r - wa_x, wa_b - wa_y
            else:
                wa_x = wa_y = 0
                wa_w, wa_h = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
            w = min(scale_px(780), max(scale_px(520), wa_w - scale_px(32)))
            max_h = max(scale_px(420), wa_h - scale_px(40))
            min_h = min(scale_px(380), max_h)
            x = wa_x + max(0, (wa_w - w) // 2)
            y = wa_y + max(0, (wa_h - min_h) // 2)
            self._auto_size = (w, min_h)
            self._auto_sizes.add((w, min_h))
            self.top.geometry("%dx%d+%d+%d" % (w, min_h, x, y))
            self.top.update_idletasks()
            body_h = self.scroll.body.winfo_reqheight()
            footer_h = self.footer.winfo_reqheight() + scale_px(22)
            desired = max(min_h, body_h + footer_h + scale_px(4))
            h = min(desired, max_h)
            y = wa_y + max(0, (wa_h - h) // 2)
            self._auto_size = (w, h)
            self._auto_sizes.add((w, h))
            self.top.geometry("%dx%d+%d+%d" % (w, h, x, y))
            self.top.update_idletasks()
            self._sync_scrollbar()
        except Exception:
            pass

    def _settle_layout(self):
        try:
            if not self.top.winfo_exists():
                return
            self._fit()
        except Exception:
            pass

    def _build(self):
        top = self.top
        self._setup_ttk_style()
        self.scroll = ScrollFrame(top, bg=UI_BG)
        self.scroll.pack(fill="both", expand=True)
        try:
            top.bind("<MouseWheel>", self.scroll.handle_wheel)
        except Exception:
            pass
        content = self.scroll.body

        # ---------- 顶部：标题 + 一句目的 + 开始前确认条 ----------
        make_dialog_header(content, "自动传送设置",
                           "不同地图时，自动把另一个角色传到控制角色身边，仅传送至以太之光。",
                           bg=UI_BG, padx=20, top_pad=6, bottom_pad=3)

        confirm = Card(content, padx=12, pady=5, bg=UI_TIP_BG, border=UI_TIP_BORDER)
        confirm.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(4)))
        cbody = confirm.body
        tk.Label(cbody, text="开始前确认", bg=UI_TIP_BG, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(anchor="w")
        step1 = tk.Label(cbody, text="① 游戏内传送界面：标签页选「全部」，分类方式选「以地区为单位划分」。",
                         bg=UI_TIP_BG, fg=UI_TEXT, font=UI_FONT_BODY, justify="left", anchor="w")
        step1.pack(anchor="w", pady=(scale_px(2), 0))
        bind_wraplength(step1, cbody, margin=4)
        key_row = tk.Frame(cbody, bg=UI_TIP_BG)
        key_row.pack(fill="x", pady=(scale_px(3), 0))
        tk.Label(key_row, text="② 传送菜单键：", bg=UI_TIP_BG, fg=UI_TEXT,
                 font=UI_FONT_BODY).pack(side="left")
        key_mods = getattr(self.app, "teleport_mods", 0)
        key_vk = getattr(self.app, "teleport_vk", 0)
        if key_vk:
            tokens = format_hotkey(key_mods, key_vk).split(" + ")
            for idx, token in enumerate(tokens):
                if idx:
                    tk.Label(key_row, text="+", bg=UI_TIP_BG, fg=UI_MUTED_STRONG,
                             font=UI_FONT_BODY).pack(side="left", padx=scale_px(3))
                self._make_keycap(key_row, token).pack(side="left")
            tk.Label(key_row, text="✓ 已设置", bg=UI_TIP_BG, fg=UI_SUCCESS_TEXT,
                     font=(UI_FONT, 10, "bold")).pack(side="left", padx=(scale_px(8), 0))
        else:
            tk.Label(key_row, text="⚠ 未设置", bg=UI_TIP_BG, fg=UI_WARN_DARK,
                     font=(UI_FONT, 10, "bold")).pack(side="left")
            key_path = tk.Label(cbody,
                                text="请到 键位设置 → 基础快捷键 → 传送菜单键 设置。",
                                bg=UI_TIP_BG, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL,
                                justify="left", anchor="w")
            key_path.pack(anchor="w", pady=(scale_px(2), 0))
            bind_wraplength(key_path, cbody, margin=4)

        # ---------- 卡一：角色绑定 ----------
        role_card = Card(content, padx=UI_CARD_PADX, pady=7)
        role_card.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(4)))
        rbody = role_card.body
        tk.Label(rbody, text="角色绑定", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(anchor="w")
        role_desc = tk.Label(rbody, text="按角色名绑定，不随窗口切换改变。",
                             bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        role_desc.pack(anchor="w", pady=(scale_px(1), scale_px(4)))
        bind_wraplength(role_desc, rbody, margin=4)

        role_row = tk.Frame(rbody, bg=UI_CARD)
        role_row.pack(fill="x")
        self.role_row = role_row
        role_row.grid_columnconfigure(0, weight=1, uniform="role")
        role_row.grid_columnconfigure(1, weight=0)
        role_row.grid_columnconfigure(2, weight=1, uniform="role")
        left_role = tk.Frame(role_row, bg=UI_CARD)
        left_role.grid(row=0, column=0, sticky="ew")
        tk.Label(left_role, text="主号角色名", bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9), anchor="w").pack(anchor="w")
        self.main_combo = ttk.Combobox(left_role, textvariable=self.main_name_var,
                                       values=self.name_values, state="readonly",
                                       style="Teleport.TCombobox", font=(UI_FONT, 10), takefocus=1)
        self.main_combo.pack(fill="x", pady=(scale_px(3), 0))
        self.swap_btn = tk.Button(
            role_row, text="⇄", command=self._swap_roles,
            font=(UI_FONT, 12), bg=UI_CARD, fg=UI_MUTED,
            activebackground=UI_SURFACE_HOVER, activeforeground=UI_PRIMARY,
            relief="flat", bd=0, highlightthickness=2,
            highlightbackground=UI_CARD, highlightcolor=UI_PRIMARY,
            padx=scale_px(6), pady=scale_px(3), cursor="hand2", takefocus=1)
        self.swap_btn.grid(row=0, column=1, sticky="s", padx=scale_px(6), pady=(0, scale_px(1)))
        self._bind_return_invoke(self.swap_btn)
        self.swap_btn.bind("<Enter>", lambda e: (self.swap_btn.configure(bg=UI_SURFACE_HOVER, fg=UI_PRIMARY),
                                                 self._schedule_swap_tip()))
        self.swap_btn.bind("<Leave>", lambda e: (self.swap_btn.configure(bg=UI_CARD, fg=UI_MUTED),
                                                 self._hide_swap_tip()))
        self.swap_btn.bind("<FocusIn>", lambda e: self._schedule_swap_tip(120))
        self.swap_btn.bind("<FocusOut>", lambda e: self._hide_swap_tip())
        self.swap_btn.bind("<Escape>", lambda e: (self._hide_swap_tip(), "break")[1])
        right_role = tk.Frame(role_row, bg=UI_CARD)
        right_role.grid(row=0, column=2, sticky="ew")
        tk.Label(right_role, text="小号角色名", bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9), anchor="w").pack(anchor="w")
        self.alt_combo = ttk.Combobox(right_role, textvariable=self.alt_name_var,
                                      values=self.name_values, state="readonly",
                                      style="Teleport.TCombobox", font=(UI_FONT, 10), takefocus=1)
        self.alt_combo.pack(fill="x", pady=(scale_px(3), 0))

        self.binding_hint_lbl = tk.Label(rbody, text="", bg=UI_CARD, fg=UI_WARN,
                                         font=(UI_FONT, 9), justify="left", anchor="w")

        direction = tk.Frame(rbody, bg=UI_CARD)
        direction.pack(fill="x", pady=(scale_px(6), 0))
        self.dir_seg = tk.Frame(direction, bg=UI_CARD)
        self.dir_seg.pack(fill="x")
        self.dir_seg.grid_columnconfigure(0, weight=1, uniform="dir")
        self.dir_seg.grid_columnconfigure(1, weight=1, uniform="dir")
        self.bidir_btn = tk.Button(
            self.dir_seg, text="● 双向：谁在前台谁留下，另一个传过来（默认）",
            command=lambda: self.bidirectional_var.set(True),
            font=(UI_FONT, 10, "bold"), relief="flat", bd=0, highlightthickness=2,
            padx=scale_px(10), pady=scale_px(5), cursor="hand2", takefocus=1, justify="center")
        self.bidir_btn.grid(row=0, column=0, sticky="nsew", padx=(0, scale_px(4)))
        self.uni_btn = tk.Button(
            self.dir_seg, text="○ 仅单向：只有主号在前台时才传送小号",
            command=lambda: self.bidirectional_var.set(False),
            font=(UI_FONT, 10), relief="flat", bd=0, highlightthickness=2,
            padx=scale_px(10), pady=scale_px(5), cursor="hand2", takefocus=1, justify="center")
        self.uni_btn.grid(row=0, column=1, sticky="nsew", padx=(scale_px(4), 0))
        self._bind_return_invoke(self.bidir_btn)
        self._bind_return_invoke(self.uni_btn)
        self.dir_seg.bind("<Configure>", lambda e: self._sync_direction_wrap(e.width))

        team_hint = tk.Label(rbody, text="已配置过住宅或传送点的其他角色会自动加入传送队伍。",
                             bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        team_hint.pack(anchor="w", pady=(scale_px(4), 0))
        bind_wraplength(team_hint, rbody, margin=4)

        # ---------- 卡二：自动读取结果 ----------
        res_card = Card(content, padx=UI_CARD_PADX, pady=7)
        res_card.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(2)))
        rbody2 = res_card.body

        title_row = tk.Frame(rbody2, bg=UI_CARD)
        title_row.pack(fill="x")
        tk.Label(title_row, text="自动读取结果", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(side="left")
        self.reload_btn = make_flat_button(title_row, "↻ 重新读取", self._auto_verify, "ghost",
                                           font=UI_FONT_SMALL, padx=8, pady=2)
        self.reload_btn.pack(side="right")
        self._make_focusable(self.reload_btn, base_bg=UI_CARD)

        self.read_status_box = tk.Frame(rbody2, bg=UI_CARD)
        self.read_status_box.pack(fill="x", pady=(scale_px(3), 0))
        self.read_status_box.bind("<Configure>",
                                  lambda e: self._layout_read_status_cells(e.width))

        tabs_row = tk.Frame(rbody2, bg=UI_CARD)
        tabs_row.pack(fill="x", pady=(scale_px(4), scale_px(2)))
        for name in self.profile_values:
            if name == "未绑定":
                continue
            holder = tk.Frame(tabs_row, bg=UI_CARD)
            holder.pack(side="left", padx=(0, scale_px(4)))
            btn = tk.Button(holder, text=name, command=lambda n=name: self._select_profile(n),
                            font=(UI_FONT, 10, "bold"), relief="flat", bd=0,
                            highlightthickness=1, highlightbackground=UI_BORDER, highlightcolor=UI_PRIMARY,
                            padx=scale_px(12), pady=scale_px(5), cursor="hand2", takefocus=1)
            btn.pack()
            self._bind_return_invoke(btn)
            ind = tk.Frame(holder, bg=UI_CARD, height=scale_px(2))
            ind.pack(fill="x")
            self.profile_tabs[name] = btn
            self.profile_tab_indicators[name] = ind

        housing_head = tk.Frame(rbody2, bg=UI_CARD)
        housing_head.pack(fill="x", pady=(scale_px(3), scale_px(1)))
        self.housing_title_lbl = tk.Label(housing_head, text="住宅（自动识别）", bg=UI_CARD, fg=UI_TEXT,
                                          font=UI_FONT_CARD_TITLE, justify="left", anchor="w")
        self.housing_title_lbl.pack(side="left")
        bind_wraplength(self.housing_title_lbl, housing_head, margin=4)
        self.housing_grid = tk.Frame(rbody2, bg=UI_CARD)
        self.housing_grid.pack(fill="x")
        self.housing_grid.bind("<Configure>", lambda e: self._relayout_housing(e.width))
        self.housing_cells = {}
        for slot_key, slot_title, _type_label in HOUSING_SLOTS:
            cell = tk.Frame(self.housing_grid, bg=UI_CARD)
            type_lbl = tk.Label(cell, text=slot_title, bg=UI_CARD, fg=UI_MUTED,
                                font=UI_FONT_BODY, anchor="nw")
            type_lbl.pack(side="left", anchor="nw")
            dot_lbl = tk.Label(cell, text="·", bg=UI_CARD, fg=UI_FAINT,
                               font=UI_FONT_BODY, anchor="nw")
            dot_lbl.pack(side="left", anchor="nw", padx=scale_px(4))
            place_lbl = tk.Label(cell, text="—", bg=UI_CARD, fg=UI_MUTED,
                                 font=UI_FONT_BODY, justify="left", anchor="w")
            place_lbl.pack(side="left", anchor="w")
            self.housing_cells[slot_key] = (cell, type_lbl, dot_lbl, place_lbl)

        # ---------- 高级 / 回退设置（手风琴） ----------
        tk.Frame(rbody2, bg=UI_BORDER, height=1).pack(fill="x", pady=(scale_px(5), scale_px(2)))
        adv_hdr = tk.Frame(rbody2, bg=UI_CARD, cursor="hand2", takefocus=1,
                           highlightthickness=2, highlightbackground=UI_CARD,
                           highlightcolor=UI_PRIMARY, padx=scale_px(4), pady=scale_px(3))
        adv_hdr.pack(fill="x")
        self.adv_arrow = tk.Label(adv_hdr, text="▸", bg=UI_CARD, fg=UI_MUTED,
                                  font=UI_FONT_CARD_TITLE, cursor="hand2")
        self.adv_arrow.pack(side="left")
        adv_title = tk.Label(adv_hdr, text="高级 / 回退设置", bg=UI_CARD, fg=UI_TEXT,
                             font=UI_FONT_CARD_TITLE, cursor="hand2")
        adv_title.pack(side="left", padx=(scale_px(6), scale_px(10)))
        adv_sub = tk.Label(adv_hdr, text="仅在自动读取失败时需要手动填写", bg=UI_CARD,
                           fg=UI_MUTED, font=UI_FONT_SMALL, cursor="hand2")
        adv_sub.pack(side="left")
        self._adv_hdr_widgets = (adv_hdr, self.adv_arrow, adv_title, adv_sub)
        self.adv_hdr = adv_hdr
        bind_accordion_header(adv_hdr, self._adv_hdr_widgets, self.adv_arrow,
                              self._toggle_advanced)

        self.advanced_body = tk.Frame(rbody2, bg=UI_CARD)
        adv_hint = tk.Label(self.advanced_body,
                            text="以下为手动回退项：自动读取失败或需要覆盖时再填写，修改随「保存并应用」生效。",
                            bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        adv_hint.pack(anchor="w", pady=(scale_px(4), scale_px(2)))
        bind_wraplength(adv_hint, rbody2, margin=4)
        tk.Label(self.advanced_body, text="住宅（手动回退）",
                 bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_CARD_TITLE, justify="left", anchor="w").pack(
                     anchor="w", pady=(scale_px(6), scale_px(2)))
        ward_values = ["未设置"] + [name for name, _map_id in HOUSING_WARDS]
        for slot_key, slot_title, _type_label in HOUSING_SLOTS:
            row = tk.Frame(self.advanced_body, bg=UI_CARD)
            row.pack(fill="x", pady=scale_px(2))
            tk.Label(row, text=slot_title, bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_BODY,
                     width=10, anchor="w").pack(side="left")
            cb = ttk.Combobox(row, textvariable=self.housing_vars[slot_key], values=ward_values,
                              state="readonly", width=18, style="Teleport.TCombobox",
                              font=UI_FONT_BODY, takefocus=1)
            cb.pack(side="left", padx=(scale_px(4), 0))
        tk.Label(self.advanced_body, text="静态以太之光（手动回退）",
                 bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_CARD_TITLE).pack(
                     anchor="w", pady=(scale_px(8), scale_px(2)))
        adv_btns = tk.Frame(self.advanced_body, bg=UI_CARD)
        adv_btns.pack(fill="x", pady=(scale_px(2), scale_px(4)))
        sel_all = make_flat_button(adv_btns, "全选静态条目", self._select_all, "secondary",
                                   font=UI_FONT_SMALL, padx=8, pady=3)
        sel_all.pack(side="left")
        self._make_focusable(sel_all)
        clr_all = make_flat_button(adv_btns, "清空静态条目", self._clear_all, "ghost",
                                   font=UI_FONT_SMALL, padx=8, pady=3)
        clr_all.pack(side="left", padx=(scale_px(5), 0))
        self._make_focusable(clr_all, base_bg=UI_CARD)
        current_region = None
        grid = None
        col = 0
        for order, aid, name, region, zone, map_id, territory in AETHERITE_CATALOG:
            if region != current_region:
                current_region = region
                tk.Label(self.advanced_body, text="%s" % region, bg=UI_CARD, fg=UI_MUTED_STRONG,
                         font=(UI_FONT, 9, "bold")).pack(anchor="w", pady=(scale_px(6), 0))
                grid = tk.Frame(self.advanced_body, bg=UI_CARD)
                grid.pack(fill="x")
                grid.grid_columnconfigure(0, weight=1)
                grid.grid_columnconfigure(1, weight=1)
                col = 0
                row_i = 0
            text = "%s（%s）" % (name, zone) if zone and zone != name else name
            cb = tk.Checkbutton(grid, text=text, variable=self.vars[aid], bg=UI_CARD,
                                activebackground=UI_CARD, activeforeground=UI_TEXT,
                                selectcolor=UI_INPUT_BG, highlightthickness=0, bd=0,
                                font=UI_FONT_SMALL, anchor="w", justify="left", takefocus=0)
            cb.grid(row=row_i, column=col, sticky="w", padx=(0, scale_px(10)), pady=scale_px(1))
            col += 1
            if col >= 2:
                col = 0
                row_i += 1

        # 监听展示相关变量变化，只刷新展示层
        self.bidirectional_var.trace_add("write", lambda *a: self._refresh_direction_ui())
        self.main_name_var.trace_add("write", lambda *a: self._refresh_binding_hint())
        self.alt_name_var.trace_add("write", lambda *a: self._refresh_binding_hint())
        self.live_summary_var.trace_add("write", lambda *a: self._refresh_read_status())
        self.housing_status_var.trace_add("write", lambda *a: self._refresh_housing_view())
        for _var in self.housing_vars.values():
            _var.trace_add("write", lambda *a: self._refresh_housing_view())
        self._refresh_profile_tabs()
        self._refresh_direction_ui()
        self._refresh_binding_hint()
        self._refresh_read_status()
        self._refresh_housing_view()
        self._sync_direction_wrap()
        self.scroll.canvas.bind("<Configure>", lambda e: self._schedule_scrollbar_sync(), add="+")
        self.scroll.body.bind("<Configure>", lambda e: self._schedule_scrollbar_sync(), add="+")

        # 底部操作区后创建，保证 Tab 焦点从内容区自然走到 [取消] → [保存并应用]
        footer = make_dialog_footer(top, padx=20, top_pad=4, bottom_pad=8, before=self.scroll)
        self.footer = footer
        cancel_btn = make_flat_button(footer, "取消", self._close, "secondary",
                                      font=UI_FONT_BODY, padx=14, pady=6)
        save_btn = make_flat_button(footer, "保存并应用", self._save, "primary",
                                    font=UI_FONT_BUTTON, padx=16, pady=7)
        save_btn.pack(side="right")
        cancel_btn.pack(side="right", padx=(0, 8))
        self._make_focusable(save_btn, primary=True)
        self._make_focusable(cancel_btn)

    def _toggle_advanced(self):
        self.advanced_open = not self.advanced_open
        try:
            if self.advanced_open:
                self.advanced_body.pack(fill="x", pady=(scale_px(4), 0))
                self.adv_arrow.configure(text="▾")
            else:
                self.advanced_body.pack_forget()
                self.adv_arrow.configure(text="▸")
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
            self._sync_scrollbar()
        except Exception:
            pass

    def _live_status_text(self, name, status):
        if status is None:
            return "%s 读取失败" % name
        if not isinstance(status, dict):
            return "%s 未读取" % name
        count = len(status.get("unlocked", set()))
        missing = status.get("missing", [])
        extra = "（缺 %d）" % len(missing) if missing else ""
        return "%s %d/%d%s" % (name, count, len(AETHERITE_CATALOG), extra)

    def _update_live_summary(self):
        names = [n for n in self.profile_values if n and n != "未绑定"]
        if not names:
            self.live_summary_var.set("实时读取：未检测到可绑定角色")
            return
        parts = [self._live_status_text(n, self.live_status.get(n)) for n in names]
        self.live_summary_var.set("实时读取：" + " · ".join(parts))

    def _apply_live_status_to_current(self):
        name = self.profile_cur
        if not name or name == "未绑定":
            self.verify_var.set("实时解锁：请先选择或绑定角色")
            return
        if name not in self.live_status:
            self.verify_var.set("实时解锁：尚未读取")
            return
        status = self.live_status.get(name)
        if status is None:
            self.verify_var.set("实时读取失败：未读取到角色 %s 的解锁/传送列表数据（可展开下方高级回退手动编辑；确认已登录、管理员权限）" % name)
            self.housing_status_var.set("自动识别住宅：读取失败（可在高级/回退设置手动配置）")
            return
        uset = status.get("unlocked", set())
        for aid, var in self.vars.items():
            var.set(aid in uset)
        prof = self.draft_profiles.get(name) or {}
        by_type = {h.get("type"): h for h in sanitize_teleport_housing(prof.get("housing", []))
                   if isinstance(h, dict)}
        for slot_key, _slot_title, _type_label in HOUSING_SLOTS:
            var = self.housing_vars.get(slot_key)
            if var is None:
                continue
            cur = str((by_type.get(slot_key) or {}).get("ward", "") or "未设置")
            var.set(cur if cur in HOUSING_WARD_TO_MAP else "未设置")
        missing = status.get("missing", [])
        msg = "已按角色 %s 自动校验：静态解锁 %d/%d" % (name, len(uset), len(AETHERITE_CATALOG))
        if missing:
            shown = missing[:8]
            msg += "；未解锁：" + "、".join(shown) + (
                " 等 %d 个" % len(missing) if len(missing) > len(shown) else "")
        if status.get("housing_detected"):
            msg += "；住宅条目 %d 条（已从游戏传送列表自动识别）" % status.get("housing_count", 0)
        self.housing_status_var.set(self._housing_summary_text(prof))
        self.verify_var.set(msg)

    def _apply_live_result(self, name, ids, entries):
        if ids is None and entries is None:
            self.live_status[name] = None
            return
        prof = self.draft_profiles.setdefault(name, {"unlocked": [], "housing": []})
        status = {"unlocked": set(), "missing": [], "housing_detected": False, "housing_count": 0}
        if ids is not None:
            uset = {item[1] for item in AETHERITE_CATALOG if item[1] in ids}
            status["unlocked"] = uset
            status["missing"] = [item[2] for item in AETHERITE_CATALOG if item[1] not in uset]
            prof["unlocked"] = [item[1] for item in AETHERITE_CATALOG if item[1] in uset]
        if entries:
            housing = build_housing_from_teleport_list(entries)
            prof["housing"] = housing
            status["housing_detected"] = True
            status["housing_count"] = len(housing)
        self.live_status[name] = status

    def _refresh_live_statuses(self):
        names = [n for n in self.profile_values if n and n != "未绑定"]
        if not names:
            self.live_summary_var.set("实时读取：未检测到可绑定角色")
            self._apply_live_status_to_current()
            return
        self.live_summary_var.set("实时读取：正在读取…")
        for name in names:
            ids, entries = read_character_teleport_data(name)
            self._apply_live_result(name, ids, entries)
        self._update_live_summary()
        self._apply_live_status_to_current()

    def _auto_verify(self):
        """按当前配置角色名只读读取解锁位图与 Telepo 传送列表，自动校验静态与住宅条目。"""
        try:
            name = str(self.profile_var.get() or "").strip()
        except Exception:
            name = ""
        if not name or name == "未绑定":
            self.verify_var.set("实时解锁：请先选择或绑定角色")
            return
        ids, entries = read_character_teleport_data(name)
        self._apply_live_result(name, ids, entries)
        self._update_live_summary()
        self._apply_live_status_to_current()

    def _select_all(self):
        for v in self.vars.values():
            v.set(True)

    def _clear_all(self):
        for v in self.vars.values():
            v.set(False)

    def _save(self):
        self._flush_ui_to_draft()
        main_name = self.main_name_var.get() if hasattr(self, "main_name_var") else ""
        alt_name = self.alt_name_var.get() if hasattr(self, "alt_name_var") else ""
        if main_name == "未绑定":
            main_name = ""
        if alt_name == "未绑定":
            alt_name = ""
        profiles = {}
        for name, prof in self.draft_profiles.items():
            sp = sanitize_teleport_profile(prof)
            if sp["unlocked"] or sp["housing"] or name in (main_name, alt_name, self.profile_cur):
                profiles[name] = sp
        self.app.apply_teleport_settings(
            profiles, main_name, alt_name, bool(self.bidirectional_var.get()))
        self._close()

    def _close(self):
        try:
            self._hide_swap_tip()
        except Exception:
            pass
        try:
            self.app.teleport_dialog = None
        except Exception:
            pass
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
        self.park_hotkey_mods = cfg.get("park_hotkey_mods", 0)
        self.park_hotkey_vk = cfg.get("park_hotkey_vk", VK_G)
        self.follow_macro_mods = cfg["follow_macro_mods"]
        self.follow_macro_vk = cfg["follow_macro_vk"]
        self.test_hotkey_mods = cfg.get("test_hotkey_mods", 0)
        self.test_hotkey_vk = cfg.get("test_hotkey_vk", 0)
        self.follow_whitelist = sanitize_whitelist(cfg.get("follow_whitelist", []))
        self.move_keys = sanitize_move_keys(cfg.get("move_keys", DEFAULT_MOVE_KEYS))
        self.ground_macros = sanitize_ground_macros(cfg.get("ground_macros", []))
        self.teleport_auto_default = bool(cfg.get("teleport_auto", False))
        self.teleport_mods = int(cfg.get("teleport_mods", 0) or 0)
        self.teleport_vk = int(cfg.get("teleport_vk", 0) or 0)
        self.teleport_main_name = sanitize_character_name(cfg.get("teleport_main_name", ""))
        self.teleport_alt_name = sanitize_character_name(cfg.get("teleport_alt_name", ""))
        self.teleport_bidirectional = bool(cfg.get("teleport_bidirectional", False))
        self.teleport_profiles = sanitize_teleport_profiles(cfg.get("teleport_profiles", {}))
        if not self.teleport_profiles:
            legacy_unlocked = sanitize_teleport_unlocked(cfg.get("teleport_unlocked", []))
            legacy_housing = sanitize_teleport_housing(cfg.get("teleport_housing", []))
            legacy_key = self.teleport_alt_name or self.teleport_main_name
            if legacy_key and (legacy_unlocked or legacy_housing):
                self.teleport_profiles[legacy_key] = {
                    "unlocked": legacy_unlocked, "housing": legacy_housing}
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
            self.park_hotkey_mods, self.park_hotkey_vk,
        )
        self.engine.set_follow_whitelist(self.follow_whitelist)
        self.engine.set_move_keys(self.move_keys)
        self.engine.set_ground_macros(self.ground_macros)
        self.engine.set_auto_resume(self.auto_resume_default)
        self.engine.set_calib(self.calib_enabled_default, self.calib_strategy_default,
                              self.calib_deviation_default)
        self.engine.set_auto_teleport(
            self.teleport_auto_default, self.teleport_mods, self.teleport_vk,
            self.teleport_profiles, self.teleport_main_name, self.teleport_alt_name,
            self.teleport_bidirectional)

        self.key_dialog = None
        self.teleport_dialog = None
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
        self._log_collapsed = True
        self._guide_open = False
        self._adv_opt_open = False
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
        self.teleport_auto_var = tk.BooleanVar(value=self.teleport_auto_default)
        self.teleport_status_var = tk.StringVar(value="")
        self.teleport_summary_var = tk.StringVar(value="")
        self.verbose_var = tk.BooleanVar(value=False)
        self.last_sync_var = tk.StringVar(value="最近同步：暂无")
        self.window_count_var = tk.StringVar(value="已选窗口 0/0")
        self.wl_summary_var = tk.StringVar(value="")
        self.ground_summary_var = tk.StringVar(value="")
        self.state_hint_var = tk.StringVar(value="")
        self.follow_tip_text_var = tk.StringVar(value="")
        self.follow_tip_status_var = tk.StringVar(value="")
        self.follow_tip_next_var = tk.StringVar(value="")
        self.adv_opt_summary_var = tk.StringVar(value="")
        self.log_summary_var = tk.StringVar(value="最近：暂无日志")
        self._refresh_wl_summary()
        self._refresh_ground_summary()
        self._refresh_teleport_summary()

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
        for attr in ("scroll", "_fixed_top"):
            try:
                w = getattr(self, attr, None)
                if w is not None:
                    w.destroy()
            except Exception:
                pass
        self.logo_img = None
        self._compact_mode = False
        self._compact_labels = []
        self._tip_shown = False
        self._pill_sig = None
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
            # 先按目标宽度完成布局（避免窗口尚未设定宽度时换行测量失真），再决定是否进入紧凑模式
            target_w = min(max(scale_px(740), min_w), max_w)
            body = getattr(self, "scroll", None)
            fixed = getattr(self, "_fixed_top", None)
            self._set_compact_mode(False)
            self.root.geometry("%dx%d+%d+%d" % (target_w, min_h, wa_x, wa_y))
            self.root.update_idletasks()

            def _current_req():
                fh = fixed.winfo_reqheight() if fixed is not None else 0
                bh = body.body.winfo_reqheight() if body is not None else 0
                return fh + bh

            full_req = _current_req()
            self._full_req_h = full_req
            compact = max_h < full_req + scale_px(4)
            self._set_compact_mode(compact)
            self.root.update_idletasks()
            req = _current_req()
            target_h = min(max(req + scale_px(6), min_h), max_h)
            x = wa_x + max(0, (wa_w - target_w) // 2)
            y = wa_y + max(0, (wa_h - target_h) // 2)
            self.root.geometry("%dx%d+%d+%d" % (target_w, target_h, x, y))
            self.root.update_idletasks()
            try:
                if body is not None:
                    body._on_body_configure()
            except Exception:
                pass
            try:
                self._layout_calib_controls()
            except Exception:
                pass
        except Exception:
            pass

    def _on_header_configure(self, event):
        """窄窗口时把顶部右侧按钮换到标题下方，避免挤压/截断。"""
        try:
            if event.widget is not self._hdr:
                return
            need = (self._hdr_left.winfo_reqwidth() + self._hdr_right.winfo_reqwidth()
                    + scale_px(4))
            narrow = event.width < need
            if narrow == self._hdr_narrow:
                return
            self._hdr_narrow = narrow
            if narrow:
                self._hdr_right.grid_configure(row=1, column=0, sticky="w", pady=(scale_px(8), 0))
            else:
                self._hdr_right.grid_configure(row=0, column=1, sticky="ne", pady=0)
        except Exception:
            pass

    # ---------- 界面辅助（仅展示） ----------
    def _make_focusable(self, btn, base_bg=None, focus_color=UI_PRIMARY):
        return make_focusable(btn, base_bg=base_bg, focus_color=focus_color)

    def _setup_main_ttk_style(self):
        setup_ttk_styles(self.root)

    def _refresh_last_sync_style(self):
        try:
            lbl = getattr(self, "last_sync_lbl", None)
            if lbl is None:
                return
            txt = str(self.last_sync_var.get() or "")
            if "暂无" in txt:
                fg = UI_MUTED
            elif any(k in txt for k in ("失败", "异常", "错误")):
                fg = UI_WARN
            else:
                fg = UI_SUCCESS_TEXT
            lbl.configure(fg=fg)
        except Exception:
            pass

    def _layout_log_summary(self):
        try:
            hdr = getattr(self, "_log_hdr", None)
            lbl = getattr(self, "log_summary_lbl", None)
            actions = getattr(self, "_log_actions", None)
            title = getattr(self, "log_title_lbl", None)
            if hdr is None or lbl is None or actions is None or title is None:
                return
            w = hdr.winfo_width()
            if w <= 1:
                return
            avail = w - actions.winfo_reqwidth() - title.winfo_reqwidth() - scale_px(22)
            lbl.configure(wraplength=max(scale_px(120), avail))
        except Exception:
            pass

    def _sync_optional_status_label(self, label, var):
        try:
            if label is None:
                return
            txt = str(var.get() or "").strip()
            if txt:
                if label.winfo_manager() != "pack":
                    label.pack(fill="x", anchor="w", pady=(scale_px(3), 0))
            else:
                if label.winfo_manager() == "pack":
                    label.pack_forget()
        except Exception:
            pass

    def _refresh_adv_opt_summary(self):
        try:
            gm_cnt = sum(1 for s in self.ground_macros if s.get("vk"))
            gm = ("已配置 %d/%d" % (gm_cnt, GROUND_MACRO_SLOTS)) if gm_cnt else "未配置"
            cal = "开" if self.calib_var.get() else "关"
            tp = "开" if self.teleport_auto_var.get() else "关"
            self.adv_opt_summary_var.set(
                "场地宏：%s · 自动校准：%s · 自动传送：%s（实验）" % (gm, cal, tp))
        except Exception:
            pass

    def _layout_calib_controls(self, width=None):
        try:
            grid = getattr(self, "calib_grid", None)
            left = getattr(self, "calib_left", None)
            right = getattr(self, "calib_right", None)
            if grid is None or left is None or right is None:
                return
            w = width if width and width > 1 else grid.winfo_width()
            if w <= 1:
                w = scale_px(640)
            wide = w >= scale_px(600)
            left.grid_forget()
            right.grid_forget()
            if wide:
                grid.grid_columnconfigure(0, weight=1)
                grid.grid_columnconfigure(1, weight=1)
                left.grid(row=0, column=0, sticky="w")
                right.grid(row=0, column=1, sticky="w", padx=(scale_px(18), 0))
            else:
                grid.grid_columnconfigure(0, weight=1)
                grid.grid_columnconfigure(1, weight=0)
                left.grid(row=0, column=0, sticky="w", pady=(0, scale_px(5)))
                right.grid(row=1, column=0, sticky="w")
        except Exception:
            pass

    def _toggle_adv_options(self):
        self._adv_opt_open = not self._adv_opt_open
        try:
            if self._adv_opt_open:
                self.adv_opt_body.pack(fill="x", pady=(scale_px(2), 0))
                self.adv_opt_arrow.configure(text="▾")
            else:
                self.adv_opt_body.pack_forget()
                self.adv_opt_arrow.configure(text="▸")
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
            self._layout_calib_controls()
        except Exception:
            pass

    # ---------- 界面搭建 ----------
    def _build_ui(self):
        root = self.root
        self._compact_labels = []
        self._hdr_narrow = False
        self._setup_main_ttk_style()

        # 顶部状态栏 + 核心操作区固定在滚动区之外，滚动时始终可见
        fixed = tk.Frame(root, bg=UI_BG)
        fixed.pack(side="top", fill="x")
        self._fixed_top = fixed

        # ---------- 顶部状态栏 ----------
        top_card = Card(fixed, padx=16, pady=10)
        top_card.pack(fill="x", padx=scale_px(16), pady=(scale_px(10), scale_px(6)))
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
                 font=UI_FONT_TITLE).pack(side="left")
        tk.Label(title_row, text=APP_VERSION, bg=UI_CARD, fg=UI_MUTED,
                 font=UI_FONT_SMALL).pack(side="left", padx=(scale_px(8), scale_px(8)),
                                          pady=(scale_px(4), 0))
        self.status_pill = Pill(title_row, bg=UI_CARD)
        self.status_pill.pack(side="left", padx=(0, scale_px(6)))
        self.admin_pill = Pill(title_row, bg=UI_CARD, font=UI_FONT_SMALL, height=22)
        self.admin_pill.pack(side="left")
        right = tk.Frame(hdr, bg=UI_CARD)
        right.grid(row=0, column=1, sticky="ne")
        self._hdr_right = right
        key_btn = make_flat_button(right, "⚙ 键位设置", lambda: self._open_key_settings("basic"),
                                   "secondary", font=(UI_FONT, 9, "bold"), padx=10, pady=5)
        key_btn.pack(side="left", padx=(0, scale_px(6)))
        self._make_focusable(key_btn)
        guide_btn = make_flat_button(right, "? 使用说明", self._show_guide, "ghost",
                                     font=UI_FONT_SMALL, padx=10, pady=5)
        guide_btn.pack(side="left", padx=(0, scale_px(6)))
        self._make_focusable(guide_btn, base_bg=UI_CARD)
        self.scale_btn = make_flat_button(
            right, "缩放 %d%% ↻" % int(round(_UI_SCALE * 100)), self._cycle_ui_scale, "secondary",
            font=UI_FONT_SMALL, padx=10, pady=5)
        self.scale_btn.pack(side="left")
        self._make_focusable(self.scale_btn)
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

        # ---------- 核心操作区（固定） ----------
        self.act_card = Card(fixed, padx=16, pady=10)
        self.act_card.pack(fill="x", padx=scale_px(16), pady=(0, scale_px(6)))
        act_card = self.act_card
        row = tk.Frame(act_card.body, bg=UI_CARD)
        row.pack(fill="x")
        self.toggle_btn = make_flat_button(row, self._toggle_btn_text(), self._toggle, "primary",
                                           font=(UI_FONT, 12, "bold"), padx=22, pady=9)
        self.toggle_btn.grid(row=0, column=0, sticky="w")
        self._make_focusable(self.toggle_btn, base_bg=UI_PRIMARY, focus_color=UI_PRIMARY_DARK)
        self.follow_btn = make_flat_button(row, self._follow_btn_text(), self._toggle_follow, "secondary",
                                           font=(UI_FONT, 11, "bold"), padx=16, pady=9)
        self.follow_btn.grid(row=0, column=1, sticky="w", padx=(scale_px(8), 0))
        self._make_focusable(self.follow_btn)
        self.btn_test = make_flat_button(row, "发送测试键 F1", self.engine.test_key, "secondary",
                                         font=UI_FONT_BODY, padx=14, pady=9)
        self.btn_test.grid(row=0, column=2, sticky="w", padx=(scale_px(8), 0))
        self._make_focusable(self.btn_test)
        meta = tk.Frame(act_card.body, bg=UI_CARD)
        meta.pack(fill="x", pady=(scale_px(8), 0))
        self.last_sync_lbl = tk.Label(meta, textvariable=self.last_sync_var, bg=UI_CARD, fg=UI_MUTED,
                                      font=UI_FONT_SMALL)
        self.last_sync_lbl.pack(side="left")
        tk.Frame(meta, bg=UI_BORDER, width=1, height=scale_px(12)).pack(
            side="left", padx=scale_px(10))
        self.window_count_lbl = tk.Label(meta, textvariable=self.window_count_var, bg=UI_CARD,
                                         fg=UI_TEXT, font=UI_FONT_SMALL)
        self.window_count_lbl.pack(side="left")
        self._refresh_last_sync_style()
        self.state_hint_lbl = tk.Label(act_card.body, textvariable=self.state_hint_var, bg=UI_CARD,
                                       fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        self.state_hint_lbl.pack(fill="x", anchor="w", pady=(scale_px(5), 0))
        bind_wraplength(self.state_hint_lbl, act_card.body, margin=4)

        # ---------- 下方滚动区：引导条 / 窗口选择 / 同步选项 / 运行日志 ----------
        self.scroll = ScrollFrame(root, bg=UI_BG)
        self.scroll.pack(fill="both", expand=True)
        container = self.scroll.body

        # ---------- 跟随模式引导条（首次启动/未同步时显示，可关闭） ----------
        self.follow_tip_card = Card(container, pady=9, padx=16, bg=UI_TIP_BG, border=UI_TIP_BORDER)
        tip = self.follow_tip_card.body
        tip_top = tk.Frame(tip, bg=UI_TIP_BG)
        tip_top.pack(fill="x")
        tip_icon = tk.Label(tip_top, text="ⓘ", bg=UI_TIP_BG, fg=UI_MUTED,
                            font=(UI_FONT, 11, "bold"))
        tip_icon.pack(side="left", padx=(0, scale_px(6)), anchor="n", pady=(scale_px(1), 0))
        tip_mid = tk.Frame(tip_top, bg=UI_TIP_BG)
        tip_mid.pack(side="left", fill="x", expand=True)
        tk.Label(tip_mid, text="跟随模式引导", bg=UI_TIP_BG, fg=UI_TEXT,
                 font=(UI_FONT, 10, "bold")).pack(anchor="w")
        tip_wrap_init = scale_px(300)
        tip_text_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_text_var, bg=UI_TIP_BG, fg=UI_TEXT,
                                font=(UI_FONT, 9), justify="left", anchor="w",
                                wraplength=tip_wrap_init)
        tip_text_lbl.pack(fill="x", anchor="w", pady=(scale_px(1), 0))
        bind_wraplength(tip_text_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        tip_status_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_status_var, bg=UI_TIP_BG,
                                  fg=UI_TEXT, font=(UI_FONT, 9, "bold"), justify="left", anchor="w",
                                  wraplength=tip_wrap_init)
        tip_status_lbl.pack(fill="x", anchor="w", pady=(scale_px(4), 0))
        bind_wraplength(tip_status_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        tip_next_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_next_var, bg=UI_TIP_BG,
                                fg=UI_TEXT, font=(UI_FONT, 9, "bold"), justify="left", anchor="w",
                                wraplength=tip_wrap_init)
        bind_wraplength(tip_next_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        self.follow_tip_text_lbl = tip_text_lbl
        self.follow_tip_status_lbl = tip_status_lbl
        self.follow_tip_next_lbl = tip_next_lbl
        tip_btns = tk.Frame(tip, bg=UI_TIP_BG)
        tip_btns.pack(fill="x", pady=(scale_px(6), 0))
        self.follow_copy_btn = tk.Button(
            tip_btns, text="复制跟随宏", command=self._copy_follow_macro_from_tip,
            font=UI_FONT_SMALL, bg=UI_INPUT_BG, fg=UI_PRIMARY, activebackground=UI_SURFACE_HOVER,
            activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=1,
            highlightbackground=UI_TIP_BORDER, highlightcolor=UI_PRIMARY,
            padx=scale_px(10), pady=scale_px(4), cursor="hand2", takefocus=1)
        self.follow_copy_btn.grid(row=0, column=0, sticky="w", padx=(0, scale_px(4)))
        self.follow_settings_btn = tk.Button(
            tip_btns, text="打开键位设置", command=lambda: self._open_key_settings("basic"),
            font=UI_FONT_SMALL, bg=UI_INPUT_BG, fg=UI_PRIMARY, activebackground=UI_SURFACE_HOVER,
            activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=1,
            highlightbackground=UI_TIP_BORDER, highlightcolor=UI_PRIMARY,
            padx=scale_px(10), pady=scale_px(4), cursor="hand2", takefocus=1)
        self.follow_settings_btn.grid(row=0, column=1, sticky="w", padx=(0, scale_px(4)))
        tk.Button(tip_btns, text="知道了", command=lambda: self._dismiss_follow_tip(False),
                  font=UI_FONT_SMALL, bg=UI_INPUT_BG, fg=UI_TEXT, activebackground=UI_SURFACE_HOVER,
                  activeforeground=UI_TEXT, relief="flat", bd=0, highlightthickness=1,
                  highlightbackground=UI_TIP_BORDER, highlightcolor=UI_PRIMARY,
                  padx=scale_px(10), pady=scale_px(4), cursor="hand2", takefocus=1).grid(
                      row=0, column=2, sticky="w", padx=(0, scale_px(4)))
        tk.Button(tip_btns, text="不再提示", command=lambda: self._dismiss_follow_tip(True),
                  font=UI_FONT_SMALL, bg=UI_TIP_BG, fg=UI_PRIMARY, activebackground=UI_PRIMARY_SOFT_HOVER,
                  activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=0,
                  padx=scale_px(8), pady=scale_px(4), cursor="hand2", takefocus=1).grid(
                      row=0, column=3, sticky="w")

        for _b in tip_btns.winfo_children():
            try:
                base = UI_TIP_BG if _b.cget("bg") == UI_TIP_BG else UI_TIP_BORDER
                self._make_focusable(_b, base_bg=base)
            except Exception:
                pass

        # ---------- 窗口选择 ----------
        win_card = Card(container, padx=16, pady=9)
        win_card.pack(fill="x", padx=scale_px(16), pady=scale_px(6))
        self.win_card = win_card
        win_hdr = tk.Frame(win_card.body, bg=UI_CARD)
        win_hdr.pack(fill="x")
        tk.Label(win_hdr, text="窗口选择", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(side="left")
        refresh_btn = make_flat_button(win_hdr, "↻ 刷新窗口", self._manual_refresh_windows, "ghost",
                                       font=UI_FONT_SMALL, padx=8, pady=3)
        refresh_btn.pack(side="right")
        self._make_focusable(refresh_btn, base_bg=UI_CARD)
        win_desc_wrap = tk.Frame(win_card.body, bg=UI_CARD)
        win_desc_wrap.pack(fill="x")
        win_desc = tk.Label(
            win_desc_wrap, text="自动识别 FF14 窗口；最前面的窗口为主控，其余勾选窗口接收同步。",
            bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        win_desc.pack(fill="x", pady=(scale_px(2), scale_px(3)))
        bind_wraplength(win_desc, win_desc_wrap, margin=4)
        self._compact_labels.append((win_desc, {"fill": "x", "pady": (scale_px(2), scale_px(3))}))
        self.win_container = tk.Frame(win_card.body, bg=UI_CARD)
        self.win_container.pack(fill="x")

        # ---------- 同步选项 ----------
        opt_card = Card(container, padx=16, pady=10)
        opt_card.pack(fill="x", padx=scale_px(16), pady=scale_px(6))
        self.opt_card = opt_card
        tk.Label(opt_card.body, text="同步选项", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(anchor="w", pady=(0, scale_px(2)))

        def _divider(parent):
            tk.Frame(parent, bg=UI_BORDER, height=1).pack(fill="x", pady=scale_px(6))

        def option_row(parent, title, sub=None, sub_var=None, var=None, link_text=None,
                       link_cmd=None, tag=None, click_cmd=None, compact_sub=True):
            r = tk.Frame(parent, bg=UI_CARD)
            r.pack(fill="x", pady=scale_px(3))
            r.grid_columnconfigure(0, weight=1)
            r.grid_columnconfigure(1, weight=0, minsize=scale_px(64))
            t = tk.Frame(r, bg=UI_CARD)
            t.grid(row=0, column=0, sticky="w")
            trow = tk.Frame(t, bg=UI_CARD)
            trow.pack(anchor="w")
            title_lbl = tk.Label(trow, text=title, bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_BODY)
            title_lbl.pack(side="left")
            if tag:
                tk.Label(trow, text=tag, bg=UI_SURFACE_PRESSED, fg=UI_TEXT, font=UI_FONT_SMALL,
                         padx=scale_px(5)).pack(side="left", padx=(scale_px(6), 0))
            sub_lbl = None
            if sub is not None or sub_var is not None:
                kw = {"textvariable": sub_var} if sub_var is not None else {"text": sub}
                sub_lbl = tk.Label(t, bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                   justify="left", anchor="w", **kw)
                sub_lbl.pack(anchor="w", pady=(scale_px(1), 0))
                bind_wraplength(sub_lbl, r, margin=88)
                if compact_sub:
                    self._compact_labels.append((sub_lbl, {"anchor": "w"}))
            if var is not None:
                Toggle(r, var, bg=UI_CARD).grid(row=0, column=1, sticky="e")
            elif link_text is not None:
                btn = make_flat_button(r, link_text, link_cmd, "ghost",
                                       font=UI_FONT_SMALL, padx=8, pady=4)
                btn.grid(row=0, column=1, sticky="e")
                self._make_focusable(btn, base_bg=UI_CARD)
            if click_cmd is not None:
                for w in (r, t, trow, title_lbl, sub_lbl):
                    if w is not None:
                        try:
                            w.configure(cursor="hand2")
                            w.bind("<Button-1>", lambda e, fn=click_cmd: fn())
                        except Exception:
                            pass
            return r

        def section_title(parent, title, sub=None, right_var=None):
            h = tk.Frame(parent, bg=UI_CARD)
            h.pack(fill="x", pady=(scale_px(3), scale_px(1)))
            h.grid_columnconfigure(0, weight=1)
            h.grid_columnconfigure(1, weight=0, minsize=scale_px(64))
            left_f = tk.Frame(h, bg=UI_CARD)
            left_f.grid(row=0, column=0, sticky="w")
            tk.Label(left_f, text=title, bg=UI_CARD, fg=UI_TEXT,
                     font=UI_FONT_CARD_TITLE).pack(side="left")
            if sub:
                sl = tk.Label(left_f, text=sub, bg=UI_CARD, fg=UI_MUTED,
                              font=UI_FONT_SMALL, justify="left", anchor="w")
                sl.pack(side="left", padx=(scale_px(8), 0))
                bind_wraplength(sl, h, margin=84)
                self._compact_labels.append((sl, {"side": "left", "padx": (scale_px(8), 0)}))
            if right_var is not None:
                Toggle(h, right_var, bg=UI_CARD).grid(row=0, column=1, sticky="e")
            return h, left_f

        option_row(opt_card.body, "同步鼠标侧键", "按键 4 / 5 · 需在游戏内绑定为快捷键", var=self.side_var)
        option_row(opt_card.body, "同步鼠标视角与滚轮", "右键拖动转镜头 · 滚轮缩放", var=self.mouse_var)
        option_row(opt_card.body, "启动时自动开始同步（延迟 5 秒）",
                   "默认关闭；开启后识别到 2 个 FF14 窗口再等约 5 秒自动开启，期间可随时手动开始或停止",
                   var=self.auto_start_var)
        opt_info_wrap = tk.Frame(opt_card.body, bg=UI_CARD)
        opt_info_wrap.pack(fill="x")
        opt_info = tk.Label(opt_info_wrap, text="ⓘ 开始前请将两个窗口镜头朝向对齐一致",
                            bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL)
        opt_info.pack(anchor="w")
        self._compact_labels.append((opt_info, {"anchor": "w"}))
        _divider(opt_card.body)
        section_title(opt_card.body, "跟随模式相关", "主号前台操作，小号执行跟随宏与移动键")
        option_row(opt_card.body, "跟随中按技能等按键自动切回同步",
                   "移动键、空格与放行单键除外；纯修饰键不触发", var=self.auto_resume_var)
        option_row(opt_card.body, "跟随放行单键", sub_var=self.wl_summary_var,
                   link_text="设置 ›", link_cmd=lambda: self._open_key_settings("whitelist"),
                   click_cmd=lambda: self._open_key_settings("whitelist"), compact_sub=False)
        _divider(opt_card.body)

        # ---------- 进阶功能（默认收起，渐进披露） ----------
        adv_hdr = tk.Frame(opt_card.body, bg=UI_CARD, cursor="hand2", takefocus=1,
                           highlightthickness=2, highlightbackground=UI_CARD, highlightcolor=UI_PRIMARY,
                           padx=scale_px(4), pady=scale_px(4))
        adv_hdr.pack(fill="x")
        self.adv_opt_arrow = tk.Label(adv_hdr, text="▾" if self._adv_opt_open else "▸",
                                      bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_CARD_TITLE,
                                      cursor="hand2")
        self.adv_opt_arrow.pack(side="left")
        adv_title = tk.Label(adv_hdr, text="进阶功能", bg=UI_CARD, fg=UI_TEXT,
                             font=UI_FONT_CARD_TITLE, cursor="hand2")
        adv_title.pack(side="left", padx=(scale_px(6), scale_px(10)))
        adv_sum = tk.Label(adv_hdr, textvariable=self.adv_opt_summary_var, bg=UI_CARD, fg=UI_MUTED,
                           font=UI_FONT_SMALL, justify="left", anchor="w", cursor="hand2")
        adv_sum.pack(side="left", fill="x", expand=True)
        bind_wraplength(adv_sum, opt_card.body, margin=96)
        self._adv_opt_hdr_widgets = (adv_hdr, self.adv_opt_arrow, adv_title, adv_sum)
        bind_accordion_header(adv_hdr, self._adv_opt_hdr_widgets, self.adv_opt_arrow,
                              self._toggle_adv_options)

        self.adv_opt_body = tk.Frame(opt_card.body, bg=UI_CARD)
        if self._adv_opt_open:
            self.adv_opt_body.pack(fill="x", pady=(scale_px(2), 0))

        option_row(self.adv_opt_body, "场地技能宏", sub_var=self.ground_summary_var,
                   link_text="设置 ›", link_cmd=lambda: self._open_key_settings("ground"),
                   click_cmd=lambda: self._open_key_settings("ground"), compact_sub=False)
        _divider(self.adv_opt_body)

        section_title(self.adv_opt_body, "自动校准（坐标纠偏）", right_var=self.calib_var)
        cl_sub = tk.Label(self.adv_opt_body,
                          text="只读游戏内存获取坐标；偏差超阈值时短暂接管跟随者走位，回到阈值内自动交还",
                          bg=UI_CARD, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL, justify="left", anchor="w")
        cl_sub.pack(anchor="w", pady=(scale_px(1), scale_px(4)))
        bind_wraplength(cl_sub, self.adv_opt_body, margin=8)
        self.calib_grid = tk.Frame(self.adv_opt_body, bg=UI_CARD)
        self.calib_grid.pack(fill="x", pady=(scale_px(2), 0))
        self.calib_grid.bind("<Configure>", lambda e: self._layout_calib_controls(e.width))
        self.calib_left = tk.Frame(self.calib_grid, bg=UI_CARD)
        tk.Label(self.calib_left, text="偏差阈值", bg=UI_CARD, fg=UI_MUTED_STRONG,
                 font=UI_FONT_BODY).pack(side="left")
        cl_dev = ttk.Spinbox(self.calib_left, from_=1.5, to=10.0, increment=0.5, width=5,
                             textvariable=self.calib_dev_var, font=UI_FONT_BODY,
                             style="Main.TSpinbox", command=self._apply_calib)
        cl_dev.pack(side="left", padx=(scale_px(6), scale_px(3)))
        cl_dev.bind("<FocusOut>", lambda e: self._apply_calib())
        tk.Label(self.calib_left, text="码", bg=UI_CARD, fg=UI_MUTED_STRONG,
                 font=UI_FONT_SMALL).pack(side="left")
        self.calib_right = tk.Frame(self.calib_grid, bg=UI_CARD)
        tk.Label(self.calib_right, text="距离策略", bg=UI_CARD, fg=UI_MUTED_STRONG,
                 font=UI_FONT_BODY).pack(side="left")
        cl_combo = ttk.Combobox(self.calib_right, textvariable=self.calib_strategy_var, width=18,
                                state="readonly", font=UI_FONT_BODY, style="Main.TCombobox",
                                values=tuple(CALIB_STRATEGY_LABELS.values()))
        cl_combo.pack(side="left", padx=(scale_px(6), 0))
        cl_combo.bind("<<ComboboxSelected>>", lambda e: self._apply_calib())
        self.calib_state_lbl = tk.Label(self.adv_opt_body, textvariable=self.calib_status_var,
                                        bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                        justify="left", anchor="w")
        bind_wraplength(self.calib_state_lbl, self.adv_opt_body, margin=8)
        self._sync_optional_status_label(self.calib_state_lbl, self.calib_status_var)
        _divider(self.adv_opt_body)

        tp_hdr = tk.Frame(self.adv_opt_body, bg=UI_CARD)
        tp_hdr.pack(fill="x", pady=(scale_px(3), scale_px(1)))
        tp_hdr.grid_columnconfigure(0, weight=1)
        tp_hdr.grid_columnconfigure(1, weight=0, minsize=scale_px(64))
        tp_left = tk.Frame(tp_hdr, bg=UI_CARD)
        tp_left.grid(row=0, column=0, sticky="w")
        tk.Label(tp_left, text="自动传送（跨图）", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(side="left")
        tk.Label(tp_left, text="实验", bg=UI_SURFACE_PRESSED, fg=UI_TEXT, font=UI_FONT_SMALL,
                 padx=scale_px(5)).pack(side="left", padx=(scale_px(6), 0))
        Toggle(tp_hdr, self.teleport_auto_var, bg=UI_CARD).grid(
            row=0, column=1, sticky="e")
        tp_sub = tk.Label(self.adv_opt_body,
                          text="检测到主号与小号不同地图时，自动暂停转发、打开传送界面选点并落地校验后恢复同步；需先配置角色与传送菜单键",
                          bg=UI_CARD, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL, justify="left", anchor="w")
        tp_sub.pack(anchor="w", pady=(scale_px(1), scale_px(3)))
        bind_wraplength(tp_sub, self.adv_opt_body, margin=8)
        option_row(self.adv_opt_body, "传送角色与目标设置", sub_var=self.teleport_summary_var,
                   link_text="设置 ›", link_cmd=self._open_teleport_settings,
                   click_cmd=self._open_teleport_settings, compact_sub=False)
        self.teleport_state_lbl = tk.Label(self.adv_opt_body, textvariable=self.teleport_status_var,
                                           bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                           justify="left", anchor="w")
        bind_wraplength(self.teleport_state_lbl, self.adv_opt_body, margin=8)
        self._sync_optional_status_label(self.teleport_state_lbl, self.teleport_status_var)
        self._refresh_adv_opt_summary()

        # ---------- 运行日志（默认收起为单行摘要） ----------
        log_card = Card(container, padx=16, pady=9)
        log_card.pack(fill="x", padx=scale_px(16), pady=scale_px(6))
        self.log_card = log_card
        log_hdr = tk.Frame(log_card.body, bg=UI_CARD)
        log_hdr.pack(fill="x")
        log_actions = tk.Frame(log_hdr, bg=UI_CARD)
        log_actions.pack(side="right")
        self._log_hdr = log_hdr
        self._log_actions = log_actions
        log_left = tk.Frame(log_hdr, bg=UI_CARD)
        log_left.pack(side="left", fill="x", expand=True)
        self.log_title_lbl = tk.Label(log_left, text="运行日志", bg=UI_CARD, fg=UI_TEXT,
                                      font=UI_FONT_CARD_TITLE)
        self.log_title_lbl.pack(side="left")
        vf = tk.Frame(log_actions, bg=UI_CARD)
        vf.pack(side="left", padx=(0, scale_px(12)))
        tk.Label(vf, text="详细日志", bg=UI_CARD, fg=UI_MUTED,
                 font=UI_FONT_SMALL).pack(side="left", padx=(0, scale_px(4)))
        Toggle(vf, self.verbose_var, bg=UI_CARD, width=34, height=18).pack(side="left")
        for _txt, _cmd in (("清空", self._clear_logs), ("复制", self._copy_logs)):
            b = make_flat_button(log_actions, _txt, _cmd, "ghost",
                                 font=UI_FONT_SMALL, padx=10, pady=3)
            b.pack(side="left", padx=(0, scale_px(2)))
            self._make_focusable(b, base_bg=UI_CARD)
        self.btn_log_toggle = make_flat_button(log_actions, "展开", self._toggle_log_panel, "ghost",
                                               font=UI_FONT_SMALL, padx=10, pady=3)
        self.btn_log_toggle.pack(side="left")
        self._make_focusable(self.btn_log_toggle, base_bg=UI_CARD)
        self.log_summary_lbl = tk.Label(log_left, textvariable=self.log_summary_var,
                                        bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                        justify="left", anchor="w")
        try:
            log_hdr.bind("<Configure>", lambda e: self._layout_log_summary(), add="+")
        except Exception:
            pass
        self.log_text = tk.Text(
            log_card.body, height=5, bg=UI_LOG_BG, fg=UI_LOG_TEXT, insertbackground=UI_LOG_TEXT,
            relief="flat", bd=0, highlightthickness=0, font=UI_FONT_MONO_SMALL, wrap="word",
            state="disabled", padx=scale_px(10), pady=scale_px(8), spacing1=1)
        self.log_text.tag_configure("ts", foreground=UI_LOG_TS)
        self.log_text.tag_configure("info", foreground=UI_LOG_TEXT)
        self.log_text.tag_configure("ok", foreground=UI_LOG_OK)
        self.log_text.tag_configure("warn", foreground=UI_LOG_WARN)
        self.log_text.tag_configure("count", foreground=UI_LOG_COUNT)
        if self._log_collapsed:
            self.log_summary_lbl.pack(side="left", padx=(scale_px(6), 0))
            self.btn_log_toggle.configure(text="展开")
            self._layout_log_summary()
        else:
            self.log_summary_lbl.pack_forget()
            self.log_text.pack(fill="x", pady=(scale_px(8), 0))
            self.btn_log_toggle.configure(text="收起")

        # ---------- 高级说明折叠面板 ----------
        guide_card = Card(container)
        guide_card.pack(fill="x", padx=scale_px(16), pady=(scale_px(6), scale_px(6)))
        gh = tk.Frame(guide_card.body, bg=UI_CARD, cursor="hand2", takefocus=1,
                      highlightthickness=2, highlightbackground=UI_CARD, highlightcolor=UI_PRIMARY,
                      padx=scale_px(4), pady=scale_px(4))
        gh.pack(fill="x")
        self.guide_arrow = tk.Label(gh, text="▸", bg=UI_CARD, fg=UI_MUTED,
                                    font=UI_FONT_CARD_TITLE, cursor="hand2")
        self.guide_arrow.pack(side="left")
        g_title = tk.Label(gh, text="高级说明 / 使用指南", bg=UI_CARD, fg=UI_TEXT,
                           font=UI_FONT_CARD_TITLE, cursor="hand2")
        g_title.pack(side="left", padx=(scale_px(4), scale_px(8)))
        g_sub = tk.Label(gh, text="Raw Input · DirectInput · 跟随模式 · 场地技能宏 · 权限与排查", bg=UI_CARD,
                         fg=UI_MUTED, font=UI_FONT_SMALL, cursor="hand2", justify="left", anchor="w")
        g_sub.pack(side="left")
        bind_wraplength(g_sub, gh, margin=170)
        self._compact_labels.append((g_sub, {"side": "left"}))
        self.guide_btn = make_flat_button(gh, "展开", self._toggle_guide_panel, "ghost",
                                          font=UI_FONT_SMALL, padx=8, pady=3)
        self.guide_btn.pack(side="right")
        self._make_focusable(self.guide_btn, base_bg=UI_CARD)
        self._guide_hdr_widgets = (gh, self.guide_arrow, g_title, g_sub)
        bind_accordion_header(gh, self._guide_hdr_widgets, self.guide_arrow,
                              self._toggle_guide_panel)
        self.guide_body = tk.Frame(guide_card.body, bg=UI_CARD)
        self.guide_text = tk.Text(
            self.guide_body, height=11, bg=UI_SURFACE_ALT, fg=UI_TEXT, relief="flat", bd=0,
            highlightthickness=0, font=UI_FONT_BODY, wrap="word",
            padx=scale_px(12), pady=scale_px(10), spacing1=1, spacing3=2)
        populate_guide_text(self.guide_text)
        self.guide_text.pack(fill="x")
        if self._guide_open:
            self.guide_body.pack(fill="x", pady=(scale_px(8), 0))
            self.guide_arrow.configure(text="▾")
            self.guide_btn.configure(text="收起")

        footer_lbl = tk.Label(container, text="作者：%s  ·  开源协议：%s" % (APP_AUTHORS, APP_LICENSE),
                              bg=UI_BG, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL)
        footer_pack = {"pady": (scale_px(2), scale_px(10))}
        footer_lbl.pack(**footer_pack)
        self._compact_labels.append((footer_lbl, footer_pack))
        self._refresh_shortcut_texts()
        self._refresh_follow_tip()
        self._layout_calib_controls()
        self._refresh_last_sync_style()

    def _bind_vars(self):
        self.side_var.trace_add("write", lambda *a: self._apply_side_sync())
        self.mouse_var.trace_add("write", lambda *a: self._apply_mouse_sync())
        self.auto_resume_var.trace_add("write", lambda *a: self._apply_auto_resume())
        self.auto_start_var.trace_add("write", lambda *a: self._apply_auto_start())
        self.calib_var.trace_add("write", lambda *a: self._apply_calib())
        self.teleport_auto_var.trace_add("write", lambda *a: self._apply_auto_teleport())
        self.verbose_var.trace_add("write", lambda *a: setattr(self.engine, "verbose", bool(self.verbose_var.get())))
        self.last_sync_var.trace_add("write", lambda *a: self._refresh_last_sync_style())
        self.calib_status_var.trace_add(
            "write", lambda *a: self._sync_optional_status_label(
                getattr(self, "calib_state_lbl", None), self.calib_status_var))
        self.teleport_status_var.trace_add(
            "write", lambda *a: self._sync_optional_status_label(
                getattr(self, "teleport_state_lbl", None), self.teleport_status_var))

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
        self._refresh_adv_opt_summary()

    def _apply_auto_teleport(self):
        """应用跨图自动传送开关与配置。"""
        self.teleport_auto_default = bool(self.teleport_auto_var.get())
        self.engine.set_auto_teleport(
            self.teleport_auto_default, self.teleport_mods, self.teleport_vk,
            self.teleport_profiles, self.teleport_main_name, self.teleport_alt_name,
            self.teleport_bidirectional)
        self._save_config()
        self._append_log("跨图自动传送已%s" % ("开启" if self.teleport_auto_default else "关闭"))
        self._refresh_adv_opt_summary()

    def _refresh_teleport_summary(self):
        alt_name = getattr(self, "teleport_alt_name", "") or ""
        main_name = getattr(self, "teleport_main_name", "") or ""
        profiles = getattr(self, "teleport_profiles", {}) or {}
        stat_name = alt_name or main_name
        prof = profiles.get(stat_name, {}) if stat_name else {}
        if not prof and main_name:
            prof = profiles.get(main_name, {}) or {}
            stat_name = main_name
        count = len(prof.get("unlocked", []) or [])
        housing_n = len(prof.get("housing", []) or [])
        key_txt = format_binding(getattr(self, "teleport_mods", 0), getattr(self, "teleport_vk", 0))
        if not getattr(self, "teleport_vk", 0):
            key_txt = "未设传送菜单键"
        main_n = main_name or "未绑定主号"
        alt_n = alt_name or "未绑定小号"
        bidirectional = bool(getattr(self, "teleport_bidirectional", False))
        arrow = "⇄" if bidirectional else "→"
        mode = "（双向）" if bidirectional else "（仅单向）"
        if stat_name:
            detail = "%s：已解锁 %d 个以太之光 · %d 处住宅" % (stat_name, count, housing_n)
        else:
            detail = "未配置传送角色"
        extra_n = len([n for n in profiles if n and n not in (main_name, alt_name)])
        extra_txt = (" · 其他角色 %d 个" % extra_n) if extra_n > 0 else ""
        self.teleport_summary_var.set("%s %s %s%s · %s%s · %s" % (
            main_n, arrow, alt_n, mode, detail, extra_txt, key_txt))
        self._refresh_adv_opt_summary()

    def _open_teleport_settings(self):
        if self.teleport_dialog is not None:
            try:
                if self.teleport_dialog.top.winfo_exists():
                    self.teleport_dialog.top.lift()
                    self.teleport_dialog.top.focus_force()
                    return
            except Exception:
                pass
            self.teleport_dialog = None
        self.teleport_dialog = TeleportSettingsDialog(self)

    def apply_teleport_settings(self, profiles, main_name=None, alt_name=None, bidirectional=None):
        self.teleport_profiles = sanitize_teleport_profiles(profiles)
        if main_name is not None:
            self.teleport_main_name = sanitize_character_name(main_name)
        if alt_name is not None:
            self.teleport_alt_name = sanitize_character_name(alt_name)
        if bidirectional is not None:
            self.teleport_bidirectional = bool(bidirectional)
        self.engine.set_auto_teleport(
            bool(self.teleport_auto_var.get()), self.teleport_mods, self.teleport_vk,
            self.teleport_profiles, self.teleport_main_name, self.teleport_alt_name,
            self.teleport_bidirectional)
        self._save_config()
        self._refresh_teleport_summary()
        self._append_log("自动传送设置已更新：主号=%s，小号=%s，模式=%s，角色配置=%d 个" % (
            self.teleport_main_name or "未绑定", self.teleport_alt_name or "未绑定",
            "双向" if self.teleport_bidirectional else "单向", len(self.teleport_profiles)))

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
            hk_park = format_binding(self.park_hotkey_mods, self.park_hotkey_vk)
            parked_n = len(self.engine.parked)
            slot = self._main_slot_label()
            if self.engine.enabled and self.engine.follow_mode:
                text = "当前：跟随中（主控 %s，已暂停键盘/侧键转发） · %s 退出跟随模式 · %s 停止同步" % (
                    slot, hk_follow, hk_sync)
                color = UI_FOLLOW
            elif self.engine.enabled and parked_n:
                text = "当前：定点留守中（主控 %s，已冻结 %d 个跟随窗口） · %s 恢复同步 · %s 停止同步" % (
                    slot, parked_n, hk_park, hk_sync)
                color = UI_FOLLOW
            elif self.engine.enabled:
                text = "当前：同步中（主控 %s，完整映射） · %s 开启跟随模式 · %s 停止同步" % (
                    slot, hk_follow, hk_sync)
                color = UI_MUTED
            else:
                text = "当前未开启同步：先点「开始同步」，再按 %s 或点「跟随模式」。" % hk_follow
                color = UI_MUTED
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
        try:
            if hasattr(self, "follow_tip_status_lbl"):
                self.follow_tip_status_lbl.configure(
                    fg=UI_SUCCESS_TEXT if status.startswith("已就绪") else UI_TEXT)
        except Exception:
            pass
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
                before_w = getattr(self, "win_card", None)
                pack_kwargs = {"fill": "x", "padx": scale_px(16), "pady": (scale_px(2), scale_px(6))}
                if before_w is not None:
                    pack_kwargs["before"] = before_w
                self.follow_tip_card.pack(**pack_kwargs)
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
        self.wl_summary_var.set("单独设置 %d/%d · 空格固定放行" % (count, FOLLOW_WL_SLOTS))

    def _refresh_ground_summary(self):
        count = sum(1 for s in self.ground_macros if s.get("vk"))
        if count:
            self.ground_summary_var.set("已配置 %d/%d · 默认占位符 <t>（选中目标放目标脚下）" % (
                count, GROUND_MACRO_SLOTS))
        else:
            self.ground_summary_var.set("未配置 · 最多 %d 个槽位 · 默认占位符 <t>" % GROUND_MACRO_SLOTS)
        self._refresh_adv_opt_summary()

    def _refresh_shortcut_texts(self):
        self._refresh_wl_summary()
        self._refresh_ground_summary()
        self._refresh_teleport_summary()
        self._refresh_follow_tip_text()
        try:
            if hasattr(self, "scale_btn"):
                self.scale_btn.configure(text="缩放 %d%% ↻" % int(round(_UI_SCALE * 100)))
        except Exception:
            pass
        self._refresh_adv_opt_summary()
        self._update_toggle_ui()

    def _set_btn_style(self, b, bg, active_bg, fg=UI_ON_PRIMARY, border=None, focus_color=None):
        border = border or bg
        focus_color = focus_color or UI_PRIMARY
        try:
            b._ui_style = {"bg": bg, "fg": fg, "active_bg": active_bg,
                           "border": border, "focus": focus_color}
            b.configure(bg=bg, activebackground=active_bg, fg=fg, activeforeground=fg,
                        highlightbackground=border, highlightcolor=focus_color)
        except Exception:
            pass

        def on_enter(_e):
            try:
                if str(b.cget("state")) == "disabled":
                    return
                st = getattr(b, "_ui_style", None)
                if st:
                    b.configure(bg=st["active_bg"])
            except Exception:
                pass

        def on_leave(_e):
            try:
                if str(b.cget("state")) == "disabled":
                    return
                st = getattr(b, "_ui_style", None)
                if st:
                    b.configure(bg=st["bg"])
            except Exception:
                pass

        b.bind("<Enter>", on_enter)
        b.bind("<Leave>", on_leave)

    def _refresh_pill(self):
        warn = time.monotonic() < self._pill_warn_until
        sig = (is_admin(), self._hook_failed, warn, self.engine.enabled, self.engine.follow_mode,
               bool(self.engine.parked))
        if sig == self._pill_sig:
            return
        self._pill_sig = sig
        if is_admin():
            set_pill(self.admin_pill, "quiet_success", "🛡 已获取")
        else:
            set_pill(self.admin_pill, "quiet_warn", "⚠ 未获取")
        if self._hook_failed:
            set_pill(self.status_pill, "danger", "异常")
        elif warn:
            set_pill(self.status_pill, "warning", "异常")
        elif self.engine.enabled and self.engine.follow_mode:
            set_pill(self.status_pill, "follow", "跟随模式")
        elif self.engine.enabled and self.engine.parked:
            set_pill(self.status_pill, "follow", "定点留守")
        elif self.engine.enabled:
            set_pill(self.status_pill, "success", "同步中")
        elif not is_admin():
            set_pill(self.status_pill, "quiet_warn", "权限不足")
        else:
            set_pill(self.status_pill, "neutral", "未开启")

    def _update_toggle_ui(self):
        e = self.engine
        try:
            self.toggle_btn.configure(text=self._toggle_btn_text())
            self.follow_btn.configure(text=self._follow_btn_text())
            # 开始/停止同步始终是唯一实心主按钮
            self._set_btn_style(self.toggle_btn, UI_PRIMARY, UI_PRIMARY_DARK, UI_ON_PRIMARY,
                                border=UI_PRIMARY, focus_color=UI_PRIMARY_DARK)
            if e.enabled and e.follow_mode:
                self._set_btn_style(self.follow_btn, UI_FOLLOW_SOFT, UI_FOLLOW_SOFT_HOVER, UI_FOLLOW_DARK,
                                    border=UI_FOLLOW_BORDER, focus_color=UI_FOLLOW_DARK)
            else:
                self._set_btn_style(self.follow_btn, UI_SURFACE_ALT, UI_SURFACE_PRESSED, UI_TEXT,
                                    border=UI_BORDER_STRONG, focus_color=UI_PRIMARY)
            self._set_btn_style(self.btn_test, UI_SURFACE_ALT, UI_SURFACE_PRESSED, UI_TEXT,
                                border=UI_BORDER_STRONG, focus_color=UI_PRIMARY)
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
        try:
            if self._log_records:
                rec = self._log_records[-1]
                txt = str(rec.get("text") or "")
                if rec.get("count", 1) > 1:
                    txt += " ×%d" % rec["count"]
                if rec.get("resolved"):
                    txt += "（已自动解除）"
                self.log_summary_var.set("最近：%s" % txt)
            else:
                self.log_summary_var.set("最近：暂无日志")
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
                if getattr(self, "log_summary_lbl", None) is not None and \
                        self.log_summary_lbl.winfo_manager() != "pack":
                    self.log_summary_lbl.pack(side="left", padx=(scale_px(6), 0))
                    self._layout_log_summary()
                self.btn_log_toggle.configure(text="展开")
            else:
                if getattr(self, "log_summary_lbl", None) is not None:
                    self.log_summary_lbl.pack_forget()
                self.log_text.pack(fill="x", pady=(scale_px(8), 0))
                self.log_text.configure(height=3 if self._compact_mode else 5)
                self.btn_log_toggle.configure(text="收起")
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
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
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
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
        try:
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                ww, wh = wa_r - wa_x, wa_b - wa_y
            else:
                ww, wh = top.winfo_screenwidth(), top.winfo_screenheight()
            w = min(scale_px(640), max(scale_px(480), ww - scale_px(32)))
            h = min(scale_px(640), max(scale_px(420), wh - scale_px(40)))
            top.geometry("%dx%d+%d+%d" % (w, h, wa_x + max(0, (ww - w) // 2), wa_y + max(0, (wh - h) // 2)))
            top.minsize(min(scale_px(480), w), min(scale_px(420), h))
        except Exception:
            top.geometry("620x620")
        top.transient(self.root)
        self._guide_modal = top
        make_dialog_header(top, "使用说明 / 高级说明",
                           "主界面只保留精简提示，完整说明集中在这里。",
                           bg=UI_BG, padx=20, top_pad=14, bottom_pad=6)
        body_wrap = tk.Frame(top, bg=UI_BG)
        body_wrap.pack(fill="both", expand=True, padx=scale_px(16), pady=(0, scale_px(4)))
        card = Card(body_wrap, padx=UI_CARD_PADX, pady=UI_CARD_PADY)
        card.pack(fill="both", expand=True)
        text_wrap = tk.Frame(card.body, bg=UI_SURFACE_ALT, highlightthickness=1,
                             highlightbackground=UI_BORDER, highlightcolor=UI_BORDER)
        text_wrap.pack(fill="both", expand=True)
        txt = tk.Text(text_wrap, height=20, bg=UI_SURFACE_ALT, fg=UI_TEXT, relief="flat", bd=0,
                      highlightthickness=0, font=UI_FONT_BODY, wrap="word",
                      padx=scale_px(12), pady=scale_px(10), spacing1=1, spacing3=2)
        sb = tk.Scrollbar(text_wrap, orient="vertical", command=txt.yview,
                          width=max(6, scale_px(10)), bg=UI_BORDER, troughcolor=UI_SURFACE_ALT,
                          activebackground=UI_MUTED, relief="flat", bd=0, highlightthickness=0)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        populate_guide_text(txt)
        footer = tk.Frame(top, bg=UI_BG)
        footer.pack(side="bottom", fill="x", padx=scale_px(20), pady=(scale_px(8), scale_px(14)))
        close_btn = make_flat_button(footer, "关闭", top.destroy, "primary",
                                     font=UI_FONT_BUTTON, padx=20, pady=7)
        close_btn.pack(side="right")
        make_focusable(close_btn, focus_color=UI_PRIMARY_DARK)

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
        self.park_hotkey_mods = int(cfg.get("park_hotkey_mods", self.park_hotkey_mods))
        self.park_hotkey_vk = int(cfg.get("park_hotkey_vk", self.park_hotkey_vk))
        self.follow_macro_mods = int(cfg["follow_macro_mods"])
        self.follow_macro_vk = int(cfg["follow_macro_vk"])
        self.test_hotkey_mods = int(cfg.get("test_hotkey_mods", 0))
        self.test_hotkey_vk = int(cfg.get("test_hotkey_vk", 0))
        self.teleport_mods = int(cfg.get("teleport_mods", self.teleport_mods))
        self.teleport_vk = int(cfg.get("teleport_vk", self.teleport_vk))
        self.follow_whitelist = sanitize_whitelist(cfg.get("follow_whitelist", []))
        self.move_keys = sanitize_move_keys(cfg.get("move_keys", self.move_keys))
        self.ground_macros = sanitize_ground_macros(cfg.get("ground_macros", self.ground_macros))
        self.engine.set_hotkeys(
            self.hotkey_mods, self.hotkey_vk,
            self.follow_hotkey_mods, self.follow_hotkey_vk,
            self.follow_macro_mods, self.follow_macro_vk,
            self.test_hotkey_mods, self.test_hotkey_vk,
            self.park_hotkey_mods, self.park_hotkey_vk,
        )
        self.engine.set_follow_whitelist(self.follow_whitelist)
        self.engine.set_move_keys(self.move_keys)
        self.engine.set_ground_macros(self.ground_macros)
        self.engine.set_auto_teleport(
            bool(self.teleport_auto_var.get()), self.teleport_mods, self.teleport_vk,
            self.teleport_profiles, self.teleport_main_name, self.teleport_alt_name,
            self.teleport_bidirectional)
        self._save_config()
        self._follow_tip_copied = False
        self._refresh_shortcut_texts()
        wl_desc = "、".join(format_wl_entry(m, v) for m, v in self.follow_whitelist if v) or "无"
        move_desc = "/".join(vk_display_name(v, 0, False) for v in self.move_keys if v) or "无"
        gm_count = sum(1 for s in self.ground_macros if s.get("vk"))
        self._append_log("键位设置已更新：开始/停止=%s，跟随模式=%s，定点留守=%s，跟随宏=%s，发送测试键=%s，传送菜单=%s，放行单键=空格+%s，移动键=%s，场地技能宏=%d 个" % (
            format_binding(self.hotkey_mods, self.hotkey_vk),
            format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk),
            format_binding(self.park_hotkey_mods, self.park_hotkey_vk),
            format_binding(self.follow_macro_mods, self.follow_macro_vk),
            format_binding(self.test_hotkey_mods, self.test_hotkey_vk),
            format_binding(self.teleport_mods, self.teleport_vk),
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
        self._append_log("程序已启动，正在监听键盘（%s 开关同步，%s 跟随模式，%s 定点留守）" % (
            format_binding(self.hotkey_mods, self.hotkey_vk),
            format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk),
            format_binding(self.park_hotkey_mods, self.park_hotkey_vk)))
        if not is_admin():
            self._append_log("提示：当前不是管理员身份；若按键发不出去或鼠标同步注入失败，请关闭后用“启动.cmd”重新打开")
        self._refresh_pill()
        self._refresh_windows()
        try:
            self.root.after(80, self._fit_window_height)
        except Exception:
            pass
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
                elif kind == "toggle_park":
                    self._toggle_park()
                elif kind == "follow_mode":
                    self._update_toggle_ui()
                elif kind == "park_mode":
                    self._update_toggle_ui()
                elif kind == "calib":
                    self.calib_status_var.set(ev[1])
                elif kind == "teleport":
                    self.teleport_status_var.set(ev[1])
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

    def _toggle_park(self):
        self.engine.toggle_park()
        self._update_toggle_ui()

    def _save_config(self):
        save_config({
            "hotkey_mods": self.hotkey_mods, "hotkey_vk": self.hotkey_vk,
            "follow_hotkey_mods": self.follow_hotkey_mods, "follow_hotkey_vk": self.follow_hotkey_vk,
            "park_hotkey_mods": self.park_hotkey_mods, "park_hotkey_vk": self.park_hotkey_vk,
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
            "teleport_auto": bool(self.teleport_auto_var.get()),
            "teleport_mods": self.teleport_mods,
            "teleport_vk": self.teleport_vk,
            "teleport_unlocked": list((self.teleport_profiles.get(self.teleport_alt_name) or {}).get("unlocked", [])),
            "teleport_housing": [dict(h) for h in (self.teleport_profiles.get(self.teleport_alt_name) or {}).get("housing", [])],
            "teleport_profiles": {
                name: {"unlocked": list(prof.get("unlocked", [])),
                       "housing": [dict(h) for h in prof.get("housing", [])]}
                for name, prof in self.teleport_profiles.items()
            },
            "teleport_main_name": self.teleport_main_name,
            "teleport_alt_name": self.teleport_alt_name,
            "teleport_bidirectional": bool(self.teleport_bidirectional),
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
                active = (hwnd == fg)
                try:
                    label.configure(
                        text="当前前台" if active else "",
                        bg=UI_PRIMARY_SOFT if active else UI_CARD,
                        fg=UI_PRIMARY_DARK,
                        padx=scale_px(6) if active else 0,
                        pady=scale_px(1) if active else 0)
                except Exception:
                    pass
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
                     bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL).pack(anchor="w", pady=4)
            self.engine.set_targets([])
            self._update_window_count()
            return
        for idx, (hwnd, pid, title) in enumerate(wins, start=1):
            row = tk.Frame(self.win_container, bg=UI_CARD, padx=scale_px(6), pady=scale_px(4))
            row.pack(fill="x", pady=scale_px(1))
            var = tk.BooleanVar(value=self.checked.get(hwnd, True))
            self.win_vars[hwnd] = var
            cb = tk.Checkbutton(
                row, variable=var, command=lambda h=hwnd: self._on_check_toggled(h),
                bg=UI_CARD, activebackground=UI_CARD, selectcolor=UI_INPUT_BG,
                highlightthickness=1, highlightbackground=UI_CARD, highlightcolor=UI_PRIMARY,
                bd=0, cursor="hand2", takefocus=1)
            cb.pack(side="left", anchor="center")
            rank_lbl = tk.Label(row, text="%d号位" % idx, bg=UI_CARD, fg=UI_TEXT,
                                font=(UI_FONT, 11, "bold"))
            rank_lbl.pack(side="left", anchor="center", padx=(scale_px(4), scale_px(8)))
            right = tk.Frame(row, bg=UI_CARD)
            right.pack(side="right", anchor="center")
            mark = tk.Label(right, text="", bg=UI_CARD, fg=UI_PRIMARY_DARK,
                            font=(UI_FONT, 9, "bold"))
            mark.pack(side="right")
            tech = tk.Entry(
                right, state="readonly", relief="flat", bd=0, highlightthickness=0,
                readonlybackground=UI_CARD, fg=UI_MUTED, font=UI_FONT_MONO_SMALL,
                selectbackground=UI_PRIMARY_SOFT, selectforeground=UI_TEXT,
                takefocus=0, cursor="xterm", width=25)
            tech.pack(side="right", padx=(0, scale_px(8)))
            tech.configure(state="normal")
            tech.delete(0, "end")
            tech.insert(0, "PID %d · 句柄 0x%X" % (pid, hwnd))
            tech.configure(state="readonly")
            self.marker_labels[hwnd] = mark
            hover_widgets = (row, cb, rank_lbl, right, tech)

            def _set_row_bg(on, _widgets=hover_widgets, _cb=cb):
                bg = UI_SURFACE_ALT if on else UI_CARD
                for w in _widgets:
                    try:
                        if isinstance(w, tk.Entry):
                            w.configure(readonlybackground=bg, bg=bg)
                        else:
                            w.configure(bg=bg)
                    except Exception:
                        pass
                try:
                    _cb.configure(activebackground=bg, highlightbackground=bg)
                except Exception:
                    pass

            for w in hover_widgets:
                w.bind("<Enter>", lambda e, f=_set_row_bg: f(True))
                w.bind("<Leave>", lambda e, f=_set_row_bg: f(False))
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
            if self.teleport_dialog is not None:
                self.teleport_dialog._close()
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
