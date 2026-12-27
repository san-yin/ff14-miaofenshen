# -*- coding: utf-8 -*-
"""keysync.config 配置逻辑测试：默认值、sanitize、原子保存与失败回退、旧配置迁移。"""
import json

import pytest

from keysync import config


# -------------------- 默认值与 sanitize --------------------
def test_default_config_defaults():
    cfg = config.default_config()
    assert cfg["hotkey_vk"] == config.VK_F9
    assert cfg["follow_hotkey_vk"] == config.VK_F10
    assert cfg["follow_macro_vk"] == config.VK_F12
    assert cfg["park_hotkey_vk"] == config.VK_G
    assert cfg["move_keys"] == [0x57, 0x53, 0x41, 0x44]
    assert cfg["auto_resume"] is True
    assert cfg["calib_enabled"] is True
    assert cfg["calib_strategy"] == "hybrid"
    assert cfg["calib_deviation"] == 3.0
    assert cfg["auto_start_sync"] is False
    assert cfg["teleport_auto"] is False
    assert cfg["teleport_bidirectional"] is True
    assert cfg["ui_scale"] == 1.0


def test_sanitize_ui_scale():
    assert config.sanitize_ui_scale(1.0) == 1.0
    assert config.sanitize_ui_scale("0.9") == 0.9
    assert config.sanitize_ui_scale(0.8) == 0.8
    assert config.sanitize_ui_scale(0.84) == 0.8
    assert config.sanitize_ui_scale(0.5) == 1.0
    assert config.sanitize_ui_scale("bad") == 1.0


def test_normalize_calib_strategy_and_deviation():
    assert config.normalize_calib_strategy("direct") == "direct"
    assert config.normalize_calib_strategy("hybrid") == "hybrid"
    assert config.normalize_calib_strategy("unknown") == "hybrid"
    assert config.sanitize_calib_deviation(1.5) == 1.5
    assert config.sanitize_calib_deviation(10) == 10.0
    assert config.sanitize_calib_deviation(1.0) == 3.0
    assert config.sanitize_calib_deviation("bad") == 3.0


def test_sanitize_whitelist_dedup_and_slot_limit():
    out = config.sanitize_whitelist([
        [1, 0x20], [1, 0x20], 0x20, 0x47, [0, 0xA2], "bad", 0x48, 0x49,
    ])
    # 最多 5 个槽；重复槽置空；空格单键与修饰键无效；第 6 个起丢弃
    assert out == [(1, 0x20), (0, 0), (0, 0), (0, 0x47), (0, 0)]


def test_sanitize_move_keys():
    assert config.sanitize_move_keys([0x57, 0x57, 0x20, 0xA0]) == [0x57, 0, 0, 0]
    assert config.sanitize_move_keys(["x", None]) == [0, 0, 0, 0]
    assert config.sanitize_move_keys("not-a-list") == [0x57, 0x53, 0x41, 0x44]


def test_normalize_ground_placeholder():
    assert config.normalize_ground_placeholder("<t>") == "t"
    assert config.normalize_ground_placeholder(" <ATTACK3> ") == "attack3"
    assert config.normalize_ground_placeholder("8") == "8"
    assert config.normalize_ground_placeholder("attack9") == "t"
    assert config.normalize_ground_placeholder(None) == "t"


def test_sanitize_ground_macros_dedup_and_invalid_keys():
    slots = config.sanitize_ground_macros([
        {"label": '庇护所"', "mods": 1, "vk": 0x47, "placeholder": "<t>", "passthrough": False},
        {"label": "野战治疗阵", "mods": 1, "vk": 0x47},       # 与上一槽冲突 -> 键位置空
        {"label": "地星", "mods": 0, "vk": config.VK_ESCAPE},  # ESC 非法
        {"label": "测试", "mods": 0, "vk": 0x60, "placeholder": "bad"},
    ])
    assert len(slots) == 4
    assert slots[0]["label"] == "庇护所" and slots[0]["vk"] == 0x47
    assert slots[0]["passthrough"] is False
    assert slots[1]["vk"] == 0 and slots[1]["mods"] == 0
    assert slots[2]["vk"] == 0
    assert slots[3]["placeholder"] == "t" and slots[3]["passthrough"] is True


def test_ground_macro_template_and_brief():
    tpl_t = config.build_ground_macro_template({"label": "庇护所", "placeholder": "<t>"})
    assert tpl_t == '/micon 庇护所\n/ac "庇护所" <t>\n/ac "庇护所" <1>'
    tpl_a = config.build_ground_macro_template({"label": '野战"治疗阵', "placeholder": "attack1"})
    assert tpl_a == '/micon 野战治疗阵\n/ac "野战治疗阵" <attack1>\n/ac "野战治疗阵" <1>'
    brief = config.format_ground_slot_brief(
        0, {"label": "地星", "mods": 0, "vk": 0, "placeholder": "t", "passthrough": False})
    assert "地星" in brief and "仅转发小号" in brief and "<t>" in brief


# -------------------- 配置原子保存 / 加载 --------------------
def _patch_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "app_dir", lambda: str(tmp_path))


def test_save_config_atomic_success(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    cfg = config.default_config()
    cfg["hotkey_vk"] = 0x47
    ok, err = config.save_config(cfg)
    assert (ok, err) == (True, "")
    data = json.loads((tmp_path / "keysync_config.json").read_text(encoding="utf-8"))
    assert data["hotkey_vk"] == 0x47
    assert not (tmp_path / "keysync_config.json.tmp").exists()


def test_save_config_failure_keeps_old_file_and_cleans_tmp(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    ok, _ = config.save_config({"hotkey_vk": 0x47})
    assert ok is True
    old_text = (tmp_path / "keysync_config.json").read_text(encoding="utf-8")

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(config.os, "replace", boom)
    ok, err = config.save_config({"hotkey_vk": 0x48})
    assert ok is False
    assert "disk full" in err
    assert (tmp_path / "keysync_config.json").read_text(encoding="utf-8") == old_text
    assert not (tmp_path / "keysync_config.json.tmp").exists()


def test_load_config_missing_or_corrupt_returns_defaults(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    cfg = config.load_config()
    assert cfg["hotkey_vk"] == config.VK_F9

    (tmp_path / "keysync_config.json").write_text("{ not json", encoding="utf-8")
    cfg = config.load_config()
    assert cfg["hotkey_vk"] == config.VK_F9


def test_load_config_legacy_teleport_migration(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "teleport_alt_name": "小号甲",
        "teleport_unlocked": [52, 8, 8, 99999],
        "teleport_housing": ["白银乡 个人小屋"],
    }, ensure_ascii=False), encoding="utf-8")
    cfg = config.load_config()
    prof = cfg["teleport_profiles"]["小号甲"]
    assert prof["unlocked"] == [8, 52]  # 去重、过滤非法、按目录顺序排列
    assert prof["housing"] == [{
        "label": "白银乡 个人房屋", "map_id": 364, "type": "personal", "ward": "白银乡"}]


def test_load_config_park_hotkey_conflict_disabled(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "hotkey_mods": 1, "hotkey_vk": 0x47,
        "park_hotkey_mods": 1, "park_hotkey_vk": 0x47,
    }), encoding="utf-8")
    cfg = config.load_config()
    assert (cfg["hotkey_mods"], cfg["hotkey_vk"]) == (1, 0x47)
    assert (cfg["park_hotkey_mods"], cfg["park_hotkey_vk"]) == (0, 0)


def test_load_config_invalid_hotkeys_fall_back_to_defaults(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "hotkey_mods": 0, "hotkey_vk": config.VK_ESCAPE,
        "follow_macro_mods": 0, "follow_macro_vk": 0xA0,
    }), encoding="utf-8")
    cfg = config.load_config()
    assert cfg["hotkey_vk"] == config.VK_F9
    assert cfg["hotkey_mods"] == 0
    assert cfg["follow_macro_vk"] == config.VK_F12
