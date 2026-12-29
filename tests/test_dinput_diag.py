# -*- coding: utf-8 -*-
"""F21：DirectInput vtable 发现失败的状态聚合诊断（只读，不改变同步行为）。"""
import threading
import time

from keysync.engine import SyncEngine
from keysync.ui.app import App


def _bare():
    eng = SyncEngine.__new__(SyncEngine)
    eng.lock = threading.RLock()
    eng._dinput_state = "unknown"
    eng._dinput_fails = 0
    eng._dinput_last_error = ""
    eng._dinput_retry_at = 0.0
    eng._dinput_retry_delay = 15.0
    eng._dinput_unavailable_after = 3
    logs = []
    eng.log = logs.append
    return eng, logs


def test_first_failure_is_transient_with_backoff():
    eng, logs = _bare()
    eng._note_dinput_failure(RuntimeError("DirectInput8Create 失败 0x80070005"), time.perf_counter())
    diag = eng.native_mouse_diag()
    assert diag["state"] == "error" and diag["fails"] == 1
    assert "0x80070005" in diag["last_error"]
    assert 0 < diag["retry_in"] <= 15
    assert len(logs) == 1 and "原生鼠标同步初始化失败" in logs[0]
    assert "其他功能不受影响" in logs[0]


def test_persistent_failure_becomes_unavailable_and_stops_spamming():
    eng, logs = _bare()
    for _ in range(2):
        eng._note_dinput_failure(RuntimeError("CreateDevice 失败 0x8007000E"), time.perf_counter())
    assert eng.native_mouse_diag()["state"] == "error"
    eng._note_dinput_failure(RuntimeError("CreateDevice 失败 0x8007000E"), time.perf_counter())
    diag = eng.native_mouse_diag()
    assert diag["state"] == "unavailable" and diag["fails"] == 3
    assert len(logs) == 2 and "原生鼠标同步暂不可用" in logs[1]
    # 继续失败不再新增提示
    eng._note_dinput_failure(RuntimeError("CreateDevice 失败 0x8007000E"), time.perf_counter())
    assert len(logs) == 2 and eng.native_mouse_diag()["fails"] == 4


def test_recovery_resets_state_and_notifies_once():
    eng, logs = _bare()
    eng._note_dinput_failure(RuntimeError("DirectInput8Create 失败 0x80070005"), time.perf_counter())
    eng._note_dinput_ok()
    diag = eng.native_mouse_diag()
    assert diag["state"] == "ok" and diag["fails"] == 0
    assert diag["last_error"] == "" and diag["retry_in"] == 0.0
    assert len(logs) == 2 and "已恢复" in logs[1]
    eng._note_dinput_ok()
    assert len(logs) == 2


def test_status_helper_is_fault_tolerant():
    eng, _logs = _bare()
    assert App._safe_native_mouse(eng)["state"] == "unknown"
    assert App._safe_native_mouse(object()) == {}

    class Boom:
        def native_mouse_diag(self):
            raise RuntimeError("崩了")

    assert App._safe_native_mouse(Boom()) == {}
