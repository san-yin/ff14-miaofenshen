# -*- coding: utf-8 -*-
"""鼠标同步诊断计数（F23 取证用）：只统计，不参与任何行为判断。"""
import threading

from keysync.engine import SyncEngine
from keysync.ui.app import App


def _bare_engine():
    eng = SyncEngine.__new__(SyncEngine)
    eng.lock = threading.RLock()
    eng._diag = {"raw_events": 0, "fed_events": 0, "feed_pids": [], "feed_at": 0.0}
    eng._fg_rbutton_down = False
    return eng


def test_bump_and_snapshot():
    eng = _bare_engine()
    eng._bump_diag(raw=3)
    eng._bump_diag(fed=2)
    diag = eng.mouse_diag()
    assert diag["raw_events"] == 3
    assert diag["fed_events"] == 2
    assert diag["rbutton_down"] is False


def test_bump_without_args_is_noop():
    eng = _bare_engine()
    eng._bump_diag()
    assert eng.mouse_diag()["raw_events"] == 0


def test_snapshot_copies_feed_pids():
    eng = _bare_engine()
    eng._diag["feed_pids"] = [111, 222]
    diag = eng.mouse_diag()
    diag["feed_pids"].append(333)
    assert eng.mouse_diag()["feed_pids"] == [111, 222]


def test_safe_mouse_diag_tolerates_broken_engine():
    class Broken:
        @staticmethod
        def mouse_diag():
            raise RuntimeError("boom")

    assert App._safe_mouse_diag(Broken()) == {}
    assert App._safe_mouse_diag(object()) == {}


def test_inflight_stuck_logs_once():
    import queue as _queue
    import time
    from types import SimpleNamespace

    eng = SyncEngine.__new__(SyncEngine)
    eng.events = _queue.Queue()
    eng.lock = threading.RLock()
    c = SimpleNamespace(pid=42, inflight_at=time.perf_counter() - 2.0, _stuck_logged=False,
                        read_header=lambda: None)
    eng._report_inflight_stuck(c)
    eng._report_inflight_stuck(c)
    msgs = []
    while not eng.events.empty():
        msgs.append(eng.events.get())
    assert len(msgs) == 1 and "42" in msgs[0][1]


def test_inflight_stuck_ignored_before_timeout():
    import queue as _queue
    import time
    from types import SimpleNamespace

    eng = SyncEngine.__new__(SyncEngine)
    eng.events = _queue.Queue()
    eng.lock = threading.RLock()
    c = SimpleNamespace(pid=7, inflight_at=time.perf_counter(), _stuck_logged=False,
                        read_header=lambda: None)
    eng._report_inflight_stuck(c)
    assert eng.events.empty()
