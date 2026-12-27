# -*- coding: utf-8 -*-
"""自动传送只读遥测：未知 UI、阶段、尝试与动作记录的纯逻辑测试。"""
import threading
from types import SimpleNamespace

from keysync import engine as engmod
from keysync import telemetry


def _clock():
    tick = {"n": 0}

    def now():
        tick["n"] += 1
        return "t%d" % tick["n"]

    return now


def test_initial_ui_state_is_unknown_not_false():
    tel = telemetry.TeleportTelemetry(clock=_clock())
    snap = tel.snapshot()
    assert snap["phase"] == "idle"
    ui = snap["ui_observation"]
    assert ui["observed"] is False
    assert ui["menu_open"] is None and ui["selected_index"] is None
    assert ui["confidence"] == "unknown"
    assert snap["active_attempt"] is None and snap["last_attempt"] is None


def test_attempt_phase_actions_and_deep_copy():
    tel = telemetry.TeleportTelemetry(clock=_clock(), max_actions=3, max_phases=10)
    attempt_id = tel.begin_attempt(
        controller={"name": "主号", "map_id": 364},
        target={"name": "小号", "map_id": 859},
        destination={"label": "白银乡 部队房屋", "index_zero_based": 1, "index_one_based": 2,
                     "visible_total": 108},
        housing_mode=True,
        expect_house_key=(641, 28, 31),
    )
    assert attempt_id == 1
    assert tel.set_phase("navigating", "send navigation steps") is True
    assert tel.set_phase("navigating", "send navigation steps") is False  # 不重复刷历史
    assert tel.record_action("navigate_down", True, key="NUMPAD2", detail="step 1/1", index=0, total=1) == 1
    assert tel.record_action("navigate_down", False, key="NUMPAD2", detail="step 2/2", index=1, total=1) == 2
    assert tel.record_action("confirm_destination", True, key="NUMPAD0", detail="retry_confirm") == 3
    assert tel.record_action("confirm_destination", True, key="NUMPAD0", detail="extra") == 4

    running = tel.snapshot()
    attempt = running["active_attempt"]
    assert attempt["outcome"] == "running" and attempt["stage"] == "navigating"
    assert attempt["destination"]["index_one_based"] == 2
    assert attempt["expect_house_key"] == [641, 28, 31]
    assert attempt["action_count"] == 4
    # 动作环形缓存只保留最近 3 条，但序号仍连续
    assert [a["seq"] for a in running["actions"]] == [2, 3, 4]
    assert running["actions"][0]["posted"] is False
    assert running["last_action_seq"] == 4

    # 快照是深拷贝，外部修改不影响内部状态
    attempt["destination"]["label"] = "changed"
    assert tel.snapshot()["active_attempt"]["destination"]["label"] == "白银乡 部队房屋"

    done = tel.finish_attempt("failed", "等待落地校验超时")
    assert done["outcome"] == "failed" and done["finished_at"]
    after = tel.snapshot()
    assert after["active_attempt"] is None
    assert after["last_attempt"]["id"] == 1 and after["last_attempt"]["outcome"] == "failed"
    assert after["phase"] == "failed"
    assert tel.finish_attempt("failed", "again") is None


def test_finish_attempt_rejects_unknown_outcome():
    tel = telemetry.TeleportTelemetry(clock=_clock())
    tel.begin_attempt(controller={}, target={}, destination={})
    try:
        tel.finish_attempt("maybe", "")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid outcome must be rejected")
    assert tel.snapshot()["active_attempt"]["outcome"] == "running"


def test_ui_observation_can_be_filled_later_without_turning_unknown_into_false():
    tel = telemetry.TeleportTelemetry(clock=_clock())
    tel.set_ui_observation(observed=True, menu_open=True, selected_index=3,
                           confidence="observed", source="test")
    ui = tel.snapshot()["ui_observation"]
    assert ui["menu_open"] is True and ui["selected_index"] == 3
    assert ui["confidence"] == "observed"
    # 未给出的字段保持原值/未知，而不是被改写为 False
    assert ui["selected_aetheryte_id"] is None


def test_unavailable_snapshot_is_read_only_unknown():
    snap = telemetry.unavailable_snapshot()
    assert snap["available"] is False and snap["active"] is False
    assert snap["ui_observation"]["menu_open"] is None


def test_auto_teleporter_telemetry_merges_engine_state_without_io():
    eng = SimpleNamespace(
        enabled=True, auto_teleport_enabled=True, follow_mode=False, parked=set(),
        targets=[11, 22], _teleport_hold={22},
        teleport_main_name="main", teleport_alt_name="alt", teleport_vk=0x70,
        teleport_bidirectional=True, teleport_status="自动传送待命",
        lock=threading.RLock(),
    )
    tp = engmod.AutoTeleporter(eng)
    tp._telemetry.set_phase("navigating", "test")
    tel = tp.telemetry()
    assert tel["available"] is True and tel["worker_running"] is False
    assert tel["auto_enabled"] is True and tel["sync_enabled"] is True
    assert tel["hold_targets"] == [22] and tel["targets_count"] == 2
    assert tel["configured"] == {"main_bound": True, "alt_bound": True, "teleport_hotkey_set": True}
    assert tel["status_text"] == "自动传送待命"
    assert tel["cooldown"]["active"] is False
    assert tel["ui_observation"]["menu_open"] is None
