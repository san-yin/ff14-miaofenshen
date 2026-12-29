# -*- coding: utf-8 -*-
"""F03+F04 窄测试：键鼠钩子健康单一事实源 + 鼠标钩子失败事件消费者。

全部用假 App / 假 Engine / 假 root，不创建 Tk 窗口、不安装真实钩子。
"""
import queue
from types import SimpleNamespace

from keysync.ui.app import App


class FakeRoot:
    def __init__(self):
        self.after_calls = 0

    def after(self, _ms, _fn=None):
        self.after_calls += 1


class FakeEngine:
    """只承载健康探测用到的两个句柄字段。"""

    def __init__(self):
        self._hhook = None
        self._mouse_hhook = None


def make_fake_app(**kw):
    engine = kw.pop("engine", None) or FakeEngine()
    app = SimpleNamespace(
        engine=engine,
        _hook_failed=False,
        _mouse_hook_failed=False,
        _unknown_ev_at={},
        events=queue.Queue(),
        root=FakeRoot(),
        logs=[],
        pill_refreshes=0,
    )
    for k, v in kw.items():
        setattr(app, k, v)
    app._append_log = app.logs.append
    app._refresh_pill = lambda: setattr(app, "pill_refreshes", app.pill_refreshes + 1)
    real_poll = App._poll_events
    app._poll_events = lambda: real_poll(app)
    return app


# ---------- F03：字段名拼写 ----------

def test_health_reads_mouse_hhook_handle():
    app = make_fake_app()
    app.engine._hhook = object()
    app.engine._mouse_hhook = object()
    h = App._hook_health(app)
    assert h["keyboard_handle"] is True
    assert h["mouse_handle"] is True


def test_health_ignores_nonexistent_mhook_attribute():
    """回归锁定：真实字段是 _mouse_hhook；仅有 _mouse_mhook 时必须判为无句柄。"""
    app = make_fake_app()
    app.engine._mouse_mhook = object()  # 历史拼写，不应被读取
    h = App._hook_health(app)
    assert h["mouse_handle"] is False


# ---------- F04：键鼠健康聚合 ----------

def test_health_aggregates_both_hooks():
    app = make_fake_app()
    assert App._hook_health(app)["ok"] is True

    app._mouse_hook_failed = True
    h = App._hook_health(app)
    assert h["ok"] is False
    assert h["mouse"] is False
    assert h["keyboard"] is True  # 鼠标侧失败不得污染键盘结论


def test_keyboard_failure_keeps_mouse_result():
    app = make_fake_app(_hook_failed=True)
    h = App._hook_health(app)
    assert h["ok"] is False
    assert h["keyboard"] is False
    assert h["mouse"] is True


# ---------- F04：事件消费者 ----------

def test_mouse_hook_failed_event_is_consumed():
    app = make_fake_app()
    app.events.put(("mouse_hook_failed",))
    app._poll_events()
    assert app._mouse_hook_failed is True
    assert app._hook_failed is False
    assert any("鼠标侧键钩子安装失败" in s for s in app.logs)
    assert app.pill_refreshes >= 1


def test_keyboard_hook_failed_event_unchanged():
    app = make_fake_app()
    app.events.put(("hook_failed",))
    app._poll_events()
    assert app._hook_failed is True
    assert app._mouse_hook_failed is False


def test_unknown_event_logged_once_per_kind():
    app = make_fake_app()
    app.events.put(("unknown_kind",))
    app.events.put(("unknown_kind",))
    app._poll_events()
    hits = [s for s in app.logs if "未处理的事件类型：unknown_kind" in s]
    assert len(hits) == 1

    app._poll_events()  # 仍在上一次记录后的节流窗口内
    app.events.put(("unknown_kind",))
    app._poll_events()
    hits = [s for s in app.logs if "未处理的事件类型：unknown_kind" in s]
    assert len(hits) == 1

    app.events.put(("another_kind",))
    app._poll_events()
    assert any("未处理的事件类型：another_kind" in s for s in app.logs)

