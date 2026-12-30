"""镜头/相机距离自动校准：配置校验、快照字段 fail-closed、修正方向/限速/滚轮换算、
增益自适应、冷却与临时右键保持的收尾。"""
import collections
import queue
import struct

import keysync.engine as engmod
from keysync.config import (CALIB_CAMERA_LIMITS, default_config,
                            sanitize_calib_camera_pair)
from keysync.engine import (CameraCalibrator, _clamp, dist_thresholds,
                            dist_trigger_ratio)
from keysync.memory import (CAMERA_DIST_WHEEL_GAIN, CAMERA_FAIL_GIVEUP, CAMERA_GAIN_H,
                            CAMERA_GAIN_V, CAMERA_GIVEUP_RETRY_VIEW, CAMERA_INIT_SETTLE,
                            CAMERA_OK_COOLDOWN, CAMERA_FAIL_COOLDOWN,
                            CAMERA_SERVO_MAX_PX, CAMERA_STEP_MAX_RAD, CAMERA_TICK,
                            CAMERA_WHEEL_MAX_STEP,
                            OFF_CAMERA_DIR_H, OFF_CAMERA_DIR_V, OFF_CAMERA_DISTANCE,
                            OFF_CHAR_MGR_BATTLE_CHARAS, OFF_CHARACTER_DATA_FLAGS,
                            OFF_CHARACTER_ENTITY, OFF_CHARACTER_HP, OFF_CHARACTER_MAX_HP,
                            OFF_CHARACTER_NAME, OFF_CHARACTER_POSITION,
                            OFF_CHARACTER_ROTATION, OFF_GAME_MAIN_LOAD_STATE,
                            OFF_GAME_MAIN_MAP, OFF_GAME_MAIN_TERRITORY, FF14Memory)

GAME_MAIN = 0x1000
CHAR_MGR = 0x2000
CHAR = 0x3000
CAMERA = 0x4000


class FakeMem(FF14Memory):
    """只提供 snapshot() 需要的读取接口，不打开真实进程。"""

    def __init__(self, dir_h=1.0, dir_v=-0.2, cam_dist=5.25,
                 dir_v_error=False, dist_error=False):
        self._ready = True
        self.game_main = GAME_MAIN
        self.character_manager = CHAR_MGR
        self.control = CAMERA
        self._dir_h = dir_h
        self._dir_v = dir_v
        self._cam_dist = cam_dist
        self._dir_v_error = dir_v_error
        self._dist_error = dist_error

    def u32(self, addr):
        if addr == self.game_main + OFF_GAME_MAIN_LOAD_STATE:
            return 2
        if addr == self.game_main + OFF_GAME_MAIN_TERRITORY:
            return 129
        if addr == self.game_main + OFF_GAME_MAIN_MAP:
            return 129
        if addr == CHAR + OFF_CHARACTER_ENTITY:
            return 42
        if addr == CHAR + OFF_CHARACTER_HP:
            return 500
        if addr == CHAR + OFF_CHARACTER_MAX_HP:
            return 1000
        raise OSError("未知地址 0x%X" % addr)

    def ptr(self, addr):
        if addr == self.character_manager + OFF_CHAR_MGR_BATTLE_CHARAS:
            return CHAR
        if addr == self.control:
            return CAMERA
        return 0

    def read(self, addr, size):
        if addr == CHAR + OFF_CHARACTER_POSITION:
            return struct.pack("<3f", 100.0, 0.0, 100.0)
        if addr == CHAR + OFF_CHARACTER_NAME:
            return b"Test\x00".ljust(size, b"\x00")
        if addr == CHAR + OFF_CHARACTER_DATA_FLAGS:
            return b"\x00"
        raise OSError("未知读取 0x%X" % addr)

    def f32(self, addr):
        if addr == CHAR + OFF_CHARACTER_ROTATION:
            return 0.0
        if addr == CAMERA + OFF_CAMERA_DIR_H:
            return self._dir_h
        if addr == CAMERA + OFF_CAMERA_DIR_V:
            if self._dir_v_error:
                raise OSError("俯仰读取失败")
            return self._dir_v
        if addr == CAMERA + OFF_CAMERA_DISTANCE:
            if self._dist_error:
                raise OSError("相机距离读取失败")
            return self._cam_dist
        raise OSError("未知 float 0x%X" % addr)

    def teleport_active(self):
        return False


# ---------- 快照：新增字段 fail-closed ----------

def test_snapshot_reads_pitch_and_camera_distance():
    snap = FakeMem().snapshot()
    assert snap["ok"] is True
    assert abs(snap["dir_v"] + 0.2) < 1e-6
    assert abs(snap["cam_dist"] - 5.25) < 1e-6
    assert snap["camera"] is True


def test_pitch_read_failure_stays_none_without_breaking_camera():
    snap = FakeMem(dir_v_error=True).snapshot()
    assert snap["dir_v"] is None
    assert snap["dir_h"] is not None
    assert snap["camera"] is True, "俯仰读失败不得连带把整个镜头判为不可用"


def test_distance_read_failure_stays_none():
    snap = FakeMem(dist_error=True).snapshot()
    assert snap["cam_dist"] is None
    assert snap["dir_v"] is not None


# ---------- 配置 ----------

def test_default_config_camera_calib_on():
    cfg = default_config()
    assert cfg["calib_camera_enabled"] is True
    assert cfg["calib_camera_yaw_trigger_deg"] == 15.0
    assert cfg["calib_camera_pitch_trigger_deg"] == 20.0
    assert cfg["calib_camera_dist_trigger_pct"] == 35.0
    assert cfg["calib_camera_dist_dead_pct"] == 12.0


def test_camera_pair_dead_must_be_below_trigger():
    t, d, ok = sanitize_calib_camera_pair(
        "calib_camera_yaw_trigger_deg", "calib_camera_yaw_dead_deg", 10.0, 12.0)
    assert ok is False
    assert t == 10.0 and d == 5.0


def test_camera_pair_invalid_value_falls_back():
    t, d, ok = sanitize_calib_camera_pair(
        "calib_camera_pitch_trigger_deg", "calib_camera_pitch_dead_deg", "坏值", -3)
    assert ok is False
    assert t == CALIB_CAMERA_LIMITS["calib_camera_pitch_trigger_deg"][0]
    assert d == CALIB_CAMERA_LIMITS["calib_camera_pitch_dead_deg"][0]


def test_engine_set_calib_camera_ignores_non_positive():
    eng = engmod.SyncEngine(queue.Queue())
    eng.set_calib_camera(True, {"yaw_trigger": -1.0, "pitch_dead": 0})
    assert eng.calib_camera_enabled is True
    assert eng.calib_camera_thresholds["yaw_trigger"] == 15.0
    assert eng.calib_camera_thresholds["pitch_dead"] == 7.0


# ---------- 临时右键保持 ----------

class FakeClient:
    def __init__(self, role="feed"):
        self.role = role
        self.queue = collections.deque()
        self.pending_dx = 0
        self.pending_dy = 0
        self.rbutton_sent = False
        self.calib_hold = False


def _engine_with_client():
    eng = engmod.SyncEngine(queue.Queue())
    c = FakeClient()
    with eng._clients_lock:
        eng._clients[2] = c
    return eng, c


def test_camera_hold_begin_and_end_round_trip():
    eng, c = _engine_with_client()
    assert eng.camera_hold_begin(2) is True
    assert c.calib_hold is True
    assert c.queue[0][0] == 13 and c.queue[0][2] == "rbuttondown"
    assert eng.camera_feed(2, -40, 20, 2) is True
    eng.camera_hold_end(2)
    assert c.calib_hold is False
    kinds = [(item[0], item[2], item[3]) for item in c.queue]
    assert (13, None, "rbuttonup") in kinds
    assert 2 not in eng._camera_hold


def test_camera_hold_refuses_non_feed_client():
    eng, c = _engine_with_client()
    c.role = "main"
    assert eng.camera_hold_begin(2) is False
    assert c.calib_hold is False


def test_camera_hold_begin_idempotent_when_already_pressed():
    eng, c = _engine_with_client()
    c.rbutton_sent = True
    assert eng.camera_hold_begin(2) is False


# ---------- 修正方向 / 限速 / 滚轮换算 ----------

def _calibrator_with_client():
    eng, c = _engine_with_client()
    eng.log = lambda *a, **k: None
    cal = CameraCalibrator(eng)
    st = cal._state(2)
    return cal, st, c


def test_step_sends_opposite_sign_for_view():
    cal, st, c = _calibrator_with_client()
    snap = {"dir_h": 1.0, "dir_v": 0.0, "cam_dist": 5.25}
    res = cal._step(2, st, c, yaw_err=0.1, pitch_err=0.05, snap=snap, now=100.0)
    assert res == "sent"
    assert c.pending_dx < 0, "Δdh = -gain*dx，所以要把朝向拉正需要负位移"
    assert c.pending_dy < 0
    assert not [item for item in c.queue if item[0] == 8], "视角通路不再掺滚轮"


def test_step_clamps_single_round_angle():
    cal, st, c = _calibrator_with_client()
    snap = {"dir_h": 0.0, "dir_v": 0.0, "cam_dist": 5.25}
    cal._step(2, st, c, yaw_err=2.0, pitch_err=0.0, snap=snap, now=1.0)
    cap = int(CAMERA_STEP_MAX_RAD / CAMERA_GAIN_H)
    assert abs(c.pending_dx) <= cap + 1


def test_wheel_notches_scaled_and_clamped():
    assert CameraCalibrator._wheel_notches(3.0, 5.0) == 20, "3 格误差 × 5 倍 = 20 格"
    assert CameraCalibrator._wheel_notches(50.0, 1.0) == CAMERA_WHEEL_MAX_STEP
    assert CameraCalibrator._wheel_notches(-50.0, 1.0) == -CAMERA_WHEEL_MAX_STEP
    assert CameraCalibrator._wheel_notches(0.05, 1.0) == 0, "不足一格不滚，避免抖动"


def test_wheel_gain_defaults_and_halves_on_overshoot():
    cal, st, c = _calibrator_with_client()
    assert st["wheel_gain"] == CAMERA_DIST_WHEEL_GAIN
    st["dist_engaged"] = True
    st["dist_last_err"] = 2.0
    cal._dist_round(2, st, -3.0, 100.0)   # 滚完偏差反而变大 → 判定过冲
    assert st["wheel_gain"] == CAMERA_DIST_WHEEL_GAIN / 2.0
    assert any(item[0] == 8 for item in c.queue)


def test_step_reports_no_inject_when_hold_unavailable():
    cal, st, c = _calibrator_with_client()
    c.role = "main"
    snap = {"dir_h": 0.0, "dir_v": 0.0, "cam_dist": 5.25}
    assert cal._step(2, st, c, 0.1, 0.0, snap, 1.0) == "no-inject"


def test_step_releases_after_hold_window():
    cal, st, c = _calibrator_with_client()
    snap = {"dir_h": 0.0, "dir_v": 0.0, "cam_dist": 5.25}
    cal._step(2, st, c, 0.1, 0.0, snap, now=10.0)
    assert cal._step(2, st, c, 0.1, 0.0, snap, now=10.01) == "holding"
    assert cal._step(2, st, c, 0.1, 0.0, snap, now=10.30) == "released"
    assert st["rounds"] == 1


# ---------- 增益自适应 ----------

def test_settle_gain_adapts_toward_measured_response():
    cal, st, c = _calibrator_with_client()
    st["gain_h"] = 0.01          # 故意给错的初值
    st["sent"] = {"px": -100, "py": 0, "dh": 1.0, "dv": 0.0}
    snap = {"dir_h": 1.0 + 0.00193 * 100, "dir_v": 0.0}
    cal._settle_gain(st, snap)
    assert 0.005 < st["gain_h"] < 0.01, "实测响应偏小时增益应下调"
    assert st["gain_v"] == CAMERA_GAIN_V


# ---------- 主号镜头静止判定 / 冷却 ----------

def test_main_steady_requires_quiet_window():
    cal, st, _c = _calibrator_with_client()
    base = {"dir_h": 0.5, "dir_v": 0.1, "cam_dist": 6.0}
    cal._update_main_steady(base, 0.0)
    assert cal._main_steady is False
    cal._update_main_steady(dict(base), 0.1)
    assert cal._main_steady is False
    cal._update_main_steady(dict(base), 0.5)
    assert cal._main_steady is True
    moved = {"dir_h": 0.6, "dir_v": 0.1, "cam_dist": 6.0}
    cal._update_main_steady(moved, 0.6)
    assert cal._main_steady is False


def test_finish_sets_cooldown_by_result():
    cal, st, _c = _calibrator_with_client()
    st["engaged"] = True
    cal._finish_view(2, st, 100.0, ok=True)
    assert st["engaged"] is False
    assert st["cooldown"] == 100.0 + CAMERA_OK_COOLDOWN
    st["engaged"] = True
    cal._finish_view(2, st, 200.0, ok=False)
    assert st["cooldown"] == 200.0 + CAMERA_FAIL_COOLDOWN


def test_reset_state_soft_skips_fail_cooldown():
    cal, st, _c = _calibrator_with_client()
    st["engaged"] = True
    st["cooldown"] = 0.0
    cal.reset_state("主号操作中", soft=True)
    assert st["engaged"] is False
    assert st["cooldown"] == 0.0


def test_clamp_bounds_pitch_to_game_limits():
    assert _clamp(-2.0, -1.4835, 0.7854) == -1.4835
    assert _clamp(2.0, -1.4835, 0.7854) == 0.7854
    assert _clamp(0.1, -1.4835, 0.7854) == 0.1


# ---------- 复审回归：主号静止收敛 / 临时右键收尾 ----------

class _FakeTime:
    """可控时钟：_tick 只依赖 perf_counter，用推进值替代真实等待。"""

    def __init__(self, start=100.0):
        self.now = start

    def perf_counter(self):
        return self.now


class _FakeUser32:
    def __init__(self, fg=1):
        self.fg = fg

    def GetForegroundWindow(self):
        return self.fg

    def IsWindow(self, hwnd):
        return True

    def IsIconic(self, hwnd):
        return False


def _tick_env(monkeypatch, main_extra=None, target_extra=None):
    eng, c = _engine_with_client()
    eng.enabled = True
    eng.calib_camera_enabled = True
    eng.targets = [1, 2]
    eng.log = lambda *a, **k: None
    ft = _FakeTime()
    monkeypatch.setattr(engmod, "user32", _FakeUser32())
    monkeypatch.setattr(engmod, "window_pid", lambda hwnd: int(hwnd) + 100)
    monkeypatch.setattr(engmod, "time", ft)
    cal = CameraCalibrator(eng)
    # 主号镜头静止；跟随者朝向偏出触发阈值（约 11.5°），此时应真的开始对齐
    main_snap = {"ok": True, "loaded": True, "territory": 129, "dir_h": 0.5, "dir_v": 0.0,
                 "cam_dist": 5.0, "dead": False, "teleporting": False,
                 "pos": (100.0, 0.0, 100.0)}
    main_snap.update(main_extra or {})
    target_snap = dict(main_snap, dir_h=0.7)
    target_snap.update(target_extra or {})

    def _snap(hwnd):
        return dict(main_snap if hwnd == 1 else target_snap)

    cal._snapshot = _snap
    return cal, c, ft


def test_tick_converges_to_steady_and_starts_alignment(monkeypatch):
    """主号镜头完全静止时，_tick 必须收敛出“静止”并真的开始对齐。
    回归点：暂停分支不能在每 tick 清空主号镜头采样，否则静止判定永假、功能不触发。"""
    cal, c, ft = _tick_env(monkeypatch)
    for _ in range(int((CAMERA_INIT_SETTLE + 0.2) / CAMERA_TICK)):
        ft.now += CAMERA_TICK
        cal._tick()
    assert cal._main_steady is True
    st = cal._states.get(2)
    assert st is not None and st["init_done"] is True
    assert st["engaged"] is True or st["rounds"] > 0 or bool(c.queue), "应已开始向跟随窗口补发修正"


def test_camera_hold_end_resyncs_when_real_rbutton_down(monkeypatch):
    """保活结束时真人仍按着右键：必须补“按下”而不是“抬起”，否则该窗口此后收不到拖动。"""
    eng, c = _engine_with_client()
    monkeypatch.setattr(engmod, "user32", _FakeUser32())
    assert eng.camera_hold_begin(2) is True
    eng._fg_rbutton_down = True
    eng.camera_hold_end(2)
    assert c.calib_hold is False
    assert c.rbutton_sent is True
    kinds = [(item[0], item[2], item[3]) for item in c.queue]
    assert (13, None, "rbuttonup") not in kinds
    assert (13, "rbuttondown", None) in kinds


def test_remove_client_mid_hold_posts_rbutton_up(monkeypatch):
    """保活期间客户端被移除（切前台/取消勾选/停同步）：必须补发抬起，不能留在游戏端。"""
    eng, c = _engine_with_client()
    monkeypatch.setattr(engmod, "user32", _FakeUser32())
    c.hwnd = 2
    c.pid = 22
    c.write_header = lambda **kw: None
    c.read_valid = lambda: 0
    c.restore = lambda: None
    ups = []
    eng._post_rbutton_msg = lambda hwnd, up: ups.append(up)
    assert eng.camera_hold_begin(2) is True
    eng._remove_client(2)
    assert ups == [True]
    assert c.rbutton_sent is False
    assert c.calib_hold is False


# ---------- 距离通路：阈值分档 / 与视角操作解耦 / 稳健性 ----------

def test_distance_ratio_tiers():
    assert dist_trigger_ratio(129, {}) == 0.35, "开放世界（海都下层甲板）用默认 35%"
    assert dist_trigger_ratio(9999, {}) == 0.15, "不在以太之光目录 → 受限空间用 15%"
    assert dist_trigger_ratio(None, {}) == 0.15, "读不到 territory 按受限空间保守处理"
    assert abs(dist_trigger_ratio(129, {"dist_trigger": 50.0}) - 0.5) < 1e-9


def test_distance_thresholds_have_absolute_floor():
    trig_r, dead_r = dist_thresholds(0.15, 5.0)
    assert abs(trig_r - 1.5) < 1e-9, "小距离时至少差 2 格才算偏差"
    assert abs(dead_r - 0.75) < 1e-9
    assert abs(dist_thresholds(0.35, 5.0)[0] - 1.75) < 1e-9
    assert abs(dist_thresholds(0.35, 20.0)[0] - 7.0) < 1e-9
    assert abs(dist_thresholds(0.15, 1.5)[0] - 1.5) < 1e-9


def test_distance_alignment_runs_while_main_drag_camera(monkeypatch):
    """距离通路不依赖主号空窗期：主号按住右键拖视角时仍应滚轮修正。"""
    cal, c, ft = _tick_env(monkeypatch, target_extra={"cam_dist": 8.0, "dir_h": 0.5})
    cal.engine._fg_rbutton_down = True
    for _ in range(int((CAMERA_INIT_SETTLE + 0.2) / CAMERA_TICK)):
        ft.now += CAMERA_TICK
        cal._tick()
    st = cal._states.get(2)
    assert st is not None and st["dist_init_done"] is True
    assert st["dist_rounds"] > 0
    assert any(item[0] == 8 for item in c.queue), "应向跟随窗口补发滚轮"
    assert st["engaged"] is False, "右键按住时视角通路必须让位"


def test_distance_alignment_skipped_when_targets_far_apart(monkeypatch):
    """两号相距过远时地形不同，滚了也没意义：不做距离对齐。"""
    cal, c, ft = _tick_env(monkeypatch, target_extra={"cam_dist": 8.0, "dir_h": 0.5,
                                                      "pos": (140.0, 0.0, 140.0)})
    for _ in range(int((CAMERA_INIT_SETTLE + 1.2) / CAMERA_TICK)):
        ft.now += CAMERA_TICK
        cal._tick()
    st = cal._states.get(2)
    assert st["dist_engaged"] is False
    assert st["dist_rounds"] == 0


def test_view_gives_up_after_three_failures():
    cal, st, _c = _calibrator_with_client()
    for i in range(CAMERA_FAIL_GIVEUP):
        st["engaged"] = True
        cal._finish_view(2, st, 100.0 + i, ok=False)
    assert st["giveup_view"] is True


def test_distance_gives_up_after_three_failures():
    cal, st, _c = _calibrator_with_client()
    for i in range(CAMERA_FAIL_GIVEUP):
        st["dist_engaged"] = True
        cal._finish_dist(2, st, 100.0 + i, ok=False)
    assert st["giveup_dist"] is True


def test_giveup_retries_after_timeout():
    """放弃不能是永久的：到点自动解除，避免“只有换图/复活才恢复”。"""
    cal, st, _c = _calibrator_with_client()
    for i in range(CAMERA_FAIL_GIVEUP):
        st["engaged"] = True
        cal._finish_view(2, st, 100.0 + i, ok=False)
    assert st["giveup_view"] is True
    assert cal._giveup_blocked(st, "view", 110.0) is True
    assert cal._giveup_blocked(st, "view", 102.0 + CAMERA_GIVEUP_RETRY_VIEW + 1) is False
    assert st["giveup_view"] is False and st["view_fails"] == 0


def test_servo_nudges_while_real_rbutton_held(monkeypatch):
    """真人一直按着右键：不伪造按下，直接用已有拖动状态补位移，且单 tick 有上限。"""
    cal, st, c = _calibrator_with_client()
    c.rbutton_sent = True
    snap = {"dir_h": 1.0, "dir_v": 0.0, "cam_dist": 5.0, "pos": (0.0, 0.0, 0.0)}
    main = {"dir_h": 1.3, "dir_v": 0.0, "cam_dist": 5.0, "pos": (0.0, 0.0, 0.0)}
    th = {"yaw_t": 0.3, "yaw_d": 0.1, "pitch_t": 0.3, "pitch_d": 0.1, "dist_ratio": 0.35}
    msg = cal._tick_view(2, st, c, snap, main, 100.0, th, quiet=False)
    assert msg.startswith("镜头跟随微调中")
    assert c.pending_dx < 0
    assert abs(c.pending_dx) <= CAMERA_SERVO_MAX_PX
    assert st["servo"] is True


def test_servo_does_nothing_when_deadband(monkeypatch):
    cal, st, c = _calibrator_with_client()
    c.rbutton_sent = True
    snap = {"dir_h": 1.0, "dir_v": 0.0, "cam_dist": 5.0}
    main = {"dir_h": 1.0, "dir_v": 0.0, "cam_dist": 5.0}
    th = {"yaw_t": 0.3, "yaw_d": 0.1, "pitch_t": 0.3, "pitch_d": 0.1, "dist_ratio": 0.35}
    assert cal._tick_view(2, st, c, snap, main, 100.0, th, quiet=False) == ""
    assert c.pending_dx == 0 and st["servo"] is False
