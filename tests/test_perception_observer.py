# -*- coding: utf-8 -*-
"""只读感知后台观测（perception_observer）的纯逻辑测试：替身采样器，不碰真实游戏。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from keysync import perception_observer as po  # noqa: E402


class FakeEngine:
    def __init__(self, enabled=False):
        self.perception_enabled = enabled


def _snap(pid=100, casting=False, action=None, target=None, in_combat=False,
          dead=False, hp=1000, max_hp=1000, name="三音",
          target_readable=True, status_readable=True, gauge=True):
    tgt = None
    if target is not None:
        tgt = {"name": target[0], "entity_id": target[1], "hp": 50, "max_hp": 100,
               "distance": 2.5}
    gauge_obj = ({"supported": True, "job": "WhiteMage", "lily": 1, "blood_lily": 0,
                  "lily_timer_raw": 450} if gauge else
                 {"supported": False, "job": "Unsupported", "raw_head": "00"})
    return {"pid": pid, "sections": {
        "player_state": {"loaded": True, "name": name, "entity_id": 1,
                         "classjob": 24, "level": 100},
        "character": {"name": name, "entity_id": 1, "hp": hp, "max_hp": max_hp,
                      "dead": dead, "in_combat": in_combat},
        "cast": ({"casting": casting, "interruptible": False, "action_id": action,
                  "elapsed": 0.5, "total": 2.0, "remaining": 1.5} if casting else
                 {"casting": False, "interruptible": False, "action_id": None,
                  "elapsed": None, "total": None, "remaining": None}),
        "statuses": ({"count": 1, "statuses": [{"id": 501, "param": 0,
                                                "source": 0, "remaining": 3.0}]}
                     if status_readable else {"readable": False, "error": "读不到"}),
        "target": ({"readable": True, "target": tgt} if target_readable else
                   {"readable": False, "error": "读不到"}),
        "job_gauge": {"readable": True, "classjob": 24, "gauge": gauge_obj},
        "party": {"count": 2, "members": []},
    }}


def _make(snaps_list, enabled=True):
    """snaps_list: 每轮 poll_once 返回的快照列表（按调用次序取）。"""
    logs = []
    calls = {"n": 0}

    def sampler():
        idx = min(calls["n"], len(snaps_list) - 1)
        calls["n"] += 1
        return snaps_list[idx]

    obs = po.PerceptionObserver(FakeEngine(enabled), sampler=sampler,
                                logger=logs.append, clock=lambda: 0.0)
    return obs, logs, calls


def test_disabled_observer_never_samples():
    obs, logs, calls = _make([[_snap()]], enabled=False)
    assert obs.poll_once(now=0.0) == po.PERCEPTION_IDLE_INTERVAL
    assert calls["n"] == 0 and logs == []


def test_heartbeat_once_per_window_and_no_event_on_first():
    obs, logs, calls = _make([[_snap()]])
    assert obs.poll_once(now=0.0) == po.PERCEPTION_SAMPLE_INTERVAL
    assert len(logs) == 1 and logs[0].startswith("感知摘要 PID 100 三音")
    assert "变化" not in logs[0] and "读条开始" not in logs[0]
    obs.poll_once(now=30.0)  # 窗口内重复状态不再写
    assert len(logs) == 1
    obs.poll_once(now=60.5)  # 超过 60 秒再写一行摘要
    assert len(logs) == 2 and logs[1].startswith("感知摘要")


def test_change_events_cast_target_combat_death():
    seq = [
        [_snap()],
        [_snap(casting=True, action=25859)],
        [_snap()],
        [_snap(target=("木人", 9001))],
        [_snap(target=("木人", 9001), in_combat=True)],
        [_snap(target=("木人", 9001), in_combat=True, dead=True, hp=0)],
    ]
    obs, logs, _ = _make(seq)
    obs.poll_once(now=0.0)
    obs.poll_once(now=2.0)
    obs.poll_once(now=4.0)
    obs.poll_once(now=6.0)
    obs.poll_once(now=8.0)
    obs.poll_once(now=10.0)
    assert any("读条开始 action=25859 total=2.0" in s for s in logs)
    assert any(s.endswith("读条结束") for s in logs)
    assert any("目标切换 → 木人" in s for s in logs)
    assert any("进入战斗" in s for s in logs)
    assert any("自身死亡" in s for s in logs)
    assert logs[0].startswith("感知摘要")  # 首轮只摘要，不报变化


def test_target_deselect_logs_none():
    obs, logs, _ = _make([[_snap(target=("木人", 9001))],
                          [_snap(target=None)], [_snap(target=None)]])
    obs.poll_once(now=0.0)
    obs.poll_once(now=2.0)
    obs.poll_once(now=4.0)
    hits = [s for s in logs if "目标切换 → 无" in s]
    assert len(hits) == 1


def test_error_logged_once_until_reason_changes():
    seq = [[{"pid": 100, "error": "OpenProcess 失败"}],
           [{"pid": 100, "error": "OpenProcess 失败"}],
           [{"pid": 100, "error": "进程已退出"}],
           [_snap()]]
    obs, logs, _ = _make(seq)
    obs.poll_once(now=0.0)
    obs.poll_once(now=2.0)
    obs.poll_once(now=4.0)
    obs.poll_once(now=6.0)
    fails = [s for s in logs if "读取失败" in s]
    assert fails == ["感知 PID 100 读取失败：OpenProcess 失败",
                     "感知 PID 100 读取失败：进程已退出"]
    assert any(s.startswith("感知摘要") for s in logs)  # 恢复后照常摘要


def test_toggle_off_resets_and_reenable_only_summary():
    eng = FakeEngine(True)
    logs = []
    cur = {"snap": _snap()}
    obs = po.PerceptionObserver(eng, sampler=lambda: [cur["snap"]],
                                logger=logs.append, clock=lambda: 0.0)
    obs.poll_once(now=0.0)
    cur["snap"] = _snap(casting=True, action=25859)
    obs.poll_once(now=2.0)
    assert any("读条开始" in s for s in logs)
    eng.perception_enabled = False
    obs.poll_once(now=4.0)
    eng.perception_enabled = True
    before = len(logs)
    cur["snap"] = _snap()  # 重新开启后状态“变回去了”，但不应把关闭期间的变化算成事件
    obs.poll_once(now=6.0)
    new_lines = logs[before:]
    assert new_lines and new_lines[0].startswith("感知摘要")
    assert not any("读条结束" in s for s in new_lines)


def test_compact_line_marks_unknown_not_zero():
    snap = _snap(target=None, target_readable=False, status_readable=False, gauge=False)
    line = po.compact_perception_line(snap)
    assert "目标=无（读取失败）" in line
    assert "buff=unknown" in line and "量谱=未接入" in line
    err_line = po.compact_perception_line({"pid": 7, "error": "boom"})
    assert err_line == "感知 PID 7 连接失败：boom"


def test_compact_line_contains_core_fields():
    snap = _snap(casting=True, action=25859, target=("木人", 9001), in_combat=True)
    line = po.compact_perception_line(snap)
    for piece in ("PID 100", "三音", "job=24", "lv=100", "hp=1000/1000",
                  "战斗中=True", "读条=action=25859 0.5/2.0",
                  "目标=木人 hp=50/100 距离=2.5", "buff=1",
                  "量谱=WhiteMage(blood_lily=0 lily=1)", "队伍=2"):
        assert piece in line, piece


def test_compact_line_new_job_gauge_hides_raw_timers():
    snap = _snap()
    snap["sections"]["job_gauge"] = {"readable": True, "classjob": 27, "gauge": {
        "supported": True, "job": "Scholar", "aetherflow": 2, "fairy_gauge": 55,
        "seraph_timer_raw": 1200, "dismissed_fairy": 1}}
    line = po.compact_perception_line(snap)
    assert "量谱=Scholar(aetherflow=2 dismissed_fairy=1 fairy_gauge=55)" in line


def test_state_signature_error_is_not_ok():
    assert po.perception_state({"pid": 1, "error": "x"}) == {"ok": False}
    assert po.perception_state({"pid": 1, "sections": {}})["ok"] is True
