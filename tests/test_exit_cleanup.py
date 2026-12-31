# -*- coding: utf-8 -*-
"""F14 / F17 / F18 窄测试：退出路径复用统一关闭入口、引擎停止时显式结束录制态、
单实例 mutex 句柄归还、日志句柄 flush / close 收尾。

全部用假对象，不创建 Tk 窗口、不装钩子、不做注入。
覆盖：_on_close 走 _close_settings；
_close_settings 确实结束录制并销毁设置窗口；_close_settings 抛错时仍会 engine.stop()；
SyncEngine.stop() 清空 _capture_target / _capture_up_vk；
_close_mutex_handle 幂等且不关空句柄、main() 两个启动分支都归还 mutex；
_close_log_file 先停 faulthandler 再 flush / close、flush 失败仍 close；
_on_close 在引擎停止之后才收尾日志。
"""
import io
import os
import threading

from keysync import engine as engine_mod
from keysync.engine import SyncEngine
from keysync.ui import app as app_mod
from keysync.ui.app import App

VK_W = 0x57
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeEngineStop:
    def __init__(self):
        self.stopped = 0

    def stop(self):
        self.stopped += 1


class FakeRoot:
    def __init__(self):
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


class FakeCloseApp:
    """只提供 _on_close 需要的字段与入口，记录调用顺序。"""

    def __init__(self):
        self.order = []
        self.teleport_dialog = None
        self.settings_top = None
        self.settings_key_dialog = None
        self.engine = FakeEngineStop()
        self.root = FakeRoot()

    def _stop_api_if_needed(self):
        self.order.append("api")

    def _close_settings(self):
        self.order.append("close_settings")
        App._close_settings(self)


class FakePanel:
    def __init__(self):
        self.stops = 0

    def _stop_recording(self):
        self.stops += 1


class FakeTop:
    def __init__(self):
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


def _fake_stop_engine():
    eng = SyncEngine.__new__(SyncEngine)
    eng.lock = threading.RLock()
    eng._running = True
    eng.invite_accepter = None
    eng.duty_helper = None
    eng.perception_observer = None
    eng.auto_teleporter = None
    eng.calibrator = None
    eng.camera_calibrator = None
    eng._camera_hold = set()
    eng._teleport_hold = {}
    eng.set_enabled = lambda enabled: None
    eng._stop_raw_listener = lambda: None
    eng._stop_mouse_hook = lambda: None
    eng._hook_tid = None
    eng._hook_thread = None
    eng._sync_thread = None
    eng._watchdog_thread = None
    eng._capture_target = "toggle"
    eng._capture_up_vk = VK_W
    return eng


# ---------- 引擎停止 ----------

def test_engine_stop_clears_capture_state(monkeypatch):
    monkeypatch.setattr(engine_mod, "release_cursor_clip", lambda: None)
    monkeypatch.setattr(engine_mod, "diag_log", lambda *a, **k: None)
    monkeypatch.setattr(engine_mod, "winmm", None)
    eng = _fake_stop_engine()
    eng.stop()
    assert eng._capture_target is None
    assert eng._capture_up_vk is None
    assert eng._running is False


# ---------- 退出路径 ----------

def test_on_close_reuses_close_settings(monkeypatch):
    monkeypatch.setattr(app_mod, "release_cursor_clip", lambda: None)
    app = FakeCloseApp()
    panel, top = FakePanel(), FakeTop()
    app.settings_key_dialog = panel
    app.settings_top = top

    App._on_close(app)

    assert app.order == ["api", "close_settings"]  # 先停接口，再统一关闭设置
    assert panel.stops == 1  # 录制态被显式结束
    assert top.destroyed is True
    assert app.settings_key_dialog is None and app.settings_top is None
    assert app.engine.stopped == 1
    assert app.root.destroyed is True


def test_on_close_stops_engine_even_if_close_settings_raises(monkeypatch):
    monkeypatch.setattr(app_mod, "release_cursor_clip", lambda: None)

    class BoomApp(FakeCloseApp):
        def _close_settings(self):
            raise RuntimeError("boom")

    app = BoomApp()
    App._on_close(app)

    assert app.engine.stopped == 1  # 关闭设置失败也必须归还注入
    assert app.root.destroyed is True


# ---------- F17：单实例 mutex 句柄 ----------

class FakeKernel32:
    def __init__(self):
        self.closed = []

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1


def test_close_mutex_handle_closes_once(monkeypatch):
    fake = FakeKernel32()
    monkeypatch.setattr(app_mod, "kernel32", fake)
    monkeypatch.setattr(app_mod, "_mutex_handle", 0x1234)

    app_mod._close_mutex_handle()
    app_mod._close_mutex_handle()

    assert fake.closed == [0x1234]  # 重复调用不得二次 CloseHandle
    assert app_mod._mutex_handle is None


def test_close_mutex_handle_ignores_null_handle(monkeypatch):
    fake = FakeKernel32()
    monkeypatch.setattr(app_mod, "kernel32", fake)
    monkeypatch.setattr(app_mod, "_mutex_handle", 0)

    app_mod._close_mutex_handle()

    assert fake.closed == []
    assert app_mod._mutex_handle is None


def test_main_closes_mutex_in_both_start_branches():
    """静态守卫：重复启动分支（finally）与正常退出分支（mainloop 后 finally）都要归还 mutex。"""
    src = io.open(os.path.join(ROOT, "keysync", "ui", "app.py"), encoding="utf-8").read()
    body = src[src.index("def main():"):]
    assert body.count("_close_mutex_handle()") == 2


# ---------- F18：日志句柄收尾 ----------

class FakeLogFile:
    def __init__(self, calls, fail_flush=False):
        self.calls = calls
        self.fail_flush = fail_flush

    def flush(self):
        self.calls.append("flush")
        if self.fail_flush:
            raise OSError("flush-fail")

    def close(self):
        self.calls.append("close")


def _patch_faulthandler(monkeypatch, calls):
    monkeypatch.setattr(app_mod.faulthandler, "disable", lambda: calls.append("disable"))


def test_close_log_file_disables_faulthandler_before_flush_and_close(monkeypatch):
    calls = []
    monkeypatch.setattr(app_mod, "_log_fp", FakeLogFile(calls))
    _patch_faulthandler(monkeypatch, calls)

    app_mod._close_log_file()

    assert calls == ["disable", "flush", "close"]  # 先停 faulthandler 再写盘收尾
    assert app_mod._log_fp is None

    app_mod._close_log_file()  # 幂等：不再碰已关闭的句柄
    assert calls == ["disable", "flush", "close"]


def test_close_log_file_still_closes_when_flush_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(app_mod, "_log_fp", FakeLogFile(calls, fail_flush=True))
    _patch_faulthandler(monkeypatch, calls)

    app_mod._close_log_file()

    assert calls == ["disable", "flush", "close"]
    assert app_mod._log_fp is None


def test_on_close_flushes_log_after_engine_stop(monkeypatch):
    monkeypatch.setattr(app_mod, "release_cursor_clip", lambda: None)
    monkeypatch.setattr(app_mod, "_close_log_file", lambda: app.order.append("close_log"))
    app = FakeCloseApp()
    app.engine.stop = lambda: app.order.append("stop_engine")

    App._on_close(app)

    assert app.order == ["api", "close_settings", "stop_engine", "close_log"]
    assert app.root.destroyed is True
