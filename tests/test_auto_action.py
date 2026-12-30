# -*- coding: utf-8 -*-
"""自动应答基础能力测试：统一延迟配置、后台光标固定在多流程/前后台切换下的行为。"""
import queue
import random
from types import SimpleNamespace

from keysync import config
from keysync import engine as engmod


# -------------------- 统一延迟：sanitize 与取值 --------------------
def test_sanitize_auto_delay_mode_and_seconds():
    assert config.sanitize_auto_delay_mode("fixed") == "fixed"
    assert config.sanitize_auto_delay_mode("random") == "random"
    assert config.sanitize_auto_delay_mode("bogus") == "immediate"
    assert config.sanitize_auto_delay_mode(None) == "immediate"
    assert config.sanitize_auto_delay_seconds("7") == 7
    assert config.sanitize_auto_delay_seconds(3.6) == 4
    assert config.sanitize_auto_delay_seconds(0) == config.AUTO_DELAY_DEFAULT_SECONDS
    assert config.sanitize_auto_delay_seconds(11) == config.AUTO_DELAY_DEFAULT_SECONDS
    assert config.sanitize_auto_delay_seconds("abc") == config.AUTO_DELAY_DEFAULT_SECONDS


def test_auto_delay_seconds_for_modes():
    assert config.auto_delay_seconds_for("immediate", 5) == 0.0
    assert config.auto_delay_seconds_for("fixed", 5) == 5.0
    assert config.auto_delay_seconds_for("fixed", 99) == float(config.AUTO_DELAY_DEFAULT_SECONDS)
    rng = random.Random(7)
    a = config.auto_delay_seconds_for("random", 5, rng=rng)
    b = config.auto_delay_seconds_for("random", 5, rng=random.Random(7))
    assert a == b
    assert config.AUTO_DELAY_MIN_SECONDS <= a <= config.AUTO_DELAY_MAX_SECONDS


def test_config_loads_auto_action_keys_and_keeps_old_config_compatible(tmp_path, monkeypatch):
    import json

    cfg = config.default_config()
    assert cfg["auto_confirm_enter_duty"] is False
    assert cfg["auto_leave_duty"] is False
    assert cfg["auto_action_delay_mode"] == "immediate"
    assert cfg["auto_action_delay_seconds"] == config.AUTO_DELAY_DEFAULT_SECONDS
    assert cfg["leave_duty_menu_mods"] == 0
    assert cfg["leave_duty_menu_vk"] == 0x55  # 默认 U，旧配置没有该键也用它

    monkeypatch.setattr(config, "app_dir", lambda: str(tmp_path))
    # 旧配置没有这些键：不产生告警，全部用默认值
    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "auto_accept_party_invite": True,
    }), encoding="utf-8")
    loaded, issues = config.load_config_with_issues()
    assert issues == []
    assert loaded["auto_action_delay_mode"] == "immediate"
    assert loaded["auto_confirm_enter_duty"] is False
    assert loaded["leave_duty_menu_vk"] == 0x55

    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "auto_confirm_enter_duty": True,
        "auto_leave_duty": True,
        "auto_action_delay_mode": "random",
        "auto_action_delay_seconds": 9,
    }), encoding="utf-8")
    loaded, issues = config.load_config_with_issues()
    assert issues == []
    assert loaded["auto_confirm_enter_duty"] is True
    assert loaded["auto_leave_duty"] is True
    assert loaded["auto_action_delay_mode"] == "random"
    assert loaded["auto_action_delay_seconds"] == 9

    (tmp_path / "keysync_config.json").write_text(json.dumps({
        "auto_action_delay_mode": "later",
        "auto_action_delay_seconds": 99,
    }), encoding="utf-8")
    loaded, issues = config.load_config_with_issues()
    assert loaded["auto_action_delay_mode"] == "immediate"
    assert loaded["auto_action_delay_seconds"] == config.AUTO_DELAY_DEFAULT_SECONDS
    text = "\n".join(issues)
    assert "auto_action_delay_mode" in text and "auto_action_delay_seconds" in text


def test_set_auto_actions_bumps_epoch_only_on_delay_change():
    eng = engmod.SyncEngine(queue.Queue())
    epoch = eng._auto_delay_epoch
    eng.set_auto_actions(True, False, "immediate", config.AUTO_DELAY_DEFAULT_SECONDS)
    assert eng._auto_delay_epoch == epoch  # 默认值不变不刷新版本号
    eng.set_auto_actions(True, False, "fixed", config.AUTO_DELAY_DEFAULT_SECONDS)
    assert eng._auto_delay_epoch == epoch + 1
    eng.set_auto_actions(True, False, "fixed", config.AUTO_DELAY_DEFAULT_SECONDS)
    assert eng._auto_delay_epoch == epoch + 1  # 同值重复设置不刷新
    eng.set_auto_actions(False, True, "fixed", 8)
    assert eng._auto_delay_epoch == epoch + 2
    assert eng.auto_confirm_enter_duty is False
    assert eng.auto_leave_duty is True
    assert eng.auto_action_delay_seconds == 8


# -------------------- 后台光标固定 --------------------
def _make_engine(monkeypatch, fg):
    eng = engmod.SyncEngine(queue.Queue())
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        IsWindow=lambda h: True, GetForegroundWindow=lambda: fg[0]))
    pins = []
    monkeypatch.setattr(eng, "_set_client_cursor_pin",
                        lambda h, enabled: pins.append((h, enabled)))
    monkeypatch.setattr(engmod, "release_cursor_clip", lambda: None)
    return eng, pins


def test_cursor_guard_only_pins_background_window(monkeypatch):
    fg = [500]
    eng, pins = _make_engine(monkeypatch, fg)
    assert eng.begin_cursor_guard(111, "invite") is True
    assert pins == [(111, True)]
    # 前台窗口绝不固定
    assert eng.begin_cursor_guard(500, "invite") is False
    assert (500, True) not in pins


def test_cursor_guard_refcount_between_flows(monkeypatch):
    fg = [500]
    eng, pins = _make_engine(monkeypatch, fg)
    eng.begin_cursor_guard(111, "teleport")
    eng.begin_cursor_guard(111, "invite")
    assert eng.cursor_guard_active(111) is True
    assert eng.end_cursor_guard(111, "teleport") is True  # 仍有 invite 持有
    assert (111, False) not in pins
    assert eng.end_cursor_guard(111, "invite") is False
    assert pins[-1] == (111, False)


def test_cursor_guard_unpins_when_window_becomes_foreground(monkeypatch):
    fg = [500]
    eng, pins = _make_engine(monkeypatch, fg)
    eng.begin_cursor_guard(111, "duty_confirm")
    fg[0] = 111
    eng._sync_all_cursor_guards()
    assert pins[-1] == (111, False)
    fg[0] = 500
    eng._sync_all_cursor_guards()
    assert pins[-1] == (111, True)


def test_cursor_guard_cleared_on_stop_and_target_removal(monkeypatch):
    fg = [500]
    eng, pins = _make_engine(monkeypatch, fg)
    eng.begin_cursor_guard(111, "leave_duty")
    eng._drop_cursor_guards([111], "窗口已关闭")
    assert eng.cursor_guard_active(111) is False
    assert pins[-1] == (111, False)
    eng.begin_cursor_guard(222, "leave_duty")
    eng._clear_all_cursor_pins()
    assert eng.cursor_guard_active(222) is False


def test_teleport_hold_uses_shared_cursor_guard(monkeypatch):
    fg = [500]
    eng, pins = _make_engine(monkeypatch, fg)
    eng.calibrator = None
    monkeypatch.setattr(eng, "_release_target", lambda *a, **k: None)
    assert eng.begin_teleport_hold(111) is True
    assert eng.cursor_guard_active(111) is True
    assert (111, True) in pins
    eng.end_teleport_hold(111)
    assert eng.cursor_guard_active(111) is False
    assert pins[-1] == (111, False)


# -------------------- 邀请确认的延迟等待 --------------------
def _make_accepter(delay_mode="fixed", delay_seconds=2, prompt="确定要加入三音的小队吗？"):
    eng = engmod.SyncEngine(queue.Queue())
    eng.teleport_main_name = "三音"
    eng.teleport_alt_name = "希伊·珂琳娜"
    eng.set_auto_actions(False, False, delay_mode, delay_seconds)
    acc = engmod.AutoInviteAccepter(eng)
    state = {"prompt": prompt}
    acc._yesno_for = lambda hwnd: {"available": True, "open": True, "prompt": state["prompt"]}
    sent = []
    acc._send_confirm = lambda *a, **k: sent.append((a, k))
    snap = {"ok": True, "loaded": True, "dead": False, "in_combat": False}
    args = (111, snap, "希伊·珂琳娜", snap, "三音", "三音", "希伊·珂琳娜", True, True, False)
    return eng, acc, state, sent, args


def test_invite_confirm_waits_for_delay_then_sends():
    _eng, acc, _state, sent, args = _make_accepter()
    for _ in range(4):
        acc._check_window(*args)
    assert sent == []  # 连续稳定读取后只开始等待
    assert 111 in acc._waits
    acc._waits[111]["deadline"] = 0.0  # 模拟等待时间到
    acc._check_window(*args)
    assert len(sent) == 1


def test_invite_wait_cancelled_when_prompt_changes():
    _eng, acc, state, sent, args = _make_accepter()
    acc._check_window(*args)
    acc._check_window(*args)
    assert 111 in acc._waits
    state["prompt"] = "确定要放弃任务吗？"  # 变成其他确认框
    acc._check_window(*args)
    assert 111 not in acc._waits
    assert sent == []


def test_invite_wait_dropped_when_delay_config_changes():
    eng, acc, _state, sent, _args = _make_accepter()
    acc._waits[111] = {"key": ("party", "x", "y"), "deadline": 1e18}
    acc._delay_epoch = eng._auto_delay_epoch
    eng.set_auto_actions(False, False, "random", 2)
    acc._sync_delay_epoch()
    assert acc._waits == {}
    assert sent == []


def test_invite_immediate_mode_sends_without_wait():
    _eng, acc, _state, sent, args = _make_accepter(delay_mode="immediate")
    acc._check_window(*args)
    assert sent == []
    acc._check_window(*args)  # 第二次稳定读取后立即发送
    assert len(sent) == 1
    assert acc._waits == {}


# -------------------- 进入副本确认窗 / 退本确认文本 --------------------
def test_contents_finder_confirm_state_visibility_and_name():
    from keysync import memory as memmod

    class _M:
        _ready = True

        def _loaded_addon_ptrs(self):
            return [0x9000]

        def _addon_name(self, ptr):
            return memmod.ADDON_CONTENTS_FINDER_CONFIRM_NAME

        def u32(self, addr):
            return 1 << 20  # 只置可见位

        def _read_yesno_prompt(self, addon):
            return "水妖幻园多恩美格禁园"

        contents_finder_confirm_state = memmod.FF14Memory.contents_finder_confirm_state

    m = _M()
    st = m.contents_finder_confirm_state()
    assert st["available"] is True and st["open"] is True
    assert st["name"] == "水妖幻园多恩美格禁园"
    m.u32 = lambda addr: 0  # 界面存在但不可见：视为没有弹窗
    st = m.contents_finder_confirm_state()
    assert st["available"] is True and st["open"] is False
    m._loaded_addon_ptrs = lambda: []  # 界面未加载
    st = m.contents_finder_confirm_state()
    assert st["open"] is False


# -------------------- 自动确认进入副本 / 自动退本 --------------------
def _duty_snap(terr=821, loaded=True, dead=False, combat=False):
    return {"ok": True, "loaded": loaded, "dead": dead, "in_combat": combat, "territory": terr}


def _menu(is_open):
    """addon_window_state 的假返回：任务菜单开/关。"""
    return {"available": True, "open": is_open, "found": "ContentsFinder" if is_open else "",
            "visible": ["ContentsFinder"] if is_open else [], "reason": ""}


def _make_duty(monkeypatch, delay_mode="immediate", delay_seconds=3):
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        IsWindow=lambda h: True, GetForegroundWindow=lambda: 500,
        MapVirtualKeyW=lambda vk, t: 0))
    eng = engmod.SyncEngine(queue.Queue())
    eng.teleport_main_name = "三音"
    eng.teleport_alt_name = "希伊·珂琳娜"
    eng.set_auto_actions(True, True, delay_mode, delay_seconds)
    helper = engmod.AutoDutyHelper(eng)
    helper.confirm_states = {}
    helper._confirm_for = lambda hwnd: helper.confirm_states.get(
        hwnd, {"available": True, "open": False, "name": ""})
    helper.snapshots = {}
    helper._snapshot = lambda hwnd: helper.snapshots.get(hwnd)
    helper._party_pair_ok = lambda *a: (True, "")
    return eng, helper


def test_enter_duty_needs_two_stable_reads_then_confirms(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    helper.confirm_states[111] = {"available": True, "open": True, "name": "水妖幻园多恩美格禁园"}
    sent = []
    helper._send_enter_inner = lambda *a: (sent.append(a), True)[1]
    snap = _duty_snap()
    helper._check_enter(111, snap, "三音", 0.0)
    assert sent == []
    helper._check_enter(111, snap, "三音", 0.0)
    assert len(sent) == 1
    # 同一确认窗不重复按；确认窗关闭后标记自动失效
    helper._check_enter(111, snap, "三音", 0.0)
    assert len(sent) == 1
    helper.confirm_states[111] = {"available": True, "open": False, "name": ""}
    helper._check_enter(111, snap, "三音", 0.0)
    assert 111 not in helper._enter_sent


def test_enter_duty_waits_for_delay_then_confirms(monkeypatch):
    _eng, helper = _make_duty(monkeypatch, "fixed", 2)
    helper.confirm_states[111] = {"available": True, "open": True, "name": "水妖幻园多恩美格禁园"}
    sent = []
    helper._send_enter_inner = lambda *a: (sent.append(a), True)[1]
    snap = _duty_snap()
    for _ in range(3):
        helper._check_enter(111, snap, "三音", 0.0)
    assert sent == []
    assert 111 in helper._enter_waits
    helper._enter_waits[111]["deadline"] = 0.0  # 模拟等待时间到
    helper._check_enter(111, snap, "三音", 0.0)
    assert len(sent) == 1


def test_enter_duty_skips_while_dead_or_reading_map(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    helper.confirm_states[111] = {"available": True, "open": True, "name": "水妖幻园多恩美格禁园"}
    sent = []
    helper._send_enter_inner = lambda *a: (sent.append(a), True)[1]
    helper._check_enter(111, _duty_snap(dead=True), "三音", 0.0)
    helper._check_enter(111, _duty_snap(dead=True), "三音", 0.0)
    helper._check_enter(111, _duty_snap(loaded=False), "三音", 0.0)
    helper._check_enter(111, _duty_snap(loaded=False), "三音", 0.0)
    assert sent == []
    assert helper._enter_pending == {}


def test_enter_duty_sends_tested_key_sequence(monkeypatch):
    """真机实测：「参加」不是默认焦点，小键盘 0 → 4 → 0 才能进本。"""
    _eng, helper = _make_duty(monkeypatch)
    taps = []
    helper._tap = lambda hwnd, vk: (taps.append(vk), True)[1]

    def confirm(hwnd):
        if len(taps) >= len(engmod.DUTY_ENTER_VKS):
            return {"available": True, "open": False, "name": ""}
        return {"available": True, "open": True, "name": "水妖幻园多恩美格禁园"}

    helper._confirm_for = confirm
    assert helper._send_enter_inner(111, "三音", "水妖幻园多恩美格禁园") is True
    assert taps == list(engmod.DUTY_ENTER_VKS)


def test_enter_duty_does_nothing_when_state_unreadable(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    helper._confirm_for = lambda hwnd: {"available": False, "open": None, "name": ""}
    sent = []
    helper._send_enter_inner = lambda *a: (sent.append(a), True)[1]
    snap = _duty_snap()
    for _ in range(3):
        helper._check_enter(111, snap, "三音", 0.0)
    assert sent == []


def test_duty_zone_armed_requires_same_restricted_territory():
    armed, terr, _reason = engmod.duty_zone_armed(_duty_snap(), _duty_snap())
    assert armed is True and terr == 821
    armed, _terr, reason = engmod.duty_zone_armed(_duty_snap(1191), _duty_snap(1191))
    assert armed is False and "开放地图" in reason
    assert engmod.duty_zone_armed(_duty_snap(), _duty_snap(terr=822))[0] is False
    assert engmod.duty_zone_armed(_duty_snap(dead=True), _duty_snap())[0] is False
    assert engmod.duty_zone_armed(_duty_snap(combat=True), _duty_snap())[0] is False
    assert engmod.duty_zone_armed(_duty_snap(loaded=False), _duty_snap())[0] is False
    assert engmod.duty_zone_armed(None, _duty_snap())[0] is False


def test_leave_duty_arms_then_sends_after_main_leaves(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    win = {"三音": (111, _duty_snap()), "希伊·珂琳娜": (222, _duty_snap())}
    helper._check_leave(0.0, win, "三音", "希伊·珂琳娜")
    assert helper._leave.get("phase") == "armed"
    win["三音"] = (111, _duty_snap(terr=1191))  # 主号离开副本回到开放地图
    helper._check_leave(1.0, win, "三音", "希伊·珂琳娜")
    assert helper._leave.get("phase") == "wait"
    sent = []
    helper._send_leave = lambda *a: (sent.append(a), True)[1]
    # 主号已在开放地图、小号仍在副本：按 hwnd 返回各自快照
    helper._snapshot = lambda hwnd: _duty_snap(terr=1191) if hwnd == 111 else _duty_snap()
    helper._check_leave(2.0, win, "三音", "希伊·珂琳娜")
    assert sent == [(222, 821, "希伊·珂琳娜")]
    assert helper._leave == {}


def test_leave_duty_keeps_arm_when_main_window_temporarily_missing(monkeypatch):
    """主号退本时的读图会让窗口短暂读不到：布防不能被清掉，持续不可见才按“已离开”推进。"""
    _eng, helper = _make_duty(monkeypatch)
    win = {"三音": (111, _duty_snap()), "希伊·珂琳娜": (222, _duty_snap())}
    helper._check_leave(0.0, win, "三音", "希伊·珂琳娜")
    assert helper._leave.get("phase") == "armed"
    del win["三音"]
    helper._check_leave(1.0, win, "三音", "希伊·珂琳娜")
    assert helper._leave.get("phase") == "armed"  # 不清布防
    helper._check_leave(6.0, win, "三音", "希伊·珂琳娜")  # 持续 5 秒不可见
    assert helper._leave.get("phase") == "wait"


def test_leave_duty_treats_main_loading_as_left_after_settle(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    win = {"三音": (111, _duty_snap()), "希伊·珂琳娜": (222, _duty_snap())}
    helper._check_leave(0.0, win, "三音", "希伊·珂琳娜")
    win["三音"] = (111, _duty_snap(loaded=False))
    helper._check_leave(1.0, win, "三音", "希伊·珂琳娜")  # 刚布防 1 秒：不算离开
    assert helper._leave.get("phase") == "armed"
    helper._check_leave(3.0, win, "三音", "希伊·珂琳娜")  # 过了稳定期：读图即视为离开
    assert helper._leave.get("phase") == "wait"


def test_duty_helper_busy_reflects_leave_state(monkeypatch):
    """自动传送据此让位：退本布防/发送期间算忙。"""
    _eng, helper = _make_duty(monkeypatch)
    assert helper.busy() is False
    win = {"三音": (111, _duty_snap()), "希伊·珂琳娜": (222, _duty_snap())}
    helper._check_leave(0.0, win, "三音", "希伊·珂琳娜")
    assert helper.busy() is True


def test_leave_duty_disarms_when_alt_leaves_first(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    win = {"三音": (111, _duty_snap()), "希伊·珂琳娜": (222, _duty_snap())}
    helper._check_leave(0.0, win, "三音", "希伊·珂琳娜")
    assert helper._leave.get("phase") == "armed"
    win["希伊·珂琳娜"] = (222, _duty_snap(terr=1191))  # 小号先退出副本
    helper._check_leave(1.0, win, "三音", "希伊·珂琳娜")
    assert helper._leave == {}


def test_leave_duty_cancels_when_alt_is_not_safe(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    win = {"三音": (111, _duty_snap(terr=1191)), "希伊·珂琳娜": (222, _duty_snap())}
    helper._leave = {"alt_h": 222, "alt_name": "希伊·珂琳娜", "terr": 821,
                     "phase": "wait", "deadline": 0.0}
    sent = []
    helper._send_leave = lambda *a: (sent.append(a), True)[1]
    helper._snapshot = lambda hwnd: _duty_snap(dead=True)
    helper._check_leave(1.0, win, "三音", "希伊·珂琳娜")
    assert sent == []
    assert helper._leave == {}


def test_leave_duty_cancels_when_alt_already_left(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    win = {"三音": (111, _duty_snap(terr=1191)), "希伊·珂琳娜": (222, _duty_snap(terr=1191))}
    helper._leave = {"alt_h": 222, "alt_name": "希伊·珂琳娜", "terr": 821,
                     "phase": "wait", "deadline": 0.0}
    sent = []
    helper._send_leave = lambda *a: (sent.append(a), True)[1]
    helper._snapshot = lambda hwnd: _duty_snap(terr=1191)
    helper._check_leave(1.0, win, "三音", "希伊·珂琳娜")
    assert sent == []
    assert helper._leave == {}


def test_leave_duty_not_armed_outside_duty_or_without_party(monkeypatch):
    _eng, helper = _make_duty(monkeypatch)
    open_win = {"三音": (111, _duty_snap(terr=1191)), "希伊·珂琳娜": (222, _duty_snap(terr=1191))}
    helper._check_leave(0.0, open_win, "三音", "希伊·珂琳娜")
    assert helper._leave == {}
    helper._party_pair_ok = lambda *a: (False, "主号与小号不在同一队伍中")
    duty_win = {"三音": (111, _duty_snap()), "希伊·珂琳娜": (222, _duty_snap())}
    helper._check_leave(0.0, duty_win, "三音", "希伊·珂琳娜")
    assert helper._leave == {}


def test_leave_duty_sends_nav_first_without_menu_key(monkeypatch):
    """同步通常已经替小号把任务菜单打开：先直接发导航，一次成功就绝不补按菜单键。"""
    eng, helper = _make_duty(monkeypatch)
    posted = []
    monkeypatch.setattr(eng, "_post_key_combo",
                        lambda hwnd, mods, vk, slow=False: (posted.append(vk), True)[1])
    taps = []
    helper._tap = lambda hwnd, vk: (taps.append(vk), True)[1]
    helper._snapshot = lambda hwnd: _duty_snap(terr=1191)
    assert helper._send_leave_inner(222, 821, "希伊·珂琳娜") is True
    assert posted == []  # 不发菜单键
    assert taps == list(engmod.DUTY_LEAVE_NAV_VKS)


def test_leave_duty_retries_with_menu_key_after_failed_nav(monkeypatch):
    """导航没生效才补按一次任务菜单键（借前台），再发一遍导航。"""
    eng, helper = _make_duty(monkeypatch)
    posted = []
    monkeypatch.setattr(eng, "_post_key_combo",
                        lambda hwnd, mods, vk, slow=False: (posted.append((hwnd, mods, vk)), True)[1])
    taps = []
    helper._tap = lambda hwnd, vk: (taps.append(vk), True)[1]
    left = {"n": 0}

    def snap(hwnd):
        left["n"] += 1
        # 第一次等待（10 秒无变化）后再给答案：第二遍导航后才算离开
        return _duty_snap() if len(taps) < 8 else _duty_snap(terr=1191)

    helper._snapshot = snap
    assert helper._send_leave_inner(222, 821, "希伊·珂琳娜") is True
    assert posted == [(222, 0, 0x55)]  # 默认 U，只补一次
    assert taps == list(engmod.DUTY_LEAVE_NAV_VKS) * 2


def test_leave_duty_reports_failure_when_map_unchanged(monkeypatch):
    eng, helper = _make_duty(monkeypatch)
    monkeypatch.setattr(eng, "_post_key_combo", lambda *a, **k: True)
    helper._duty_menu_state = lambda hwnd: _menu(None)
    helper._wait_duty_menu = lambda hwnd, want, timeout: True
    monkeypatch.setattr(engmod, "DUTY_LEAVE_VERIFY_WAIT", 0.05)
    monkeypatch.setattr(engmod, "DUTY_RETRY_GAP", 0.0)
    taps = []
    helper._tap = lambda hwnd, vk: (taps.append(vk), True)[1]
    helper._snapshot = lambda hwnd: _duty_snap()  # 一直停在副本里
    assert helper._send_leave_inner(222, 821, "希伊·珂琳娜") is False
    assert taps == list(engmod.DUTY_LEAVE_NAV_VKS) * 2 + [0x1B]  # 两次尝试后按 ESC 收菜单


def test_set_leave_duty_key_sanitizes():
    eng = engmod.SyncEngine(queue.Queue())
    assert (eng.leave_duty_menu_mods, eng.leave_duty_menu_vk) == (0, 0x55)  # 默认 U
    eng.set_leave_duty_key(0, 0x56)
    assert (eng.leave_duty_menu_mods, eng.leave_duty_menu_vk) == (0, 0x56)
    eng.set_leave_duty_key(0, 0)  # 0 = 未设置
    assert eng.leave_duty_menu_vk == 0
    eng.set_leave_duty_key(99, 9999)  # 非法值回退默认 U
    assert (eng.leave_duty_menu_mods, eng.leave_duty_menu_vk) == (0, 0x55)

