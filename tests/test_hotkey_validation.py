# -*- coding: utf-8 -*-
"""F08 窄测试：键位校验单一事实源。

同一套 validate_binding_set() 必须同时服务：配置加载、键位面板草稿、引擎 setter。
覆盖：重复（含 park↔teleport_toggle）、移动键、空格、放行键、场地宏槽位；三层结论一致。
"""
import json
import threading
from types import SimpleNamespace

import keysync.config as config_module
from keysync.common import VK_F10, VK_G, VK_SPACE
from keysync.config import describe_binding_issue, validate_binding_set
from keysync.engine import SyncEngine
from keysync.ui.dialogs import KeySettingsDialog

VK_W = 0x57  # W 键（移动键样例）


# ---------- 纯校验函数 ----------

def test_duplicate_reported_from_both_sides():
    issues = validate_binding_set({"park": (0, VK_F10), "teleport_toggle": (0, VK_F10)})
    keys = {i["key"] for i in issues if i["kind"] == "duplicate"}
    assert keys == {"park", "teleport_toggle"}


def test_move_key_blocked_only_without_modifier():
    assert [i["kind"] for i in validate_binding_set({"park": (0, VK_W)}, move_keys=[VK_W])] == ["move"]
    assert validate_binding_set({"park": (2, VK_W)}, move_keys=[VK_W]) == []


def test_space_blocked_only_without_modifier():
    assert [i["kind"] for i in validate_binding_set({"toggle": (0, VK_SPACE)})] == ["space"]
    assert validate_binding_set({"toggle": (2, VK_SPACE)}) == []


def test_whitelist_conflict_detected():
    issues = validate_binding_set({"macro": (2, VK_G)}, follow_whitelist=[(2, VK_G)])
    assert issues and issues[0]["kind"] == "whitelist"


def test_ground_slot_conflict_detected():
    issues = validate_binding_set({"park": (0, VK_G)}, ground_macros=[{"mods": 0, "vk": VK_G}])
    assert issues and issues[0]["kind"] == "ground" and issues[0]["slot"] == 0


def test_unbound_keys_are_ignored():
    assert validate_binding_set({"toggle": (0, 0), "park": (0, 0)}) == []


def test_describe_messages_are_chinese_and_specific():
    dup = describe_binding_issue(
        {"key": "park", "kind": "duplicate", "other": "teleport_toggle", "mods": 0, "vk": VK_F10})
    assert "自动过图" in dup and "冲突" in dup
    move = describe_binding_issue({"key": "park", "kind": "move", "mods": 0, "vk": VK_W})
    assert "移动键" in move
    ground = describe_binding_issue(
        {"key": "park", "kind": "ground", "other": None, "mods": 0, "vk": VK_G, "slot": 1})
    assert "槽位 2" in ground


# ---------- 配置加载层 ----------

def test_config_load_disables_park_when_conflicting_with_teleport_toggle(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "app_dir", lambda: str(tmp_path))
    data = config_module.default_config()
    data["park_hotkey_mods"], data["park_hotkey_vk"] = 0, VK_F10
    data["teleport_toggle_hotkey_mods"], data["teleport_toggle_hotkey_vk"] = 0, VK_F10
    (tmp_path / "keysync_config.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    cfg, issues = config_module.load_config_with_issues()
    assert cfg["park_hotkey_vk"] == 0
    assert cfg["teleport_toggle_hotkey_vk"] == VK_F10  # 只停用 park，不改用户显式配置的 auto 过图
    assert any("自动停用定点留守" in s for s in issues)


def test_config_load_reports_park_conflict_once(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "app_dir", lambda: str(tmp_path))
    data = config_module.default_config()
    data["park_hotkey_mods"], data["park_hotkey_vk"] = 0, VK_F10
    data["teleport_toggle_hotkey_mods"], data["teleport_toggle_hotkey_vk"] = 0, VK_F10
    (tmp_path / "keysync_config.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    _cfg, issues = config_module.load_config_with_issues()
    conflict = [s for s in issues if "键位冲突" in s]
    # 同一对键位只合并成一条，保留“已自动停用定点留守”，不再反向重复报“已被占用”
    assert len(conflict) == 1
    assert "自动停用定点留守" in conflict[0]
    assert not any("已被“定点留守”占用" in s for s in issues)


# ---------- 键位面板层 ----------

class FakeDraftDialog:
    _binding_issues = KeySettingsDialog._binding_issues
    _check_hotkey_conflict = KeySettingsDialog._check_hotkey_conflict
    HOTKEYS = KeySettingsDialog.HOTKEYS

    def __init__(self):
        self.draft = {
            "toggle": [0, 0x77], "follow": [0, 0], "park": [0, VK_G],
            "macro": [0, 0x7B], "teleport_toggle": [0, VK_F10], "teleport": [2, 0x5A],
            "leave_menu": [0, 0x55],
            "wl": [], "move": [], "ground": [],
        }


def test_dialog_reports_park_conflict_with_teleport_toggle():
    msg = FakeDraftDialog()._check_hotkey_conflict("park", 0, VK_F10)
    assert msg and "自动过图" in msg


def test_dialog_reports_no_conflict_for_free_key():
    assert FakeDraftDialog()._check_hotkey_conflict("park", 0, 0x78) is None


def test_dialog_reports_move_key_without_modifier():
    dlg = FakeDraftDialog()
    dlg.draft["move"] = [VK_W]
    assert "移动键" in dlg._check_hotkey_conflict("park", 0, VK_W)


# ---------- 引擎 setter 层 ----------

def test_engine_set_hotkeys_logs_same_verdict():
    fake = SimpleNamespace(
        lock=threading.RLock(), teleport_mods=0, teleport_vk=0,
        move_keys=[], follow_whitelist=[], ground_macros=[], logs=[])
    fake.log = lambda msg: fake.logs.append(msg)
    fake._warn_binding_conflicts = lambda issues: SyncEngine._warn_binding_conflicts(fake, issues)

    SyncEngine.set_hotkeys(fake, 0, 0x77, 0, 0, 0, 0x7B, 0, VK_F10, 0, VK_F10)
    assert any("自动过图" in s for s in fake.logs)


def test_engine_set_hotkeys_stays_quiet_without_conflict():
    fake = SimpleNamespace(
        lock=threading.RLock(), teleport_mods=0, teleport_vk=0,
        move_keys=[], follow_whitelist=[], ground_macros=[], logs=[])
    fake.log = lambda msg: fake.logs.append(msg)
    fake._warn_binding_conflicts = lambda issues: SyncEngine._warn_binding_conflicts(fake, issues)

    SyncEngine.set_hotkeys(fake, 0, 0x77, 0, 0, 0, 0x7B, 0, VK_G, 0, VK_F10)
    assert fake.logs == []
