# -*- coding: utf-8 -*-
"""房区精确传送（一期仅部队房）：字段解码与门牌匹配规则。"""
from keysync import config as cfg
from keysync import memory as memmod


def _fc_entry(index=1):
    return {"index": index, "aetheryte_id": 0, "gil": 0, "territory": 641,
            "estate_type": 0, "ward": 0, "plot": 0, "sub_index": 0}


def _shared_entry(index=3):
    return {"index": index, "aetheryte_id": 0, "gil": 0, "territory": 341,
            "estate_type": 4, "ward": 1, "plot": 59, "sub_index": 1}


def test_decode_outdoor_fc_plot_and_empty_ground():
    # 白银乡第28区第31号（HouseId ward0=27 / HouseUnit plot0=30 / terr641）
    raw = b"\x00\x00\x1b\x00\x81\x02\x34\x04\x1e\x02\xff\xc0\x00\x00\x00\x00"
    loc = memmod.decode_housing_record(raw, indoor=False)
    assert loc["territory"] == 641 and loc["ward"] == 28 and loc["plot"] == 31
    assert loc["house_key"] == (641, 28, 31) and not loc["indoor"]
    # 空地 HouseUnit=0xFF → 门牌无效
    empty = b"\x00\x00\x1b\x00\x81\x02\x34\x04\xff\x02\xff\xcc\x00\x00\x00\x00"
    loc2 = memmod.decode_housing_record(empty, indoor=False)
    assert loc2["ward"] == 28 and loc2["plot"] == 0 and loc2["house_key"] is None


def test_decode_indoor_fc_plot_and_apartment():
    # 屋内 HouseId.Unit=0x1e → plot0=30
    raw = b"\x1e\x00\x1b\x00\x81\x02\x34\x04\x00\x00\x00\x00\x03\x37\x41\x57"
    loc = memmod.decode_housing_record(raw, indoor=True)
    assert loc["indoor"] and loc["territory"] == 641 and loc["ward"] == 28 and loc["plot"] == 31
    # 公寓 Unit 带 0x80 标记：一期不参与部队房匹配
    apt = b"\x80\x00\x40\x0d\xd3\x03\x34\x04\x00\x00\x00\x00\x00\x00\x00\x00"
    loc2 = memmod.decode_housing_record(apt, indoor=True)
    assert loc2["apartment"] and loc2["house_key"] is None


def test_resolve_fc_house_teleport_exact_match():
    main_loc = {"territory": 641, "ward": 28, "plot": 31, "indoor": True, "house_key": (641, 28, 31)}
    owned = {"fc": {"territory": 641, "ward": 28, "plot": 31}}
    entries = [_local_house_entry(0, 979, 6), _fc_entry(1), _shared_entry(2)]
    entry, idx, total, reason = cfg.resolve_fc_house_teleport(main_loc, entries, owned)
    assert reason == "" and idx == 1 and total == 3
    assert entry["type"] == "fc" and "第28区31号" in entry["label"]
    assert entry["map_id"] == 364 and entry["territory"] == 641


def test_decode_teleport_info_house_id():
    # TeleportInfo.HouseId（0x10 起 8 字节）：白银乡部队房屋第28区31号
    loc = memmod.decode_house_id(b"\x1e\x00\x1b\x00\x81\x02\x34\x04")
    assert loc["territory"] == 641 and loc["ward"] == 28 and loc["plot"] == 31
    assert loc["house_key"] == (641, 28, 31) and not loc["apartment"]
    apt = memmod.decode_house_id(b"\x80\x00\x40\x0d\xd3\x03\x34\x04")
    assert apt["apartment"] and apt["house_key"] is None
    assert memmod.decode_house_id(b"\xff" * 8) is None


def test_resolve_fc_house_teleport_skips_entry_with_wrong_house_key():
    main_loc = {"territory": 641, "ward": 28, "plot": 31, "house_key": (641, 28, 31)}
    owned = {"fc": {"territory": 641, "ward": 28, "plot": 31}}
    bad = _fc_entry(1)
    bad["house_key"] = (641, 29, 31)
    entry, idx, _total, reason = cfg.resolve_fc_house_teleport(main_loc, [bad], owned)
    assert entry is None and idx == -1 and "没有部队房屋条目" in reason


def _local_house_entry(index, territory, estate_type):
    return {"index": index, "aetheryte_id": 0, "gil": 0, "territory": territory,
            "estate_type": estate_type, "ward": 0, "plot": 0, "sub_index": 0}


def test_resolve_fc_house_teleport_skips_wrong_ward_plot_or_empty_ground():
    entries = [_fc_entry(1)]
    # 小号部队房是别的区/号 → 不传送
    owned = {"fc": {"territory": 641, "ward": 29, "plot": 31}}
    main_loc = {"territory": 641, "ward": 28, "plot": 31, "house_key": (641, 28, 31)}
    entry, idx, _total, reason = cfg.resolve_fc_house_teleport(main_loc, entries, owned)
    assert entry is None and idx == -1 and "不传送" in reason
    # 大号站在房区空地（plot=0）→ 不传送
    empty_loc = {"territory": 641, "ward": 28, "plot": 0, "house_key": None}
    owned_ok = {"fc": {"territory": 641, "ward": 28, "plot": 31}}
    entry2, idx2, _t, reason2 = cfg.resolve_fc_house_teleport(empty_loc, entries, owned_ok)
    assert entry2 is None and idx2 == -1 and "不传送" in reason2
    # 小号名下没有部队房 → 不传送
    entry3, _i3, _t3, reason3 = cfg.resolve_fc_house_teleport(main_loc, entries, {})
    assert entry3 is None and "没有部队房屋" in reason3


def test_resolve_fc_house_teleport_missing_fc_entry_in_list():
    main_loc = {"territory": 641, "ward": 28, "plot": 31, "house_key": (641, 28, 31)}
    owned = {"fc": {"territory": 641, "ward": 28, "plot": 31}}
    entries = [_local_house_entry(0, 979, 6), _shared_entry(1)]
    entry, idx, _total, reason = cfg.resolve_fc_house_teleport(main_loc, entries, owned)
    assert entry is None and idx == -1 and "没有部队房屋条目" in reason
