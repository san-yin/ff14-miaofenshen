# -*- coding: utf-8 -*-
"""keysync.common 纯逻辑测试：光标异常判定、按键归一化/校验、日志轮转、界面缩放状态。"""
import os
import time

import pytest

from keysync import common


# -------------------- 看门狗：光标异常判定 --------------------
def _samples(rows):
    """rows: [(t, x, y, raw_dx_cum), ...] -> analyze_cursor_samples 需要的 6 元组。"""
    return [(t, x, y, raw, raw, 0) for t, x, y, raw in rows]


def _patch_cursor(monkeypatch, showing=True, at_edge=False):
    monkeypatch.setattr(common, "cursor_showing", lambda: showing)
    monkeypatch.setattr(common, "cursor_edge_clamp", lambda *a, **k: at_edge)


def test_analyze_needs_enough_samples_and_span(monkeypatch):
    _patch_cursor(monkeypatch)
    assert common.analyze_cursor_samples([]) == (None, None)
    assert common.analyze_cursor_samples(_samples([(i * 0.05, 100, 100, i * 50) for i in range(5)])) == (None, None)
    # 样本足够但时间跨度不足 0.4 秒
    short = _samples([(i * 0.01, 100, 100, i * 80) for i in range(10)])
    assert common.analyze_cursor_samples(short) == (None, None)


def test_analyze_stuck_when_raw_moves_but_cursor_fixed(monkeypatch):
    _patch_cursor(monkeypatch, showing=True)
    rows = [(i * 0.07, 500, 400, i * 100) for i in range(10)]  # 跨度 0.63s，Raw 净位移 900
    kind, stats = common.analyze_cursor_samples(_samples(rows))
    assert kind == "stuck"
    assert stats["raw_net"] == pytest.approx(900)
    assert stats["net"] == 0


def test_analyze_normal_cursor_movement_not_flagged(monkeypatch):
    _patch_cursor(monkeypatch, showing=True)
    rows = [(i * 0.07, 500 + i * 20, 400, i * 100) for i in range(10)]
    kind, _stats = common.analyze_cursor_samples(_samples(rows))
    assert kind is None


def test_analyze_jitter_detected(monkeypatch):
    _patch_cursor(monkeypatch, showing=True)
    # 光标在 500/504 之间来回跳，Raw 持续增加；路径 72、反向 >= 8、净位移 <= 8
    xs = [500, 504] * 10
    rows = [(i * 0.07, xs[i], 400, i * 100) for i in range(20)]
    kind, stats = common.analyze_cursor_samples(_samples(rows))
    assert kind == "jitter"
    assert stats["reversals"] >= 8
    assert stats["path"] <= 120


def test_analyze_ignores_hand_tremble_small_raw_net(monkeypatch):
    _patch_cursor(monkeypatch, showing=True)
    # 光标不动但 Raw 来回抖动、净位移很小：不判定异常
    rows = []
    raw = 0
    for i in range(12):
        raw += 120 if i % 2 == 0 else -120
        rows.append((i * 0.06, 500, 400, raw))
    kind, stats = common.analyze_cursor_samples(_samples(rows))
    assert kind is None
    assert stats["raw_net"] < common.WATCHDOG_MIN_RAW_NET


def test_analyze_hidden_cursor_pin_detected(monkeypatch):
    _patch_cursor(monkeypatch, showing=False)
    # 光标隐藏 + 原始位移累积足够大（>=120），即使净位移小也判钉死
    rows = [(i * 0.07, 500, 400, i * 50) for i in range(10)]
    kind, _stats = common.analyze_cursor_samples(_samples(rows))
    assert kind == "stuck"


def test_analyze_screen_edge_clamp_ignored(monkeypatch):
    _patch_cursor(monkeypatch, showing=True, at_edge=True)
    rows = [(i * 0.07, 1920, 400, i * 100) for i in range(10)]
    kind, stats = common.analyze_cursor_samples(_samples(rows))
    assert kind is None
    assert stats["at_edge"] is True


# -------------------- 按键归一化与校验 --------------------
def test_normalize_vk_maps_left_right_modifiers():
    assert common.normalize_vk(common.VK_LCONTROL) == common.VK_CONTROL
    assert common.normalize_vk(common.VK_RCONTROL) == common.VK_CONTROL
    assert common.normalize_vk(common.VK_LSHIFT) == common.VK_SHIFT
    assert common.normalize_vk(common.VK_RSHIFT) == common.VK_SHIFT
    assert common.normalize_vk(common.VK_LMENU) == common.VK_MENU
    assert common.normalize_vk(common.VK_RMENU) == common.VK_MENU
    assert common.normalize_vk(0x47) == 0x47


def test_normalize_wl_entry_rules():
    assert common.normalize_wl_entry([1, 0x20]) == (1, 0x20)        # Ctrl+Space 允许
    assert common.normalize_wl_entry(0x20) == (0, 0)                 # 空格单键固定放行，不占槽位
    assert common.normalize_wl_entry([0, 0xA2]) == (0, 0)            # 修饰键本身不能作为槽位
    assert common.normalize_wl_entry([0, 0]) == (0, 0)
    assert common.normalize_wl_entry("bad") == (0, 0)
    assert common.normalize_wl_entry([9, 0x47]) == (1, 0x47)         # mods 只保留低 3 位
    assert common.normalize_wl_entry(0x47) == (0, 0x47)              # 兼容旧版纯 vk


def test_format_empty_bindings():
    assert common.format_binding(0, 0) == "未设置"
    assert common.format_wl_entry(0, 0) == "未设"
    assert common.hotkey_mod_bit(common.VK_LCONTROL) == common.HOTKEY_MOD_CTRL
    assert common.hotkey_mod_bit(common.VK_RMENU) == common.HOTKEY_MOD_ALT
    assert common.hotkey_mod_bit(0x47) == 0
    assert common._valid_hotkey(0, 0x47) is True
    assert common._valid_hotkey(0, common.VK_ESCAPE) is False
    assert common._valid_hotkey(0, common.VK_LSHIFT) is False


# -------------------- 日志轮转 --------------------
def test_rotate_log_below_limit_untouched(tmp_path):
    p = tmp_path / "keysync.log"
    p.write_text("small", encoding="utf-8")
    assert common.rotate_log_if_needed(str(p), max_bytes=1024) is False
    assert p.exists() and not (tmp_path / "keysync.log.1").exists()


def test_rotate_log_over_limit_creates_single_backup(tmp_path):
    p = tmp_path / "keysync.log"
    p.write_text("new" * 600, encoding="utf-8")
    assert common.rotate_log_if_needed(str(p), max_bytes=1000) is True
    assert not p.exists()
    assert (tmp_path / "keysync.log.1").read_text(encoding="utf-8") == "new" * 600
    # 再次超限轮转时覆盖旧归档，只保留一份
    p.write_text("later" * 400, encoding="utf-8")
    assert common.rotate_log_if_needed(str(p), max_bytes=1000) is True
    assert (tmp_path / "keysync.log.1").read_text(encoding="utf-8") == "later" * 400


def test_rotate_missing_log_returns_false(tmp_path):
    assert common.rotate_log_if_needed(str(tmp_path / "missing.log"), max_bytes=10) is False


# -------------------- 界面缩放状态与目录定位 --------------------
def test_scale_state_shared_by_common_helpers():
    assert common.scale_px(10) == 10
    common.set_scale_state(dpi_scale=1.5, ui_scale=0.8)
    assert common.get_dpi_scale() == pytest.approx(1.5)
    assert common.get_ui_scale() == pytest.approx(0.8)
    assert common.scale_px(10) == 12
    common.set_scale_state(ui_scale=1.0)
    assert common.get_dpi_scale() == pytest.approx(1.5)
    assert common.scale_px(10) == 15


def test_source_app_dir_is_project_root():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert os.path.normcase(common.app_dir()) == os.path.normcase(root)
    assert os.path.normcase(common.resource_dir()) == os.path.normcase(root)
    assert common.find_icon_path() is not None
