# -*- coding: utf-8 -*-
"""F23 窄测试：右键状态校准与事件补齐。

背景：镜头位移喂食要求 `_fg_rbutton_down` 为真，且游戏端必须真收到右键按下事件才会转镜头。
只改标志不补事件时表现仍是“滚轮能同步、视角不动”（滚轮走 PostMessage 独立通道）。
"""
import collections
import threading
from types import SimpleNamespace

import keysync.engine as engine_module
from keysync.engine import SyncEngine


class _FakeUser32:
    def __init__(self, state):
        self.state = state

    def GetAsyncKeyState(self, vk):
        return self.state


def _bare_engine():
    eng = SyncEngine.__new__(SyncEngine)
    eng.lock = threading.RLock()
    eng._fg_rbutton_down = False
    eng._raw_rbutton_down = False
    return eng


def _fake_client():
    return SimpleNamespace(queue=collections.deque(), pending_dx=0, pending_dy=0, rbutton_sent=False)


def test_apply_rbutton_down_is_idempotent():
    eng = _bare_engine()
    c = _fake_client()
    eng._apply_rbutton_state(True, [c])
    eng._apply_rbutton_state(True, [c])
    assert eng._fg_rbutton_down is True
    assert c.rbutton_sent is True
    assert list(c.queue) == [(13, 0x80, "rbuttondown", None)]


def test_apply_rbutton_up_flushes_pending_then_releases():
    eng = _bare_engine()
    eng._fg_rbutton_down = True
    c = _fake_client()
    c.pending_dx = 12
    c.pending_dy = -5
    c.rbutton_sent = True
    eng._apply_rbutton_state(False, [c])
    assert eng._fg_rbutton_down is False
    assert c.rbutton_sent is False
    assert c.pending_dx == 0 and c.pending_dy == 0
    assert list(c.queue) == [(0, 12, None, None), (4, (-5) & 0xFFFFFFFF, None, None),
                             (13, 0x00, None, "rbuttonup")]


def test_calibration_fills_missing_down_and_sends_event(monkeypatch):
    """切前台前就按住右键：标志是 False，但物理键仍按住 → 必须补发按下事件。"""
    eng = _bare_engine()
    c = _fake_client()
    monkeypatch.setattr(engine_module, "user32", _FakeUser32(0x8000))
    eng._sync_rbutton_state([c], down_only=True)
    assert eng._fg_rbutton_down is True
    assert c.rbutton_sent is True
    assert list(c.queue) == [(13, 0x80, "rbuttondown", None)]


def test_calibration_uses_raw_state_before_getasynckeystate(monkeypatch):
    eng = _bare_engine()
    eng._raw_rbutton_down = True
    c = _fake_client()
    monkeypatch.setattr(engine_module, "user32", _FakeUser32(0x0000))
    eng._sync_rbutton_state([c], down_only=True)
    assert eng._fg_rbutton_down is True
    assert c.rbutton_sent is True


def test_calibration_up_phase_clears_stuck_down(monkeypatch):
    eng = _bare_engine()
    eng._fg_rbutton_down = True
    c = _fake_client()
    c.rbutton_sent = True
    monkeypatch.setattr(engine_module, "user32", _FakeUser32(0x0000))
    eng._sync_rbutton_state([c])
    assert eng._fg_rbutton_down is False
    assert c.rbutton_sent is False


def test_calibration_phases_ignore_opposite_side(monkeypatch):
    eng = _bare_engine()
    c = _fake_client()
    monkeypatch.setattr(engine_module, "user32", _FakeUser32(0x0000))
    eng._sync_rbutton_state([c], down_only=True)   # 只补按下：松开态不动作
    assert eng._fg_rbutton_down is False
    assert list(c.queue) == []

    monkeypatch.setattr(engine_module, "user32", _FakeUser32(0x8000))
    eng._fg_rbutton_down = True
    c.rbutton_sent = True
    eng._sync_rbutton_state([c])                   # 只补松开：按住态不动作
    assert eng._fg_rbutton_down is True
    assert list(c.queue) == []


def test_calibration_survives_api_error(monkeypatch):
    eng = _bare_engine()
    eng._fg_rbutton_down = True
    c = _fake_client()

    class Broken:
        @staticmethod
        def GetAsyncKeyState(vk):
            raise RuntimeError("boom")

    monkeypatch.setattr(engine_module, "user32", Broken())
    eng._sync_rbutton_state([c])
    assert eng._fg_rbutton_down is True  # 读不到时保留原值，不清门控
