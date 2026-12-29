# -*- coding: utf-8 -*-
"""F11 窄测试：录制态进/出的对称清理。

场景：先按住 W（已转发给后台）→ 点录制 → 松 W（录制态吞掉抬起）→ 取消录制。
修复后：进入录制时就把仍在转发的按键补抬起，避免后台残留“幽灵按住”。
"""
import threading

from keysync.common import user32
from keysync.engine import SyncEngine

VK_W = 0x57
VK_CTRL = 0x11
REAL_HWND = int(user32.GetDesktopWindow())  # _release_all 会校验 IsWindow，测试需用真实句柄


def _fake_engine():
    eng = SyncEngine.__new__(SyncEngine)
    eng.lock = threading.RLock()
    eng._sent_down = {REAL_HWND: {VK_W: (0x11, False, False)}}
    eng._last_down = {VK_W: (0x11, False, False)}
    eng._ground_swallowed = {0x20}
    eng._held_mods = set()
    eng._hotkey_down = True
    eng._follow_down = True
    eng._park_down = True
    eng._teleport_toggle_down = True
    eng._capture_target = None
    eng._capture_up_vk = None
    eng._post_fail_count = 0
    eng._post_fail_last = {}
    eng.logs = []
    eng.log = lambda msg: eng.logs.append(msg)
    eng._dispatch_post = lambda items: []
    return eng


def test_begin_capture_releases_held_keys():
    eng = _fake_engine()
    eng.begin_hotkey_capture("park")
    assert eng._sent_down == {}
    assert eng._last_down == {}
    assert eng._ground_swallowed == set()
    assert eng._capture_target == "park"
    assert any("进入快捷键录制：已释放 1 个未抬起的按键" in s for s in eng.logs)


def test_begin_capture_resets_all_hotkey_down_flags():
    eng = _fake_engine()
    eng.begin_hotkey_capture("teleport_toggle")
    assert eng._hotkey_down is False
    assert eng._follow_down is False
    assert eng._park_down is False
    assert eng._teleport_toggle_down is False  # 旧实现漏掉这个


def test_cancel_capture_is_idempotent_and_logs_on_release():
    eng = _fake_engine()
    eng.begin_hotkey_capture("park")
    eng._capture_up_vk = VK_W
    eng._sent_down = {REAL_HWND: {VK_W: (0x11, False, False)}}  # 录制期间又出现的残留
    eng.cancel_hotkey_capture()
    assert eng._capture_target is None
    assert eng._capture_up_vk is None
    assert eng._sent_down == {}
    assert any("退出快捷键录制：已释放 1 个未抬起的按键" in s for s in eng.logs)
    eng.cancel_hotkey_capture()  # 再取消一次不得抛错
    assert eng._capture_target is None


def test_capture_reset_is_quiet_when_nothing_held():
    eng = _fake_engine()
    eng._sent_down = {}
    eng.begin_hotkey_capture("toggle")
    assert eng.logs == []

