# -*- coding: utf-8 -*-
"""定点留守：只冻结移动键/方向键，其余键盘与鼠标侧键照常同步。"""
import queue
from types import SimpleNamespace

from keysync import engine as engmod


class _FakeUser32:
    def IsWindow(self, hwnd):
        return True

    def GetForegroundWindow(self):
        return 1

    def MapVirtualKeyW(self, vk, mode):
        return 0x11

    def ScreenToClient(self, hwnd, pt):
        return 1

    def PostMessageW(self, *args):
        return 1


def _make_engine(monkeypatch):
    eng = engmod.SyncEngine(queue.Queue())
    eng.enabled = True
    eng.targets = [1, 2]
    eng.follow_mode = False
    eng.parked = {2}
    eng.move_keys = [0x57, 0x53, 0x41, 0x44]  # W/S/A/D
    eng.ground_macros = []
    eng.calibrating.clear()
    eng._teleport_hold.clear()
    posted = []
    monkeypatch.setattr(engmod, "user32", _FakeUser32())
    monkeypatch.setattr(eng, "_dispatch_post", lambda items: posted.extend(items) or [])
    return eng, posted


def test_park_blocks_move_keys_and_arrows(monkeypatch):
    eng, posted = _make_engine(monkeypatch)
    assert eng._handle_key(0x57, 0x11, False, False, False) is False  # W
    assert posted == []
    assert eng._handle_key(engmod.VK_LEFT, 0x4B, True, False, False) is False
    assert posted == []
    assert eng._handle_key(0x26, 0x48, True, False, False) is False  # ↑
    assert posted == []


def test_park_still_forwards_skills_and_jump(monkeypatch):
    eng, posted = _make_engine(monkeypatch)
    assert eng._handle_key(0x20, 0x39, False, False, False) is False  # 空格跳跃
    assert [item[0] for item in posted] == [2]
    posted.clear()
    assert eng._handle_key(0x46, 0x21, False, False, False) is False  # 普通技能键
    assert [item[0] for item in posted] == [2]


def test_park_still_forwards_mouse_side_buttons(monkeypatch):
    eng, _posted = _make_engine(monkeypatch)
    eng.sync_side = True
    calls = []
    monkeypatch.setattr(eng, "_post_xbutton",
                        lambda hwnd, x, y, xid, is_up: calls.append((hwnd, xid, is_up)))
    ms = SimpleNamespace(mouseData=(1 << 16), pt=SimpleNamespace(x=10, y=10))
    eng._handle_mouse(engmod.WM_XBUTTONDOWN, ms)
    assert calls == [(2, 1, False)]
