# -*- coding: utf-8 -*-
"""F02 + F07 窄测试：跨线程共享容器的一致性。

F02：日志 records/seq 由 Tk 线程写、HTTP 线程读，必须同锁快照。
F07：engine._clients 的增删与 API 读取必须同锁，注入/恢复等慢调用留在锁外。
"""
import gc
import threading
from types import SimpleNamespace

from keysync.engine import SyncEngine
from keysync.ui.app import App, _throttle_automatic_gc


class FakeLogHost:
    """只借用 App 的日志相关方法，不创建 Tk 窗口。"""

    _append_log = App._append_log
    _log_snapshot = App._log_snapshot
    _clear_logs = App._clear_logs

    def __init__(self):
        self._log_records = []
        self._log_seq = 0
        self._log_lock = threading.Lock()
        self._last_log_norm = None
        self._last_log_ts = 0.0
        self.rendered = 0

    def _render_logs(self):
        self.rendered += 1

    @staticmethod
    def _classify_log(text):
        return "error" if "失败" in text else "info"


def test_snapshot_is_isolated_copy():
    host = FakeLogHost()
    host._append_log("跟随模式已开启")
    seq, records = host._log_snapshot()
    records[0]["text"] = "被篡改"
    assert host._log_snapshot()[0] == seq
    assert host._log_snapshot()[1][0]["text"] == "跟随模式已开启"


def test_seq_and_records_monotonic_under_concurrency():
    host = FakeLogHost()
    errors = []

    def writer(tag):
        try:
            for i in range(200):
                host._append_log("事件%s-%d" % (tag, i))
        except Exception as e:  # pragma: no cover - 失败即测试失败
            errors.append(e)

    def reader():
        try:
            last = 0
            for _ in range(400):
                seq, records = host._log_snapshot()
                assert seq >= last
                last = seq
                assert len(records) <= 300
                for rec in records:
                    assert rec["seq"] <= seq
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(t,)) for t in ("A", "B")]
    threads += [threading.Thread(target=reader) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    seq, records = host._log_snapshot()
    assert seq >= 300  # 合并只影响同级 warn，info 每条独立
    assert [r["seq"] for r in records] == sorted(r["seq"] for r in records)
    assert len({r["seq"] for r in records}) == len(records)


def test_clear_logs_resets_under_lock():
    host = FakeLogHost()
    host._append_log("普通日志")
    host._clear_logs()
    seq, records = host._log_snapshot()
    assert records == []
    # 清空不重置自增序号，避免订阅端把旧 seq 当成新事件
    assert seq == 1


class RecordingLock:
    def __init__(self):
        self.entries = 0
        self._lock = threading.RLock()

    def __enter__(self):
        self.entries += 1
        return self._lock.__enter__()

    def __exit__(self, *exc):
        return self._lock.__exit__(*exc)


def _bare_engine():
    eng = SyncEngine.__new__(SyncEngine)
    eng._clients = {}
    eng._clients_lock = RecordingLock()
    eng._inject_fail_until = {}
    eng._inject_delay_until = {}
    eng._fg_rbutton_down = True
    eng.verbose = False
    eng.log = lambda msg: None
    return eng


def test_remove_client_takes_lock_and_is_idempotent():
    eng = _bare_engine()
    before = eng._clients_lock.entries
    assert eng._remove_client(0x1234) is None
    assert eng._clients_lock.entries > before


def test_restore_all_clients_takes_lock_and_clears():
    eng = _bare_engine()
    released = []
    eng._clients[0xAA] = SimpleNamespace(hwnd=0xAA, pid=1, rbutton_sent=False,
                                         restore=lambda: released.append(0xAA))
    eng._inject_fail_until[0xAA] = 1.0
    before = eng._clients_lock.entries
    eng._restore_all_clients()
    assert eng._clients_lock.entries > before
    assert eng._clients == {}
    assert released == [0xAA]
    assert eng._fg_rbutton_down is False
    assert eng._inject_fail_until == {}


def test_client_snapshot_safe_while_writer_mutates():
    eng = _bare_engine()
    errors = []

    def writer():
        try:
            for i in range(500):
                with eng._clients_lock:
                    eng._clients[i] = SimpleNamespace(hwnd=i, pid=i)
                with eng._clients_lock:
                    eng._clients.pop(i, None)
        except Exception as e:  # pragma: no cover
            errors.append(e)

    def reader():
        try:
            for _ in range(500):
                with eng._clients_lock:
                    list(eng._clients.values())
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors


def test_automatic_gc_disabled_so_tk_objects_die_on_main_thread():
    """自动循环 GC 必须关闭：tkinter 变量析构只能在 Tk 主线程，否则会与引擎锁互等死锁。"""
    was_enabled = gc.isenabled()
    try:
        gc.enable()
        _throttle_automatic_gc()
        assert gc.isenabled() is False
    finally:
        if was_enabled:
            gc.enable()
        else:
            gc.disable()
