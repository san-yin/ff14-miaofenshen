# -*- coding: utf-8 -*-
"""自动传送落地等待/确认补按/落点不符与前台切换取消的单元测试（不访问游戏）。"""
import queue
import threading

from keysync import engine as engmod


class _FakeTime:
    def __init__(self):
        self.t = 100.0

    def perf_counter(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class _FakeEngine:
    def __init__(self):
        self.enabled = True
        self.teleport_status = ""
        self.events = queue.Queue()
        self.lock = threading.RLock()


def _make_tp():
    eng = _FakeEngine()
    at = engmod.AutoTeleporter(eng)
    at._stop = threading.Event()
    at._abort = threading.Event()
    return eng, at


def _seq_snapshot(seq):
    """返回按序列吐快照的函数，序列用完后重复最后一项。"""
    state = {"i": 0}

    def snapshot(_hwnd):
        i = state["i"]
        item = seq[min(i, len(seq) - 1)]
        state["i"] += 1
        return item

    return snapshot


def _snap(map_id, loaded=True, teleporting=False, territory=0):
    return {"ok": True, "map_id": map_id, "territory": territory, "loaded": loaded,
            "teleporting": teleporting}


ENTRY = {"map_id": 12, "territory": 129, "label": "利姆萨·罗敏萨下层甲板"}


def test_wait_landing_wrong_map_fails_fast(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 20.0)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([
        _snap(2, loaded=True, territory=132),      # 起点
        _snap(2, loaded=False, territory=132),     # 读图中
        _snap(364, loaded=True, territory=641),    # 落到白银乡（非目标）
    ])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    t0 = fake_time.t
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=False, start_map=2, start_territory=132)
    assert ok is False
    assert "落点不符" in msg and "364" in msg
    assert fake_time.t - t0 < 2.0  # 不应等到 30 秒超时
    assert taps == []


def test_wait_landing_success_after_loading(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([
        _snap(2, loaded=False, teleporting=True, territory=132),
        _snap(2, loaded=False, territory=132),
        _snap(12, loaded=True, territory=129),
    ])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=False, start_map=2, start_territory=132)
    assert ok is True
    assert "自动传送完成" in msg and "地图 ID 12" in msg
    assert taps == []


def test_wait_landing_confirmation_lost_retries_then_fails(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 20.0)
    monkeypatch.setattr(engmod, "TELEPORT_RETRY_GRACE", 4.0)
    monkeypatch.setattr(engmod, "TELEPORT_CONFIRM_RETRIES", 2)
    monkeypatch.setattr(engmod, "TELEPORT_CONFIRM_WAIT", 1.0)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([_snap(2, loaded=True, territory=132)])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    t0 = fake_time.t
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is False
    assert "确认未生效" in msg
    assert taps == [engmod.TELEPORT_NAV_OK_VK, engmod.TELEPORT_NAV_OK_VK]
    # 4s 第一次补按 + 4s 第二次补按 + 1s 最终观察 ≈ 9s，远小于 30s
    assert 8.0 <= fake_time.t - t0 <= 12.0


def test_wait_landing_aborts_when_foreground_leaves_before_start(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([_snap(2, loaded=True, territory=132)])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    at._aborted = lambda: True
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is False
    assert "自动传送已取消" in msg and "前台" in msg
    assert taps == []


def test_wait_landing_no_retry_once_teleport_started(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 2.0)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([_snap(2, loaded=True, teleporting=True, territory=132)])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is False
    assert "等待落地校验超时" in msg
    assert taps == []  # 已进入咏唱/传送流程后不再补按确认


def test_tap_timings_not_too_fast():
    # 后台低帧率下需按住足够久，避免按键在两帧之间被吞（本次不稳定根因）
    assert engmod.TELEPORT_NAV_HOLD >= 0.06
    assert engmod.TELEPORT_NAV_GAP >= 0.04
