# -*- coding: utf-8 -*-
"""F01 窄测试：录制事件路由 + 内嵌/独立取消语义。

全部用假面板 / 假引擎 / 假控件，不创建 Tk 窗口、不触发真实钩子与注入。
覆盖：captured/cancel 投递给当前活动面板；内嵌取消必停录制并刷新；独立取消销毁窗口；
取消按钮在录制中仍可被键盘激活。
"""
from keysync.ui.app import App
from keysync.ui.dialogs import KeySettingsDialog
from keysync.ui.widgets import _ui_button_can_invoke


class FakePanel:
    """假键位面板：只记录收到的录制事件。"""

    def __init__(self):
        self.events = []

    def handle_capture(self, ev):
        self.events.append(ev)


class FakeApp:
    """假 App：只提供路由所需的字段与日志入口。"""

    def __init__(self, key_dialog=None, settings_key_dialog=None):
        self.key_dialog = key_dialog
        self.settings_key_dialog = settings_key_dialog
        self.logs = []
        self.closed_settings = 0

    def _append_log(self, text):
        self.logs.append(text)

    def _close_settings(self):
        self.closed_settings += 1
        self.settings_key_dialog = None
        self.key_dialog = None


class FakeEngine:
    def __init__(self):
        self.cancel_count = 0

    def cancel_hotkey_capture(self):
        self.cancel_count += 1


class FakeTop:
    def __init__(self):
        self.destroyed = False
        self.released = False

    def grab_release(self):
        self.released = True

    def destroy(self):
        self.destroyed = True


class FakeButton:
    """够用的假按钮：满足 make_focusable 与激活守卫的最小调用面。"""

    def __init__(self):
        self._opts = {"bg": "#ffffff", "state": "normal"}
        self._ui_style = None
        self._ui_activate_guard = None
        self.invoked = 0

    def cget(self, key):
        if key in self._opts:
            return self._opts[key]
        raise KeyError(key)

    def configure(self, **kw):
        self._opts.update(kw)

    def bind(self, *_a, **_k):
        return None

    def invoke(self):
        self.invoked += 1


class FakeKeyDialog:
    """复用 KeySettingsDialog 的取消/关闭真实逻辑，其余用假对象记录调用。"""

    _stop_recording = KeySettingsDialog._stop_recording
    _on_cancel = KeySettingsDialog._on_cancel
    _close = KeySettingsDialog._close
    _focus_btn = KeySettingsDialog._focus_btn

    def __init__(self, embedded):
        self._embedded = embedded
        self._closed = False
        self.recording_target = "toggle"
        self.engine = FakeEngine()
        self.top = FakeTop()
        self.status = []
        self.refreshed = 0
        self.app = FakeApp(settings_key_dialog=self) if embedded else FakeApp(key_dialog=self)

    def _refresh(self):
        self.refreshed += 1

    def _set_status(self, text, color=None):
        self.status.append(text)


# ---------- 事件路由 ----------

def test_route_prefers_embedded_panel():
    embedded, standalone = FakePanel(), FakePanel()
    app = FakeApp(key_dialog=standalone, settings_key_dialog=embedded)
    App._route_hotkey_event(app, ("hotkey_captured", "toggle", 0, 0x77))
    App._route_hotkey_event(app, ("hotkey_cancel", "toggle"))
    assert embedded.events == [("hotkey_captured", "toggle", 0, 0x77), ("hotkey_cancel", "toggle")]
    assert standalone.events == []


def test_route_falls_back_to_standalone_dialog():
    standalone = FakePanel()
    app = FakeApp(key_dialog=standalone, settings_key_dialog=None)
    App._route_hotkey_event(app, ("hotkey_captured", "toggle", 0, 0x77))
    assert standalone.events == [("hotkey_captured", "toggle", 0, 0x77)]


def test_route_without_any_panel_is_noop():
    app = FakeApp()
    App._route_hotkey_event(app, ("hotkey_captured", "toggle", 0, 0x77))
    assert app.logs == []


def test_route_logs_handler_exception():
    class BoomPanel:
        def handle_capture(self, ev):
            raise RuntimeError("boom")

    app = FakeApp(settings_key_dialog=BoomPanel())
    App._route_hotkey_event(app, ("hotkey_captured", "toggle", 0, 0x77))
    assert app.logs and "键位录制处理异常" in app.logs[0]


# ---------- 取消语义 ----------

def test_embedded_cancel_stops_capture_and_closes_settings():
    dlg = FakeKeyDialog(embedded=True)
    dlg._on_cancel()
    assert dlg.recording_target is None
    assert dlg.engine.cancel_count == 1
    assert dlg.app.closed_settings == 1  # 内嵌取消 = 关闭整个设置窗口，未保存修改随草稿丢弃
    assert dlg.app.settings_key_dialog is None


def test_standalone_cancel_closes_dialog():
    dlg = FakeKeyDialog(embedded=False)
    dlg._on_cancel()
    assert dlg.recording_target is None
    assert dlg.engine.cancel_count == 1
    assert dlg._closed is True
    assert dlg.app.key_dialog is None
    assert dlg.top.destroyed is True


def test_embedded_cancel_without_recording_still_closes_settings():
    dlg = FakeKeyDialog(embedded=True)
    dlg.recording_target = None
    dlg._on_cancel()
    assert dlg.engine.cancel_count == 0
    assert dlg.app.closed_settings == 1


def test_events_after_cancel_find_no_active_panel():
    """取消关闭设置窗口后，settings_key_dialog 已清空：迟到事件不派发、不抛异常。"""
    dlg = FakeKeyDialog(embedded=True)
    app = dlg.app
    dlg._on_cancel()
    App._route_hotkey_event(app, ("hotkey_captured", "toggle", 0, 0x77))
    assert app.logs == []


# ---------- 取消按钮守卫 ----------

def test_cancel_button_stays_activatable_while_recording():
    dlg = FakeKeyDialog(embedded=True)  # recording_target 非空，模拟录制中
    cancel_btn = FakeButton()
    dlg._focus_btn(cancel_btn, always_active=True)
    assert _ui_button_can_invoke(cancel_btn) is True


def test_other_buttons_stay_blocked_while_recording():
    dlg = FakeKeyDialog(embedded=True)
    save_btn = FakeButton()
    dlg._focus_btn(save_btn)
    assert _ui_button_can_invoke(save_btn) is False
