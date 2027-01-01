# -*- coding: utf-8 -*-
"""只读探针工具的纯逻辑测试：全部使用合成内存样本，不依赖真实游戏。"""
import importlib.util
import os
import struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPEC = importlib.util.spec_from_file_location(
    "readonly_probe", os.path.join(ROOT, "tools", "readonly_probe.py"))
rp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rp)


class FakeReader:
    def __init__(self, segments, pid=1234):
        self.pid = pid
        self.segments = segments

    def read(self, addr, size):
        for base, buf in self.segments:
            if base <= addr and addr + size <= base + len(buf):
                off = addr - base
                return bytes(buf[off:off + size])
        raise rp.ReadError("未映射 0x%X（%d 字节）" % (addr, size))

    def ptr(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]


# 合成样本地址
CONTROL = 0x100000
GROUP_MANAGER = 0x200008
PS_STATIC = 0x300000
PS = 0x310000
LOCAL = 0x400000
TARGET = 0x500000
JOB_GAUGE_MANAGER = 0x600000
ACTION_MANAGER = 0x700000


def _put(buf, off, fmt, *values):
    struct.pack_into("<" + fmt, buf, off, *values)


def _put_name(buf, off, text):
    raw = text.encode("utf-8")
    buf[off:off + len(raw)] = raw
    buf[off + len(raw)] = 0


def make_world(hp=1234, max_hp=2000, target_ptr=TARGET):
    control = bytearray(0x76B0)
    _put(control, 0x190 + 0x80, "Q", target_ptr)
    _put(control, 0x76A0, "Q", LOCAL)

    ps = bytearray(rp.PS_SIZE)
    ps[0] = 1
    _put_name(ps, 1, "测试角色")
    _put(ps, rp.PS_OFF_ENTITY_ID, "I", 0x11223344)
    ps[rp.PS_OFF_CLASSJOB] = 19
    _put(ps, rp.PS_OFF_LEVEL, "h", 100)

    local = bytearray(0x2800)
    _put_name(local, rp.OFF_CHARACTER_NAME, "测试角色")
    _put(local, rp.OFF_CHARACTER_ENTITY, "I", 0x11223344)
    _put(local, rp.OFF_CHARACTER_POSITION, "3f", 10.0, 5.0, 20.0)
    _put(local, rp.OFF_CHARACTER_HP, "I", hp)
    _put(local, rp.OFF_CHARACTER_MAX_HP, "I", max_hp)
    _put(local, rp.OFF_CHARACTER_MP, "I", 800)
    _put(local, rp.OFF_CHARACTER_MAX_MP, "I", 1000)
    local[rp.OFF_CHARACTER_CLASSJOB] = 19
    local[rp.OFF_CHARACTER_LEVEL] = 100
    local[rp.OFF_CHARACTER_FLAGS] = 0x02  # InCombat
    # 两条状态：一条带层数/剩余时间，一条剩余时间非法
    sm = rp.OFF_BATTLECHARA_STATUS
    local[sm + 0x3D8] = 2
    _put(local, sm + 0x8, "HHfQ", 1001, 3, 12.5, 0xE0000001)
    _put(local, sm + 0x18, "HHfQ", 1002, 0, float("nan"), 0xE0000002)
    # 读条
    cm = rp.OFF_BATTLECHARA_CAST
    local[cm + 0x00] = 0x03  # casting + interruptible
    local[cm + 0x01] = 1
    _put(local, cm + 0x04, "I", 0x100)
    _put(local, cm + 0x10, "Q", 0xABCD)
    _put(local, cm + 0x34, "f", 1.5)
    _put(local, cm + 0x3C, "f", 2.5)

    target = bytearray(0x2800)
    _put_name(target, rp.OFF_CHARACTER_NAME, "木桩")
    _put(target, rp.OFF_CHARACTER_ENTITY, "I", 0x999)
    _put(target, rp.OFF_CHARACTER_BASE_ID, "I", 0x1234)
    target[rp.OFF_CHARACTER_OBJECT_KIND] = 2  # BattleNpc
    _put(target, rp.OFF_CHARACTER_POSITION, "3f", 13.0, 5.0, 24.0)
    _put(target, rp.OFF_CHARACTER_HP, "I", 5000)
    _put(target, rp.OFF_CHARACTER_MAX_HP, "I", 10000)
    target[rp.OFF_CHARACTER_CLASSJOB] = 1
    target[rp.OFF_CHARACTER_LEVEL] = 1
    # 目标身上的状态：两条，第二条带层数
    tsm = rp.OFF_BATTLECHARA_STATUS
    target[tsm + 0x3D8] = 2
    _put(target, tsm + 0x8, "HHfQ", 2001, 0, 5.0, 0xE0000009)
    _put(target, tsm + 0x18, "HHfQ", 2002, 2, 7.5, 0xE000000A)

    group = bytearray(0x8500)
    group[rp.OFF_GROUP_MANAGER_MAIN_GROUP + rp.OFF_GROUP_MEMBER_COUNT] = 1
    member = rp.OFF_GROUP_MANAGER_MAIN_GROUP
    _put_name(group, member + rp.OFF_PARTY_MEMBER_NAME, "队友")
    _put(group, member + rp.OFF_PARTY_MEMBER_ENTITY, "I", 0x2222)
    _put(group, member + rp.OFF_PARTY_MEMBER_HP, "I", 1500)
    _put(group, member + rp.OFF_PARTY_MEMBER_MAX_HP, "I", 2000)
    _put(group, member + rp.OFF_PARTY_MEMBER_MP, "H", 400)
    _put(group, member + rp.OFF_PARTY_MEMBER_MAX_MP, "H", 600)
    group[member + rp.OFF_PARTY_MEMBER_CLASSJOB] = 19
    group[member + rp.OFF_PARTY_MEMBER_LEVEL] = 100
    group[member + 0x3D8] = 1
    _put(group, member + 0x8, "HHfQ", 500, 1, 8.0, 0xE0000003)

    # 职业量谱：默认白魔 24，联合体在 Manager+0x08
    job_gauge = bytearray(rp.JG_READ_SIZE)
    _put(job_gauge, rp.JG_OFF_CURRENT_GAUGE, "Q", JOB_GAUGE_MANAGER + rp.JG_OFF_GAUGE)
    _put(job_gauge, rp.JG_OFF_GAUGE + 0x0A, "h", 450)
    job_gauge[rp.JG_OFF_GAUGE + 0x0C] = 2  # Lily
    job_gauge[rp.JG_OFF_GAUGE + 0x0D] = 1  # BloodLily
    job_gauge[rp.JG_OFF_CLASSJOB] = 24

    # ActionManager 原始字段
    action_manager = bytearray(rp.AM_READ_SIZE)
    _put(action_manager, rp.AM_OFF_ANIMATION_LOCK, "f", 0.65)
    _put(action_manager, rp.AM_OFF_CAST_SPELL_ID, "I", 0x0BB8)
    _put(action_manager, rp.AM_OFF_CAST_ACTION_TYPE, "I", 1)
    _put(action_manager, rp.AM_OFF_CAST_ACTION_ID, "I", 0x0BB9)
    _put(action_manager, rp.AM_OFF_CAST_TIME_ELAPSED, "f", 0.5)
    _put(action_manager, rp.AM_OFF_CAST_TIME_TOTAL, "f", 2.0)
    _put(action_manager, rp.AM_OFF_CAST_TARGET_ID, "Q", 0xABCD)
    _put(action_manager, rp.AM_OFF_COMBO_TIMER, "f", 5.0)
    _put(action_manager, rp.AM_OFF_COMBO_ACTION, "I", 0x1234)

    segments = [
        (CONTROL, control),
        (PS, ps),
        (LOCAL, local),
        (TARGET, target),
        (GROUP_MANAGER, group),
        (JOB_GAUGE_MANAGER, job_gauge),
        (ACTION_MANAGER, action_manager),
    ]
    return FakeReader(segments)


STATIC = {
    "player_state_static": PS,
    "control": CONTROL,
    "group_manager": GROUP_MANAGER,
    "job_gauge_manager": JOB_GAUGE_MANAGER,
    "action_manager": ACTION_MANAGER,
    "errors": {},
}


def test_full_snapshot_readable():
    snap = rp.collect_snapshot(make_world(), STATIC)
    sec = snap["sections"]
    assert sec["player_state"]["classjob"] == 19
    assert sec["player_state"]["level"] == 100
    assert sec["player_state"]["name"] == "测试角色"
    ch = sec["character"]
    assert (ch["hp"], ch["max_hp"], ch["mp"], ch["max_mp"]) == (1234, 2000, 800, 1000)
    assert ch["dead"] is False and ch["in_combat"] is True
    assert ch["position"] == [10.0, 5.0, 20.0]
    st = sec["statuses"]
    assert st["count"] == 2
    assert st["statuses"][0] == {"id": 1001, "param": 3, "source": 0xE0000001, "remaining": 12.5}
    assert st["statuses"][1]["remaining"] is None  # NaN 不冒充数字
    cast = sec["cast"]
    assert cast["casting"] is True and cast["interruptible"] is True
    assert cast["action_id"] == 0x100 and cast["total"] == 2.5
    assert cast["remaining"] == 1.0 and cast["progress"] == 0.6
    tgt = sec["target"]["target"]
    assert tgt["name"] == "木桩" and tgt["kind_name"] == "BattleNpc"
    assert tgt["hp"] == 5000 and tgt["max_hp"] == 10000
    assert tgt["distance"] == 5.0
    assert tgt["cast"]["casting"] is False
    tst = tgt["statuses"]
    assert [s["id"] for s in tst["statuses"]] == [2001, 2002]
    assert tst["statuses"][1]["param"] == 2 and tst["statuses"][1]["remaining"] == 7.5
    assert "buff=2001(参数0,5.0s)、2002(参数2,7.5s)" in rp.format_summary(snap)
    party = sec["party"]
    assert party["count"] == 1
    m = party["members"][0]
    assert m["name"] == "队友" and m["classjob"] == 19 and m["level"] == 100
    assert m["hp"] == 1500 and m["max_hp"] == 2000 and m["mp"] == 400 and m["max_mp"] == 600
    assert m["dead"] is False
    assert [s["id"] for s in m["statuses"]] == [500]
    assert rp.format_summary(snap).count("异常") == 0


def test_no_target_is_null_not_zero():
    snap = rp.collect_snapshot(make_world(target_ptr=0), STATIC)
    assert snap["sections"]["target"] == {"readable": True, "target": None}
    text = rp.format_summary(snap)
    assert "无目标" in text


def test_section_failure_is_isolated():
    reader = make_world()
    reader.segments = [s for s in reader.segments if s[0] != TARGET]
    snap = rp.collect_snapshot(reader, STATIC)
    sec = snap["sections"]
    assert sec["target"]["readable"] is False
    assert sec["character"]["hp"] == 1234  # 其他模块不受连带影响
    assert sec["party"]["count"] == 1


def test_hp_over_max_becomes_unknown():
    snap = rp.collect_snapshot(make_world(hp=5000, max_hp=2000), STATIC)
    ch = snap["sections"]["character"]
    assert ch["hp"] is None and ch["max_hp"] is None and ch["dead"] is None
    assert any("HP" in a for a in ch["anomalies"])


def test_missing_static_reports_unknown():
    static = dict(STATIC)
    static["group_manager"] = None
    static["errors"] = {"group_manager": "特征码命中 0 处"}
    snap = rp.collect_snapshot(make_world(), static)
    party = snap["sections"]["party"]
    assert party["readable"] is False and "特征码" in party["error"]


def test_decode_player_state_not_loaded_and_bad_level():
    buf = bytearray(rp.PS_SIZE)
    buf[0] = 0
    out = rp.decode_player_state(buf)
    assert out["loaded"] is False and out["classjob"] is None and out["anomalies"]
    buf[0] = 1
    buf[rp.PS_OFF_CLASSJOB] = 19
    _put(buf, rp.PS_OFF_LEVEL, "h", 999)
    out = rp.decode_player_state(buf)
    assert out["classjob"] == 19 and out["level"] is None


def test_decode_cast_idle_has_no_stale_action():
    out = rp.decode_cast_info(bytes(rp.CAST_READ_SIZE))
    assert out["casting"] is False
    assert out["action_id"] is None and out["remaining"] is None


def test_decode_status_count_clamped():
    buf = bytearray(rp.STATUS_READ_SIZE)
    buf[0x3D8] = 200
    out = rp.decode_status_manager(buf)
    assert out["count"] == rp.MAX_STATUS_COUNT
    assert out["statuses"] == []
    assert out["anomalies"]


def test_decode_target_non_battle_kind_skips_hp():
    buf = bytearray(rp.CHARACTER_READ_SIZE)
    _put_name(buf, rp.OFF_CHARACTER_NAME, "水晶")
    buf[rp.OFF_CHARACTER_OBJECT_KIND] = 5  # Aetheryte
    _put(buf, rp.OFF_CHARACTER_HP, "I", 123)
    _put(buf, rp.OFF_CHARACTER_MAX_HP, "I", 456)
    out = rp.decode_target(buf)
    assert out["kind_name"] == "Aetheryte" and out["hp"] is None and out["max_hp"] is None


def test_decode_party_member_bad_mp_and_status_limit():
    buf = bytearray(rp.PARTY_MEMBER_SIZE)
    buf[rp.OFF_PARTY_MEMBER_HP] = 0  # 直接写 0 会被判 HP 不合理（max=0）
    buf[rp.OFF_PARTY_MEMBER_MP] = 10
    buf[rp.OFF_PARTY_MEMBER_MAX_MP] = 5
    buf[0x3D8] = 2
    _put(buf, 0x8, "HHfQ", 1, 0, 1.0, 0)
    _put(buf, 0x18, "HHfQ", 2, 0, 1.0, 0)
    out = rp.decode_party_member(buf)
    assert out["hp"] is None and out["mp"] is None
    assert [s["id"] for s in out["statuses"]] == [1, 2]
    assert len(out["anomalies"]) >= 2


def test_distance_3d():
    assert rp.distance_3d([0, 0, 0], [3, 4, 0]) == 5.0
    assert rp.distance_3d(None, [1, 2, 3]) is None
    assert rp.distance_3d([1, 2, 3], [1, 2, 3]) == 0.0


def test_format_summary_handles_connection_error():
    text = rp.format_summary({"pid": 42, "error": "OpenProcess 失败"})
    assert "PID 42" in text and "连接失败" in text


def test_battle_npc_target_keeps_only_hp_anomaly():
    buf = bytearray(rp.CHARACTER_READ_SIZE)
    buf[rp.OFF_CHARACTER_OBJECT_KIND] = 2
    _put(buf, rp.OFF_CHARACTER_HP, "I", 100)
    _put(buf, rp.OFF_CHARACTER_MAX_HP, "I", 50)  # HP 超上限
    out = rp.decode_target(buf)
    assert out["hp"] is None
    assert out["classjob"] is None
    assert out["anomalies"] and all(a.startswith("HP") for a in out["anomalies"])


def test_full_snapshot_has_gauge_and_action_manager():
    snap = rp.collect_snapshot(make_world(), STATIC)
    sec = snap["sections"]
    jg = sec["job_gauge"]
    assert jg["classjob"] == 24
    g = jg["gauge"]
    assert g["supported"] is True and g["job"] == "WhiteMage"
    assert g["lily"] == 2 and g["blood_lily"] == 1 and g["lily_timer_raw"] == 450
    am = sec["action_manager"]
    assert am["animation_lock"] == 0.65
    assert am["combo_action"] == 0x1234 and am["combo_timer"] == 5.0
    assert am["cast_action_id"] == 0x0BB9 and am["cast_spell_id"] == 0x0BB8
    assert am["cast_action_type"] == 1
    assert am["cast_time_elapsed"] == 0.5 and am["cast_time_total"] == 2.0
    assert am["cast_target_id"] == 0xABCD
    text = rp.format_summary(snap)
    assert "WhiteMage" in text and "animation_lock" in text


def test_decode_nin_gauge_and_bounds():
    union = bytearray(rp.GAUGE_UNION_SIZE)
    union[0x08] = 75
    union[0x0A] = 3
    out = rp.decode_gauge(30, union)
    assert out["supported"] is True and out["job"] == "Ninja"
    assert out["ninki"] == 75 and out["kazematoi"] == 3
    union[0x08] = 200
    union[0x0A] = 9
    out = rp.decode_gauge(30, union)
    assert out["ninki"] is None and out["kazematoi"] is None and out["anomalies"]


def test_decode_whm_gauge_bounds():
    union = bytearray(rp.GAUGE_UNION_SIZE)
    union[0x0C] = 9
    union[0x0D] = 2
    out = rp.decode_whm_gauge(union)
    assert out["lily"] is None and out["blood_lily"] == 2 and out["anomalies"]


def test_decode_gauge_unsupported_job_keeps_raw():
    # 青魔（36）没有职业量谱结构，保留原始头字节
    out = rp.decode_gauge(36, bytearray(rp.GAUGE_UNION_SIZE))
    assert out["supported"] is False and len(out["raw_head"]) == 0x30


def test_decode_job_gauge_manager_bad_classjob():
    buf = bytearray(rp.JG_READ_SIZE)
    out = rp.decode_job_gauge_manager(buf)
    assert out["classjob"] is None and out["gauge"] is None and out["anomalies"]


def test_decode_action_manager_invalid_floats():
    buf = bytearray(rp.AM_READ_SIZE)
    _put(buf, rp.AM_OFF_ANIMATION_LOCK, "f", float("nan"))
    _put(buf, rp.AM_OFF_COMBO_TIMER, "f", 999.0)
    out = rp.decode_action_manager(buf)
    assert out["animation_lock"] is None and out["combo_timer"] is None
    assert len(out["anomalies"]) == 2


def test_missing_gauge_static_reports_unknown():
    static = dict(STATIC)
    static["job_gauge_manager"] = None
    static["errors"] = {"job_gauge_manager": "特征码命中 0 处"}
    snap = rp.collect_snapshot(make_world(), static)
    assert snap["sections"]["job_gauge"]["readable"] is False
    assert snap["sections"]["action_manager"]["animation_lock"] == 0.65


def test_target_status_and_cast_failure_isolated():
    reader = make_world()
    reader.segments = [
        (base, buf[:rp.CHARACTER_READ_SIZE] if base == TARGET else buf)
        for base, buf in reader.segments
    ]
    snap = rp.collect_snapshot(reader, STATIC)
    tgt = snap["sections"]["target"]["target"]
    assert tgt["hp"] == 5000  # 头部字段仍可读
    assert tgt["cast"]["readable"] is False
    assert tgt["statuses"]["readable"] is False
    assert "buff=unknown" in rp.format_summary(snap)


def test_target_status_text_missing_is_empty():
    assert rp._target_statuses_text(None) == ""
    assert rp._target_statuses_text({"count": 0, "statuses": []}) == " buff=无"


# -------------------- 各职业量谱（解析器合成样本；真机状态见取证方案） --------------------
ALL_JOB_GAUGES = {
    19: "Paladin", 20: "Monk", 21: "Warrior", 22: "Dragoon", 23: "Bard",
    24: "WhiteMage", 25: "BlackMage", 27: "Summoner", 28: "Scholar",
    30: "Ninja", 31: "Machinist", 32: "DarkKnight", 33: "Astrologian",
    34: "Samurai", 35: "RedMage", 37: "Gunbreaker", 38: "Dancer",
    39: "Reaper", 40: "Sage", 41: "Viper", 42: "Pictomancer",
    43: "Beastmaster",
}


def _gauge_union():
    return bytearray(rp.GAUGE_UNION_SIZE)


def test_all_job_gauges_supported_on_zero_union():
    for job_id, name in ALL_JOB_GAUGES.items():
        out = rp.decode_gauge(job_id, _gauge_union())
        assert out["supported"] is True and out["job"] == name, job_id
        assert "anomalies" not in out, job_id
        assert len(out) > 2, job_id


def test_healer_gauges_values():
    u = _gauge_union()
    u[0x08] = 2
    u[0x09] = 55
    _put(u, 0x0A, "h", 1200)
    u[0x0C] = 1
    out = rp.decode_gauge(28, u)
    assert (out["aetherflow"], out["fairy_gauge"],
            out["seraph_timer_raw"], out["dismissed_fairy"]) == (2, 55, 1200, 1)

    u = _gauge_union()
    _put(u, 0x08, "H", 0x8532)  # 四张卡依次 2 / 3 / 5 / 8
    u[0x0A] = 1
    out = rp.decode_gauge(33, u)
    assert (out["card1"], out["card2"], out["card3"],
            out["current_arcana"], out["current_draw"]) == (2, 3, 5, 8, 1)

    u = _gauge_union()
    _put(u, 0x08, "h", 2500)
    u[0x0A] = 3
    u[0x0B] = 2
    u[0x0C] = 1
    out = rp.decode_gauge(40, u)
    assert (out["addersgall_timer_raw"], out["addersgall"], out["addersting"],
            out["eukrasia"], out["eukrasia_active"]) == (2500, 3, 2, 1, True)


def test_magic_dps_gauges_values():
    u = _gauge_union()
    _put(u, 0x08, "h", 15000)
    u[0x0A] = 0xFD  # -3（冰 3 层）
    u[0x0B] = 2
    u[0x0C] = 3
    u[0x0D] = (6 << 2) | 0x03
    out = rp.decode_gauge(25, u)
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
    out = rp.decode_gauge(27, u)
    assert (out["summon_timer_raw"], out["attunement_timer_raw"],
            out["return_summon"], out["return_summon_glam"]) == (5000, 15000, 23, 4)
    assert (out["attunement_type"], out["attunement_count"], out["aether_flags"]) == (2, 5, 0x60)

    u = _gauge_union()
    u[0x08] = 80
    u[0x09] = 45
    u[0x0A] = 2
    out = rp.decode_gauge(35, u)
    assert (out["white_mana"], out["black_mana"], out["mana_stacks"]) == (80, 45, 2)

    u = _gauge_union()
    u[0x08] = 77
    u[0x0A] = 3
    u[0x0B] = 0x33
    u[0x0C] = 0x30
    out = rp.decode_gauge(42, u)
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
    out = rp.decode_gauge(23, u)
    assert (out["song_timer_raw"], out["repertoire"], out["soul_voice"],
            out["radiant_finale_coda"], out["song_flags"]) == (18000, 3, 88, 2, 0x11)

    u = _gauge_union()
    _put(u, 0x08, "h", 4000)
    _put(u, 0x0A, "h", 12000)
    u[0x0C] = 50
    u[0x0D] = 60
    u[0x0E] = 60
    u[0x0F] = 1
    out = rp.decode_gauge(31, u)
    assert (out["overheat_time_remaining_raw"], out["summon_time_remaining_raw"]) == (4000, 12000)
    assert (out["heat"], out["battery"], out["last_summon_battery_power"],
            out["timer_active"]) == (50, 60, 60, 1)

    # 召唤机器人时 TimerActive=2（真机实测枚举 0/1/2）
    u[0x0F] = 2
    out = rp.decode_gauge(31, u)
    assert out["timer_active"] == 2 and not out.get("anomalies")

    u = _gauge_union()
    u[0x08] = 4
    u[0x09] = 90
    u[0x0A] = 1
    u[0x0B] = 2
    u[0x0C] = 3
    u[0x0D] = 4
    u[0x0E] = 2
    out = rp.decode_gauge(38, u)
    assert (out["feathers"], out["esprit"], out["step_index"], out["current_step"]) == (4, 90, 2, 3)
    u[0x0E] = 4
    assert rp.decode_gauge(38, u)["current_step"] == 0  # 索引越界返回 Finish=0


def test_melee_gauges_values():
    u = _gauge_union()
    u[0x08] = 5
    u[0x09] = 1
    u[0x0A] = 2
    u[0x0B] = 3
    u[0x0C] = 0x15  # 三个 2 bit 段均为 1
    u[0x0D] = 3
    _put(u, 0x0E, "H", 15000)
    out = rp.decode_gauge(20, u)
    assert (out["chakra"], out["beast_chakra1"], out["beast_chakra2"],
            out["beast_chakra3"]) == (5, 1, 2, 3)
    assert (out["opo_opo_stacks"], out["raptor_stacks"], out["coeurl_stacks"]) == (1, 1, 1)
    assert (out["nadi"], out["blitz_time_remaining_raw"]) == (3, 15000)

    u = _gauge_union()
    _put(u, 0x08, "h", 5000)
    u[0x0A] = 2
    u[0x0B] = 2
    u[0x0C] = 1
    out = rp.decode_gauge(22, u)
    assert (out["lotd_timer_raw"], out["lotd_state"], out["eye_count"],
            out["firstminds_focus_count"]) == (5000, 2, 2, 1)

    u = _gauge_union()
    u[0x0A] = 3
    u[0x0B] = 70
    u[0x0C] = 3
    u[0x0D] = 5
    out = rp.decode_gauge(34, u)
    assert (out["kaeshi"], out["kenki"], out["meditation_stacks"], out["sen_flags"]) == (3, 70, 3, 5)

    u = _gauge_union()
    u[0x08] = 50
    u[0x09] = 40
    _put(u, 0x0A, "H", 12000)
    u[0x0C] = 5
    u[0x0D] = 2
    out = rp.decode_gauge(39, u)
    assert (out["soul"], out["shroud"], out["enshrouded_time_remaining_raw"],
            out["lemure_shroud"], out["void_shroud"]) == (50, 40, 12000, 5, 2)

    u = _gauge_union()
    u[0x08] = 2
    u[0x09] = 3
    u[0x0A] = 60
    u[0x0B] = 4
    _put(u, 0x0E, "H", 9000)
    u[0x10] = 3 << 2
    out = rp.decode_gauge(41, u)
    assert (out["rattling_coil_stacks"], out["anguine_tribute"],
            out["serpent_offering"], out["dread_combo"]) == (2, 3, 60, 4)
    assert (out["reawakened_timer_raw"], out["serpent_combo"]) == (9000, 3)


def test_tank_and_bst_gauges_values():
    u = _gauge_union()
    u[0x08] = 100
    _put(u, 0x0A, "H", 8000)
    u[0x0C] = 2
    out = rp.decode_gauge(19, u)
    assert (out["oath_gauge"], out["confiteor_combo_timer_raw"],
            out["confiteor_combo_step"]) == (100, 8000, 2)

    u = _gauge_union()
    u[0x08] = 66
    assert rp.decode_gauge(21, u)["beast_gauge"] == 66

    u = _gauge_union()
    u[0x08] = 30
    u[0x09] = 1
    _put(u, 0x0A, "H", 15000)
    _put(u, 0x10, "H", 1)
    out = rp.decode_gauge(32, u)
    assert (out["blood"], out["dark_arts_state"], out["darkside_timer_raw"],
            out["shadow_timer_raw"], out["delirium_step"]) == (30, 1, 15000, 0, 1)

    u = _gauge_union()
    u[0x08] = 3
    _put(u, 0x0A, "h", 15000)
    u[0x0C] = 1
    out = rp.decode_gauge(37, u)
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
    out = rp.decode_gauge(43, u)
    assert (out["tp_gauge"], out["pet_tp_gauge"], out["pet_tp_at_last_use"],
            out["active_battlehorn"], out["instinctual_combo_state"]) == (50, 40, 30, 2, 1)
    assert (out["current_affinity"], out["chain_count"]) == (4, 7)
    assert (out["kinship_battlehorn"], out["kinship_classification"]) == (5, 3)
    assert (out["natural_instinct"], out["mastered_instinct"]) == (1, 2)


def test_new_gauges_out_of_range_become_null_with_anomaly():
    u = _gauge_union()
    u[0x0A] = 0xC0  # i8 读为 -64，超出元素姿态 -3..3
    out = rp.decode_gauge(25, u)
    assert out["element_stance"] is None
    assert out["umbral_stacks"] is None and out["astral_stacks"] is None
    assert any("element_stance" in a for a in out["anomalies"])

    u = _gauge_union()
    _put(u, 0x08, "H", 0x0099)  # 卡 1/2 为未定义枚举值 9
    out = rp.decode_gauge(33, u)
    assert out["card1"] is None and out["card2"] is None
    assert out["card3"] == 0 and out["current_arcana"] == 0
    assert out["anomalies"]

    u = _gauge_union()
    u[0x0A] = 9  # 舞步 1 非法
    u[0x0E] = 0
    out = rp.decode_gauge(38, u)
    assert out["dance_step1"] is None and out["current_step"] is None
    assert out["anomalies"]


def test_format_summary_generic_gauge_fields():
    snap = rp.collect_snapshot(make_world(), STATIC)
    jg = bytearray(rp.JG_READ_SIZE)
    jg[rp.JG_OFF_CLASSJOB] = 28
    jg[rp.JG_OFF_GAUGE + 0x08] = 2      # Aetherflow
    jg[rp.JG_OFF_GAUGE + 0x09] = 55     # FairyGauge
    _put(jg, rp.JG_OFF_GAUGE + 0x0A, "h", 1200)  # SeraphTimer
    jg[rp.JG_OFF_GAUGE + 0x0C] = 1      # DismissedFairy
    snap["sections"]["job_gauge"] = rp.decode_job_gauge_manager(jg)
    text = rp.format_summary(snap)
    assert "[职业量谱] job=28 Scholar aetherflow=2 fairy_gauge=55 seraph_timer_raw=1200 dismissed_fairy=1" in text
