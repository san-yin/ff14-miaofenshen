# -*- coding: utf-8 -*-
"""keysync.config 传送数据纯逻辑测试：可见列表、目标解析、住宅条目识别与迁移。"""
from keysync import config
from keysync.engine import _should_log_status


# -------------------- 住宅区手动回退配置（旧版文本迁移） --------------------
def test_sanitize_teleport_housing_legacy_mixed_formats():
    out = config.sanitize_teleport_housing([
        "白银乡 个人小屋",           # 旧版叫法“个人小屋”
        "薰衣草苗圃 部队房屋",
        "海雾村 公寓",
        "高脚孤丘 共享房屋",
        "白银乡 共享房屋 | 364",      # 竖线分隔地图 ID
        "白银乡 个人房屋",           # 重复槽位 -> 丢弃
        "不存在的地方",              # 无法识别住宅区 -> 丢弃
    ])
    assert out == [
        {"label": "海雾村 公寓", "map_id": 72, "type": "apartment", "ward": "海雾村"},
        {"label": "白银乡 个人房屋", "map_id": 364, "type": "personal", "ward": "白银乡"},
        {"label": "薰衣草苗圃 部队房屋", "map_id": 82, "type": "fc", "ward": "薰衣草苗圃"},
        {"label": "高脚孤丘 共享房屋", "map_id": 83, "type": "shared1", "ward": "高脚孤丘"},
        {"label": "白银乡 共享房屋", "map_id": 364, "type": "shared2", "ward": "白银乡"},
    ]


def test_sanitize_teleport_housing_accepts_dict_with_type_and_map():
    out = config.sanitize_teleport_housing([
        {"label": "白银乡 个人房屋", "type": "personal", "ward": "白银乡", "map_id": 364},
        {"label": "白银乡 个人房屋", "type": "personal", "ward": "白银乡", "map_id": 364},
        {"label": "海雾村 共享房屋", "type": "shared", "ward": "海雾村", "map_id": 72},
    ])
    assert len(out) == 2
    assert out[0]["label"] == "白银乡 个人房屋"
    assert out[1]["type"] == "shared1" and out[1]["map_id"] == 72


def test_sanitize_teleport_profiles_and_names():
    profiles = config.sanitize_teleport_profiles({
        "  小号甲  ": {"unlocked": [52, 8, 999], "housing": ["白银乡 个人房屋"]},
        "": {"unlocked": [8]},
        "小号乙": "bad",
    })
    assert set(profiles.keys()) == {"小号甲", "小号乙"}
    assert profiles["小号甲"]["unlocked"] == [8, 52]
    assert profiles["小号乙"] == {"unlocked": [], "housing": []}
    assert config.sanitize_character_name("  abc\n def ") == "abc  def"
    assert config.sanitize_character_name(None) == ""
    assert config.sanitize_teleport_unlocked([52, 8, 8, 999]) == [8, 52]


# -------------------- 静态目录可见列表与目标解析 --------------------
def test_build_visible_list_housing_first_then_unlocked_static():
    housing = [{"label": "白银乡 个人房屋", "type": "personal", "ward": "白银乡", "map_id": 364}]
    visible = config.build_teleport_visible_list([8], housing)
    assert [e["label"] for e in visible] == ["白银乡 个人房屋", "利姆萨·罗敏萨下层甲板"]
    assert visible[0]["custom"] is True and visible[0]["order"] < 0
    assert visible[1]["custom"] is False and visible[1]["id"] == 8 and visible[1]["map_id"] == 12


def test_resolve_target_from_static_list():
    entry, idx, visible, err = config.resolve_teleport_target({"map_id": 12, "territory": 129}, [8], [])
    assert err == ""
    assert idx == 0 and entry["id"] == 8
    # 选中的列表里没有主号所在地图对应条目
    entry, idx, _visible, err = config.resolve_teleport_target({"map_id": 12, "territory": 129}, [52], [])
    assert entry is None and idx == -1 and "未勾选" in err


def test_resolve_target_from_housing_entry():
    housing = [{"label": "白银乡 个人房屋", "type": "personal", "ward": "白银乡", "map_id": 364}]
    entry, idx, _visible, err = config.resolve_teleport_target({"map_id": 364, "territory": 641}, [8], housing)
    assert err == "" and idx == 0 and entry["custom"] is True and entry["label"] == "白银乡 个人房屋"


def test_resolve_target_reports_housing_missing_and_dungeon():
    _entry, idx, _visible, err = config.resolve_teleport_target({"map_id": 364, "territory": 641}, [8], [])
    assert idx == -1 and "住宅区" in err
    _entry, idx, _visible, err = config.resolve_teleport_target({"map_id": 9999, "territory": 1}, [8], [])
    assert idx == -1 and "没有可用以太之光" in err


def test_resolve_target_empty_visible_list():
    entry, idx, visible, err = config.resolve_teleport_target({"map_id": 12}, [], [])
    assert entry is None and idx == -1 and visible == [] and "列表为空" in err


# -------------------- Telepo 真实列表解析 --------------------
def _info(index, aetheryte_id=0, territory=0, estate_type=0, ward=0, plot=0, sub_index=0):
    return {
        "index": index, "aetheryte_id": aetheryte_id, "territory": territory,
        "estate_type": estate_type, "ward": ward, "plot": plot, "sub_index": sub_index,
    }


def test_describe_teleport_housing_info_types():
    assert config.describe_teleport_housing_info(_info(0, territory=339, estate_type=6))["slot_key"] == "apartment"
    assert config.describe_teleport_housing_info(_info(0, territory=641, estate_type=2))["label"] == "白银乡 个人房屋"
    fc = config.describe_teleport_housing_info(_info(0, territory=340, estate_type=0))
    assert fc["slot_key"] == "fc" and fc["map_id"] == 82
    shared = config.describe_teleport_housing_info(_info(0, territory=341, estate_type=4, ward=6, plot=12))
    assert shared["slot_key"] == "shared" and shared["label"] == "高脚孤丘 共享房屋（第6区12号）"
    assert config.describe_teleport_housing_info(_info(0, territory=9999, estate_type=2)) is None
    assert config.describe_teleport_housing_info("bad") is None


def test_build_housing_from_teleport_list_orders_slots_and_skips_static():
    entries = [
        _info(0, aetheryte_id=8, territory=129),                    # 静态条目 -> 跳过
        _info(1, territory=341, estate_type=4, ward=3, plot=5),     # 共享 1
        _info(2, territory=641, estate_type=2, ward=5, plot=30),    # 个人
        _info(3, territory=339, estate_type=6),                     # 公寓
        _info(4, territory=340, estate_type=0),                     # 部队
        _info(5, territory=341, estate_type=4, ward=7, plot=8),     # 共享 2
        _info(6, territory=341, estate_type=4, ward=9, plot=9),     # 第三个共享 -> 丢弃
    ]
    out = config.build_housing_from_teleport_list(entries)
    assert [h["type"] for h in out] == ["apartment", "personal", "fc", "shared1", "shared2"]
    assert out[0]["label"] == "海雾村 公寓" and out[0]["map_id"] == 72
    assert out[1]["label"] == "白银乡 个人房屋" and out[1]["map_id"] == 364
    assert out[2]["label"] == "薰衣草苗圃 部队房屋" and out[2]["map_id"] == 82
    assert out[3]["label"] == "高脚孤丘 共享房屋（第3区5号）"
    assert out[4]["label"] == "高脚孤丘 共享房屋（第7区8号）"


def test_resolve_from_teleport_list_static_and_housing():
    entries = [
        _info(0, aetheryte_id=52, territory=134),   # 中拉诺西亚 map 15
        _info(1, aetheryte_id=8, territory=129),    # 利姆萨·罗敏萨下层甲板 map 12
        _info(2, territory=641, estate_type=2, ward=5, plot=30),
    ]
    # 控制角色在 map 12 / territory 129 -> 命中索引 1 的静态条目
    entry, idx, count, err = config.resolve_teleport_target_from_teleport_list(
        {"map_id": 12, "territory": 129, "pos": (0, 0, 0)}, entries)
    assert err == "" and idx == 1 and count == 3 and entry["id"] == 8
    # 控制角色在白银乡（territory 641 / map 364）-> 命中住宅条目，索引 2
    entry, idx, count, err = config.resolve_teleport_target_from_teleport_list(
        {"map_id": 364, "territory": 641}, entries)
    assert err == "" and idx == 2 and entry["custom"] is True and entry["map_id"] == 364


def test_resolve_from_teleport_list_error_cases():
    entry, idx, count, err = config.resolve_teleport_target_from_teleport_list(
        {"map_id": 12, "territory": 129}, [])
    assert entry is None and idx == -1 and count == 0 and "未读取到" in err

    entries = [_info(0, aetheryte_id=8, territory=129)]
    entry, idx, count, err = config.resolve_teleport_target_from_teleport_list(
        {"map_id": 364, "territory": 641}, entries)
    assert entry is None and idx == -1 and count == 1 and "住宅区" in err

    entry, idx, count, err = config.resolve_teleport_target_from_teleport_list(
        {"map_id": 9999, "territory": 1}, entries)
    assert entry is None and idx == -1 and "没有可用以太之光" in err

    entry, idx, count, err = config.resolve_teleport_target_from_teleport_list(
        {"map_id": 12, "territory": 129}, [_info(0, aetheryte_id=52, territory=134)])
    assert entry is None and idx == -1 and "未找到地图 ID 12" in err


# -------------------- 同城街区回退（海都上层/下层等） --------------------
def test_maps_share_city_pairs():
    assert config.maps_share_city(11, 12) and config.maps_share_city(12, 11)
    assert config.maps_share_city(3, 2) and config.maps_share_city(2, 3)
    assert config.maps_share_city(14, 13) and config.maps_share_city(219, 218)
    assert not config.maps_share_city(12, 13)
    assert not config.maps_share_city(0, 0)


def test_resolve_from_teleport_list_falls_back_to_same_city():
    entries = [
        _info(0, aetheryte_id=52, territory=134),   # 中拉诺西亚
        _info(1, aetheryte_id=8, territory=129),    # 利姆萨·罗敏萨下层甲板
    ]
    # 控制角色在海都上层甲板（map 11，无以太之光）-> 回退传送到下层甲板
    entry, idx, count, err = config.resolve_teleport_target_from_teleport_list(
        {"map_id": 11, "territory": 128}, entries)
    assert err == "" and idx == 1 and count == 2
    assert entry["id"] == 8 and entry["fallback_from"] == 11


def test_resolve_static_falls_back_for_gridania_old_street():
    entry, idx, _visible, err = config.resolve_teleport_target(
        {"map_id": 3, "territory": 133}, [2], [])
    assert err == "" and idx == 0 and entry["id"] == 2 and entry["fallback_from"] == 3


def test_city_fallback_missing_reports_neighbor_district():
    entry, idx, _count, err = config.resolve_teleport_target_from_teleport_list(
        {"map_id": 11, "territory": 128}, [_info(0, aetheryte_id=9, territory=130)])
    assert entry is None and idx == -1
    assert "下层甲板" in err and "副本" not in err


def test_teleport_entry_matches_map_uses_destination_map():
    entry = {"map_id": 12, "territory": 129}
    assert config.teleport_entry_matches_map(entry, 12, 129)
    assert not config.teleport_entry_matches_map(entry, 11, 128)


def test_status_log_only_key_states():
    """状态并入主日志的过滤：只记关键状态，进度/确认中不写，避免刷屏。"""
    assert _should_log_status("自动传送待命：两个角色同图")
    assert _should_log_status("自动传送暂停：控制角色在住宅区")
    assert _should_log_status("自动传送不可用：未设置传送菜单键")
    assert not _should_log_status("自动同意跳过：自动同意队伍邀请已关闭")
    assert not _should_log_status("自动传送检测：控制与传送角色不同地图，确认中…")
    assert not _should_log_status("自动传送中：正在打开发送角色的传送菜单…")
    assert not _should_log_status("")
