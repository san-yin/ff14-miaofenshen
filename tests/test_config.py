# -*- coding: utf-8 -*-
"""keysync.config 配置逻辑测试：默认值、sanitize、原子保存与失败回退、旧配置迁移。"""
import io
import json
import os

from keysync import config

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# -------------------- 默认值与 sanitize --------------------
def test_default_config_defaults():
    cfg = config.default_config()
    assert cfg["hotkey_vk"] == config.VK_F9
    assert cfg["follow_hotkey_vk"] == 0  # 跟随模式默认空置（兜底功能）
    assert cfg["teleport_toggle_hotkey_vk"] == config.VK_F10  # 自动过图默认 F10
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


def test_load_config_legacy_migration_works_with_existing_profiles(monkeypatch, tmp_path):
    """F13：迁移收敛到 load 层后，按“绑定名是否已有 profile”判定，而不是“profiles 是否整体为空”。"""
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "teleport_alt_name": "小号甲",
        "teleport_profiles": {"别的角色": {"unlocked": [8], "housing": []}},
        "teleport_unlocked": [52],
    }, ensure_ascii=False), encoding="utf-8")
    cfg = config.load_config()
    assert cfg["teleport_profiles"]["别的角色"]["unlocked"] == [8]
    assert cfg["teleport_profiles"]["小号甲"]["unlocked"] == [52]


def test_load_config_legacy_migration_keeps_existing_profile(monkeypatch, tmp_path):
    """同名 profile 已存在时保留现条目，不被旧全局字段覆盖。"""
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "teleport_alt_name": "小号甲",
        "teleport_profiles": {"小号甲": {"unlocked": [8], "housing": []}},
        "teleport_unlocked": [52],
    }, ensure_ascii=False), encoding="utf-8")
    cfg = config.load_config()
    assert cfg["teleport_profiles"]["小号甲"]["unlocked"] == [8]


def test_load_config_legacy_migration_needs_bound_name_and_data(monkeypatch, tmp_path):
    """没有绑定角色名、或旧数据为空时都不迁移。"""
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "teleport_unlocked": [52],
    }, ensure_ascii=False), encoding="utf-8")
    assert config.load_config()["teleport_profiles"] == {}

    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "teleport_alt_name": "小号甲",
    }, ensure_ascii=False), encoding="utf-8")
    assert config.load_config()["teleport_profiles"] == {}


def test_load_config_legacy_migration_sanitizes_name_and_falls_back_to_main(monkeypatch, tmp_path):
    """绑定名按统一清洗规则处理；小号名为空时退回到主号名。"""
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "teleport_main_name": "  主号乙 ",
        "teleport_unlocked": [52],
    }, ensure_ascii=False), encoding="utf-8")
    cfg = config.load_config()
    assert list(cfg["teleport_profiles"]) == ["主号乙"]


def test_app_layer_has_no_second_migration():
    """F13 静态守卫：界面层不再自带迁移，只消费 load 层结果。"""
    app_py = os.path.join(_ROOT, "keysync", "ui", "app.py")
    src = io.open(app_py, encoding="utf-8").read()
    assert "legacy_" not in src
    assert "sanitize_teleport_unlocked" not in src


def test_load_layer_migration_is_single_implementation():
    """迁移实现只有一处：config.py 里定义并调用同一个函数。"""
    cfg_py = os.path.join(_ROOT, "keysync", "config.py")
    src = io.open(cfg_py, encoding="utf-8").read()
    assert src.count("def migrate_legacy_teleport_profiles(") == 1
    assert src.count("cfg = migrate_legacy_teleport_profiles(cfg)") == 1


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


# -------------------- 容错读取：坏字段不拖累其他字段，并给出可读告警 --------------------
def test_load_config_with_issues_missing_file_is_silent(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    cfg, issues = config.load_config_with_issues()
    assert cfg == config.default_config()
    assert issues == []


def test_load_config_corrupt_json_reports_and_keeps_file(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    path = tmp_path / "keysync_config.json"
    path.write_text("{ broken json", encoding="utf-8")
    cfg, issues = config.load_config_with_issues()
    assert cfg == config.default_config()
    assert len(issues) == 1 and "读取配置文件失败" in issues[0]
    assert path.read_text(encoding="utf-8") == "{ broken json"  # 不覆盖用户原文件


def test_load_config_non_object_reports(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text("[1, 2, 3]", encoding="utf-8")
    cfg, issues = config.load_config_with_issues()
    assert cfg == config.default_config()
    assert len(issues) == 1 and "顶层不是 JSON 对象" in issues[0]


def test_load_config_bad_hotkey_only_resets_that_pair(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "hotkey_mods": 1, "hotkey_vk": "not-a-key",
        "follow_macro_mods": 1, "follow_macro_vk": 0x47,
        "ui_scale": 0.8,
    }), encoding="utf-8")
    cfg, issues = config.load_config_with_issues()
    assert (cfg["hotkey_mods"], cfg["hotkey_vk"]) == (0, config.VK_F9)
    # 前面的字段坏掉，后面的字段仍然要读到
    assert (cfg["follow_macro_mods"], cfg["follow_macro_vk"]) == (1, 0x47)
    assert cfg["ui_scale"] == 0.8
    assert any("hotkey_vk" in s and "格式错误" in s for s in issues)


def test_load_config_bad_teleport_key_does_not_block_other_fields(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "teleport_auto": True, "teleport_mods": "oops", "teleport_vk": 0x5A,
        "ui_scale": 0.9,
    }), encoding="utf-8")
    cfg, issues = config.load_config_with_issues()
    assert cfg["teleport_auto"] is True
    assert (cfg["teleport_mods"], cfg["teleport_vk"]) == (0, 0)
    assert cfg["ui_scale"] == 0.9
    assert any("teleport_mods" in s for s in issues)


def test_load_config_wrong_type_fields_are_reported(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "auto_resume": "yes", "ground_macros": {"bad": 1},
        "teleport_profiles": [], "follow_whitelist": "bad",
        "ui_scale": 0.9,
    }), encoding="utf-8")
    cfg, issues = config.load_config_with_issues()
    assert cfg["auto_resume"] is True
    assert cfg["ground_macros"] == []
    assert cfg["teleport_profiles"] == {}
    assert cfg["ui_scale"] == 0.9  # 坏字段后面的合法字段仍生效
    text = "\n".join(issues)
    for key in ("auto_resume", "ground_macros", "teleport_profiles", "follow_whitelist"):
        assert key in text


def test_load_config_follow_hotkey_conflict_is_reported(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "hotkey_mods": 1, "hotkey_vk": 0x47,
        "follow_hotkey_mods": 1, "follow_hotkey_vk": 0x47,
        "ui_scale": 0.8,
    }), encoding="utf-8")
    cfg, issues = config.load_config_with_issues()
    assert (cfg["hotkey_mods"], cfg["hotkey_vk"]) == (1, 0x47)
    assert (cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"]) == (0, 0)
    assert cfg["ui_scale"] == 0.8
    assert any("跟随模式快捷键" in s for s in issues)


def test_load_config_legacy_wrapper_returns_dict_only(monkeypatch, tmp_path):
    _patch_dir(monkeypatch, tmp_path)
    cfg = config.load_config()
    assert isinstance(cfg, dict)
    assert "hotkey_vk" in cfg


def test_load_config_accepts_utf8_bom(monkeypatch, tmp_path):
    """被记事本/PowerShell 存成带 BOM 的 UTF-8 配置应正常读取，而不是报错回退默认值。"""
    _patch_dir(monkeypatch, tmp_path)
    (tmp_path / "keysync_config.json").write_text(
        "\ufeff" + json.dumps({"ui_scale": 0.8, "follow_hotkey_mods": 1, "follow_hotkey_vk": 0x47}),
        encoding="utf-8")
    cfg, issues = config.load_config_with_issues()
    assert issues == []
    assert cfg["ui_scale"] == 0.8
    assert (cfg["follow_hotkey_mods"], cfg["follow_hotkey_vk"]) == (1, 0x47)
