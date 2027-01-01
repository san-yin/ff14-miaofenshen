# -*- coding: utf-8 -*-
"""职业量谱解析的合成样本测试（不依赖游戏进程，也不依赖命令行探针脚本）。

真机验证状态：白魔(24)/忍者(30)/兽王(43)/骑士(19)/战士(21)/绝枪(37)/学者(28)/贤者(40)/占星(33) 已真机核对；暗黑(32) 部分核对；其余职业仅本文件的合成样本。
"""
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from keysync import perception as pc  # noqa: E402


def _put(buf, off, fmt, *values):
    struct.pack_into("<" + fmt, buf, off, *values)


def _gauge_union():
    return bytearray(pc.GAUGE_UNION_SIZE)


ALL_JOB_GAUGES = {
    19: "Paladin", 20: "Monk", 21: "Warrior", 22: "Dragoon", 23: "Bard",
    24: "WhiteMage", 25: "BlackMage", 27: "Summoner", 28: "Scholar",
    30: "Ninja", 31: "Machinist", 32: "DarkKnight", 33: "Astrologian",
    34: "Samurai", 35: "RedMage", 37: "Gunbreaker", 38: "Dancer",
    39: "Reaper", 40: "Sage", 41: "Viper", 42: "Pictomancer",
    43: "Beastmaster",
}


def test_decode_whm_gauge_bounds_and_field_order():
    union = _gauge_union()
    _put(union, 0x0A, "h", 450)
    union[0x0C] = 9
    union[0x0D] = 2
    out = pc.decode_whm_gauge(union)
    assert out["lily"] is None and out["blood_lily"] == 2 and out["anomalies"]
    assert out["lily_timer_raw"] == 450
    assert list(out.keys()) == ["supported", "job", "lily", "blood_lily",
                                "lily_timer_raw", "anomalies"]


def test_decode_nin_gauge_and_bounds():
    union = _gauge_union()
    union[0x08] = 75
    union[0x0A] = 3
    out = pc.decode_gauge(30, union)
    assert out["supported"] is True and out["job"] == "Ninja"
    assert out["ninki"] == 75 and out["kazematoi"] == 3
    union[0x08] = 200
    union[0x0A] = 9
    out = pc.decode_gauge(30, union)
    assert out["ninki"] is None and out["kazematoi"] is None and out["anomalies"]


def test_decode_gauge_unsupported_job_keeps_raw():
    # 青魔（36）没有职业量谱结构，保留原始头字节
    out = pc.decode_gauge(36, bytearray(pc.GAUGE_UNION_SIZE))
    assert out["supported"] is False and len(out["raw_head"]) == 0x30
    # 秘术师基础职业（26）无独立职业量谱，不应挂到召唤/学者上
    assert pc.decode_gauge(26, bytearray(pc.GAUGE_UNION_SIZE))["supported"] is False


def test_decode_job_gauge_manager_bad_classjob():
    buf = bytearray(pc.JG_READ_SIZE)
    out = pc.decode_job_gauge_manager(buf)
    assert out["classjob"] is None and out["gauge"] is None and out["anomalies"]


def test_all_job_gauges_supported_on_zero_union():
    for job_id, name in ALL_JOB_GAUGES.items():
        out = pc.decode_gauge(job_id, _gauge_union())
        assert out["supported"] is True and out["job"] == name, job_id
        assert "anomalies" not in out, job_id
        assert len(out) > 2, job_id


def test_healer_gauges_values():
    u = _gauge_union()
    u[0x08] = 2
    u[0x09] = 55
    _put(u, 0x0A, "h", 1200)
    u[0x0C] = 1
    out = pc.decode_gauge(28, u)
    assert (out["aetherflow"], out["fairy_gauge"],
            out["seraph_timer_raw"], out["dismissed_fairy"]) == (2, 55, 1200, 1)

    u = _gauge_union()
    _put(u, 0x08, "H", 0x8532)  # 四张卡依次 2 / 3 / 5 / 8
    u[0x0A] = 1
    out = pc.decode_gauge(33, u)
    assert (out["card1"], out["card2"], out["card3"],
            out["current_arcana"], out["current_draw"]) == (2, 3, 5, 8, 1)

    u = _gauge_union()
    _put(u, 0x08, "h", 2500)
    u[0x0A] = 3
    u[0x0B] = 2
    u[0x0C] = 1
    out = pc.decode_gauge(40, u)
    assert (out["addersgall_timer_raw"], out["addersgall"], out["addersting"],
            out["eukrasia"], out["eukrasia_active"]) == (2500, 3, 2, 1, True)


def test_magic_dps_gauges_values():
    u = _gauge_union()
    _put(u, 0x08, "h", 15000)
    u[0x0A] = 0xFD  # -3（冰 3 层）
    u[0x0B] = 2
    u[0x0C] = 3
    u[0x0D] = (6 << 2) | 0x03
    out = pc.decode_gauge(25, u)
    assert out["enochian_timer_raw"] == 15000
    assert out["element_stance"] == -3
    assert out["umbral_stacks"] == 3 and out["astral_stacks"] == 0
    assert out["enochian_active"] is True and out["paradox_active"] is True
    assert out["astral_soul_stacks"] == 6
    assert (out["umbral_hearts"], out["polyglot_stacks"]) == (2, 3)

    u = _gauge_union()
    _put(u, 0x08, "H", 5000)
    _put(u, 0x0A, "H", 15000)
    u[0x0C] = 23
    u[0x0D] = 4
    u[0x0E] = (5 << 2) | 2
    u[0x0F] = 0x60
    out = pc.decode_gauge(27, u)
    assert (out["summon_timer_raw"], out["attunement_timer_raw"],
            out["return_summon"], out["return_summon_glam"]) == (5000, 15000, 23, 4)
    assert (out["attunement_type"], out["attunement_count"], out["aether_flags"]) == (2, 5, 0x60)

    u = _gauge_union()
    u[0x08] = 80
    u[0x09] = 45
    u[0x0A] = 2
    out = pc.decode_gauge(35, u)
    assert (out["white_mana"], out["black_mana"], out["mana_stacks"]) == (80, 45, 2)

    u = _gauge_union()
    u[0x08] = 77
    u[0x0A] = 3
    u[0x0B] = 0x33
    u[0x0C] = 0x30
    out = pc.decode_gauge(42, u)
    assert (out["pallete_gauge"], out["paint"]) == (77, 3)
    assert out["creature_motif_drawn"] and out["weapon_motif_drawn"]
    assert out["landscape_motif_drawn"]
    assert out["moogle_portrait_ready"] and out["madeen_portrait_ready"]


def test_ranged_gauges_values():
    u = _gauge_union()
    _put(u, 0x08, "H", 18000)
    u[0x0C] = 3
    u[0x0D] = 88
    u[0x0E] = 2
    u[0x0F] = 0x11
    out = pc.decode_gauge(23, u)
    assert (out["song_timer_raw"], out["repertoire"], out["soul_voice"],
            out["radiant_finale_coda"], out["song_flags"]) == (18000, 3, 88, 2, 0x11)

    u = _gauge_union()
    _put(u, 0x08, "h", 4000)
    _put(u, 0x0A, "h", 12000)
    u[0x0C] = 50
    u[0x0D] = 60
    u[0x0E] = 60
    u[0x0F] = 1
    out = pc.decode_gauge(31, u)
    assert (out["overheat_time_remaining_raw"], out["summon_time_remaining_raw"]) == (4000, 12000)
    assert (out["heat"], out["battery"], out["last_summon_battery_power"],
            out["timer_active"]) == (50, 60, 60, 1)

    # 召唤机器人时 TimerActive=2（真机实测枚举 0/1/2）
    u[0x0F] = 2
    out = pc.decode_gauge(31, u)
    assert out["timer_active"] == 2 and not out.get("anomalies")

    u = _gauge_union()
    u[0x08] = 4
    u[0x09] = 90
    u[0x0A] = 1
    u[0x0B] = 2
    u[0x0C] = 3
    u[0x0D] = 4
    u[0x0E] = 2
    out = pc.decode_gauge(38, u)
    assert (out["feathers"], out["esprit"], out["step_index"], out["current_step"]) == (4, 90, 2, 3)
    u[0x0E] = 4
    assert pc.decode_gauge(38, u)["current_step"] == 0  # 索引越界返回 Finish=0


def test_melee_gauges_values():
    u = _gauge_union()
    u[0x08] = 5
    u[0x09] = 1
    u[0x0A] = 2
    u[0x0B] = 3
    u[0x0C] = 0x15  # 三个 2 bit 段均为 1
    u[0x0D] = 3
    _put(u, 0x0E, "H", 15000)
    out = pc.decode_gauge(20, u)
    assert (out["chakra"], out["beast_chakra1"], out["beast_chakra2"],
            out["beast_chakra3"]) == (5, 1, 2, 3)
    assert (out["opo_opo_stacks"], out["raptor_stacks"], out["coeurl_stacks"]) == (1, 1, 1)
    assert (out["nadi"], out["blitz_time_remaining_raw"]) == (3, 15000)

    u = _gauge_union()
    _put(u, 0x08, "h", 5000)
    u[0x0A] = 2
    u[0x0B] = 2
    u[0x0C] = 1
    out = pc.decode_gauge(22, u)
    assert (out["lotd_timer_raw"], out["lotd_state"], out["eye_count"],
            out["firstminds_focus_count"]) == (5000, 2, 2, 1)

    u = _gauge_union()
    u[0x0A] = 3
    u[0x0B] = 70
    u[0x0C] = 3
    u[0x0D] = 5
    out = pc.decode_gauge(34, u)
    assert (out["kaeshi"], out["kenki"], out["meditation_stacks"], out["sen_flags"]) == (3, 70, 3, 5)

    u = _gauge_union()
    u[0x08] = 50
    u[0x09] = 40
    _put(u, 0x0A, "H", 12000)
    u[0x0C] = 5
    u[0x0D] = 2
    out = pc.decode_gauge(39, u)
    assert (out["soul"], out["shroud"], out["enshrouded_time_remaining_raw"],
            out["lemure_shroud"], out["void_shroud"]) == (50, 40, 12000, 5, 2)

    u = _gauge_union()
    u[0x08] = 2
    u[0x09] = 3
    u[0x0A] = 60
    u[0x0B] = 4
    _put(u, 0x0E, "H", 9000)
    u[0x10] = 3 << 2
    out = pc.decode_gauge(41, u)
    assert (out["rattling_coil_stacks"], out["anguine_tribute"],
            out["serpent_offering"], out["dread_combo"]) == (2, 3, 60, 4)
    assert (out["reawakened_timer_raw"], out["serpent_combo"]) == (9000, 3)


def test_tank_and_bst_gauges_values():
    u = _gauge_union()
    u[0x08] = 100
    _put(u, 0x0A, "H", 8000)
    u[0x0C] = 2
    out = pc.decode_gauge(19, u)
    assert (out["oath_gauge"], out["confiteor_combo_timer_raw"],
            out["confiteor_combo_step"]) == (100, 8000, 2)

    u = _gauge_union()
    u[0x08] = 66
    assert pc.decode_gauge(21, u)["beast_gauge"] == 66

    u = _gauge_union()
    u[0x08] = 30
    u[0x09] = 1
    _put(u, 0x0A, "H", 15000)
    _put(u, 0x10, "H", 1)
    out = pc.decode_gauge(32, u)
    assert (out["blood"], out["dark_arts_state"], out["darkside_timer_raw"],
            out["shadow_timer_raw"], out["delirium_step"]) == (30, 1, 15000, 0, 1)

    u = _gauge_union()
    u[0x08] = 3
    _put(u, 0x0A, "h", 15000)
    u[0x0C] = 1
    out = pc.decode_gauge(37, u)
    assert (out["ammo"], out["max_timer_duration_raw"], out["ammo_combo_step"]) == (3, 15000, 1)

    u = _gauge_union()
    u[0x08] = 50
    u[0x09] = 40
    u[0x0A] = 30
    u[0x0B] = 2
    u[0x0C] = 1
    u[0x0D] = 4
    u[0x0E] = 7
    u[0x0F] = (3 << 4) | 5
    u[0x10] = (2 << 2) | 1
    out = pc.decode_gauge(43, u)
    assert (out["tp_gauge"], out["pet_tp_gauge"], out["pet_tp_at_last_use"],
            out["active_battlehorn"], out["instinctual_combo_state"]) == (50, 40, 30, 2, 1)
    assert (out["current_affinity"], out["chain_count"]) == (4, 7)
    assert (out["kinship_battlehorn"], out["kinship_classification"]) == (5, 3)
    assert (out["natural_instinct"], out["mastered_instinct"]) == (1, 2)


def test_new_gauges_out_of_range_become_null_with_anomaly():
    u = _gauge_union()
    u[0x0A] = 0xC0  # i8 读为 -64，超出元素姿态 -3..3
    out = pc.decode_gauge(25, u)
    assert out["element_stance"] is None
    assert out["umbral_stacks"] is None and out["astral_stacks"] is None
    assert any("element_stance" in a for a in out["anomalies"])

    u = _gauge_union()
    _put(u, 0x08, "H", 0x0099)  # 卡 1/2 为未定义枚举值 9
    out = pc.decode_gauge(33, u)
    assert out["card1"] is None and out["card2"] is None
    assert out["card3"] == 0 and out["current_arcana"] == 0
    assert out["anomalies"]

    u = _gauge_union()
    u[0x0A] = 9  # 舞步 1 非法
    u[0x0E] = 0
    out = pc.decode_gauge(38, u)
    assert out["dance_step1"] is None and out["current_step"] is None
    assert out["anomalies"]


def test_format_gauge_fields_white_mage_keeps_legacy_label():
    whm = {"supported": True, "job": "WhiteMage", "lily": 2,
           "blood_lily": 1, "lily_timer_raw": 450}
    assert pc._format_gauge_fields(whm) == "lily=2 blood_lily=1 lily_timer(原始值)=450"
    sch = {"supported": True, "job": "Scholar", "aetherflow": 2,
           "fairy_gauge": 55, "seraph_timer_raw": 1200, "dismissed_fairy": 1}
    assert pc._format_gauge_fields(sch) == (
        "aetherflow=2 fairy_gauge=55 seraph_timer_raw=1200 dismissed_fairy=1")
