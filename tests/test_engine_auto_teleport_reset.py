# -*- coding: utf-8 -*-
"""AutoTeleporter 冷却/状态重置测试：关闭或重新打开自动传送立即清空 30 秒失败冷却与异图确认状态。"""
import queue
import time

from keysync import engine as engmod


def _make_engine():
    eng = engmod.SyncEngine(queue.Queue())
    at = engmod.AutoTeleporter(eng)
    eng.auto_teleporter = at
    eng.set_auto_teleport(True, 0, 0, {})
    return eng, at


def _seed_cooldown(at):
    key = (12, 129, 15, 134, "小号甲")
    until = time.perf_counter() + engmod.TELEPORT_FAIL_COOLDOWN
    at._mismatch[111] = (key, time.perf_counter())
    at._cooldowns[111] = (key, until)
    at._cooldown_until = until
    at._cooldown_key = key
    at._status_hold_until = time.perf_counter() + 5.0
    at._set_status("自动传送冷却中：上次失败，稍后自动重试或请手动处理")


def test_disable_auto_teleport_clears_cooldown_immediately():
    eng, at = _make_engine()
    _seed_cooldown(at)
    epoch = at._reset_epoch
    eng.set_auto_teleport(False, 0, 0, {})
    assert at._cooldowns == {}
    assert at._mismatch == {}
    assert at._cooldown_until == 0.0
    assert at._cooldown_key is None
    assert at._status_hold_until == 0.0
    assert at._reset_epoch == epoch + 1
    assert eng.teleport_status == ""


def test_reenable_auto_teleport_resets_again():
    eng, at = _make_engine()
    eng.set_auto_teleport(False, 0, 0, {})
    _seed_cooldown(at)
    epoch = at._reset_epoch
    eng.set_auto_teleport(True, 0, 0, {})
    assert at._cooldowns == {} and at._mismatch == {}
    assert at._status_hold_until == 0.0
    assert at._reset_epoch == epoch + 1
    assert eng.auto_teleport_enabled is True


def test_disable_sync_also_clears_teleport_cooldown():
    eng, at = _make_engine()
    eng.enabled = True
    _seed_cooldown(at)
    eng.set_enabled(False)
    assert at._cooldowns == {} and at._mismatch == {}
    assert at._cooldown_until == 0.0 and at._cooldown_key is None


def test_tick_disabled_clears_cooldown_without_waiting():
    eng, at = _make_engine()
    _seed_cooldown(at)
    eng.auto_teleport_enabled = False
    at._tick()
    assert at._cooldowns == {} and at._mismatch == {}
    assert at._cooldown_until == 0.0 and at._cooldown_key is None


def test_apply_config_while_still_enabled_keeps_cooldown():
    eng, at = _make_engine()
    _seed_cooldown(at)
    epoch = at._reset_epoch
    eng.set_auto_teleport(True, 1, 0x60, {})
    assert at._reset_epoch == epoch
    assert 111 in at._cooldowns
