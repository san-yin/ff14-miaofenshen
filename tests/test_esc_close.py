# -*- coding: utf-8 -*-
"""v2.8.2 K04 窄测试：Esc 关闭链 + 草稿脏判定 + 主窗口退出确认。

全部用假 app / 假面板 / 假控件，不创建 Tk 窗口、不触发真实钩子与注入。
"""
from types import SimpleNamespace

import pytest

from keysync.common import VK_F10, VK_G
from keysync.config import sanitize_teleport_profiles
from keysync.ui import app as app_module
from keysync.ui import dialogs as dialogs_module
from keysync.ui.app import App
from keysync.ui.dialogs import KeySettingsDialog, TeleportSettingsDialog

VK_W, VK_A, VK_S, VK_D = 0x57, 0x41, 0x53, 0x44


class Var:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


class FakeEngine:
    def __init__(self):
        self.cancel_count = 0

    def cancel_hotkey_capture(self):
        self.cancel_count += 1


class FakeKeyApp:
    def __init__(self):
        self.hotkey_mods, self.hotkey_vk = 0, 0x77
        self.follow_hotkey_mods, self.follow_hotkey_vk = 0, 0
        self.park_hotkey_mods, self.park_hotkey_vk = 0, VK_G
        self.follow_macro_mods, self.follow_macro_vk = 0, 0x7B
        self.teleport_toggle_hotkey_mods, self.teleport_toggle_hotkey_vk = 0, VK_F10
        self.teleport_mods, self.teleport_vk = 2, 0x5A
        self.follow_whitelist = []
        self.move_keys = [VK_W, VK_S, VK_A, VK_D]
        self.ground_macros = []


class KeyPanel:
    _draft_baseline = KeySettingsDialog._draft_baseline
    _draft_dirty = KeySettingsDialog._draft_dirty
    _on_esc = KeySettingsDialog._on_esc
    _sync_ground_draft_from_vars = KeySettingsDialog._sync_ground_draft_from_vars
    _pad_wl = staticmethod(KeySettingsDialog._pad_wl)
    _pad_move = staticmethod(KeySettingsDialog._pad_move)
    _pad_ground = staticmethod(KeySettingsDialog._pad_ground)
    _stop_recording = KeySettingsDialog._stop_recording

    def __init__(self):
        self.app = FakeKeyApp()
        self.engine = FakeEngine()
        self.top = object()
        self.recording_target = None
        self.draft = self._draft_baseline()
        self.ground_label_vars = [Var(s.get("label", "")) for s in self.draft["ground"]]
        self.ground_ph_vars = [Var("<%s>" % s.get("placeholder", "t")) for s in self.draft["ground"]]
        self.ground_pt_vars = [Var(bool(s.get("passthrough", True))) for s in self.draft["ground"]]
        self.cancelled = 0
        self.status = []
        self.refreshed = 0

    def _refresh(self):
        self.refreshed += 1

    def _on_cancel(self):
        self.cancelled += 1

    def _set_status(self, text, color=None, transient=True):
        self.status.append(text)


@pytest.fixture
def confirm(monkeypatch):
    """桩掉自绘确认框 ask_confirm（默认否/Esc=否 的行为由 test_confirm_dialog.py 真窗口覆盖）。"""
    calls = []

    def _set(result):
        def _ask(parent, title, message, **kw):
            calls.append((parent, title, message, kw))
            return result
        monkeypatch.setattr(dialogs_module, "ask_confirm", _ask)
        monkeypatch.setattr(app_module, "ask_confirm", _ask)
        return calls
    return _set


@pytest.fixture
def no_dialog(monkeypatch):
    def _fail(*_a, **_k):
        raise AssertionError("不应弹出确认框")
    monkeypatch.setattr(dialogs_module, "ask_confirm", _fail)
    monkeypatch.setattr(app_module, "ask_confirm", _fail)


# ---------- 键位面板 Esc ----------

def test_clean_draft_esc_closes_without_dialog(no_dialog):
    p = KeyPanel()
    p._on_esc()
    assert p.cancelled == 1


def test_dirty_draft_esc_asks_confirm(confirm):
    calls = confirm(False)
    p = KeyPanel()
    p.draft["park"] = [0, 0]
    p._on_esc()
    assert p.cancelled == 0
    assert len(calls) == 1
    _parent, title, body, _kw = calls[0]
    assert title == "确认关闭"
    assert "放弃所有已变更的设置" in body


def test_dirty_draft_esc_yes_closes(confirm):
    confirm(True)
    p = KeyPanel()
    p.draft["park"] = [0, 0]
    p._on_esc()
    assert p.cancelled == 1


def test_recording_esc_cancels_recording_only(no_dialog):
    p = KeyPanel()
    p.recording_target = "park"
    p._on_esc()
    assert p.recording_target is None
    assert p.engine.cancel_count == 1
    assert p.cancelled == 0
    assert p.draft["park"] == [0, VK_G]
    assert p.refreshed == 1  # 取消录制必须刷新外观（真机回归）


def test_ground_label_change_makes_dirty():
    p = KeyPanel()
    assert not p._draft_dirty()
    p.ground_label_vars[0].set("庇护所")
    assert p._draft_dirty()


def test_wl_change_makes_dirty():
    p = KeyPanel()
    p.draft["wl"][0] = (0, 0x7A)
    assert p._draft_dirty()


def test_save_updates_baseline_and_clears_dirty():
    p = KeyPanel()
    p.draft["park"] = [0, 0]
    assert p._draft_dirty()
    p.app.park_hotkey_vk = 0  # 模拟保存成功后 app 属性回写
    assert not p._draft_dirty()


# ---------- 设置窗口 / 主窗口 Esc ----------

def test_settings_esc_feature_tab_closes_directly():
    fake = SimpleNamespace(settings_tab="feature", settings_key_dialog=None, closed=0)
    fake._close_settings = lambda: setattr(fake, "closed", fake.closed + 1)
    App._on_settings_esc(fake)
    assert fake.closed == 1


def test_settings_esc_key_tab_delegates_to_panel():
    dlg = SimpleNamespace(esc=0)
    dlg._on_esc = lambda: setattr(dlg, "esc", dlg.esc + 1)
    fake = SimpleNamespace(settings_tab="keysync", settings_key_dialog=dlg, closed=0)
    fake._close_settings = lambda: setattr(fake, "closed", fake.closed + 1)
    App._on_settings_esc(fake)
    assert dlg.esc == 1 and fake.closed == 0


def test_main_esc_yes_calls_on_close(confirm):
    calls = confirm(True)
    fake = SimpleNamespace(root=object(), closed=0)
    fake._on_close = lambda: setattr(fake, "closed", fake.closed + 1)
    App._on_main_esc(fake)
    assert fake.closed == 1
    _parent, title, body, _kw = calls[0]
    assert title == "确认退出"
    assert "确定要关闭狒狒猫分身吗" in body


def test_main_esc_no_stays(confirm):
    confirm(False)
    fake = SimpleNamespace(root=object(), closed=0)
    fake._on_close = lambda: setattr(fake, "closed", fake.closed + 1)
    App._on_main_esc(fake)
    assert fake.closed == 0


# ---------- 自动传送设置 Esc ----------

class TeleportPanel:
    _draft_dirty = TeleportSettingsDialog._draft_dirty
    _on_esc = TeleportSettingsDialog._on_esc

    def __init__(self, profiles=None, main="三音", alt="希伊·珂琳娜", bidir=True):
        self.app = SimpleNamespace(
            teleport_profiles=profiles or {}, teleport_main_name=main,
            teleport_alt_name=alt, teleport_bidirectional=bidir)
        self.draft_profiles = sanitize_teleport_profiles(profiles or {})
        self.main_name_var = Var(main or "未绑定")
        self.alt_name_var = Var(alt or "未绑定")
        self.bidirectional_var = Var(bidir)
        self.top = object()
        self.closed = 0

    def _flush_ui_to_draft(self):
        pass

    def _close(self):
        self.closed += 1


PROFILES = {"希伊·珂琳娜": {"unlocked": [2, 5], "housing": []}}


def test_teleport_clean_esc_closes_without_dialog(no_dialog):
    p = TeleportPanel(profiles=PROFILES)
    p._on_esc()
    assert p.closed == 1


def test_teleport_dirty_esc_no_stays(confirm):
    calls = confirm(False)
    p = TeleportPanel(profiles=PROFILES)
    p.draft_profiles["希伊·珂琳娜"]["unlocked"].append(9)
    p._on_esc()
    assert p.closed == 0
    assert "放弃所有已变更的设置" in calls[0][2]


def test_teleport_dirty_esc_yes_closes(confirm):
    confirm(True)
    p = TeleportPanel(profiles=PROFILES)
    p.draft_profiles["希伊·珂琳娜"]["unlocked"].append(9)
    p._on_esc()
    assert p.closed == 1


def test_teleport_name_change_makes_dirty():
    p = TeleportPanel(profiles=PROFILES)
    assert not p._draft_dirty()
    p.main_name_var.set("别人")
    assert p._draft_dirty()


def test_teleport_bidirectional_flip_makes_dirty():
    p = TeleportPanel(profiles=PROFILES)
    p.bidirectional_var.set(False)
    assert p._draft_dirty()


def test_teleport_unbound_name_normalizes_clean():
    p = TeleportPanel(profiles=PROFILES, main="", alt="")
    assert p.main_name_var.get() == "未绑定"
    assert not p._draft_dirty()
