# -*- coding: utf-8 -*-
"""自动同意队伍/传送邀请测试：弹窗文本解析、规则判断、只读内存解析、单次按键与 fail-closed。"""
import json
import queue
import struct
import threading
from types import SimpleNamespace

from keysync import config
from keysync import engine as engmod
from keysync import memory as memmod
from keysync.memory import FF14Memory


# -------------------- 提示文本解析 --------------------
def test_parse_party_invite_with_control_codes():
    text = "确定要加入希伊·珂琳娜\x02\x12\x02Y\x03白金幻象的小队吗？"
    parsed = memmod.parse_select_yesno_prompt(text)
    assert parsed["kind"] == "party"
    assert parsed["sender"] == "希伊·珂琳娜"


def test_parse_party_invite_plain():
    parsed = memmod.parse_select_yesno_prompt("确定要加入三音的小队吗？")
    assert parsed["kind"] == "party" and parsed["sender"] == "三音"


def test_parse_teleport_invite():
    parsed = memmod.parse_select_yesno_prompt("要接受前往“格里达尼亚新街”的传送邀请吗？")
    assert parsed["kind"] == "teleport"
    assert parsed["destination"] == "格里达尼亚新街"


def test_parse_other_yesno_is_unknown():
    for text in ("", "确定要放弃任务吗？", "要返回旅馆休息吗？", "确定要加入的小队吗？",
                 "要接受前往的传送邀请吗？"):
        assert memmod.parse_select_yesno_prompt(text)["kind"] == "unknown"


# -------------------- 规则判断 --------------------
def test_decide_party_invite_only_other_bound_character():
    allowed, reason = engmod.decide_party_invite("三音", "希伊·珂琳娜", "三音", "希伊·珂琳娜")
    assert allowed is True and "三音" in reason
    allowed, reason = engmod.decide_party_invite("三音", "三音", "三音", "希伊·珂琳娜")
    assert allowed is False and "发起者" in reason
    allowed, _ = engmod.decide_party_invite("路人甲", "希伊·珂琳娜", "三音", "希伊·珂琳娜")
    assert allowed is False
    allowed, _ = engmod.decide_party_invite("三音", "路人乙", "三音", "希伊·珂琳娜")
    assert allowed is False
    allowed, _ = engmod.decide_party_invite("三音", "三音", "", "希伊·珂琳娜")
    assert allowed is False
    allowed, _ = engmod.decide_party_invite("三音", "三音", "三音", "三音")
    assert allowed is False


def test_decide_teleport_invite_loose_requires_other_in_party():
    allowed, reason = engmod.decide_teleport_invite(
        "希伊·珂琳娜", "三音", "希伊·珂琳娜", ["希伊·珂琳娜", "三音", "路人甲"], local_only=False)
    assert allowed is True and "三音" in reason
    allowed, reason = engmod.decide_teleport_invite(
        "希伊·珂琳娜", "三音", "希伊·珂琳娜", ["希伊·珂琳娜", "路人甲"], local_only=False)
    assert allowed is False and "三音" in reason
    allowed, _ = engmod.decide_teleport_invite(
        "希伊·珂琳娜", "三音", "希伊·珂琳娜", [], local_only=False)
    assert allowed is False
    allowed, _ = engmod.decide_teleport_invite(
        "希伊·珂琳娜", "三音", "希伊·珂琳娜", ["三音", "路人甲"], local_only=False)
    assert allowed is False


def test_decide_teleport_invite_strict_only_two_bound_roles():
    allowed, reason = engmod.decide_teleport_invite(
        "希伊·珂琳娜", "三音", "希伊·珂琳娜", ["三音", "希伊·珂琳娜"], local_only=True)
    assert allowed is True and "严格" in reason
    allowed, reason = engmod.decide_teleport_invite(
        "希伊·珂琳娜", "三音", "希伊·珂琳娜", ["三音", "希伊·珂琳娜", "路人甲"], local_only=True)
    assert allowed is False and "其他成员" in reason


# -------------------- 配置 --------------------
def test_config_defaults_and_load_for_auto_accept(monkeypatch, tmp_path):
    cfg = config.default_config()
    assert cfg["auto_accept_party_invite"] is True
    assert cfg["auto_accept_teleport_invite"] is True
    assert cfg["auto_accept_teleport_local_only"] is False
    monkeypatch.setattr(config, "app_dir", lambda: str(tmp_path))
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "auto_accept_party_invite": False,
        "auto_accept_teleport_invite": False,
        "auto_accept_teleport_local_only": True,
    }), encoding="utf-8")
    loaded, issues = config.load_config_with_issues()
    assert issues == []
    assert loaded["auto_accept_party_invite"] is False
    assert loaded["auto_accept_teleport_invite"] is False
    assert loaded["auto_accept_teleport_local_only"] is True

    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "auto_accept_party_invite": "yes", "auto_accept_teleport_invite": 1,
    }), encoding="utf-8")
    loaded, issues = config.load_config_with_issues()
    assert loaded["auto_accept_party_invite"] is True
    assert loaded["auto_accept_teleport_invite"] is True
    text = "\n".join(issues)
    assert "auto_accept_party_invite" in text and "auto_accept_teleport_invite" in text


# -------------------- 只读内存解析（假内存） --------------------
class _FakeMem:
    """用内存字典模拟 FF14Memory.read，验证 party_state / select_yesno_state 的解析与 fail-closed。"""

    def __init__(self):
        self._ready = True
        self.group_manager = 0x100000
        self.select_yesno_addon = 0
        self._bytes = {}
        self._addons = []

    def put(self, addr, data):
        for i, b in enumerate(data):
            self._bytes[addr + i] = b

    def read(self, addr, size):
        out = bytearray()
        for i in range(size):
            out.append(self._bytes.get(addr + i, 0))
        return bytes(out)

    def u32(self, addr):
        return struct.unpack("<I", self.read(addr, 4))[0]

    def ptr(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def _loaded_addon_ptrs(self):
        return list(self._addons)

    def _addon_name(self, ptr):
        if ptr == 0x9000:
            return memmod.ADDON_SELECT_YESNO_NAME
        return "Other"

    def _find_yesno_addon(self):
        return 0x9000 if 0x9000 in self._addons else 0

    party_state = FF14Memory.party_state
    _read_cstring = FF14Memory._read_cstring
    _read_yesno_prompt = FF14Memory._read_yesno_prompt
    select_yesno_state = FF14Memory.select_yesno_state


def _party_mem(names, count=None):
    m = _FakeMem()
    mg = m.group_manager + memmod.OFF_GROUP_MANAGER_MAIN_GROUP
    c = len(names) if count is None else count
    m.put(mg + memmod.OFF_GROUP_MEMBER_COUNT, bytes([c]))
    for i, name in enumerate(names):
        base = mg + i * memmod.GROUP_PARTY_MEMBER_SIZE
        m.put(base + memmod.OFF_PARTY_MEMBER_CONTENT_ID, struct.pack("<Q", 0x1000 + i))
        m.put(base + memmod.OFF_PARTY_MEMBER_NAME, name.encode("utf-8") + b"\x00")
    # 在 MemberCount 之后放残留成员槽位，确保读取时被忽略
    base = mg + len(names) * memmod.GROUP_PARTY_MEMBER_SIZE
    m.put(base + memmod.OFF_PARTY_MEMBER_CONTENT_ID, struct.pack("<Q", 0xDEAD))
    m.put(base + memmod.OFF_PARTY_MEMBER_NAME, "残留队友".encode("utf-8") + b"\x00")
    return m


def test_party_state_reads_only_member_count_slots():
    m = _party_mem(["三音", "希伊·珂琳娜"])
    st = m.party_state()
    assert st["available"] is True and st["in_party"] is True
    assert st["member_count"] == 2
    assert [x["name"] for x in st["members"]] == ["三音", "希伊·珂琳娜"]
    assert all(x["content_id"] for x in st["members"])

    solo = _party_mem([], count=0)
    st = solo.party_state()
    assert st["available"] is True and st["in_party"] is False and st["members"] == []


def test_party_state_fail_closed_on_bad_count_or_member():
    bad = _party_mem(["三音"], count=9)
    st = bad.party_state()
    assert st["available"] is False and st["in_party"] is None

    m = _party_mem(["三音", "希伊·珂琳娜"])
    base = m.group_manager + memmod.OFF_GROUP_MANAGER_MAIN_GROUP + memmod.GROUP_PARTY_MEMBER_SIZE
    m.put(base + memmod.OFF_PARTY_MEMBER_CONTENT_ID, struct.pack("<Q", 0))
    st = m.party_state()
    assert st["available"] is False and st["in_party"] is None


def _yesno_mem(visible=True, prompt=None, use_cached=False, prompt_type=8):
    m = _FakeMem()
    m._addons = [0x9000]
    addon = 0x9000
    flags = (3 << 20) if visible else (2 << 20)  # vis bit0=1 可见；隐藏时 bit0=0
    m.put(addon + memmod.OFF_ATK_UNIT_FLAGS, struct.pack("<I", flags))
    if prompt is not None:
        text = prompt.encode("utf-8") + b"\x00"
        buf = 0x200000
        if use_cached:
            m.put(buf, text)
            vec = 0x300000
            m.put(vec, struct.pack("<Q", buf))
            m.put(addon + memmod.OFF_ADDON_YESNO_CACHED_STRINGS, struct.pack("<QQ", vec, vec + 8))
            m.put(addon + memmod.OFF_ADDON_YESNO_ATK_VALUES, struct.pack("<Q", 0))
        else:
            av = 0x400000
            m.put(av, struct.pack("<I", prompt_type))
            m.put(av + 8, struct.pack("<Q", buf))
            m.put(buf, text)
            m.put(addon + memmod.OFF_ADDON_YESNO_ATK_VALUES, struct.pack("<Q", av))
    return m


def test_select_yesno_state_reads_prompt_and_visibility():
    m = _yesno_mem(True, "要接受前往“格里达尼亚新街”的传送邀请吗？")
    st = m.select_yesno_state()
    assert st["available"] is True and st["open"] is True
    assert st["prompt"] == "要接受前往“格里达尼亚新街”的传送邀请吗？"

    m = _yesno_mem(False, "任意文本")
    st = m.select_yesno_state()
    assert st["available"] is True and st["open"] is False

    m = _FakeMem()
    st = m.select_yesno_state()
    assert st["available"] is True and st["open"] is False


def test_select_yesno_state_cached_fallback_and_empty_prompt_fail_closed():
    m = _yesno_mem(True, "确定要加入三音的小队吗？", use_cached=True)
    st = m.select_yesno_state()
    assert st["available"] is True and st["open"] is True
    assert st["prompt"] == "确定要加入三音的小队吗？"

    m = _yesno_mem(True, prompt=None)
    st = m.select_yesno_state()
    assert st["available"] is True and st["open"] is True
    assert st["prompt"] == "" and "无法读取" in st["reason"]


# -------------------- AutoInviteAccepter 流程 --------------------
class _FakeEngine:
    def __init__(self, main="三音", alt="希伊·珂琳娜"):
        self.lock = threading.RLock()
        self.targets = [101, 202]
        self._teleport_hold = set()
        self.teleport_main_name = main
        self.teleport_alt_name = alt
        self.auto_accept_party_invite = True
        self.auto_accept_teleport_invite = True
        self.auto_accept_teleport_local_only = False
        self._auto_delay_epoch = 0
        self.invite_status = ""
        self.events = queue.Queue()
        self.logs = []

    def auto_delay_for_action(self):
        return 0.0

    def begin_cursor_guard(self, hwnd, owner):
        return True

    def end_cursor_guard(self, hwnd, owner):
        return False

    def log(self, msg):
        self.logs.append(msg)


def _snap(name, loaded=True, dead=False, in_combat=False):
    return {"ok": True, "name": name, "loaded": loaded, "dead": dead, "in_combat": in_combat}


def _make_accept(monkeypatch, engine=None):
    eng = engine or _FakeEngine()
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(IsWindow=lambda h: True))
    monkeypatch.setattr(engmod, "INVITE_SELECT_GAP", 0.0)
    monkeypatch.setattr(engmod, "INVITE_RETRY_GAP", 0.0)
    acc = engmod.AutoInviteAccepter(eng)
    acc._stop = threading.Event()
    return eng, acc


PARTY_PROMPT = "确定要加入三音\x02\x12\x02Y\x03白金幻象的小队吗？"  # 发给希伊的角色
TELE_PROMPT = "要接受前往“格里达尼亚新街”的传送邀请吗？"


def _wire(acc, snaps, yesnos, parties=None, tap_ret=True):
    acc._snapshot = lambda h: snaps.get(h)
    acc._yesno_for = lambda h: yesnos[h].pop(0) if isinstance(yesnos.get(h), list) and yesnos[h] else (
        yesnos.get(h))
    acc._party_for = lambda h: (parties or {}).get(h)
    taps = []
    acc._tap = lambda h, vk: (taps.append((h, vk)) or tap_ret)
    return taps


def _open(prompt):
    return {"available": True, "open": True, "prompt": prompt, "reason": ""}


CLOSED = {"available": True, "open": False, "prompt": "", "reason": ""}


def test_party_invite_accepts_once_after_stable_reads(monkeypatch):
    eng, acc = _make_accept(monkeypatch)
    snaps = {101: _snap("三音"), 202: _snap("希伊·珂琳娜")}
    yesnos = {202: [_open(PARTY_PROMPT), _open(PARTY_PROMPT), CLOSED]}
    taps = _wire(acc, snaps, yesnos)
    acc._tick()  # 第一次读到：等待稳定，不按
    assert taps == []
    acc._tick()  # 第二次读到同一可处理弹窗：小键盘 4 ×2 选中“是”，再小键盘 0 确认，并确认消失
    assert taps == [(202, memmod.INVITE_SELECT_VK), (202, memmod.INVITE_SELECT_VK),
                    (202, memmod.INVITE_CONFIRM_VK)]
    assert any("自动同意队伍邀请" in m and "三音" in m for m in eng.logs)
    assert "自动同意队伍邀请" in eng.invite_status


def test_party_invite_stranger_is_skipped_without_key(monkeypatch):
    eng, acc = _make_accept(monkeypatch)
    snaps = {101: _snap("三音"), 202: _snap("希伊·珂琳娜")}
    yesnos = {202: [_open("确定要加入路人甲的小队吗？")] * 4}
    taps = _wire(acc, snaps, yesnos)
    for _ in range(3):
        acc._tick()
    assert taps == []
    assert sum(1 for m in eng.logs if "自动同意跳过" in m) == 1
    assert any("路人甲" in m for m in eng.logs)


def test_party_invite_requires_both_online_and_not_busy(monkeypatch):
    eng, acc = _make_accept(monkeypatch)
    snaps = {101: _snap("三音", dead=True), 202: _snap("希伊·珂琳娜")}
    yesnos = {202: [_open(PARTY_PROMPT)] * 4}
    taps = _wire(acc, snaps, yesnos)
    for _ in range(3):
        acc._tick()
    assert taps == []
    assert any("已死亡" in m for m in eng.logs)

    snaps = {101: _snap("三音"), 202: _snap("希伊·珂琳娜")}
    yesnos = {202: [_open(PARTY_PROMPT)] * 4}
    taps = _wire(acc, snaps, yesnos)
    eng._teleport_hold.add(101)
    for _ in range(3):
        acc._tick()
    assert taps == []
    eng._teleport_hold.clear()


def test_teleport_invite_loose_and_strict_rules(monkeypatch):
    eng, acc = _make_accept(monkeypatch)
    snaps = {101: _snap("三音"), 202: _snap("希伊·珂琳娜")}
    party = {"available": True, "in_party": True, "member_count": 3,
             "members": [{"name": "希伊·珂琳娜"}, {"name": "三音"}, {"name": "路人甲"}]}
    yesnos = {202: [_open(TELE_PROMPT), _open(TELE_PROMPT), CLOSED]}
    taps = _wire(acc, snaps, yesnos, parties={202: party})
    acc._tick()
    acc._tick()
    assert taps == [(202, memmod.INVITE_SELECT_VK), (202, memmod.INVITE_SELECT_VK),
                    (202, memmod.INVITE_CONFIRM_VK)]
    assert any("自动同意传送邀请" in m and "格里达尼亚新街" in m for m in eng.logs)

    eng2, acc2 = _make_accept(monkeypatch)
    eng2.auto_accept_teleport_local_only = True
    yesnos = {202: [_open(TELE_PROMPT)] * 4}
    taps = _wire(acc2, snaps, yesnos, parties={202: party})
    for _ in range(3):
        acc2._tick()
    assert taps == []
    assert any("严格模式" in m and "其他成员" in m for m in eng2.logs)

    eng3, acc3 = _make_accept(monkeypatch)
    eng3.auto_accept_teleport_local_only = True
    party2 = {"available": True, "in_party": True, "member_count": 2,
              "members": [{"name": "希伊·珂琳娜"}, {"name": "三音"}]}
    yesnos = {202: [_open(TELE_PROMPT), _open(TELE_PROMPT), CLOSED]}
    taps = _wire(acc3, snaps, yesnos, parties={202: party2})
    acc3._tick()
    acc3._tick()
    assert taps == [(202, memmod.INVITE_SELECT_VK), (202, memmod.INVITE_SELECT_VK),
                    (202, memmod.INVITE_CONFIRM_VK)]


def test_teleport_invite_party_unavailable_or_missing_other_fails_closed(monkeypatch):
    eng, acc = _make_accept(monkeypatch)
    snaps = {101: _snap("三音"), 202: _snap("希伊·珂琳娜")}
    yesnos = {202: [_open(TELE_PROMPT)] * 4}
    taps = _wire(acc, snaps, yesnos, parties={202: {"available": False, "in_party": None, "members": []}})
    for _ in range(3):
        acc._tick()
    assert taps == []

    party = {"available": True, "in_party": True, "members": [{"name": "希伊·珂琳娜"}, {"name": "路人甲"}]}
    yesnos[202] = [_open(TELE_PROMPT)] * 3
    taps = _wire(acc, snaps, yesnos, parties={202: party})
    acc._tick()
    acc._tick()
    assert taps == []
    assert any("三音" in m and "不在队伍内" in m for m in eng.logs)


def test_confirm_failure_presses_only_once_and_clears_after_close(monkeypatch):
    monkeypatch.setattr(engmod, "INVITE_CONFIRM_WAIT", 0.0)
    eng, acc = _make_accept(monkeypatch)
    snaps = {101: _snap("三音"), 202: _snap("希伊·珂琳娜")}
    yesnos = {202: [_open(PARTY_PROMPT)] * 8}
    taps = _wire(acc, snaps, yesnos)
    for _ in range(5):
        acc._tick()
    # 同一弹窗无变化仍开着：默认重试一次，每次 4、4、0 三键，之后不再补按
    one_try = [(202, memmod.INVITE_SELECT_VK), (202, memmod.INVITE_SELECT_VK),
               (202, memmod.INVITE_CONFIRM_VK)]
    assert taps == one_try * 2
    assert any("自动同意失败" in m for m in eng.logs)
    # 弹窗真正消失后状态清理，新弹窗可以再次处理
    yesnos[202] = [CLOSED, _open(PARTY_PROMPT), _open(PARTY_PROMPT), CLOSED]
    acc._tick()
    acc._tick()
    acc._tick()
    assert len(taps) == 12  # 新弹窗同样重试一次（每次 3 键）


def test_confirm_stops_without_retry_when_prompt_changes(monkeypatch):
    eng, acc = _make_accept(monkeypatch)
    snaps = {101: _snap("三音"), 202: _snap("希伊·珂琳娜")}
    reject_prompt = "确定要拒绝三音\x02\x12\x02Y\x03白金幻象发来的组队邀请吗？"
    yesnos = {202: [_open(PARTY_PROMPT), _open(PARTY_PROMPT), _open(reject_prompt)]}
    taps = _wire(acc, snaps, yesnos)
    acc._tick()
    acc._tick()
    assert taps == [(202, memmod.INVITE_SELECT_VK), (202, memmod.INVITE_SELECT_VK),
                    (202, memmod.INVITE_CONFIRM_VK)]
    assert any("自动同意失败" in m for m in eng.logs)
    assert sum(1 for m in eng.logs if "自动同意失败" in m) == 1


def test_switches_off_and_unreadable_popup_do_nothing(monkeypatch):
    eng, acc = _make_accept(monkeypatch)
    snaps = {101: _snap("三音"), 202: _snap("希伊·珂琳娜")}
    yesnos = {202: [_open(PARTY_PROMPT)] * 4}
    taps = _wire(acc, snaps, yesnos)
    eng.auto_accept_party_invite = False
    eng.auto_accept_teleport_invite = False
    for _ in range(2):
        acc._tick()
    assert taps == []

    eng.auto_accept_party_invite = True
    yesnos[202] = [
        {"available": True, "open": True, "prompt": "", "reason": "无法读取 SelectYesno 提示文本"}] * 4
    for _ in range(3):
        acc._tick()
    assert taps == []
    assert any("无法读取弹窗文本" in eng.invite_status for _ in [0])

    yesnos[202] = [{"available": False, "open": None, "prompt": "", "reason": "err"}] * 3
    for _ in range(2):
        acc._tick()
    assert taps == []
