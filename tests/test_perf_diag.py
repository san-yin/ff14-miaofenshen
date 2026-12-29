# -*- coding: utf-8 -*-
"""F19 / F20 只读性能诊断测试：Raw 队列丢弃计数与键盘 LL 回调耗时统计。

全部使用假对象与纯逻辑，不安装真实 Hook、不注入进程、不读游戏内存。
"""
import collections
import threading
import time

from keysync.engine import RAW_QUEUE_LIMIT, SyncEngine


def _bare_engine():
    """未跑 __init__ 的最小引擎：只装诊断所需字段与一个假日志出口。"""
    eng = SyncEngine.__new__(SyncEngine)
    eng.lock = threading.RLock()
    eng.events = collections.deque()
    eng.logged = []
    eng.log = lambda msg: eng.logged.append(msg)
    eng._diag = {"raw_events": 0, "motion_events": 0, "fed_events": 0,
                 "feed_pids": [], "feed_at": 0.0, "raw_dropped": 0}
    eng._raw_events = collections.deque(maxlen=4096)
    eng._raw_drop_log_at = 0.0
    eng._hook_timing = {"calls": 0, "total": 0.0, "max": 0.0,
                        "over_5ms": 0, "over_20ms": 0}
    eng._fg_rbutton_down = False
    eng._raw_rbutton_down = False
    eng._clients_lock = threading.RLock()
    eng._clients = {}
    return eng


# ---------------- F19：Raw 队列丢弃计数 ----------------

def test_raw_limit_is_below_deque_maxlen():
    """软上限必须小于 deque 的 maxlen，否则计数永远触发不到。"""
    eng = _bare_engine()
    assert RAW_QUEUE_LIMIT == 4000
    assert eng._raw_events.maxlen == 4096
    assert RAW_QUEUE_LIMIT < eng._raw_events.maxlen


def test_enqueue_fills_until_limit_then_drops_and_counts():
    eng = _bare_engine()
    for _ in range(RAW_QUEUE_LIMIT):
        assert eng._enqueue_raw_event(0, 1, 1, 0, 0) is True
    assert len(eng._raw_events) == RAW_QUEUE_LIMIT
    assert eng._diag["raw_dropped"] == 0

    assert eng._enqueue_raw_event(0, 5, 5, 0, 0) is False
    assert len(eng._raw_events) == RAW_QUEUE_LIMIT  # 满时丢最新，队列不再增长
    assert eng._diag["raw_dropped"] == 1


def test_enqueue_dropped_counter_accumulates():
    eng = _bare_engine()
    for _ in range(RAW_QUEUE_LIMIT):
        eng._enqueue_raw_event(0, 1, 1, 0, 0)
    for _ in range(3):
        eng._enqueue_raw_event(0, 1, 1, 0, 0)
    assert eng._diag["raw_dropped"] == 3


def test_mouse_diag_exposes_raw_dropped_and_queue():
    eng = _bare_engine()
    for _ in range(RAW_QUEUE_LIMIT):
        eng._enqueue_raw_event(0, 1, 1, 0, 0)
    eng._enqueue_raw_event(0, 1, 1, 0, 0)
    diag = eng.mouse_diag()
    assert diag["raw_queue"] == RAW_QUEUE_LIMIT
    assert diag["raw_dropped"] == 1


def test_maybe_log_raw_drop_reports_once_then_throttles():
    eng = _bare_engine()
    eng._maybe_log_raw_drop(1)
    assert len(eng.logged) == 1
    assert str(RAW_QUEUE_LIMIT) in eng.logged[0]
    assert "丢弃 1 条" in eng.logged[0]

    eng._maybe_log_raw_drop(2)  # 5 秒内不再刷日志
    assert len(eng.logged) == 1


def test_maybe_log_raw_drop_reports_again_after_interval():
    eng = _bare_engine()
    eng._maybe_log_raw_drop(1)
    eng._raw_drop_log_at = time.perf_counter() - 6.0
    eng._maybe_log_raw_drop(2)
    assert len(eng.logged) == 2
    assert "丢弃 2 条" in eng.logged[1]


# ---------------- F20：键盘 LL 回调耗时 ----------------

def test_hook_timing_counts_calls_and_buckets():
    eng = _bare_engine()
    eng._note_hook_elapsed(0.0002)
    eng._note_hook_elapsed(0.008)
    eng._note_hook_elapsed(0.05)
    st = eng._hook_timing
    assert st["calls"] == 3
    assert abs(st["total"] - 0.0582) < 1e-9
    assert abs(st["max"] - 0.05) < 1e-9
    assert st["over_5ms"] == 2
    assert st["over_20ms"] == 1


def test_hook_timing_snapshot_shape_and_average():
    eng = _bare_engine()
    eng._note_hook_elapsed(0.002)
    eng._note_hook_elapsed(0.004)
    snap = eng.hook_timing()
    assert snap["calls"] == 2
    assert snap["avg_ms"] == 3.0
    assert snap["max_ms"] == 4.0
    assert snap["over_5ms"] == 0 and snap["over_20ms"] == 0


def test_hook_timing_empty_snapshot():
    eng = _bare_engine()
    assert eng.hook_timing() == {"calls": 0, "avg_ms": 0.0, "max_ms": 0.0,
                                 "over_5ms": 0, "over_20ms": 0}


def test_hook_proc_wrapper_records_and_passes_through_return():
    eng = _bare_engine()
    eng._hook_proc_inner = lambda nCode, wParam, lParam: 1
    assert eng._hook_proc(0, 0, 0) == 1
    assert eng._hook_timing["calls"] == 1


def test_hook_proc_wrapper_records_even_when_inner_raises():
    eng = _bare_engine()

    def boom(nCode, wParam, lParam):
        raise RuntimeError("inner-fail")

    eng._hook_proc_inner = boom
    try:
        eng._hook_proc(0, 0, 0)
    except RuntimeError as e:
        assert "inner-fail" in str(e)
    else:
        raise AssertionError("异常必须继续上抛，不能吞掉")
    assert eng._hook_timing["calls"] == 1


def test_hook_timing_is_thread_safe():
    eng = _bare_engine()

    def worker():
        for _ in range(200):
            eng._note_hook_elapsed(0.0001)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert eng._hook_timing["calls"] == 2000
    assert eng.hook_timing()["calls"] == 2000


# ---------------- 界面侧透出 ----------------

def test_safe_hook_timing_degrades_gracefully():
    from keysync.ui.app import App

    assert App._safe_hook_timing(object()) == {}

    class Broken:
        def hook_timing(self):
            raise RuntimeError("boom-timing")

    assert App._safe_hook_timing(Broken()) == {}

    class Ok:
        def hook_timing(self):
            return {"calls": 3, "avg_ms": 0.1, "max_ms": 0.2,
                    "over_5ms": 0, "over_20ms": 0}

    assert App._safe_hook_timing(Ok())["calls"] == 3
