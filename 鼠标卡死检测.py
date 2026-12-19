# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""狒狒猫分身 - 鼠标钉死/光标抖动独立检测程序

用途：
  当“使用跟随模式或同步模式时鼠标有概率被钉死在前台窗口、移动时抖动”复现时，
  本程序独立于主程序运行，记录现场信息到同目录的 鼠标卡死检测.log，便于定位根因：
  - 每 15ms 采样光标位置与系统鼠标裁剪区（GetClipCursor）；
  - 用独立隐藏窗口的 Raw Input 统计真实鼠标位移，判断“鼠标在动但光标不动/来回抖”；
  - 记录当前前台窗口、前台线程抓取窗口（SetCapture）、所有 FF14 窗口区域；
  - 读取每个 FF14 进程的 ffxiv_dx11.exe 与 dinput8.dll 的 IAT 槽，标记 6 个光标/捕获 API
    当前是“真实调用”还是“已被主程序补丁拦截”；
  - 发现系统裁剪区异常并持续 0.15 秒时自动调用 ClipCursor(NULL) 解除，并记录解除前后结果。

用法（建议以管理员身份运行，便于读取游戏进程 IAT）：
  python 鼠标卡死检测.py
  加 --no-autofix 可只记录不自动解除裁剪。

作者：三音 & Trae AI & DeepSeek 大肥鱼 & 千问大小姐    开源协议：MIT License
"""

import collections
import ctypes
import ctypes.wintypes as wintypes
import os
import struct
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ffxiv_keysync as ks  # noqa: E402

user32 = ks.user32
kernel32 = ks.kernel32
psapi = ks.psapi

LOG_PATH = os.path.join(HERE, "鼠标卡死检测.log")
AUTO_FIX = "--no-autofix" not in sys.argv

_log_lock = threading.Lock()


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    try:
        with _log_lock:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        pass
    try:
        print(line)
    except Exception:
        pass


# -------------------- Raw Input 独立监听 --------------------
_raw_lock = threading.Lock()
_raw_total = 0
_raw_hwnd = None
_raw_wp = None
_raw_ready = threading.Event()


def _raw_proc(hwnd, msg, wparam, lparam):
    global _raw_total
    if msg == ks.WM_INPUT:
        try:
            buf = (ctypes.c_ubyte * 48)()
            size = wintypes.UINT(48)
            n = user32.GetRawInputData(lparam, ks.RID_INPUT, buf, ctypes.byref(size), 24)
            if n == 48:
                raw = bytes(buf)
                if struct.unpack_from("<I", raw, 0)[0] == 0:  # RIM_TYPEMOUSE
                    dx, dy = struct.unpack_from("<ii", raw, 36)
                    with _raw_lock:
                        _raw_total += abs(dx) + abs(dy)
        except Exception:
            pass
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def _raw_thread_main():
    global _raw_hwnd, _raw_wp
    try:
        hinst = kernel32.GetModuleHandleW(None)
        _raw_wp = ks.WNDPROC(_raw_proc)
        wc = ks.WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(ks.WNDCLASSEXW)
        wc.lpfnWndProc = _raw_wp
        wc.hInstance = hinst
        wc.lpszClassName = "FFXIVKeysyncMouseDetectRaw"
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:
            log("Raw Input 窗口类注册失败（错误码 %d）" % ctypes.get_last_error())
        hwnd = user32.CreateWindowExW(
            0, "FFXIVKeysyncMouseDetectRaw", "detect-raw", 0,
            0, 0, 0, 0, ks.HWND_MESSAGE, None, hinst, None)
        if not hwnd:
            log("Raw Input 隐藏窗口创建失败（错误码 %d）" % ctypes.get_last_error())
            _raw_ready.set()
            return
        _raw_hwnd = hwnd
        rid = ks.RAWINPUTDEVICE(0x01, 0x02, ks.RIDEV_INPUTSINK, hwnd)
        if not user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(ks.RAWINPUTDEVICE)):
            log("Raw Input 鼠标注册失败（错误码 %d）" % ctypes.get_last_error())
        _raw_ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    except Exception as e:
        log("Raw Input 监听线程异常：%s" % e)
        _raw_ready.set()


# -------------------- 进程 IAT 补丁状态探测 --------------------
IAT_FUNCS = ("GetForegroundWindow", "GetActiveWindow", "ClipCursor",
             "SetCursorPos", "ReleaseCapture", "SetCapture")


def _read_qword(h, addr):
    buf = ctypes.create_string_buffer(8)
    n = ctypes.c_size_t()
    if not kernel32.ReadProcessMemory(h, addr, buf, 8, ctypes.byref(n)):
        return None
    return struct.unpack("<Q", buf.raw)[0]


def _list_modules(h):
    mods = (ctypes.c_void_p * 1024)()
    need = wintypes.DWORD()
    if not psapi.EnumProcessModules(h, mods, ctypes.sizeof(mods), ctypes.byref(need)):
        return []
    count = min(need.value // ctypes.sizeof(ctypes.c_void_p), 1024)
    out = []
    buf = ctypes.create_unicode_buffer(520)
    for i in range(count):
        try:
            if psapi.GetModuleFileNameExW(h, mods[i], buf, 520):
                out.append((buf.value, mods[i] or 0))
        except Exception:
            pass
    return out


def _module_iat_state(pid, hp, modules, module_basename):
    """返回 "模块名: 函数=真实/补丁(...)" 的描述列表。"""
    lines = []
    target = None
    user32_base = None
    for path, base in modules:
        base_name = os.path.basename(path).lower()
        if base_name == module_basename.lower():
            target = (path, base)
        elif base_name == "user32.dll":
            user32_base = base
    if target is None:
        return ["%s: 未加载" % module_basename]
    if user32_base is None:
        return ["%s: 无法定位 user32.dll 基址" % module_basename]
    try:
        iat = ks.parse_exe_iat(target[0])
    except Exception as e:
        return ["%s: 解析导入表失败 %s" % (module_basename, e)]
    parts = []
    for fn in IAT_FUNCS:
        rva = iat.get(("user32.dll", fn))
        if rva is None:
            parts.append("%s=缺失" % fn)
            continue
        val = _read_qword(hp, target[1] + rva)
        if val is None:
            parts.append("%s=读取失败" % fn)
        elif user32_base <= val < user32_base + 0x400000:
            parts.append("%s=真实" % fn)
        else:
            parts.append("%s=已补丁(0x%X)" % (fn, val))
    return ["%s: %s" % (module_basename, " ".join(parts))]


def process_patch_lines():
    lines = []
    wins = ks.enumerate_ffxiv_windows()
    seen = set()
    for hwnd, pid, title in wins:
        if pid in seen:
            continue
        seen.add(pid)
        hp = kernel32.OpenProcess(0x0410, False, pid)  # QUERY_INFORMATION | VM_READ
        if not hp:
            hp = kernel32.OpenProcess(0x1F0FFF, False, pid)
        if not hp:
            lines.append("PID %d: 无法打开进程（错误码 %d）" % (pid, ctypes.get_last_error()))
            continue
        try:
            modules = _list_modules(hp)
            lines.extend(_module_iat_state(pid, hp, modules, "ffxiv_dx11.exe"))
            lines.extend(_module_iat_state(pid, hp, modules, "dinput8.dll"))
        finally:
            try:
                kernel32.CloseHandle(hp)
            except Exception:
                pass
    return lines


# -------------------- 采样与异常判定 --------------------
class Sampler:
    def __init__(self):
        self.samples = collections.deque(maxlen=80)
        self.last_clip = None
        self.clip_bad_since = 0.0
        self.last_heal = 0.0
        self.last_clip_log = 0.0
        self.jitter_episode = False
        self.last_jitter_log = 0.0
        self.last_hb = 0.0

    def stats(self):
        if len(self.samples) < 2:
            return None
        t0, x0, y0, r0 = self.samples[0]
        tn, xn, yn, rn = self.samples[-1]
        path = 0
        reversals = 0
        last_dir = 0
        prev = self.samples[0]
        for s in list(self.samples)[1:]:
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
        return {
            "span": tn - t0, "raw_delta": rn - r0, "path": path,
            "net": net, "reversals": reversals, "x": xn, "y": yn,
        }

    def dump(self, reason, st=None):
        try:
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            clip = ks.get_clip_rect()
            log("---- 现场快照：%s ----" % reason)
            log("光标位置=(%d,%d) 裁剪区=%s 工作区=%s 虚拟屏幕=%s" % (
                pt.x, pt.y, clip, ks.get_work_area(), ks.get_virtual_screen_rect()))
            log("前台窗口: %s" % ks.describe_hwnd(user32.GetForegroundWindow()))
            log("前台抓取窗口(SetCapture): %s" % ks.describe_hwnd(ks.get_fg_capture_hwnd()))
            if st:
                log("采样统计: Raw位移=%dpx 光标净位移=%.1fpx 路径=%.1fpx 反向=%d 时长=%.2fs" % (
                    st["raw_delta"], st["net"], st["path"], st["reversals"], st["span"]))
            for h, pid, title in ks.enumerate_ffxiv_windows():
                rc = wintypes.RECT()
                user32.GetWindowRect(h, ctypes.byref(rc))
                log("FF14窗口: 0x%X pid=%d rect=(%d,%d,%d,%d) title=%s" % (
                    h, pid, rc.left, rc.top, rc.right, rc.bottom, title))
            for line in process_patch_lines():
                log("IAT状态 %s" % line)
            log("---- 快照结束 ----")
        except Exception as e:
            log("写快照异常：%s" % e)

    def step(self):
        pt = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return
        now = time.perf_counter()
        with _raw_lock:
            raw_total = _raw_total
        self.samples.append((now, pt.x, pt.y, raw_total))
        while self.samples and now - self.samples[0][0] > 0.40:
            self.samples.popleft()
        clip = ks.get_clip_rect()
        work = ks.get_work_area()
        confined = ks.clip_confined(clip, work)
        if clip != self.last_clip:
            if confined:
                self.clip_bad_since = now
                self.last_clip_log = now
                self.last_heal = 0.0
                log("检测到系统鼠标裁剪区异常：clip=%s 工作区=%s 虚拟屏幕=%s" % (
                    clip, work, ks.get_virtual_screen_rect()))
                self.dump("检测到鼠标裁剪区异常")
            elif self.last_clip is not None:
                log("鼠标裁剪区已变化/恢复：clip=%s" % (clip,))
                if self.clip_bad_since:
                    log("裁剪区异常解除")
                self.clip_bad_since = 0.0
            self.last_clip = clip
        if confined:
            if not self.clip_bad_since:
                self.clip_bad_since = now
            if AUTO_FIX and now - self.clip_bad_since >= 0.15 and now - self.last_heal >= 0.5:
                self.last_heal = now
                ks.release_cursor_clip()
                time.sleep(0.02)
                after = ks.get_clip_rect()
                log("尝试自动解除裁剪：之前=%s 之后=%s" % (clip, after))
                if after != clip:
                    log("裁剪区已自动解除")
                elif now - self.last_clip_log >= 3.0:
                    self.last_clip_log = now
                    log("裁剪仍存在：clip=%s" % (after,))
        else:
            self.clip_bad_since = 0.0

        st = self.stats()
        rbutton_down = bool(user32.GetAsyncKeyState(0x02) & 0x8000)
        if rbutton_down:
            # 按住右键时游戏可能正常捕获/锁定光标用于转镜头，此时不判为钉死
            self.jitter_episode = False
        elif st and st["span"] >= 0.18 and st["raw_delta"] >= 80:
            stuck = st["net"] <= 4 and st["path"] <= 40
            jitter = st["reversals"] >= 6 and st["net"] <= 8 and st["path"] <= 80
            if (stuck or jitter) and not self.jitter_episode and now - self.last_jitter_log >= 1.5:
                self.jitter_episode = True
                self.last_jitter_log = now
                log("检测到%s迹象：Raw位移=%dpx 光标净位移=%.1fpx 路径=%.1fpx 反向=%d 时长=%.2fs" % (
                    "光标钉死" if stuck else "光标抖动",
                    st["raw_delta"], st["net"], st["path"], st["reversals"], st["span"]))
                self.dump("疑似%s" % ("光标钉死" if stuck else "光标抖动"), st)
                ks.release_cursor_clip()
            elif st["raw_delta"] < 20 or st["net"] > 12:
                self.jitter_episode = False

        if now - self.last_hb >= 15.0:
            self.last_hb = now
            log("心跳: cursor=(%d,%d) clip=%s 前台=%s" % (
                pt.x, pt.y, clip, ks.describe_hwnd(user32.GetForegroundWindow())))


def main():
    log("==== 鼠标卡死检测启动（自动解除裁剪=%s，管理员=%s）====" % (
        "开" if AUTO_FIX else "关", ks.is_admin()))
    if not ks.is_admin():
        log("提示：当前不是管理员，可能无法读取 FF14 进程 IAT 补丁状态；其余检测仍正常工作。")
    log("将日志写入：%s" % LOG_PATH)
    th = threading.Thread(target=_raw_thread_main, name="detect-raw", daemon=True)
    th.start()
    _raw_ready.wait(1.5)
    if not _raw_ready.is_set():
        log("警告：Raw Input 监听未就绪，光标抖动检测可能不准确")
    log("开始检测，按 Ctrl+C 结束。")
    sampler = Sampler()
    try:
        while True:
            time.sleep(0.015)
            sampler.step()
    except KeyboardInterrupt:
        log("==== 检测结束 ====")


if __name__ == "__main__":
    main()
