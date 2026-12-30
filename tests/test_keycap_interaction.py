# -*- coding: utf-8 -*-
"""v2.8.2 K01/K02/K03/K05 窄测试：键帽直录/右键清除、基础页冲突覆盖框、
共用状态行默认文案与反馈回落、拒绝提示写主界面日志。

全部用假面板 / 假引擎 / 假控件，不创建 Tk 窗口、不触发真实钩子与注入。
真实方法直接绑定到假对象上调用（与 test_hotkey_validation 同一风格）。
"""
import pytest

from keysync.common import VK_BACK, VK_DELETE, VK_F10, VK_G, VK_SPACE, format_binding
from keysync.config import default_ground_slot
from keysync.ui import dialogs as dialogs_module
from keysync.ui.dialogs import KeySettingsDialog

VK_W, VK_A, VK_S, VK_D = 0x57, 0x41, 0x53, 0x44


def make_draft():
    return {
        "toggle": [0, 0x77], "follow": [0, 0], "park": [0, VK_G],
        "macro": [0, 0x7B], "teleport_toggle": [0, VK_F10], "teleport": [2, 0x5A],
        "leave_menu": [0, 0x55],
        "wl": [(0, 0)] * 5,
        "move": [VK_W, VK_S, VK_A, VK_D],
        "ground": [default_ground_slot() for _ in range(8)],
    }


class FakeStatusLbl:
    def __init__(self):
        self.text = ""
        self.fg = None

    def configure(self, **kw):
        if "text" in kw:
            self.text = kw["text"]
        if "fg" in kw:
            self.fg = kw["fg"]


class FakeTop:
    def __init__(self):
        self.timers = {}
        self.cancelled = []
        self._next = 1

    def after(self, ms, fn):
        tid = self._next
        self._next += 1
        self.timers[tid] = (ms, fn)
        return tid

    def after_cancel(self, tid):
        self.cancelled.append(tid)
        self.timers.pop(tid, None)

    def winfo_exists(self):
        return True


class FakeApp:
    def __init__(self):
        self.logs = []

    def _append_log(self, text):
        self.logs.append(text)


class FakeEngine:
    def __init__(self):
        self.begun = []
        self.cancel_count = 0

    def begin_hotkey_capture(self, target):
        self.begun.append(target)

    def cancel_hotkey_capture(self):
        self.cancel_count += 1


class Panel:
    """假键位面板：只保留被测方法需要的字段，真实方法从 KeySettingsDialog 绑定。"""

    HOTKEYS = KeySettingsDialog.HOTKEYS
    STATUS_IDLE_DEFAULT = KeySettingsDialog.STATUS_IDLE_DEFAULT
    STATUS_RECORDING = KeySettingsDialog.STATUS_RECORDING
    STATUS_FEEDBACK_MS = KeySettingsDialog.STATUS_FEEDBACK_MS

    _binding_issues = KeySettingsDialog._binding_issues
    _check_hotkey_conflict = KeySettingsDialog._check_hotkey_conflict
    _check_wl_conflict = KeySettingsDialog._check_wl_conflict
    _check_move_conflict = KeySettingsDialog._check_move_conflict
    _check_ground_conflict = KeySettingsDialog._check_ground_conflict
    _other_bindings = KeySettingsDialog._other_bindings
    _name = KeySettingsDialog._name
    handle_capture = KeySettingsDialog.handle_capture
    _begin_record = KeySettingsDialog._begin_record
    _on_clear_request = KeySettingsDialog._on_clear_request
    _reject_capture = KeySettingsDialog._reject_capture
    _clear_binding = KeySettingsDialog._clear_binding
    _clear_slot = KeySettingsDialog._clear_slot
    _clear_move = KeySettingsDialog._clear_move
    _stop_recording = KeySettingsDialog._stop_recording
    _status_default = KeySettingsDialog._status_default
    _cancel_status_timer = KeySettingsDialog._cancel_status_timer
    _set_status = KeySettingsDialog._set_status
    _status_revert = KeySettingsDialog._status_revert

    def __init__(self, active_tab="basic"):
        self.app = FakeApp()
        self.engine = FakeEngine()
        self.top = FakeTop()
        self.status_lbl = FakeStatusLbl()
        self.recording_target = None
        self._status_timer = None
        self._closed = False
        self.active_tab = active_tab
        self.draft = make_draft()
        self.refreshed = 0

    def _refresh(self):
        self.refreshed += 1

    def capture(self, target, mods, vk):
        self.recording_target = target
        self.handle_capture(("hotkey_captured", target, mods, vk))


@pytest.fixture
def no_dialog(monkeypatch):
    """覆盖框不该出现时：一旦调用直接失败。"""
    def _fail(*_a, **_k):
        raise AssertionError("不应弹出冲突覆盖框")
    monkeypatch.setattr(dialogs_module, "ask_confirm", _fail)


@pytest.fixture
def dialog_result(monkeypatch):
    calls = []

    def _set(result):
        def _ask(parent, title, message, **kw):
            calls.append((parent, title, message, kw))
            return result
        monkeypatch.setattr(dialogs_module, "ask_confirm", _ask)
        return calls
    return _set


# ---------- K01 基础页冲突覆盖框 ----------

def test_basic_internal_conflict_ok_overwrites_both_drafts(dialog_result):
    calls = dialog_result(True)
    p = Panel()
    p.capture("follow", 0, VK_G)  # G 原被定点留守占用
    assert p.draft["follow"] == [0, VK_G]
    assert p.draft["park"] == [0, 0]
    assert len(calls) == 1
    _parent, title, body, kw = calls[0]
    assert title == "键位冲突"
    assert "当前键位已设为其他功能" in body and "定点留守" in body
    assert kw.get("yes_text") == "确定" and kw.get("no_text") == "取消"
    assert any("键位覆盖" in s and "定点留守" in s for s in p.app.logs)
    assert "已录制为" in p.status_lbl.text


def test_basic_internal_conflict_cancel_changes_nothing(dialog_result):
    dialog_result(False)
    p = Panel()
    before = {k: list(v) for k, v in p.draft.items() if isinstance(v, list)}
    p.capture("follow", 0, VK_G)
    for k, v in before.items():
        assert p.draft[k] == v
    assert any("键位覆盖已取消" in s for s in p.app.logs)
    assert "已取消更改" in p.status_lbl.text


def test_cross_tab_move_conflict_rejects_without_dialog(no_dialog):
    p = Panel()
    p.capture("park", 0, VK_W)  # W 是移动键
    assert p.draft["park"] == [0, VK_G]
    assert "移动键" in p.status_lbl.text
    assert len(p.app.logs) == 1 and "键位录制拒绝" in p.app.logs[0]


def test_cross_tab_whitelist_conflict_rejects_without_dialog(no_dialog):
    p = Panel()
    p.draft["wl"][0] = (0, 0x7A)
    p.capture("park", 0, 0x7A)
    assert p.draft["park"] == [0, VK_G]
    assert "放行" in p.status_lbl.text
    assert any("键位录制拒绝" in s for s in p.app.logs)


def test_space_fixed_rule_rejects_without_dialog(no_dialog):
    p = Panel()
    p.capture("park", 0, VK_SPACE)
    assert p.draft["park"] == [0, VK_G]
    assert "空格" in p.status_lbl.text


def test_free_key_assigns_without_dialog(no_dialog):
    p = Panel()
    p.capture("park", 0, 0x78)
    assert p.draft["park"] == [0, 0x78]
    assert p.app.logs == []
    assert "已录制为" in p.status_lbl.text


def test_mods_are_normalized_before_assign(no_dialog):
    p = Panel()
    p.capture("park", 1 | 8, 0x78)  # 多余修饰位应被 &7 归一
    assert p.draft["park"] == [1, 0x78]


def test_mods_normalized_conflict_scan(dialog_result):
    dialog_result(True)
    p = Panel()
    p.draft["follow"] = [1, 0x47]  # Ctrl+G 已占用
    p.capture("park", 1 | 8, 0x47)
    assert p.draft["park"] == [1, 0x47]
    assert p.draft["follow"] == [0, 0]


# ---------- K01/K02 右键清除三态 ----------

def test_right_click_bound_basic_clears_draft():
    p = Panel()
    p._on_clear_request("park")
    assert p.draft["park"] == [0, 0]
    assert "已清除" in p.status_lbl.text


def test_right_click_unbound_basic_is_noop():
    p = Panel()
    p._on_clear_request("follow")
    assert p.draft["follow"] == [0, 0]
    assert p.status_lbl.text == ""
    assert p.app.logs == []


def test_right_click_during_own_recording_cancels_without_clearing():
    p = Panel()
    p.recording_target = "park"
    p._on_clear_request("park")
    assert p.recording_target is None
    assert p.engine.cancel_count == 1
    assert p.draft["park"] == [0, VK_G]  # 旧键位不被误清
    assert "已取消录制" in p.status_lbl.text


def test_right_click_while_other_target_recording_is_ignored():
    p = Panel()
    p.recording_target = "follow"
    p._on_clear_request("park")
    assert p.recording_target == "follow"
    assert p.draft["park"] == [0, VK_G]
    assert p.engine.cancel_count == 0


def test_right_click_wl_slot_clears():
    p = Panel()
    p.draft["wl"][1] = (0, 0x7A)
    p._on_clear_request("wl1")
    assert p.draft["wl"][1] == (0, 0)
    assert "已清空" in p.status_lbl.text


def test_right_click_move_slot_clears():
    p = Panel()
    p._on_clear_request("mv0")
    assert p.draft["move"][0] == 0
    assert "已清空" in p.status_lbl.text


def test_right_click_unbound_wl_slot_is_noop():
    p = Panel()
    p._on_clear_request("wl0")
    assert p.draft["wl"][0] == (0, 0)
    assert p.status_lbl.text == ""


def test_recording_cancel_event_keeps_draft():
    p = Panel()
    p.recording_target = "park"
    p.handle_capture(("hotkey_cancel", "park"))
    assert p.recording_target is None
    assert p.draft["park"] == [0, VK_G]
    assert "已取消录制" in p.status_lbl.text


# ---------- K03 状态行 ----------

def test_idle_default_shared_by_three_tabs():
    for tab in ("basic", "whitelist", "move"):
        p = Panel(active_tab=tab)
        assert p._status_default() == KeySettingsDialog.STATUS_IDLE_DEFAULT
    assert Panel(active_tab="ground")._status_default() == ""


def test_feedback_schedules_revert_and_new_feedback_cancels_old():
    p = Panel()
    p._set_status("第一条反馈")
    assert len(p.top.timers) == 1
    tid = next(iter(p.top.timers))
    assert p.top.timers[tid][0] == KeySettingsDialog.STATUS_FEEDBACK_MS
    p._set_status("第二条反馈")
    assert tid in p.top.cancelled
    assert len(p.top.timers) == 1


def test_revert_returns_to_idle_default():
    p = Panel()
    p._set_status("已录制为：X（尚未保存）")
    tid, (_ms, fn) = next(iter(p.top.timers.items()))
    p.top.timers.pop(tid)  # 模拟定时器到期触发（真实 Tk 触发后即出队）
    fn()
    assert p.status_lbl.text == KeySettingsDialog.STATUS_IDLE_DEFAULT
    assert p.top.timers == {}


def test_recording_prompt_is_persistent():
    p = Panel()
    p._begin_record("park")
    assert p.engine.begun == ["park"]
    assert p.status_lbl.text == KeySettingsDialog.STATUS_RECORDING
    assert p.top.timers == {}


def test_revert_during_recording_restores_recording_prompt():
    p = Panel()
    p.recording_target = "wl0"
    p._status_revert()
    assert p.status_lbl.text == KeySettingsDialog.STATUS_RECORDING


def test_success_feedback_is_transient():
    p = Panel()
    p.capture("park", 0, 0x78)
    assert len(p.top.timers) == 1


def test_empty_status_does_not_schedule():
    p = Panel(active_tab="ground")
    p._set_status("", transient=False)
    assert p.top.timers == {}


# ---------- K05 拒绝提示写主日志 ----------

def test_wl_conflict_rejection_logs_once():
    p = Panel()
    p.draft["wl"][1] = (0, 0x7A)
    p.capture("wl0", 0, 0x7A)
    assert p.draft["wl"][0] == (0, 0)
    assert len(p.app.logs) == 1
    assert "键位录制拒绝" in p.app.logs[0] and "槽位 2" in p.app.logs[0]


def test_move_conflict_rejection_logs_once():
    p = Panel()
    p.capture("mv0", 0, VK_S)  # S 已在移动键槽位 2
    assert p.draft["move"][0] == VK_W
    assert len(p.app.logs) == 1 and "键位录制拒绝" in p.app.logs[0]


def test_ground_conflict_rejection_logs_once():
    p = Panel()
    p.draft["ground"][2]["mods"], p.draft["ground"][2]["vk"] = 0, 0x7C
    p.capture("gm0", 0, 0x7C)
    assert p.draft["ground"][0]["vk"] == 0
    assert len(p.app.logs) == 1 and "键位录制拒绝" in p.app.logs[0]


def test_successful_record_writes_no_rejection_log():
    p = Panel()
    p.capture("wl0", 0, 0x7A)
    assert p.draft["wl"][0] == (0, 0x7A)
    assert p.app.logs == []


def test_delete_backspace_clear_path_in_recording_unchanged():
    """引擎把无修饰 Delete/Backspace 上报为 (0,0)：放行/移动/场地宏仍走清空。"""
    p = Panel()
    p.draft["wl"][0] = (0, 0x7A)
    p.capture("wl0", 0, 0)
    assert p.draft["wl"][0] == (0, 0)
    p.draft["move"][0] = VK_W
    p.capture("mv0", 0, 0)
    assert p.draft["move"][0] == 0
    p.draft["ground"][0]["mods"], p.draft["ground"][0]["vk"] = 0, VK_DELETE
    p.capture("gm0", 0, VK_BACK)
    assert p.draft["ground"][0]["vk"] == 0


# ---------- K01/K02 取消录制后外观恢复（真机发现：右键取消后键帽停在录制态） ----------

class FakeCap:
    def __init__(self):
        self.kw = {}

    def configure(self, **kw):
        self.kw.update(kw)


class FakeBtn:
    def __init__(self):
        self.kw = {}
        self._ui_base_kind = "secondary"

    def cget(self, name):
        if name == "state":
            return "normal"
        if name == "highlightthickness":
            return 1
        return self.kw.get(name)

    def configure(self, **kw):
        self.kw.update(kw)


class VisualPanel(Panel):
    """绑定真实 _refresh，用假控件断言键帽/槽位外观。"""

    _refresh = KeySettingsDialog._refresh

    def __init__(self):
        super().__init__()
        self.value_labels = {k: FakeCap() for k, _t, _s in self.HOTKEYS}
        self.wl_buttons = {i: FakeBtn() for i in range(5)}
        self.move_buttons = {i: FakeBtn() for i in range(4)}
        self.ground_buttons = {i: FakeBtn() for i in range(8)}


def test_rightclick_cancel_restores_keycap_visual():
    p = VisualPanel()
    p._begin_record("toggle")
    cap = p.value_labels["toggle"]
    assert cap.kw["text"] == "请按快捷键…"
    assert cap.kw["bg"] == dialogs_module.UI_PRIMARY_SOFT
    p._on_clear_request("toggle")
    assert p.recording_target is None
    assert cap.kw["text"] == format_binding(0, 0x77)
    assert cap.kw["bg"] == dialogs_module.UI_INPUT_BG
    assert cap.kw["fg"] == dialogs_module.UI_TEXT


def test_esc_fallback_cancel_restores_keycap_visual():
    p = VisualPanel()
    p._begin_record("park")
    KeySettingsDialog._on_esc(p)  # 录制分支：只取消录制，不关窗
    assert p.recording_target is None
    cap = p.value_labels["park"]
    assert cap.kw["text"] == format_binding(0, VK_G)
    assert cap.kw["bg"] == dialogs_module.UI_INPUT_BG


def test_rightclick_cancel_restores_slot_visual():
    p = VisualPanel()
    p._begin_record("wl0")
    b = p.wl_buttons[0]
    assert b.kw["text"] == "请按按键…"
    p._on_clear_request("wl0")
    assert b.kw["text"] == "未设置"
    p._begin_record("mv1")
    b2 = p.move_buttons[1]
    assert b2.kw["text"] == "请按按键…"
    p._on_clear_request("mv1")
    assert b2.kw["text"] == "S"
