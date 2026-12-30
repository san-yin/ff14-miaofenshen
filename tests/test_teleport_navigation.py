# -*- coding: utf-8 -*-
"""自动传送落地等待/确认补按/落点不符与前台切换取消的单元测试（不访问游戏）。"""
import queue
import struct
import threading
from types import SimpleNamespace

from keysync import engine as engmod
from keysync import memory as memmod


class _FakeTime:
    def __init__(self):
        self.t = 100.0

    def perf_counter(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class _FakeEngine:
    def __init__(self):
        self.enabled = True
        self.teleport_status = ""
        self.events = queue.Queue()
        self.lock = threading.RLock()
        self.logs = []

    def log(self, msg):
        self.logs.append(msg)


def _make_tp():
    eng = _FakeEngine()
    at = engmod.AutoTeleporter(eng)
    at._stop = threading.Event()
    at._abort = threading.Event()
    return eng, at


def _seq_snapshot(seq):
    """返回按序列吐快照的函数，序列用完后重复最后一项。"""
    state = {"i": 0}

    def snapshot(_hwnd):
        i = state["i"]
        item = seq[min(i, len(seq) - 1)]
        state["i"] += 1
        return item

    return snapshot


def _snap(map_id, loaded=True, teleporting=False, territory=0):
    return {"ok": True, "map_id": map_id, "territory": territory, "loaded": loaded,
            "teleporting": teleporting}


ENTRY = {"map_id": 12, "territory": 129, "label": "利姆萨·罗敏萨下层甲板"}


def test_wait_landing_wrong_map_fails_fast(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 20.0)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([
        _snap(2, loaded=True, territory=132),      # 起点
        _snap(2, loaded=False, territory=132),     # 读图中
        _snap(364, loaded=True, territory=641),    # 落到白银乡（非目标）
    ])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    t0 = fake_time.t
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=False, start_map=2, start_territory=132)
    assert ok is False
    assert "落点不符" in msg and "364" in msg
    assert fake_time.t - t0 < 2.0  # 不应等到 30 秒超时
    assert taps == []


def test_wait_landing_success_after_loading(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([
        _snap(2, loaded=False, teleporting=True, territory=132),
        _snap(2, loaded=False, territory=132),
        _snap(12, loaded=True, territory=129),
    ])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is True
    assert "自动传送完成" in msg and "地图 ID 12" in msg
    assert taps == []  # 读图开始后不再补按


def test_wait_landing_retry_once_at_10s_then_timeout(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 15.0)
    monkeypatch.setattr(engmod, "TELEPORT_RETRY_GRACE", 10.0)
    monkeypatch.setattr(engmod, "TELEPORT_CONFIRM_RETRIES", 1)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([_snap(2, loaded=True, territory=132)])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    t0 = fake_time.t
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is False
    assert "等待落地校验超时" in msg
    assert taps == [engmod.TELEPORT_NAV_OK_VK]  # 只在 10 秒宽限后补按一次
    assert 14.0 <= fake_time.t - t0 <= 16.5


def test_confirm_sent_not_cancelled_by_foreground_switch(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([
        _snap(2, loaded=False, teleporting=True, territory=132),
        _snap(12, loaded=True, territory=129),
    ])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    at._aborted = lambda: True  # 模拟确认后前台切到别的窗口
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is True
    assert "自动传送完成" in msg
    assert taps == []


def test_wait_landing_does_not_touch_confirm_during_cast(monkeypatch):
    # 已读图/进入传送流程后，即使超过宽限期也不应补按确认
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 12.0)
    monkeypatch.setattr(engmod, "TELEPORT_RETRY_GRACE", 2.0)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([_snap(2, loaded=False, teleporting=True, territory=132)])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    ok, _msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                                allow_retry=True, start_map=2, start_territory=132)
    assert ok is False
    assert taps == []


def test_wait_landing_no_retry_once_teleport_started(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 2.0)
    _eng, at = _make_tp()
    at._snapshot = _seq_snapshot([_snap(2, loaded=True, teleporting=True, territory=132)])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is False
    assert "等待落地校验超时" in msg
    assert taps == []  # 已进入咏唱/传送流程后不再补按确认


def test_tap_timings_not_too_fast():
    # 防止再退回 12/16ms 的极快连按；当前在只隔离目标窗口前提下保持约 160ms/步
    assert engmod.TELEPORT_NAV_HOLD >= 0.08
    assert engmod.TELEPORT_NAV_GAP >= 0.06
    assert engmod.TELEPORT_NAV_HOLD + engmod.TELEPORT_NAV_GAP >= 0.15
    assert engmod.TELEPORT_NAV_SETTLE >= 0.2


# -------------------- A 阶段：fail-closed 与目标窗口级隔离 --------------------
def test_begin_teleport_hold_isolates_only_target_window(monkeypatch):
    eng = engmod.SyncEngine(queue.Queue())
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(IsWindow=lambda h: True))
    calls = []
    monkeypatch.setattr(eng, "_release_target",
                        lambda hwnd, reason="": calls.append(("target", hwnd, reason)))
    monkeypatch.setattr(eng, "_release_all", lambda reason="": calls.append(("all", reason)))
    monkeypatch.setattr(eng, "_release_side_buttons",
                        lambda hwnd=None, reason="": calls.append(("side", hwnd, reason)))
    eng.calibrator = SimpleNamespace(
        disengage_window=lambda hwnd, reason="": calls.append(("cal", hwnd, reason)))
    assert eng.begin_teleport_hold(123) is True
    assert 123 in eng._teleport_hold and 456 not in eng._teleport_hold
    # 只隔离目标窗口：不调用全局 _release_all，也不释放其他跟随者的按键/侧键
    assert calls == [("cal", 123, "自动传送中"), ("target", 123, "自动传送隔离目标窗口")]
    eng.end_teleport_hold(123)
    assert not eng._teleport_hold


def test_handle_key_holds_only_teleport_target_other_followers_sync(monkeypatch):
    eng = engmod.SyncEngine(queue.Queue())
    eng.enabled = True
    eng.targets = [1, 2, 3]
    eng._teleport_hold.add(2)
    posted = []
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        GetForegroundWindow=lambda: 1, IsWindow=lambda h: True))
    monkeypatch.setattr(eng, "_dispatch_post", lambda items: posted.extend(items) or [])
    # 主号 W 按下：被传送目标 2 不接收，其他跟随者 3 照常同步
    assert eng._handle_key(0x57, 0x11, False, False, False) is False
    down = [it[0] for it in posted if it[5] is False and it[1] == 0x57]
    assert down == [3]
    assert 2 not in eng._sent_down and 3 in eng._sent_down
    # 抬起也只发给 3
    posted.clear()
    assert eng._handle_key(0x57, 0x11, False, False, True) is False
    up = [it[0] for it in posted if it[5] is True and it[1] == 0x57]
    assert up == [3]


def test_teleport_active_three_state():
    mem = memmod.FF14Memory.__new__(memmod.FF14Memory)
    mem._ready = True
    mem.telepo = 0
    assert mem.teleport_active() is None  # Telepo 指针缺失 -> 未知
    mem.telepo = 0x2000
    mem.read = lambda addr, size: b"\x01" if addr == 0x2000 + memmod.OFF_TELEPO_ACTIVE_REQUEST else b"\x00"
    assert mem.teleport_active() is True
    mem.read = lambda addr, size: b"\x00"
    assert mem.teleport_active() is False

    def boom(addr, size):
        raise OSError("read failed")

    mem.read = boom
    assert mem.teleport_active() is None  # 读取失败 -> 未知，不能当“未开始”


def test_housing_lookup_three_state():
    outdoor_raw = b"\x00\x00\x1b\x00\x81\x02\x34\x04\x1e\x02\xff\xc0\x00\x00\x00\x00"
    indoor_raw = b"\x1e\x00\x1b\x00\x81\x02\x34\x04\x00\x00\x00\x00\x03\x37\x41\x57"

    def make_mem(handler, ptr=0x1000):
        mem = memmod.FF14Memory.__new__(memmod.FF14Memory)
        mem._ready = True
        mem.housing_manager_ptr = ptr
        mem.read = handler
        return mem

    # 指针缺失 -> 未知
    mem = make_mem(lambda addr, size: b"", ptr=0)
    assert mem.housing_lookup() == ("unavailable", None)
    assert mem.housing_state() is None
    # 不在住宅区（Current 为 0）-> outside
    mem = make_mem(lambda addr, size: struct.pack("<QQQ", 0, 0, 0))
    assert mem.housing_lookup() == ("outside", None)
    assert mem.housing_state() is None
    # 室外部队房门口 -> ok
    def outdoor_read(addr, size):
        if addr == 0x1000:
            return struct.pack("<QQQ", 0x2000, 0x2000, 0)
        if addr == 0x2000 + memmod.OFF_HOUSING_HOUSE_ID:
            return outdoor_raw
        raise OSError("unexpected")

    status, st = make_mem(outdoor_read).housing_lookup()
    assert status == "ok" and st["house_key"] == (641, 28, 31)
    # 室内 -> ok（indoor 标记）
    def indoor_read(addr, size):
        if addr == 0x1000:
            return struct.pack("<QQQ", 0x3000, 0, 0x3000)
        if addr == 0x3000 + memmod.OFF_HOUSING_HOUSE_ID:
            return indoor_raw
        raise OSError("unexpected")

    status, st = make_mem(indoor_read).housing_lookup()
    assert status == "ok" and st["indoor"] and st["house_key"] == (641, 28, 31)
    # Current 与室外/室内都不匹配或读失败 -> unavailable（未知）
    mem = make_mem(lambda addr, size: struct.pack("<QQQ", 0x4000, 0x2000, 0))
    assert mem.housing_lookup() == ("unavailable", None)

    def boom(addr, size):
        raise OSError("read failed")

    assert make_mem(boom).housing_lookup() == ("unavailable", None)


def test_wait_landing_unknown_teleport_flag_does_not_retry(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 2.0)
    monkeypatch.setattr(engmod, "TELEPORT_RETRY_GRACE", 0.5)
    _eng, at = _make_tp()
    snap = _snap(2, loaded=True, territory=132)
    snap["teleporting"] = None
    at._snapshot = _seq_snapshot([snap])
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is False and "等待落地校验超时" in msg
    assert taps == []  # 传送状态未知时 fail-closed，不补按确认


def test_wait_landing_aborts_on_combat_or_death(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    _eng, at = _make_tp()
    at._main_hwnd = 1
    at._active_hwnd = 123
    at._snapshot = lambda h: {"ok": True, "in_combat": (h == 1), "dead": False} if h in (1, 123) else None
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    ok, msg = at._wait_landing(123, ENTRY, "利姆萨·罗敏萨下层甲板",
                               allow_retry=True, start_map=2, start_territory=132)
    assert ok is False and "战斗/死亡" in msg
    assert taps == []


def test_run_teleport_aborts_before_keys_on_combat():
    _eng, at = _make_tp()
    at._main_hwnd = 1
    at._active_hwnd = 123
    at._snapshot = lambda h: {"ok": True, "in_combat": (h == 1), "dead": False}
    sent = []
    at.engine._post_key_combo = lambda *a, **k: sent.append(a) or True
    ok, msg = at._run_teleport(
        123, {"map_id": 12, "territory": 129, "label": "x"}, 0, 1, 0, 0x60,
        {"name": "大号", "map_id": 12}, {"name": "小号", "map_id": 15})
    assert ok is False and "战斗/死亡" in msg
    assert sent == []


class _TickEngine:
    def __init__(self):
        self.enabled = True
        self.auto_teleport_enabled = True
        self.targets = [101, 202]
        self.follow_mode = False
        self.teleport_mods = 0
        self.teleport_vk = 0x60
        self.teleport_profiles = {}
        self.teleport_main_name = "大号"
        self.teleport_alt_name = "小号"
        self.teleport_bidirectional = True
        self.parked = set()
        self.teleport_status = ""
        self.events = queue.Queue()
        self.lock = threading.RLock()
        self.logs = []
        self._teleport_hold = set()

    def log(self, msg):
        self.logs.append(msg)

    def begin_teleport_hold(self, hwnd):
        self._teleport_hold.add(hwnd)
        return True

    def end_teleport_hold(self, hwnd):
        self._teleport_hold.discard(hwnd)


def _tick_snap(name, map_id, territory=0, loaded=True, teleporting=False,
               in_combat=False, dead=False):
    return {"ok": True, "name": name, "map_id": map_id, "territory": territory,
            "loaded": loaded, "teleporting": teleporting,
            "in_combat": in_combat, "dead": dead}


def _make_tick_tp(monkeypatch, snapshots, housing=None, owned=None, entries=None):
    eng = _TickEngine()
    at = engmod.AutoTeleporter(eng)
    at._stop = threading.Event()
    at._abort = threading.Event()
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        IsWindow=lambda h: True, GetForegroundWindow=lambda: 101))
    at._snapshot = lambda h: snapshots.get(h)
    at._housing_lookup_for = lambda h: (housing or {}).get(h, ("outside", None))
    at._owned_housing_for = lambda h: (owned or {}).get(h, {})
    at._teleport_list_for = lambda h: (entries or {}).get(h)
    runs = []
    at._run_teleport = lambda *a, **k: runs.append((a, k, set(eng._teleport_hold))) or (True, "自动传送完成")
    return eng, at, runs


def test_tick_blocks_when_controller_teleport_flag_unknown(monkeypatch):
    eng, at, runs = _make_tick_tp(monkeypatch, {
        101: _tick_snap("大号", 2, 132, teleporting=None),
        202: _tick_snap("小号", 15, 134),
    })
    at._tick()
    assert runs == []
    assert "无法读取控制角色传送状态" in eng.teleport_status
    assert eng._teleport_hold == set()


def test_tick_blocks_controller_map_zero_transition(monkeypatch):
    eng, at, runs = _make_tick_tp(monkeypatch, {
        101: _tick_snap("大号", 0, 132),
        202: _tick_snap("小号", 15, 134),
    }, housing={101: ("outside", None)})
    at._tick()
    assert runs == []
    assert "地图 ID 为 0" in eng.teleport_status


def test_tick_blocks_when_housing_lookup_unavailable_in_housing(monkeypatch):
    eng, at, runs = _make_tick_tp(monkeypatch, {
        101: _tick_snap("大号", 364, 641),
        202: _tick_snap("小号", 15, 134),
    }, housing={101: ("unavailable", None)})
    at._tick()
    assert runs == []
    assert "无法读取住宅区信息" in eng.teleport_status


def test_tick_blocks_when_live_teleport_list_missing_without_config_fallback(monkeypatch):
    eng, at, runs = _make_tick_tp(monkeypatch, {
        101: _tick_snap("大号", 12, 129),
        202: _tick_snap("小号", 15, 134),
    }, entries={202: None})
    eng.teleport_profiles = {"小号": {"unlocked": [52], "housing": []}}
    # 已稳定确认异图（超过 TELEPORT_STABLE），进入执行前必须读取实时列表
    at._mismatch[202] = ((12, 129, 15, 134, "小号"), engmod.time.perf_counter() - 5.0)
    at._tick()
    assert runs == []
    assert "无法读取被传送角色传送列表" in eng.teleport_status
    assert eng._teleport_hold == set()


def test_tick_hints_open_teleport_menu_when_live_list_empty(monkeypatch):
    eng, at, runs = _make_tick_tp(monkeypatch, {
        101: _tick_snap("大号", 12, 129),
        202: _tick_snap("小号", 15, 134),
    }, entries={202: []})
    at._mismatch[202] = ((12, 129, 15, 134, "小号"), engmod.time.perf_counter() - 5.0)
    at._tick()
    assert runs == []
    # 读取成功但列表为空：提示角色打开一次传送菜单，仍然不自动按键
    assert "打开一次传送菜单" in eng.teleport_status
    assert "无法读取" not in eng.teleport_status
    assert eng._teleport_hold == set()


def test_tick_blocks_housing_teleport_when_live_list_missing(monkeypatch):
    home = {"territory": 641, "ward": 28, "plot": 31, "house_key": (641, 28, 31), "apartment": False}
    eng, at, runs = _make_tick_tp(monkeypatch, {
        101: _tick_snap("大号", 364, 641),
        202: _tick_snap("小号", 364, 641),
    }, housing={101: ("ok", home), 202: ("outside", None)},
        owned={202: {"fc": {"territory": 641, "ward": 28, "plot": 31}}},
        entries={202: None})
    at._mismatch[202] = (("house", (641, 28, 31), "小号"), engmod.time.perf_counter() - 5.0)
    at._tick()
    assert runs == []
    assert "无法读取被传送角色传送列表" in eng.teleport_status
    assert eng._teleport_hold == set()


def test_tick_housing_teleport_holds_only_target_during_run(monkeypatch):
    home = {"territory": 641, "ward": 28, "plot": 31, "house_key": (641, 28, 31), "apartment": False}
    fc_entry = {"index": 0, "aetheryte_id": 0, "territory": 641, "estate_type": 0,
                "ward": 0, "plot": 0, "sub_index": 0}
    eng, at, runs = _make_tick_tp(monkeypatch, {
        101: _tick_snap("大号", 364, 641),
        202: _tick_snap("小号", 15, 134),
    }, housing={101: ("ok", home), 202: ("outside", None)},
        owned={202: {"fc": {"territory": 641, "ward": 28, "plot": 31}}},
        entries={202: [fc_entry]})
    at._mismatch[202] = (("house", (641, 28, 31), "小号"), engmod.time.perf_counter() - 5.0)
    at._tick()
    assert len(runs) == 1
    args, kwargs, held_during_run = runs[0]
    assert held_during_run == {202}  # 只隔离被传送的小号窗口
    assert kwargs.get("expect_house_key") == (641, 28, 31)
    assert eng._teleport_hold == set()  # 结束后释放隔离
    assert "自动传送完成" in eng.teleport_status


# -------------------- A2：光标劫持修复与房区默认落点 --------------------
def test_sync_tick_keeps_injected_client_for_teleport_hold(monkeypatch):
    eng = engmod.SyncEngine(queue.Queue())
    eng._running = True
    eng.enabled = True
    eng.sync_mouse = True
    eng.targets = [1, 123]
    eng._last_fg = 1
    eng._was_active = True
    eng._teleport_hold.add(123)
    eng._raw_thread = SimpleNamespace(is_alive=lambda: True)
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        GetForegroundWindow=lambda: 1, IsWindow=lambda h: True))
    client = SimpleNamespace(hwnd=123, pid=999, role="feed", rbutton_sent=False,
                             queue=[], pending_dx=5, pending_dy=6, inflight=None)
    eng._clients = {123: client}
    removed = []
    fed = []
    monkeypatch.setattr(eng, "_remove_client", lambda h, *a, **k: removed.append(h))
    monkeypatch.setattr(eng, "_feed_client", lambda c: fed.append(c.hwnd))
    eng._sync_tick()
    # 隔离期间保留注入客户端（防光标劫持/保留伪造前台），但不喂任何鼠标事件
    assert removed == []
    assert 123 in eng._clients
    assert client.pending_dx == 0 and client.pending_dy == 0
    assert fed == []


def test_tick_blocks_controller_outside_housing_zone_on_housing_map(monkeypatch):
    eng, at, runs = _make_tick_tp(monkeypatch, {
        101: _tick_snap("大号", 364, 641),
        202: _tick_snap("小号", 15, 134),
    }, housing={101: ("outside", None)})
    at._tick()
    assert runs == []
    assert "未读取到有效房屋门牌" in eng.teleport_status


def test_target_at_house_recognizes_default_teleport_landing():
    at = engmod.AutoTeleporter(_FakeEngine())
    controller_home = {"house_key": (641, 28, 31), "indoor": False, "apartment": False}
    controller_snap = {"pos": (-827.2, 2.02, -730.56)}
    target_home = {"territory": 641, "ward": 28, "plot": 0, "house_key": None,
                   "apartment": False, "indoor": False}
    target_snap = {"pos": (-824.69, 2.06, -720.46)}
    # 实测默认传送落点距大号约 10.4 码，HouseUnit=0xFF/plot=0
    assert at._target_at_house(target_snap, target_home, (641, 28, 31),
                               controller_home, controller_snap) is True
    # 同区远处空地不视为已在房屋
    far_snap = {"pos": (-700.0, 2.0, -700.0)}
    assert at._target_at_house(far_snap, target_home, (641, 28, 31),
                               controller_home, controller_snap) is False
    # 精确门牌匹配（门口/屋内）
    exact_home = {"territory": 641, "ward": 28, "plot": 31, "house_key": (641, 28, 31),
                  "apartment": False, "indoor": False}
    assert at._target_at_house({"pos": (0, 0, 0)}, exact_home, (641, 28, 31),
                               controller_home, controller_snap) is True
    # 不同门牌不匹配
    other_home = {"territory": 641, "ward": 28, "plot": 30, "house_key": (641, 28, 30),
                  "apartment": False, "indoor": False}
    assert at._target_at_house(far_snap, other_home, (641, 28, 31),
                               controller_home, controller_snap) is False
    # 主号在屋内：同区默认落点视为已在房屋附近
    indoor_home = {"house_key": (641, 28, 31), "indoor": True, "apartment": False}
    assert at._target_at_house(far_snap, target_home, (641, 28, 31),
                               indoor_home, {"pos": (0, 0, 0)}) is True


def test_tick_treats_default_landing_as_same_house(monkeypatch):
    controller_home = {"territory": 641, "ward": 28, "plot": 31, "house_key": (641, 28, 31),
                       "apartment": False, "indoor": False}
    target_home = {"territory": 641, "ward": 28, "plot": 0, "house_key": None,
                   "apartment": False, "indoor": False}
    cs = _tick_snap("大号", 364, 641)
    cs["pos"] = (-827.2, 2.02, -730.56)
    ts = _tick_snap("小号", 364, 641)
    ts["pos"] = (-824.69, 2.06, -720.46)
    eng, at, runs = _make_tick_tp(monkeypatch, {101: cs, 202: ts},
                                  housing={101: ("ok", controller_home), 202: ("ok", target_home)},
                                  owned={202: {"fc": {"territory": 641, "ward": 28, "plot": 31}}})
    at._tick()
    assert runs == []
    assert "两个角色已在同一房屋" in eng.teleport_status


def test_wait_landing_accepts_house_default_landing_plot_zero(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    _eng, at = _make_tp()
    entry = {"map_id": 364, "territory": 641, "label": "白银乡 部队房屋"}
    at._snapshot = _seq_snapshot([
        _snap(364, loaded=False, teleporting=True, territory=641),
        _snap(364, loaded=True, teleporting=False, territory=641),
    ])
    at._housing_state_for = lambda h: {
        "territory": 641, "ward": 28, "plot": 0, "house_key": None,
        "apartment": False, "indoor": False}
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    menu_state = {"open": True}
    ok, msg = at._wait_landing(
        123, entry, "白银乡 部队房屋", allow_retry=True, start_map=364, start_territory=641,
        expect_house_key=(641, 28, 31), menu_state=menu_state)
    assert ok is True and "自动传送完成" in msg
    assert menu_state["open"] is False and taps == []


def test_wait_landing_house_wrong_ward_fails_fast(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "TELEPORT_LAND_TIMEOUT", 20.0)
    _eng, at = _make_tp()
    entry = {"map_id": 364, "territory": 641, "label": "白银乡 部队房屋"}
    at._snapshot = _seq_snapshot([
        _snap(364, loaded=False, teleporting=True, territory=641),
        _snap(364, loaded=True, teleporting=False, territory=641),
    ])
    at._housing_state_for = lambda h: {
        "territory": 641, "ward": 29, "plot": 0, "house_key": None,
        "apartment": False, "indoor": False}
    at._tap = lambda hwnd, vk: True
    ok, msg = at._wait_landing(
        123, entry, "白银乡 部队房屋", allow_retry=True, start_map=364, start_territory=641,
        expect_house_key=(641, 28, 31))
    assert ok is False and "落点门牌不符" in msg


def test_housing_calibration_gate_same_ward_indoor_rules():
    main = {"territory": 641, "ward": 28, "indoor": False, "house_key": (641, 28, 31)}
    same = {"territory": 641, "ward": 28, "indoor": False, "house_key": None}
    assert engmod.housing_calibration_gate("ok", main, "ok", same) == (True, "")
    other_ward = {"territory": 641, "ward": 11, "indoor": False, "house_key": None}
    allowed, reason = engmod.housing_calibration_gate("ok", main, "ok", other_ward)
    assert allowed is False and "不同住宅区/小区" in reason
    indoor = {"territory": 641, "ward": 28, "indoor": True, "house_key": (641, 28, 31)}
    allowed, reason = engmod.housing_calibration_gate("ok", main, "ok", indoor)
    assert allowed is False and "室内外不同区域" in reason
    allowed, reason = engmod.housing_calibration_gate("ok", main, "unavailable", None)
    assert allowed is False and "住宅区信息不可用" in reason
    assert memmod.CALIB_STUCK_COOLDOWN == 10.0


class _CalibEngine:
    def __init__(self, auto_tp_enabled=False, auto_tp=None):
        self.lock = threading.RLock()
        self.enabled = True
        self.calib_enabled = True
        self.targets = [1, 2]
        self.calib_strategy = "hybrid"
        self.calib_deviation = 3.0
        self.follow_mode = False
        self.parked = set()
        self._teleport_hold = set()
        self.auto_teleport_enabled = auto_tp_enabled
        self.auto_teleporter = auto_tp
        self.calib_status = ""
        self.events = queue.Queue()
        self.logs = []

    def log(self, msg):
        self.logs.append(msg)

    def begin_calibration(self, hwnd):
        pass

    def end_calibration(self, hwnd):
        pass


class _FakeHousingMem:
    def __init__(self, status, state):
        self._res = (status, state)

    def housing_lookup(self):
        return self._res


def _calib_snap(x, z, map_id=364, territory=641):
    return {"ok": True, "loaded": True, "camera": True, "map_id": map_id,
            "territory": territory, "pos": (x, 1.0, z), "dir_h": 0.0}


def _run_calib_tick(monkeypatch, main_hs, target_hs, auto_tp_enabled=False, auto_tp=None):
    eng = _CalibEngine(auto_tp_enabled=auto_tp_enabled, auto_tp=auto_tp)
    cal = engmod.AutoCalibrator(eng)
    snaps = {1: _calib_snap(0.0, 0.0), 2: _calib_snap(10.0, 0.0)}
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        IsWindow=lambda h: True, GetForegroundWindow=lambda: 1, IsIconic=lambda h: False))
    monkeypatch.setattr(engmod, "window_pid", lambda h: {1: 11, 2: 22}.get(h, 0))
    cal._snapshot = lambda h: snaps.get(h)
    cal._memory = {11: _FakeHousingMem(*main_hs), 22: _FakeHousingMem(*target_hs)}
    corrections = []
    cal._correct = lambda hwnd, snap, target, now: corrections.append(hwnd)
    cal._tick()
    return cal, corrections


def test_calibrator_housing_allows_same_ward_but_blocks_other_ward(monkeypatch):
    main = ("ok", {"territory": 641, "ward": 28, "indoor": False, "house_key": (641, 28, 31)})
    other = ("ok", {"territory": 641, "ward": 11, "indoor": False, "house_key": None})
    cal, corrections = _run_calib_tick(monkeypatch, main, other)
    assert corrections == [] and not cal._states.get(2, {}).get("engaged")
    same = ("ok", {"territory": 641, "ward": 28, "indoor": False, "house_key": None})
    cal, corrections = _run_calib_tick(monkeypatch, main, same)
    assert corrections == [2] and cal._states[2]["engaged"] is True


def test_calibrator_housing_yields_to_pending_auto_teleport(monkeypatch):
    main = ("ok", {"territory": 641, "ward": 28, "indoor": False, "house_key": (641, 28, 31)})
    same = ("ok", {"territory": 641, "ward": 28, "indoor": False, "house_key": None})
    fake_at = SimpleNamespace(_target_at_house=lambda *a, **k: False)
    cal, corrections = _run_calib_tick(monkeypatch, main, same, auto_tp_enabled=True, auto_tp=fake_at)
    assert corrections == [] and not cal._states.get(2, {}).get("engaged")
    fake_at2 = SimpleNamespace(_target_at_house=lambda *a, **k: True)
    cal, corrections = _run_calib_tick(monkeypatch, main, same, auto_tp_enabled=True, auto_tp=fake_at2)
    assert corrections == [2] and cal._states[2]["engaged"] is True


def test_cursor_lock_recovery_releases_all_windows_and_forces_ui_foreground(monkeypatch):
    eng = engmod.SyncEngine(queue.Queue())
    eng.enabled = True
    eng.targets = [1, 2]
    eng.ui_hwnd = 777
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        GetForegroundWindow=lambda: 2, ShowWindow=lambda h, n: 1))
    released = []
    focused = []
    clips = []
    monkeypatch.setattr(engmod, "release_window_mouse", lambda h: released.append(h))
    monkeypatch.setattr(engmod, "force_foreground_window", lambda h: focused.append(h) or True)
    monkeypatch.setattr(engmod, "release_cursor_clip", lambda: clips.append(1))
    eng._recover_from_cursor_lock()
    assert eng.enabled is False
    # 前台窗口也要发释放鼠标消息；强制切回主程序窗口让前台游戏失焦
    assert set(released) == {1, 2}
    assert focused == [777]
    assert clips
    assert eng.watchdog_stats["auto_stopped_count"] == 1
    assert "切回本程序窗口" in eng.watchdog_stats["last_recovery"]
    events = []
    while not eng.events.empty():
        events.append(eng.events.get())
    assert ("sync_auto_stopped",) in events


def test_cursor_lock_recovery_minimizes_foreground_game_when_focus_switch_fails(monkeypatch):
    eng = engmod.SyncEngine(queue.Queue())
    eng.enabled = True
    eng.targets = [55]
    eng.ui_hwnd = 777
    shown = []
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        GetForegroundWindow=lambda: 55, ShowWindow=lambda h, n: shown.append((h, n))))
    monkeypatch.setattr(engmod, "release_window_mouse", lambda h: None)
    monkeypatch.setattr(engmod, "force_foreground_window", lambda h: False)
    monkeypatch.setattr(engmod, "release_cursor_clip", lambda: None)
    eng._recover_from_cursor_lock()
    # 切回程序窗口失败则最小化前台游戏窗口兜底
    assert shown == [(55, 6)]
    assert "最小化前台游戏窗口" in eng.watchdog_stats["last_recovery"]


def test_run_teleport_closes_menu_on_combat_abort(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        GetForegroundWindow=lambda: 1, IsWindow=lambda h: True))
    _eng, at = _make_tp()
    at._main_hwnd = 1
    at._active_hwnd = 123
    at.engine._post_key_combo = lambda *a, **k: True
    at._wait_menu_state = lambda hwnd, want, wait: (True, "")
    at._wait_selection = lambda hwnd, want, timeout=None: (
        True, {"available": True, "menu_open": True,
               "selected_index": 0 if want is None else want})
    taps = []
    at._tap = lambda hwnd, vk: taps.append(vk) or True
    calls = {"n": 0}

    def combat():
        calls["n"] += 1
        return calls["n"] >= 2

    at._combat_aborted = combat
    entry = {"map_id": 12, "territory": 129, "label": "x"}
    ok, msg = at._run_teleport(
        123, entry, 2, 5, 0, 0x60, {"name": "大号", "map_id": 2}, {"name": "小号", "map_id": 15})
    assert ok is False and "战斗/死亡" in msg
    # 重置焦点的 ESC + 中止时关闭残留菜单的 ESC
    assert taps.count(engmod.VK_ESCAPE) == 2


def test_tree_items_to_destination_skips_section_headers():
    layout = [False, True, True, True, True, True, False, True, True]
    assert memmod.tree_items_to_destination(layout, 3) == 2   # 第3个目的地（0-based=2）
    assert memmod.tree_items_to_destination(layout, 4) == 3   # 第4个目的地（0-based=3）
    assert memmod.tree_items_to_destination(layout, 0) is None  # 分组标题不可选
    assert memmod.tree_items_to_destination(layout, 99) is None
    assert memmod.resolve_tree_selection(3, 3) == 3
    assert memmod.resolve_tree_selection(3, 4) is None
    assert memmod.resolve_tree_selection(-1, -2) is None


def test_teleport_menu_state_reads_open_and_selected_index():
    m = memmod.FF14Memory.__new__(memmod.FF14Memory)
    m._ready = True
    m.teleport_addon = 0
    m._tree_layout_cache = None
    addon, tree, begin, item_base = 0x100000, 0x200000, 0x300000, 0x400000
    types = [4, 0, 0, 0, 0, 0, 4, 0, 0]  # 2 个分组标题 + 7 个目的地
    end = begin + len(types) * 8
    ptrs = [item_base + i * 0x50 for i in range(len(types))]
    m._loaded_addon_ptrs = lambda: [addon]
    m._addon_name = lambda p: "Teleport"
    m.u32 = lambda addr: (3 << memmod.ATK_UNIT_VISIBILITY_SHIFT)
    m.ptr = lambda addr: tree if addr == addon + memmod.OFF_ADDON_TELEPORT_TREE_LIST else 0

    def read(addr, size):
        if addr == tree + memmod.OFF_ATK_TREE_LIST_LENGTH:
            return struct.pack("<i", 7)
        if addr == tree + memmod.OFF_ATK_TREE_LIST_SELECTED_A:
            return struct.pack("<2i", 3, 3)
        if addr == tree + memmod.OFF_ATK_TREE_LIST_ITEMS:
            return struct.pack("<QQQ", begin, end, end)
        if addr == begin:
            return struct.pack("<%dQ" % len(ptrs), *ptrs)
        for i, t in enumerate(types):
            if addr == item_base + i * 0x50 + memmod.ATK_TREE_ITEM_READ_OFFSET:
                return bytes([t, 0, 0])[:size]
        raise OSError("unexpected read 0x%X" % addr)

    m.read = read
    st = m.teleport_menu_state()
    assert st["available"] is True
    assert st["menu_open"] is True
    assert st["selected_tree_index"] == 3
    assert st["selected_index"] == 2
    assert st["list_length"] == 7

    # 菜单关闭（不在 AllLoadedUnitsList）时明确返回未打开
    m2 = memmod.FF14Memory.__new__(memmod.FF14Memory)
    m2._ready = True
    m2.teleport_addon = 0
    m2._tree_layout_cache = None
    m2._loaded_addon_ptrs = lambda: []
    st2 = m2.teleport_menu_state()
    assert st2["available"] is True and st2["menu_open"] is False


def _make_menu_tp(monkeypatch, nav_works=True, available=True):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    monkeypatch.setattr(engmod, "user32", SimpleNamespace(
        GetForegroundWindow=lambda: 1, IsWindow=lambda h: True))
    eng, at = _make_tp()
    state = {"open": False, "selected": 0, "taps": [], "confirm": 0,
             "selected_at_confirm": None}

    def ui(_hwnd):
        if not available:
            return {"available": False, "menu_open": None, "selected_index": None,
                    "selected_tree_index": None, "list_length": 0, "reason": "no ui"}
        if not state["open"]:
            return {"available": True, "menu_open": False, "selected_index": None,
                    "selected_tree_index": None, "list_length": 112, "reason": ""}
        return {"available": True, "menu_open": True, "selected_index": state["selected"],
                "selected_tree_index": state["selected"] + 1, "list_length": 112, "reason": ""}

    at._teleport_ui_for = ui

    def combo(*_a, **_k):
        state["open"] = True
        state["selected"] = 0
        return True

    at.engine._post_key_combo = combo

    def tap(_hwnd, vk):
        state["taps"].append(vk)
        if vk == engmod.VK_ESCAPE:
            state["open"] = False
            return True
        if vk == engmod.TELEPORT_NAV_DOWN_VK:
            if nav_works and state["open"]:
                state["selected"] += 1
            return True
        if vk == engmod.TELEPORT_NAV_OK_VK:
            state["confirm"] += 1
            state["selected_at_confirm"] = state["selected"]
            return True
        return True

    at._tap = tap
    at._snapshot = lambda _h: {"ok": True, "map_id": 12, "territory": 129,
                               "loaded": True, "teleporting": False}
    at._wait_landing = lambda *a, **k: (True, "自动传送完成：测试")
    return eng, at, state


def test_run_teleport_verifies_selected_row_before_confirm(monkeypatch):
    _eng, at, state = _make_menu_tp(monkeypatch, nav_works=True)
    entry = {"map_id": 12, "territory": 129, "label": "x"}
    ok, _msg = at._run_teleport(
        123, entry, 3, 10, 0, 0x60, {"name": "大号", "map_id": 2}, {"name": "小号", "map_id": 15})
    assert ok is True
    assert state["confirm"] == 1
    assert state["selected_at_confirm"] == 3
    assert state["taps"].count(engmod.TELEPORT_NAV_DOWN_VK) == 3
    obs = at._telemetry.snapshot()["ui_observation"]
    assert obs["observed"] is True and obs["menu_open"] is True
    assert obs["selected_index"] == 3 and obs["source"] == "addon_teleport"


def test_run_teleport_stops_when_selected_row_does_not_change(monkeypatch):
    _eng, at, state = _make_menu_tp(monkeypatch, nav_works=False)
    entry = {"map_id": 12, "territory": 129, "label": "x"}
    ok, msg = at._run_teleport(
        123, entry, 3, 10, 0, 0x60, {"name": "大号", "map_id": 2}, {"name": "小号", "map_id": 15})
    assert ok is False and "选中项校验失败" in msg
    assert state["confirm"] == 0
    # 下移后选中行不变：初始 1 次 + 最多 TELEPORT_NAV_RETRIES 次条件补按，随后安全停止，绝不发确认
    assert state["taps"].count(engmod.TELEPORT_NAV_DOWN_VK) == 1 + engmod.TELEPORT_NAV_RETRIES
    assert engmod.TELEPORT_NAV_OK_VK not in state["taps"]


def test_effective_teleporting_ignores_stale_flag_on_loaded_same_map(monkeypatch):
    fake_time = _FakeTime()
    monkeypatch.setattr(engmod, "time", fake_time)
    logs = []
    monkeypatch.setattr(engmod, "diag_log", lambda msg: logs.append(msg))
    _eng, at = _make_tp()
    snap = {"ok": True, "loaded": True, "map_id": 856, "teleporting": True}
    assert at._effective_teleporting(123, snap) is True
    fake_time.t += 5.0
    assert at._effective_teleporting(123, snap) is True
    fake_time.t += engmod.TELEPORT_FLAG_STALE
    # 已在同地图 loaded 且标志滞留超阈值：按就绪处理（避免永久卡在“正在传送/读图中”）
    assert at._effective_teleporting(123, snap) is False
    assert at._effective_teleporting(123, snap) is False
    assert len(logs) == 1  # 只记一次滞留诊断，不刷屏
    # 换图后重新视为真实的传送进行中
    assert at._effective_teleporting(123, {**snap, "map_id": 857}) is True
    # 标志恢复 False / 读不到状态时保持原有语义
    assert at._effective_teleporting(123, {**snap, "teleporting": False}) is False
    assert at._effective_teleporting(123, {**snap, "teleporting": None}) is None


def test_run_teleport_stops_when_menu_state_unreadable(monkeypatch):
    _eng, at, state = _make_menu_tp(monkeypatch, available=False)
    entry = {"map_id": 12, "territory": 129, "label": "x"}
    ok, msg = at._run_teleport(
        123, entry, 0, 10, 0, 0x60, {"name": "大号", "map_id": 2}, {"name": "小号", "map_id": 15})
    assert ok is False and "无法读取传送菜单状态" in msg
    assert state["confirm"] == 0
    assert engmod.TELEPORT_NAV_DOWN_VK not in state["taps"]
    obs = at._telemetry.snapshot()["ui_observation"]
    assert obs["observed"] is False and obs["confidence"] == "unknown"
