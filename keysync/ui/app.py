# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""主窗口 App 与程序入口 main()。"""

import ctypes
import faulthandler
from tkinter import messagebox, ttk
import os
import queue
import re
import sys
import time
import tkinter as tk
from datetime import datetime

from ..common import APP_AUTHORS, APP_LICENSE, APP_NAME, APP_VERSION, DEFAULT_MOVE_KEYS, FFXIV_CLASS, FOLLOW_MACRO_TIP_NEXT, FOLLOW_WL_SLOTS, GROUND_MACRO_SLOTS, UI_SCALE_OPTIONS, VK_G, app_dir, clear_window_layered_style, detect_dpi, enable_dpi_awareness, enumerate_ffxiv_windows, find_icon_path, find_logo_path, format_binding, format_hotkey, format_wl_entry, get_dpi_scale, get_ui_scale, get_work_area, guard_iconic_repaint_flash, is_admin, kernel32, normalize_wl_entry, release_cursor_clip, rotate_log_if_needed, scale_px, set_scale_state, suppress_iconic_repaint_flash, user32, vk_display_name
from ..config import CALIB_DEFAULT_DEVIATION, CALIB_LABEL_TO_STRATEGY, CALIB_STRATEGY_LABELS, format_ground_slot_brief, load_config_with_issues, normalize_calib_strategy, sanitize_calib_deviation, sanitize_character_name, sanitize_ground_macros, sanitize_move_keys, sanitize_teleport_housing, sanitize_teleport_profiles, sanitize_teleport_unlocked, sanitize_ui_scale, sanitize_whitelist, save_config
from ..engine import SyncEngine
from ..memory import AUTO_START_DELAY_MS
from ..api import API_VERSION, LocalApiServer, filter_events
from ..telemetry import unavailable_snapshot
from .dialogs import KeySettingsDialog, TeleportSettingsDialog
from .theme import UI_BG, UI_BORDER, UI_BORDER_STRONG, UI_CARD, UI_CARD_PADX, UI_CARD_PADY, UI_FOLLOW, UI_FOLLOW_BORDER, UI_FOLLOW_DARK, UI_FOLLOW_SOFT, UI_FOLLOW_SOFT_HOVER, UI_FONT, UI_FONT_BODY, UI_FONT_BUTTON, UI_FONT_CARD_TITLE, UI_FONT_MONO_SMALL, UI_FONT_SMALL, UI_FONT_TITLE, UI_INPUT_BG, UI_LOG_BG, UI_LOG_COUNT, UI_LOG_OK, UI_LOG_TEXT, UI_LOG_TS, UI_LOG_WARN, UI_MUTED, UI_MUTED_STRONG, UI_ON_PRIMARY, UI_PRIMARY, UI_PRIMARY_DARK, UI_PRIMARY_SOFT, UI_PRIMARY_SOFT_HOVER, UI_SUCCESS_TEXT, UI_SURFACE_ALT, UI_SURFACE_HOVER, UI_SURFACE_PRESSED, UI_TEXT, UI_TIP_BG, UI_TIP_BORDER, UI_WARN
from .widgets import Card, Pill, ScrollFrame, Toggle, bind_accordion_header, bind_wraplength, copy_follow_macro, make_dialog_header, make_flat_button, make_focusable, populate_guide_text, set_pill, setup_ttk_styles


_log_fp = None
_mutex_handle = None
class App:
    def __init__(self, api=False):
        self._api_enabled = bool(api)
        self._api_server = None
        self.root = tk.Tk()
        # 创建后立即隐藏，确保构建界面与布局适配过程完全不可见
        self.root.withdraw()
        # 首次映射后外层窗口句柄才确定，届时再安装最小化/恢复防黑块保护
        self.root.bind("<Map>", self._on_root_map_guard, add="+")
        try:
            icon_path = find_icon_path()
            if icon_path:
                self.root.iconbitmap(icon_path)
                self.root.iconbitmap(default=icon_path)
        except Exception:
            pass
        cfg, self._cfg_load_issues = load_config_with_issues()
        # DPI 感知已由 main() 在创建 Tk 前开启；这里按实际 DPI 设置 tk scaling 与像素缩放
        self._dpi = detect_dpi(self.root)
        set_scale_state(dpi_scale=self._dpi / 96.0,
                        ui_scale=sanitize_ui_scale(cfg.get("ui_scale", 1.0)))
        self._scale_factor = get_dpi_scale() * get_ui_scale()
        try:
            self.root.tk.call("tk", "scaling", (self._dpi / 72.0) * get_ui_scale())
        except Exception:
            pass
        self.root.title("%s %s" % (APP_NAME, APP_VERSION))
        self.root.configure(bg=UI_BG)
        self.root.resizable(True, True)
        self._min_w = scale_px(640)
        self._min_h = scale_px(520)
        self.root.minsize(self._min_w, self._min_h)
        self.log_path = os.path.join(app_dir(), "keysync.log")
        rotate_log_if_needed(self.log_path)
        rotate_log_if_needed(os.path.join(app_dir(), "keysync_diag.log"))
        global _log_fp
        try:
            _log_fp = open(self.log_path, "a", encoding="utf-8", buffering=1)
            _log_fp.write("\n===== %s 启动 =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
            faulthandler.enable(file=_log_fp)
        except Exception:
            _log_fp = None
        self.font = (UI_FONT, 10)
        self.logo_img = None  # 主界面顶部 LOGO（需保留引用，避免被垃圾回收）
        try:
            self.root.option_add("*Font", self.font)
        except Exception:
            pass

        self.events = queue.Queue()
        self.engine = SyncEngine(self.events)
        self.hotkey_mods = cfg["hotkey_mods"]
        self.hotkey_vk = cfg["hotkey_vk"]
        self.follow_hotkey_mods = cfg["follow_hotkey_mods"]
        self.follow_hotkey_vk = cfg["follow_hotkey_vk"]
        self.park_hotkey_mods = cfg.get("park_hotkey_mods", 0)
        self.park_hotkey_vk = cfg.get("park_hotkey_vk", VK_G)
        self.follow_macro_mods = cfg["follow_macro_mods"]
        self.follow_macro_vk = cfg["follow_macro_vk"]
        self.test_hotkey_mods = cfg.get("test_hotkey_mods", 0)
        self.test_hotkey_vk = cfg.get("test_hotkey_vk", 0)
        self.follow_whitelist = sanitize_whitelist(cfg.get("follow_whitelist", []))
        self.move_keys = sanitize_move_keys(cfg.get("move_keys", DEFAULT_MOVE_KEYS))
        self.ground_macros = sanitize_ground_macros(cfg.get("ground_macros", []))
        self.teleport_auto_default = bool(cfg.get("teleport_auto", False))
        self.teleport_mods = int(cfg.get("teleport_mods", 0) or 0)
        self.teleport_vk = int(cfg.get("teleport_vk", 0) or 0)
        self.teleport_main_name = sanitize_character_name(cfg.get("teleport_main_name", ""))
        self.teleport_alt_name = sanitize_character_name(cfg.get("teleport_alt_name", ""))
        self.teleport_bidirectional = bool(cfg.get("teleport_bidirectional", False))
        self.teleport_profiles = sanitize_teleport_profiles(cfg.get("teleport_profiles", {}))
        if not self.teleport_profiles:
            legacy_unlocked = sanitize_teleport_unlocked(cfg.get("teleport_unlocked", []))
            legacy_housing = sanitize_teleport_housing(cfg.get("teleport_housing", []))
            legacy_key = self.teleport_alt_name or self.teleport_main_name
            if legacy_key and (legacy_unlocked or legacy_housing):
                self.teleport_profiles[legacy_key] = {
                    "unlocked": legacy_unlocked, "housing": legacy_housing}
        self.auto_resume_default = bool(cfg.get("auto_resume", True))
        self.calib_enabled_default = bool(cfg.get("calib_enabled", True))
        self.calib_strategy_default = normalize_calib_strategy(cfg.get("calib_strategy", "hybrid"))
        self.calib_deviation_default = sanitize_calib_deviation(
            cfg.get("calib_deviation", CALIB_DEFAULT_DEVIATION))
        self.auto_start_sync = bool(cfg.get("auto_start_sync", False))
        self._auto_started = False
        self._auto_start_job = None
        self.follow_tip_dismissed = bool(cfg.get("follow_tip_dismissed", False))
        self._tip_hidden_session = False
        self._tip_shown = False
        self._follow_tip_copied = False
        self.engine.set_hotkeys(
            self.hotkey_mods, self.hotkey_vk,
            self.follow_hotkey_mods, self.follow_hotkey_vk,
            self.follow_macro_mods, self.follow_macro_vk,
            self.test_hotkey_mods, self.test_hotkey_vk,
            self.park_hotkey_mods, self.park_hotkey_vk,
        )
        self.engine.set_follow_whitelist(self.follow_whitelist)
        self.engine.set_move_keys(self.move_keys)
        self.engine.set_ground_macros(self.ground_macros)
        self.engine.set_auto_resume(self.auto_resume_default)
        self.engine.set_calib(self.calib_enabled_default, self.calib_strategy_default,
                              self.calib_deviation_default)
        self.engine.set_auto_teleport(
            self.teleport_auto_default, self.teleport_mods, self.teleport_vk,
            self.teleport_profiles, self.teleport_main_name, self.teleport_alt_name,
            self.teleport_bidirectional)

        self.key_dialog = None
        self.teleport_dialog = None
        self._guide_modal = None
        self.win_vars = {}
        self.marker_labels = {}
        self.checked = {}
        self._last_hwnds = None
        self._hook_failed = False
        self._pill_warn_until = 0.0
        self._pill_sig = None
        self._log_records = []
        self._log_seq = 0
        self._last_log_norm = None
        self._last_log_ts = 0.0
        self._log_collapsed = True
        self._guide_open = False
        self._adv_opt_open = False
        self._compact_mode = False
        self._compact_labels = []
        self._full_req_h = scale_px(900)
        self._compact_job = None
        self._dialog_open_guard = False

        self.side_var = tk.BooleanVar(value=True)
        self.mouse_var = tk.BooleanVar(value=True)
        self.auto_resume_var = tk.BooleanVar(value=self.auto_resume_default)
        self.auto_start_var = tk.BooleanVar(value=self.auto_start_sync)
        self.calib_var = tk.BooleanVar(value=self.calib_enabled_default)
        self.calib_dev_var = tk.StringVar(value="%.1f" % self.calib_deviation_default)
        self.calib_strategy_var = tk.StringVar(
            value=CALIB_STRATEGY_LABELS.get(self.calib_strategy_default, "智能（远距沿轨迹）"))
        self.calib_status_var = tk.StringVar(value="")
        self.teleport_auto_var = tk.BooleanVar(value=self.teleport_auto_default)
        self.teleport_status_var = tk.StringVar(value="")
        self.teleport_summary_var = tk.StringVar(value="")
        self.verbose_var = tk.BooleanVar(value=False)
        self.last_sync_var = tk.StringVar(value="最近同步：暂无")
        self.window_count_var = tk.StringVar(value="已选窗口 0/0")
        self.wl_summary_var = tk.StringVar(value="")
        self.ground_summary_var = tk.StringVar(value="")
        self.state_hint_var = tk.StringVar(value="")
        self.follow_tip_text_var = tk.StringVar(value="")
        self.follow_tip_status_var = tk.StringVar(value="")
        self.follow_tip_next_var = tk.StringVar(value="")
        self.adv_opt_summary_var = tk.StringVar(value="")
        self.log_summary_var = tk.StringVar(value="最近：暂无日志")
        self._refresh_wl_summary()
        self._refresh_ground_summary()
        self._refresh_teleport_summary()

        self._build_ui()
        self._bind_vars()
        self._refresh_pill()
        self._update_toggle_ui()
        for issue in self._cfg_load_issues:
            self._append_log("配置读取提示：" + issue)
        self._cfg_load_issues = []
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<MouseWheel>", self._on_root_mousewheel)
        self.root.bind("<Control-MouseWheel>", self._on_ctrl_mousewheel)
        self.root.bind("<Configure>", self._on_root_configure)
        self._fit_window_height()
        self._show_splash()

    def _show_splash(self):
        """开场动画：黑底白字，显示程序名/版本/作者/协议，共 3 秒淡入淡出。"""
        splash = tk.Toplevel(self.root)
        splash.overrideredirect(True)
        splash.configure(bg="#000000")
        wa = get_work_area()
        if wa:
            wa_x, wa_y, wa_r, wa_b = wa
            wa_w, wa_h = wa_r - wa_x, wa_b - wa_y
        else:
            wa_x = wa_y = 0
            wa_w, wa_h = splash.winfo_screenwidth(), splash.winfo_screenheight()
        w = min(scale_px(600), max(scale_px(320), wa_w - scale_px(40)))
        h = min(scale_px(340), max(scale_px(240), wa_h - scale_px(40)))
        sx = wa_x + max(0, (wa_w - w) // 2)
        sy = wa_y + max(0, (wa_h - h) // 2)
        splash.geometry("%dx%d+%d+%d" % (w, h, sx, sy))
        try:
            splash.attributes("-topmost", True)
        except Exception:
            pass
        splash.attributes("-alpha", 0.0)
        tk.Label(splash, text=APP_NAME, bg="#000000", fg="#ffffff",
                 font=(UI_FONT, 30, "bold")).pack(pady=(82, 14))
        tk.Label(splash, text=APP_VERSION, bg="#000000", fg="#ffffff",
                 font=(UI_FONT, 15)).pack(pady=5)
        tk.Label(splash, text="作者：%s" % APP_AUTHORS, bg="#000000", fg="#ffffff",
                 font=(UI_FONT, 12)).pack(pady=5)
        tk.Label(splash, text="开源协议：%s" % APP_LICENSE, bg="#000000", fg="#ffffff",
                 font=(UI_FONT, 12)).pack(pady=5)
        try:
            splash.update_idletasks()
        except Exception:
            pass

        # 在黑屏动画背后以 alpha=0 映射主窗口，完成字体换行/紧凑模式/限高等布局适配，
        # 用户全程只能看到启动动画，不会看到窗口从空白或中间状态闪出。
        def _prepare_main_hidden():
            try:
                self.root.attributes("-alpha", 0.0)
                self.root.deiconify()
                self.root.update()
                self._fit_window_height()
                self.root.update_idletasks()
                self.root.attributes("-alpha", 0.0)
                self.root.after(120, self._refit_main_hidden)
                self.root.after(240, self._refit_main_hidden)
            except Exception:
                pass

        def _refit_main_hidden():
            try:
                if not self.root.winfo_exists():
                    return
                self.root.attributes("-alpha", 0.0)
                self._fit_window_height()
            except Exception:
                pass

        self.root.after(80, _prepare_main_hidden)

        t0 = time.monotonic()
        fade = 0.6
        total = 3.0

        def tick():
            t = time.monotonic() - t0
            if t >= total:
                try:
                    # 显示主窗口前做最后一次隐藏适配，避免出现可见跳动
                    self.root.attributes("-alpha", 0.0)
                    self._fit_window_height()
                    self.root.update_idletasks()
                    splash.destroy()
                    self.root.deiconify()
                    self.root.attributes("-alpha", 1.0)
                    clear_window_layered_style(self.root)
                    self.root.lift()
                    self.root.focus_force()
                    self._start_engine()
                    self.root.after(50, self._poll_events)
                except Exception:
                    try:
                        splash.destroy()
                    except Exception:
                        pass
                    try:
                        self.root.deiconify()
                        self.root.attributes("-alpha", 1.0)
                        clear_window_layered_style(self.root)
                        self._start_engine()
                        self.root.after(50, self._poll_events)
                    except Exception:
                        pass
                return
            if t < fade:
                alpha = t / fade
            elif t > total - fade:
                alpha = max(0.0, (total - t) / fade)
            else:
                alpha = 1.0
            try:
                splash.attributes("-alpha", alpha)
            except Exception:
                pass
            self.root.after(25, tick)

        tick()

    def _on_root_map_guard(self, event):
        if event.widget is not self.root:
            return
        try:
            suppress_iconic_repaint_flash(self.root)
        except Exception:
            pass

    def _on_root_mousewheel(self, event):
        try:
            if not hasattr(self, "scroll"):
                return
            return self.scroll.handle_wheel(event)
        except Exception:
            return

    def _on_ctrl_mousewheel(self, event):
        try:
            delta = getattr(event, "delta", 0)
            if delta == 0:
                return "break"
            cur = get_ui_scale()
            idx = UI_SCALE_OPTIONS.index(cur) if cur in UI_SCALE_OPTIONS else 0
            if delta > 0:
                new_idx = max(0, idx - 1)
            else:
                new_idx = min(len(UI_SCALE_OPTIONS) - 1, idx + 1)
            if new_idx != idx:
                self._apply_ui_scale(UI_SCALE_OPTIONS[new_idx])
            return "break"
        except Exception:
            return "break"

    def _on_root_configure(self, event):
        if event.widget is not self.root:
            return
        try:
            if self._compact_job is not None:
                self.root.after_cancel(self._compact_job)
        except Exception:
            pass
        try:
            self._compact_job = self.root.after(160, self._check_compact_by_height)
        except Exception:
            self._compact_job = None

    def _check_compact_by_height(self):
        self._compact_job = None
        try:
            if self.root.state() == "withdrawn":
                return
            h = self.root.winfo_height()
            if h <= 1:
                return
            compact = h < self._full_req_h
            if compact != self._compact_mode:
                self._set_compact_mode(compact)
        except Exception:
            pass

    def _set_compact_mode(self, compact):
        compact = bool(compact)
        if compact == self._compact_mode and hasattr(self, "log_text"):
            return
        self._compact_mode = compact
        for lbl, kwargs in getattr(self, "_compact_labels", []):
            try:
                if compact:
                    lbl.pack_forget()
                elif lbl.winfo_manager() != "pack":
                    lbl.pack(**kwargs)
            except Exception:
                pass
        try:
            if hasattr(self, "log_text") and not self._log_collapsed:
                self.log_text.configure(height=3 if compact else 5)
        except Exception:
            pass
        if compact and self._guide_open:
            self._guide_open = False
            try:
                self.guide_body.pack_forget()
                self.guide_arrow.configure(text="▸")
                self.guide_btn.configure(text="展开")
            except Exception:
                pass
        try:
            self._refresh_follow_tip()
        except Exception:
            pass
        try:
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
        except Exception:
            pass

    def _apply_ui_scale(self, new_scale):
        new_scale = sanitize_ui_scale(new_scale)
        if abs(new_scale - get_ui_scale()) < 1e-6:
            return
        try:
            if self.key_dialog is not None:
                self.key_dialog._on_cancel()
        except Exception:
            pass
        set_scale_state(ui_scale=new_scale)
        try:
            self.root.tk.call("tk", "scaling", (self._dpi / 72.0) * get_ui_scale())
        except Exception:
            pass
        self._save_config()
        self._rebuild_ui()
        self._append_log("界面缩放已切换为 %d%%" % int(round(get_ui_scale() * 100)))

    def _cycle_ui_scale(self):
        try:
            cur = get_ui_scale()
            idx = UI_SCALE_OPTIONS.index(cur) if cur in UI_SCALE_OPTIONS else 0
        except Exception:
            idx = 0
        self._apply_ui_scale(UI_SCALE_OPTIONS[(idx + 1) % len(UI_SCALE_OPTIONS)])

    def _rebuild_ui(self):
        for attr in ("scroll", "_fixed_top"):
            try:
                w = getattr(self, attr, None)
                if w is not None:
                    w.destroy()
            except Exception:
                pass
        self.logo_img = None
        self._compact_mode = False
        self._compact_labels = []
        self._tip_shown = False
        self._pill_sig = None
        self._build_ui()
        self._refresh_pill()
        self._update_toggle_ui()
        self._render_logs()
        self._last_hwnds = None
        try:
            self._scan_windows(False)
        except Exception:
            pass
        self._fit_window_height()

    def _fit_window_height(self):
        try:
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                wa_w, wa_h = wa_r - wa_x, wa_b - wa_y
            else:
                wa_x = wa_y = 0
                wa_w, wa_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            margin_h = scale_px(40)
            margin_w = scale_px(32)
            max_h = max(scale_px(420), wa_h - margin_h)
            max_w = max(scale_px(560), wa_w - margin_w)
            min_w = min(scale_px(640), max_w)
            min_h = min(scale_px(520), max_h)
            self._min_w, self._min_h = min_w, min_h
            try:
                self.root.minsize(min_w, min_h)
                self.root.maxsize(max_w, max_h)
            except Exception:
                pass
            # 先按目标宽度完成布局（避免窗口尚未设定宽度时换行测量失真），再决定是否进入紧凑模式
            target_w = min(max(scale_px(740), min_w), max_w)
            body = getattr(self, "scroll", None)
            fixed = getattr(self, "_fixed_top", None)
            self._set_compact_mode(False)
            self.root.geometry("%dx%d+%d+%d" % (target_w, min_h, wa_x, wa_y))
            self.root.update_idletasks()

            def _current_req():
                fh = fixed.winfo_reqheight() if fixed is not None else 0
                bh = body.body.winfo_reqheight() if body is not None else 0
                return fh + bh

            full_req = _current_req()
            self._full_req_h = full_req
            compact = max_h < full_req + scale_px(4)
            self._set_compact_mode(compact)
            self.root.update_idletasks()
            req = _current_req()
            target_h = min(max(req + scale_px(6), min_h), max_h)
            x = wa_x + max(0, (wa_w - target_w) // 2)
            y = wa_y + max(0, (wa_h - target_h) // 2)
            self.root.geometry("%dx%d+%d+%d" % (target_w, target_h, x, y))
            self.root.update_idletasks()
            try:
                if body is not None:
                    body._on_body_configure()
            except Exception:
                pass
            try:
                self._layout_calib_controls()
            except Exception:
                pass
        except Exception:
            pass

    def _on_header_configure(self, event):
        """窄窗口时把顶部右侧按钮换到标题下方，避免挤压/截断。"""
        try:
            if event.widget is not self._hdr:
                return
            need = (self._hdr_left.winfo_reqwidth() + self._hdr_right.winfo_reqwidth()
                    + scale_px(4))
            narrow = event.width < need
            if narrow == self._hdr_narrow:
                return
            self._hdr_narrow = narrow
            if narrow:
                self._hdr_right.grid_configure(row=1, column=0, sticky="w", pady=(scale_px(8), 0))
            else:
                self._hdr_right.grid_configure(row=0, column=1, sticky="ne", pady=0)
        except Exception:
            pass

    # ---------- 界面辅助（仅展示） ----------
    def _make_focusable(self, btn, base_bg=None, focus_color=UI_PRIMARY):
        return make_focusable(btn, base_bg=base_bg, focus_color=focus_color)

    def _setup_main_ttk_style(self):
        setup_ttk_styles(self.root)

    def _refresh_last_sync_style(self):
        try:
            lbl = getattr(self, "last_sync_lbl", None)
            if lbl is None:
                return
            txt = str(self.last_sync_var.get() or "")
            if "暂无" in txt:
                fg = UI_MUTED
            elif any(k in txt for k in ("失败", "异常", "错误")):
                fg = UI_WARN
            else:
                fg = UI_SUCCESS_TEXT
            lbl.configure(fg=fg)
        except Exception:
            pass

    def _layout_log_summary(self):
        try:
            hdr = getattr(self, "_log_hdr", None)
            lbl = getattr(self, "log_summary_lbl", None)
            actions = getattr(self, "_log_actions", None)
            title = getattr(self, "log_title_lbl", None)
            if hdr is None or lbl is None or actions is None or title is None:
                return
            w = hdr.winfo_width()
            if w <= 1:
                return
            avail = w - actions.winfo_reqwidth() - title.winfo_reqwidth() - scale_px(22)
            lbl.configure(wraplength=max(scale_px(120), avail))
        except Exception:
            pass

    def _sync_optional_status_label(self, label, var):
        try:
            if label is None:
                return
            txt = str(var.get() or "").strip()
            if txt:
                if label.winfo_manager() != "pack":
                    label.pack(fill="x", anchor="w", pady=(scale_px(3), 0))
            else:
                if label.winfo_manager() == "pack":
                    label.pack_forget()
        except Exception:
            pass

    def _refresh_adv_opt_summary(self):
        try:
            gm_cnt = sum(1 for s in self.ground_macros if s.get("vk"))
            gm = ("已配置 %d/%d" % (gm_cnt, GROUND_MACRO_SLOTS)) if gm_cnt else "未配置"
            cal = "开" if self.calib_var.get() else "关"
            tp = "开" if self.teleport_auto_var.get() else "关"
            self.adv_opt_summary_var.set(
                "场地宏：%s · 自动校准：%s · 自动传送：%s（实验）" % (gm, cal, tp))
        except Exception:
            pass

    def _layout_calib_controls(self, width=None):
        try:
            grid = getattr(self, "calib_grid", None)
            left = getattr(self, "calib_left", None)
            right = getattr(self, "calib_right", None)
            if grid is None or left is None or right is None:
                return
            w = width if width and width > 1 else grid.winfo_width()
            if w <= 1:
                w = scale_px(640)
            wide = w >= scale_px(600)
            left.grid_forget()
            right.grid_forget()
            if wide:
                grid.grid_columnconfigure(0, weight=1)
                grid.grid_columnconfigure(1, weight=1)
                left.grid(row=0, column=0, sticky="w")
                right.grid(row=0, column=1, sticky="w", padx=(scale_px(18), 0))
            else:
                grid.grid_columnconfigure(0, weight=1)
                grid.grid_columnconfigure(1, weight=0)
                left.grid(row=0, column=0, sticky="w", pady=(0, scale_px(5)))
                right.grid(row=1, column=0, sticky="w")
        except Exception:
            pass

    def _toggle_adv_options(self):
        self._adv_opt_open = not self._adv_opt_open
        try:
            if self._adv_opt_open:
                self.adv_opt_body.pack(fill="x", pady=(scale_px(2), 0))
                self.adv_opt_arrow.configure(text="▾")
            else:
                self.adv_opt_body.pack_forget()
                self.adv_opt_arrow.configure(text="▸")
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
            self._layout_calib_controls()
        except Exception:
            pass

    # ---------- 界面搭建 ----------
    def _build_ui(self):
        root = self.root
        self._compact_labels = []
        self._hdr_narrow = False
        self._setup_main_ttk_style()

        # 顶部状态栏 + 核心操作区固定在滚动区之外，滚动时始终可见
        fixed = tk.Frame(root, bg=UI_BG)
        fixed.pack(side="top", fill="x")
        self._fixed_top = fixed

        # ---------- 顶部状态栏 ----------
        top_card = Card(fixed, padx=16, pady=10)
        top_card.pack(fill="x", padx=scale_px(16), pady=(scale_px(10), scale_px(6)))
        hdr = top_card.body
        self._hdr = hdr
        hdr.grid_columnconfigure(0, weight=1)
        left = tk.Frame(hdr, bg=UI_CARD)
        left.grid(row=0, column=0, sticky="w")
        self._hdr_left = left
        title_row = tk.Frame(left, bg=UI_CARD)
        title_row.pack(anchor="w")
        try:
            logo_path = find_logo_path()
            if logo_path:
                self.logo_img = tk.PhotoImage(file=logo_path)
                tk.Label(title_row, image=self.logo_img, bg=UI_CARD).pack(
                    side="left", padx=(0, scale_px(8)))
        except Exception:
            self.logo_img = None
        tk.Label(title_row, text=APP_NAME, bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_TITLE).pack(side="left")
        tk.Label(title_row, text=APP_VERSION, bg=UI_CARD, fg=UI_MUTED,
                 font=UI_FONT_SMALL).pack(side="left", padx=(scale_px(8), scale_px(8)),
                                          pady=(scale_px(4), 0))
        self.status_pill = Pill(title_row, bg=UI_CARD)
        self.status_pill.pack(side="left", padx=(0, scale_px(6)))
        self.admin_pill = Pill(title_row, bg=UI_CARD, font=UI_FONT_SMALL, height=22)
        self.admin_pill.pack(side="left")
        right = tk.Frame(hdr, bg=UI_CARD)
        right.grid(row=0, column=1, sticky="ne")
        self._hdr_right = right
        key_btn = make_flat_button(right, "⚙ 键位设置", lambda: self._open_key_settings("basic"),
                                   "secondary", font=(UI_FONT, 9, "bold"), padx=10, pady=5)
        key_btn.pack(side="left", padx=(0, scale_px(6)))
        self._make_focusable(key_btn)
        guide_btn = make_flat_button(right, "? 使用说明", self._show_guide, "ghost",
                                     font=UI_FONT_SMALL, padx=10, pady=5)
        guide_btn.pack(side="left", padx=(0, scale_px(6)))
        self._make_focusable(guide_btn, base_bg=UI_CARD)
        self.scale_btn = make_flat_button(
            right, "缩放 %d%% ↻" % int(round(get_ui_scale() * 100)), self._cycle_ui_scale, "secondary",
            font=UI_FONT_SMALL, padx=10, pady=5)
        self.scale_btn.pack(side="left")
        self._make_focusable(self.scale_btn)
        try:
            hdr.bind("<Configure>", self._on_header_configure, add="+")
        except Exception:
            pass
        if not is_admin():
            warn_lbl = tk.Label(
                left, text="未获取管理员权限：部分功能可能失败，请关闭后右键“以管理员身份运行”。",
                bg=UI_CARD, fg=UI_WARN, font=(UI_FONT, 9), justify="left", anchor="w")
            warn_lbl.pack(anchor="w", pady=(scale_px(4), 0))
            bind_wraplength(warn_lbl, left, margin=4)

        # ---------- 核心操作区（固定） ----------
        self.act_card = Card(fixed, padx=16, pady=10)
        self.act_card.pack(fill="x", padx=scale_px(16), pady=(0, scale_px(6)))
        act_card = self.act_card
        row = tk.Frame(act_card.body, bg=UI_CARD)
        row.pack(fill="x")
        self.toggle_btn = make_flat_button(row, self._toggle_btn_text(), self._toggle, "primary",
                                           font=(UI_FONT, 12, "bold"), padx=22, pady=9)
        self.toggle_btn.grid(row=0, column=0, sticky="w")
        self._make_focusable(self.toggle_btn, base_bg=UI_PRIMARY, focus_color=UI_PRIMARY_DARK)
        self.follow_btn = make_flat_button(row, self._follow_btn_text(), self._toggle_follow, "secondary",
                                           font=(UI_FONT, 11, "bold"), padx=16, pady=9)
        self.follow_btn.grid(row=0, column=1, sticky="w", padx=(scale_px(8), 0))
        self._make_focusable(self.follow_btn)
        self.btn_test = make_flat_button(row, "发送测试键 F1", self.engine.test_key, "secondary",
                                         font=UI_FONT_BODY, padx=14, pady=9)
        self.btn_test.grid(row=0, column=2, sticky="w", padx=(scale_px(8), 0))
        self._make_focusable(self.btn_test)
        meta = tk.Frame(act_card.body, bg=UI_CARD)
        meta.pack(fill="x", pady=(scale_px(8), 0))
        self.last_sync_lbl = tk.Label(meta, textvariable=self.last_sync_var, bg=UI_CARD, fg=UI_MUTED,
                                      font=UI_FONT_SMALL)
        self.last_sync_lbl.pack(side="left")
        tk.Frame(meta, bg=UI_BORDER, width=1, height=scale_px(12)).pack(
            side="left", padx=scale_px(10))
        self.window_count_lbl = tk.Label(meta, textvariable=self.window_count_var, bg=UI_CARD,
                                         fg=UI_TEXT, font=UI_FONT_SMALL)
        self.window_count_lbl.pack(side="left")
        self._refresh_last_sync_style()
        self.state_hint_lbl = tk.Label(act_card.body, textvariable=self.state_hint_var, bg=UI_CARD,
                                       fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        self.state_hint_lbl.pack(fill="x", anchor="w", pady=(scale_px(5), 0))
        bind_wraplength(self.state_hint_lbl, act_card.body, margin=4)

        # ---------- 下方滚动区：引导条 / 窗口选择 / 同步选项 / 运行日志 ----------
        self.scroll = ScrollFrame(root, bg=UI_BG)
        self.scroll.pack(fill="both", expand=True)
        container = self.scroll.body

        # ---------- 跟随模式引导条（首次启动/未同步时显示，可关闭） ----------
        self.follow_tip_card = Card(container, pady=9, padx=16, bg=UI_TIP_BG, border=UI_TIP_BORDER)
        tip = self.follow_tip_card.body
        tip_top = tk.Frame(tip, bg=UI_TIP_BG)
        tip_top.pack(fill="x")
        tip_icon = tk.Label(tip_top, text="ⓘ", bg=UI_TIP_BG, fg=UI_MUTED,
                            font=(UI_FONT, 11, "bold"))
        tip_icon.pack(side="left", padx=(0, scale_px(6)), anchor="n", pady=(scale_px(1), 0))
        tip_mid = tk.Frame(tip_top, bg=UI_TIP_BG)
        tip_mid.pack(side="left", fill="x", expand=True)
        tk.Label(tip_mid, text="跟随模式引导", bg=UI_TIP_BG, fg=UI_TEXT,
                 font=(UI_FONT, 10, "bold")).pack(anchor="w")
        tip_wrap_init = scale_px(300)
        tip_text_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_text_var, bg=UI_TIP_BG, fg=UI_TEXT,
                                font=(UI_FONT, 9), justify="left", anchor="w",
                                wraplength=tip_wrap_init)
        tip_text_lbl.pack(fill="x", anchor="w", pady=(scale_px(1), 0))
        bind_wraplength(tip_text_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        tip_status_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_status_var, bg=UI_TIP_BG,
                                  fg=UI_TEXT, font=(UI_FONT, 9, "bold"), justify="left", anchor="w",
                                  wraplength=tip_wrap_init)
        tip_status_lbl.pack(fill="x", anchor="w", pady=(scale_px(4), 0))
        bind_wraplength(tip_status_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        tip_next_lbl = tk.Label(tip_mid, textvariable=self.follow_tip_next_var, bg=UI_TIP_BG,
                                fg=UI_TEXT, font=(UI_FONT, 9, "bold"), justify="left", anchor="w",
                                wraplength=tip_wrap_init)
        bind_wraplength(tip_next_lbl, tip, margin=36, initial=tip_wrap_init, cap_container=tip, cap_margin=36)
        self.follow_tip_text_lbl = tip_text_lbl
        self.follow_tip_status_lbl = tip_status_lbl
        self.follow_tip_next_lbl = tip_next_lbl
        tip_btns = tk.Frame(tip, bg=UI_TIP_BG)
        tip_btns.pack(fill="x", pady=(scale_px(6), 0))
        self.follow_copy_btn = tk.Button(
            tip_btns, text="复制跟随宏", command=self._copy_follow_macro_from_tip,
            font=UI_FONT_SMALL, bg=UI_INPUT_BG, fg=UI_PRIMARY, activebackground=UI_SURFACE_HOVER,
            activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=1,
            highlightbackground=UI_TIP_BORDER, highlightcolor=UI_PRIMARY,
            padx=scale_px(10), pady=scale_px(4), cursor="hand2", takefocus=1)
        self.follow_copy_btn.grid(row=0, column=0, sticky="w", padx=(0, scale_px(4)))
        self.follow_settings_btn = tk.Button(
            tip_btns, text="打开键位设置", command=lambda: self._open_key_settings("basic"),
            font=UI_FONT_SMALL, bg=UI_INPUT_BG, fg=UI_PRIMARY, activebackground=UI_SURFACE_HOVER,
            activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=1,
            highlightbackground=UI_TIP_BORDER, highlightcolor=UI_PRIMARY,
            padx=scale_px(10), pady=scale_px(4), cursor="hand2", takefocus=1)
        self.follow_settings_btn.grid(row=0, column=1, sticky="w", padx=(0, scale_px(4)))
        tk.Button(tip_btns, text="知道了", command=lambda: self._dismiss_follow_tip(False),
                  font=UI_FONT_SMALL, bg=UI_INPUT_BG, fg=UI_TEXT, activebackground=UI_SURFACE_HOVER,
                  activeforeground=UI_TEXT, relief="flat", bd=0, highlightthickness=1,
                  highlightbackground=UI_TIP_BORDER, highlightcolor=UI_PRIMARY,
                  padx=scale_px(10), pady=scale_px(4), cursor="hand2", takefocus=1).grid(
                      row=0, column=2, sticky="w", padx=(0, scale_px(4)))
        tk.Button(tip_btns, text="不再提示", command=lambda: self._dismiss_follow_tip(True),
                  font=UI_FONT_SMALL, bg=UI_TIP_BG, fg=UI_PRIMARY, activebackground=UI_PRIMARY_SOFT_HOVER,
                  activeforeground=UI_PRIMARY, relief="flat", bd=0, highlightthickness=0,
                  padx=scale_px(8), pady=scale_px(4), cursor="hand2", takefocus=1).grid(
                      row=0, column=3, sticky="w")

        for _b in tip_btns.winfo_children():
            try:
                base = UI_TIP_BG if _b.cget("bg") == UI_TIP_BG else UI_TIP_BORDER
                self._make_focusable(_b, base_bg=base)
            except Exception:
                pass

        # ---------- 窗口选择 ----------
        win_card = Card(container, padx=16, pady=9)
        win_card.pack(fill="x", padx=scale_px(16), pady=scale_px(6))
        self.win_card = win_card
        win_hdr = tk.Frame(win_card.body, bg=UI_CARD)
        win_hdr.pack(fill="x")
        tk.Label(win_hdr, text="窗口选择", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(side="left")
        refresh_btn = make_flat_button(win_hdr, "↻ 刷新窗口", self._manual_refresh_windows, "ghost",
                                       font=UI_FONT_SMALL, padx=8, pady=3)
        refresh_btn.pack(side="right")
        self._make_focusable(refresh_btn, base_bg=UI_CARD)
        win_desc_wrap = tk.Frame(win_card.body, bg=UI_CARD)
        win_desc_wrap.pack(fill="x")
        win_desc = tk.Label(
            win_desc_wrap, text="自动识别 FF14 窗口；最前面的窗口为主控，其余勾选窗口接收同步。",
            bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        win_desc.pack(fill="x", pady=(scale_px(2), scale_px(3)))
        bind_wraplength(win_desc, win_desc_wrap, margin=4)
        self._compact_labels.append((win_desc, {"fill": "x", "pady": (scale_px(2), scale_px(3))}))
        self.win_container = tk.Frame(win_card.body, bg=UI_CARD)
        self.win_container.pack(fill="x")

        # ---------- 同步选项 ----------
        opt_card = Card(container, padx=16, pady=10)
        opt_card.pack(fill="x", padx=scale_px(16), pady=scale_px(6))
        self.opt_card = opt_card
        tk.Label(opt_card.body, text="同步选项", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(anchor="w", pady=(0, scale_px(2)))

        def _divider(parent):
            tk.Frame(parent, bg=UI_BORDER, height=1).pack(fill="x", pady=scale_px(6))

        def option_row(parent, title, sub=None, sub_var=None, var=None, link_text=None,
                       link_cmd=None, tag=None, click_cmd=None, compact_sub=True):
            r = tk.Frame(parent, bg=UI_CARD)
            r.pack(fill="x", pady=scale_px(3))
            r.grid_columnconfigure(0, weight=1)
            r.grid_columnconfigure(1, weight=0, minsize=scale_px(64))
            t = tk.Frame(r, bg=UI_CARD)
            t.grid(row=0, column=0, sticky="w")
            trow = tk.Frame(t, bg=UI_CARD)
            trow.pack(anchor="w")
            title_lbl = tk.Label(trow, text=title, bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_BODY)
            title_lbl.pack(side="left")
            if tag:
                tk.Label(trow, text=tag, bg=UI_SURFACE_PRESSED, fg=UI_TEXT, font=UI_FONT_SMALL,
                         padx=scale_px(5)).pack(side="left", padx=(scale_px(6), 0))
            sub_lbl = None
            if sub is not None or sub_var is not None:
                kw = {"textvariable": sub_var} if sub_var is not None else {"text": sub}
                sub_lbl = tk.Label(t, bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                   justify="left", anchor="w", **kw)
                sub_lbl.pack(anchor="w", pady=(scale_px(1), 0))
                bind_wraplength(sub_lbl, r, margin=88)
                if compact_sub:
                    self._compact_labels.append((sub_lbl, {"anchor": "w"}))
            if var is not None:
                Toggle(r, var, bg=UI_CARD).grid(row=0, column=1, sticky="e")
            elif link_text is not None:
                btn = make_flat_button(r, link_text, link_cmd, "ghost",
                                       font=UI_FONT_SMALL, padx=8, pady=4)
                btn.grid(row=0, column=1, sticky="e")
                self._make_focusable(btn, base_bg=UI_CARD)
            if click_cmd is not None:
                for w in (r, t, trow, title_lbl, sub_lbl):
                    if w is not None:
                        try:
                            w.configure(cursor="hand2")
                            w.bind("<Button-1>", lambda e, fn=click_cmd: fn())
                        except Exception:
                            pass
            return r

        def section_title(parent, title, sub=None, right_var=None):
            h = tk.Frame(parent, bg=UI_CARD)
            h.pack(fill="x", pady=(scale_px(3), scale_px(1)))
            h.grid_columnconfigure(0, weight=1)
            h.grid_columnconfigure(1, weight=0, minsize=scale_px(64))
            left_f = tk.Frame(h, bg=UI_CARD)
            left_f.grid(row=0, column=0, sticky="w")
            tk.Label(left_f, text=title, bg=UI_CARD, fg=UI_TEXT,
                     font=UI_FONT_CARD_TITLE).pack(side="left")
            if sub:
                sl = tk.Label(left_f, text=sub, bg=UI_CARD, fg=UI_MUTED,
                              font=UI_FONT_SMALL, justify="left", anchor="w")
                sl.pack(side="left", padx=(scale_px(8), 0))
                bind_wraplength(sl, h, margin=84)
                self._compact_labels.append((sl, {"side": "left", "padx": (scale_px(8), 0)}))
            if right_var is not None:
                Toggle(h, right_var, bg=UI_CARD).grid(row=0, column=1, sticky="e")
            return h, left_f

        option_row(opt_card.body, "同步鼠标侧键", "按键 4 / 5 · 需在游戏内绑定为快捷键", var=self.side_var)
        option_row(opt_card.body, "同步鼠标视角与滚轮", "右键拖动转镜头 · 滚轮缩放", var=self.mouse_var)
        option_row(opt_card.body, "启动时自动开始同步（延迟 5 秒）",
                   "默认关闭；开启后识别到 2 个 FF14 窗口再等约 5 秒自动开启，期间可随时手动开始或停止",
                   var=self.auto_start_var)
        opt_info_wrap = tk.Frame(opt_card.body, bg=UI_CARD)
        opt_info_wrap.pack(fill="x")
        opt_info = tk.Label(opt_info_wrap, text="ⓘ 开始前请将两个窗口镜头朝向对齐一致",
                            bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL)
        opt_info.pack(anchor="w")
        self._compact_labels.append((opt_info, {"anchor": "w"}))
        _divider(opt_card.body)
        section_title(opt_card.body, "跟随模式相关", "主号前台操作，小号执行跟随宏与移动键")
        option_row(opt_card.body, "跟随中按技能等按键自动切回同步",
                   "移动键、空格与放行单键除外；纯修饰键不触发", var=self.auto_resume_var)
        option_row(opt_card.body, "跟随放行单键", sub_var=self.wl_summary_var,
                   link_text="设置 ›", link_cmd=lambda: self._open_key_settings("whitelist"),
                   click_cmd=lambda: self._open_key_settings("whitelist"), compact_sub=False)
        _divider(opt_card.body)

        # ---------- 进阶功能（默认收起，渐进披露） ----------
        adv_hdr = tk.Frame(opt_card.body, bg=UI_CARD, cursor="hand2", takefocus=1,
                           highlightthickness=2, highlightbackground=UI_CARD, highlightcolor=UI_PRIMARY,
                           padx=scale_px(4), pady=scale_px(4))
        adv_hdr.pack(fill="x")
        self.adv_opt_arrow = tk.Label(adv_hdr, text="▾" if self._adv_opt_open else "▸",
                                      bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_CARD_TITLE,
                                      cursor="hand2")
        self.adv_opt_arrow.pack(side="left")
        adv_title = tk.Label(adv_hdr, text="进阶功能", bg=UI_CARD, fg=UI_TEXT,
                             font=UI_FONT_CARD_TITLE, cursor="hand2")
        adv_title.pack(side="left", padx=(scale_px(6), scale_px(10)))
        adv_sum = tk.Label(adv_hdr, textvariable=self.adv_opt_summary_var, bg=UI_CARD, fg=UI_MUTED,
                           font=UI_FONT_SMALL, justify="left", anchor="w", cursor="hand2")
        adv_sum.pack(side="left", fill="x", expand=True)
        bind_wraplength(adv_sum, opt_card.body, margin=96)
        self._adv_opt_hdr_widgets = (adv_hdr, self.adv_opt_arrow, adv_title, adv_sum)
        bind_accordion_header(adv_hdr, self._adv_opt_hdr_widgets, self.adv_opt_arrow,
                              self._toggle_adv_options)

        self.adv_opt_body = tk.Frame(opt_card.body, bg=UI_CARD)
        if self._adv_opt_open:
            self.adv_opt_body.pack(fill="x", pady=(scale_px(2), 0))

        option_row(self.adv_opt_body, "场地技能宏", sub_var=self.ground_summary_var,
                   link_text="设置 ›", link_cmd=lambda: self._open_key_settings("ground"),
                   click_cmd=lambda: self._open_key_settings("ground"), compact_sub=False)
        _divider(self.adv_opt_body)

        section_title(self.adv_opt_body, "自动校准（坐标纠偏）", right_var=self.calib_var)
        cl_sub = tk.Label(self.adv_opt_body,
                          text="只读游戏内存获取坐标；偏差超阈值时短暂接管跟随者走位，回到阈值内自动交还",
                          bg=UI_CARD, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL, justify="left", anchor="w")
        cl_sub.pack(anchor="w", pady=(scale_px(1), scale_px(4)))
        bind_wraplength(cl_sub, self.adv_opt_body, margin=8)
        self.calib_grid = tk.Frame(self.adv_opt_body, bg=UI_CARD)
        self.calib_grid.pack(fill="x", pady=(scale_px(2), 0))
        self.calib_grid.bind("<Configure>", lambda e: self._layout_calib_controls(e.width))
        self.calib_left = tk.Frame(self.calib_grid, bg=UI_CARD)
        tk.Label(self.calib_left, text="偏差阈值", bg=UI_CARD, fg=UI_MUTED_STRONG,
                 font=UI_FONT_BODY).pack(side="left")
        cl_dev = ttk.Spinbox(self.calib_left, from_=1.5, to=10.0, increment=0.5, width=5,
                             textvariable=self.calib_dev_var, font=UI_FONT_BODY,
                             style="Main.TSpinbox", command=self._apply_calib)
        cl_dev.pack(side="left", padx=(scale_px(6), scale_px(3)))
        cl_dev.bind("<FocusOut>", lambda e: self._apply_calib())
        tk.Label(self.calib_left, text="码", bg=UI_CARD, fg=UI_MUTED_STRONG,
                 font=UI_FONT_SMALL).pack(side="left")
        self.calib_right = tk.Frame(self.calib_grid, bg=UI_CARD)
        tk.Label(self.calib_right, text="距离策略", bg=UI_CARD, fg=UI_MUTED_STRONG,
                 font=UI_FONT_BODY).pack(side="left")
        cl_combo = ttk.Combobox(self.calib_right, textvariable=self.calib_strategy_var, width=18,
                                state="readonly", font=UI_FONT_BODY, style="Main.TCombobox",
                                values=tuple(CALIB_STRATEGY_LABELS.values()))
        cl_combo.pack(side="left", padx=(scale_px(6), 0))
        cl_combo.bind("<<ComboboxSelected>>", lambda e: self._apply_calib())
        self.calib_state_lbl = tk.Label(self.adv_opt_body, textvariable=self.calib_status_var,
                                        bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                        justify="left", anchor="w")
        bind_wraplength(self.calib_state_lbl, self.adv_opt_body, margin=8)
        self._sync_optional_status_label(self.calib_state_lbl, self.calib_status_var)
        _divider(self.adv_opt_body)

        tp_hdr = tk.Frame(self.adv_opt_body, bg=UI_CARD)
        tp_hdr.pack(fill="x", pady=(scale_px(3), scale_px(1)))
        tp_hdr.grid_columnconfigure(0, weight=1)
        tp_hdr.grid_columnconfigure(1, weight=0, minsize=scale_px(64))
        tp_left = tk.Frame(tp_hdr, bg=UI_CARD)
        tp_left.grid(row=0, column=0, sticky="w")
        tk.Label(tp_left, text="自动传送（跨图）", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(side="left")
        tk.Label(tp_left, text="实验", bg=UI_SURFACE_PRESSED, fg=UI_TEXT, font=UI_FONT_SMALL,
                 padx=scale_px(5)).pack(side="left", padx=(scale_px(6), 0))
        Toggle(tp_hdr, self.teleport_auto_var, bg=UI_CARD).grid(
            row=0, column=1, sticky="e")
        tp_sub = tk.Label(self.adv_opt_body,
                          text="检测到主号与小号不同地图时，自动暂停转发、打开传送界面选点并落地校验后恢复同步；需先配置角色与传送菜单键",
                          bg=UI_CARD, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL, justify="left", anchor="w")
        tp_sub.pack(anchor="w", pady=(scale_px(1), scale_px(3)))
        bind_wraplength(tp_sub, self.adv_opt_body, margin=8)
        option_row(self.adv_opt_body, "传送角色与目标设置", sub_var=self.teleport_summary_var,
                   link_text="设置 ›", link_cmd=self._open_teleport_settings,
                   click_cmd=self._open_teleport_settings, compact_sub=False)
        self.teleport_state_lbl = tk.Label(self.adv_opt_body, textvariable=self.teleport_status_var,
                                           bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                           justify="left", anchor="w")
        bind_wraplength(self.teleport_state_lbl, self.adv_opt_body, margin=8)
        self._sync_optional_status_label(self.teleport_state_lbl, self.teleport_status_var)
        self._refresh_adv_opt_summary()

        # ---------- 运行日志（默认收起为单行摘要） ----------
        log_card = Card(container, padx=16, pady=9)
        log_card.pack(fill="x", padx=scale_px(16), pady=scale_px(6))
        self.log_card = log_card
        log_hdr = tk.Frame(log_card.body, bg=UI_CARD)
        log_hdr.pack(fill="x")
        log_actions = tk.Frame(log_hdr, bg=UI_CARD)
        log_actions.pack(side="right")
        self._log_hdr = log_hdr
        self._log_actions = log_actions
        log_left = tk.Frame(log_hdr, bg=UI_CARD)
        log_left.pack(side="left", fill="x", expand=True)
        self.log_title_lbl = tk.Label(log_left, text="运行日志", bg=UI_CARD, fg=UI_TEXT,
                                      font=UI_FONT_CARD_TITLE)
        self.log_title_lbl.pack(side="left")
        vf = tk.Frame(log_actions, bg=UI_CARD)
        vf.pack(side="left", padx=(0, scale_px(12)))
        tk.Label(vf, text="详细日志", bg=UI_CARD, fg=UI_MUTED,
                 font=UI_FONT_SMALL).pack(side="left", padx=(0, scale_px(4)))
        Toggle(vf, self.verbose_var, bg=UI_CARD, width=34, height=18).pack(side="left")
        for _txt, _cmd in (("清空", self._clear_logs), ("复制", self._copy_logs)):
            b = make_flat_button(log_actions, _txt, _cmd, "ghost",
                                 font=UI_FONT_SMALL, padx=10, pady=3)
            b.pack(side="left", padx=(0, scale_px(2)))
            self._make_focusable(b, base_bg=UI_CARD)
        self.btn_log_toggle = make_flat_button(log_actions, "展开", self._toggle_log_panel, "ghost",
                                               font=UI_FONT_SMALL, padx=10, pady=3)
        self.btn_log_toggle.pack(side="left")
        self._make_focusable(self.btn_log_toggle, base_bg=UI_CARD)
        self.log_summary_lbl = tk.Label(log_left, textvariable=self.log_summary_var,
                                        bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                        justify="left", anchor="w")
        try:
            log_hdr.bind("<Configure>", lambda e: self._layout_log_summary(), add="+")
        except Exception:
            pass
        self.log_text = tk.Text(
            log_card.body, height=5, bg=UI_LOG_BG, fg=UI_LOG_TEXT, insertbackground=UI_LOG_TEXT,
            relief="flat", bd=0, highlightthickness=0, font=UI_FONT_MONO_SMALL, wrap="word",
            state="disabled", padx=scale_px(10), pady=scale_px(8), spacing1=1)
        self.log_text.tag_configure("ts", foreground=UI_LOG_TS)
        self.log_text.tag_configure("info", foreground=UI_LOG_TEXT)
        self.log_text.tag_configure("ok", foreground=UI_LOG_OK)
        self.log_text.tag_configure("warn", foreground=UI_LOG_WARN)
        self.log_text.tag_configure("count", foreground=UI_LOG_COUNT)
        if self._log_collapsed:
            self.log_summary_lbl.pack(side="left", padx=(scale_px(6), 0))
            self.btn_log_toggle.configure(text="展开")
            self._layout_log_summary()
        else:
            self.log_summary_lbl.pack_forget()
            self.log_text.pack(fill="x", pady=(scale_px(8), 0))
            self.btn_log_toggle.configure(text="收起")

        # ---------- 高级说明折叠面板 ----------
        guide_card = Card(container)
        guide_card.pack(fill="x", padx=scale_px(16), pady=(scale_px(6), scale_px(6)))
        gh = tk.Frame(guide_card.body, bg=UI_CARD, cursor="hand2", takefocus=1,
                      highlightthickness=2, highlightbackground=UI_CARD, highlightcolor=UI_PRIMARY,
                      padx=scale_px(4), pady=scale_px(4))
        gh.pack(fill="x")
        self.guide_arrow = tk.Label(gh, text="▸", bg=UI_CARD, fg=UI_MUTED,
                                    font=UI_FONT_CARD_TITLE, cursor="hand2")
        self.guide_arrow.pack(side="left")
        g_title = tk.Label(gh, text="高级说明 / 使用指南", bg=UI_CARD, fg=UI_TEXT,
                           font=UI_FONT_CARD_TITLE, cursor="hand2")
        g_title.pack(side="left", padx=(scale_px(4), scale_px(8)))
        g_sub = tk.Label(gh, text="Raw Input · DirectInput · 跟随模式 · 场地技能宏 · 权限与排查", bg=UI_CARD,
                         fg=UI_MUTED, font=UI_FONT_SMALL, cursor="hand2", justify="left", anchor="w")
        g_sub.pack(side="left")
        bind_wraplength(g_sub, gh, margin=170)
        self._compact_labels.append((g_sub, {"side": "left"}))
        self.guide_btn = make_flat_button(gh, "展开", self._toggle_guide_panel, "ghost",
                                          font=UI_FONT_SMALL, padx=8, pady=3)
        self.guide_btn.pack(side="right")
        self._make_focusable(self.guide_btn, base_bg=UI_CARD)
        self._guide_hdr_widgets = (gh, self.guide_arrow, g_title, g_sub)
        bind_accordion_header(gh, self._guide_hdr_widgets, self.guide_arrow,
                              self._toggle_guide_panel)
        self.guide_body = tk.Frame(guide_card.body, bg=UI_CARD)
        self.guide_text = tk.Text(
            self.guide_body, height=11, bg=UI_SURFACE_ALT, fg=UI_TEXT, relief="flat", bd=0,
            highlightthickness=0, font=UI_FONT_BODY, wrap="word",
            padx=scale_px(12), pady=scale_px(10), spacing1=1, spacing3=2)
        populate_guide_text(self.guide_text)
        self.guide_text.pack(fill="x")
        if self._guide_open:
            self.guide_body.pack(fill="x", pady=(scale_px(8), 0))
            self.guide_arrow.configure(text="▾")
            self.guide_btn.configure(text="收起")

        footer_lbl = tk.Label(container, text="作者：%s  ·  开源协议：%s" % (APP_AUTHORS, APP_LICENSE),
                              bg=UI_BG, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL)
        footer_pack = {"pady": (scale_px(2), scale_px(10))}
        footer_lbl.pack(**footer_pack)
        self._compact_labels.append((footer_lbl, footer_pack))
        self._refresh_shortcut_texts()
        self._refresh_follow_tip()
        self._layout_calib_controls()
        self._refresh_last_sync_style()

    def _bind_vars(self):
        self.side_var.trace_add("write", lambda *a: self._apply_side_sync())
        self.mouse_var.trace_add("write", lambda *a: self._apply_mouse_sync())
        self.auto_resume_var.trace_add("write", lambda *a: self._apply_auto_resume())
        self.auto_start_var.trace_add("write", lambda *a: self._apply_auto_start())
        self.calib_var.trace_add("write", lambda *a: self._apply_calib())
        self.teleport_auto_var.trace_add("write", lambda *a: self._apply_auto_teleport())
        self.verbose_var.trace_add("write", lambda *a: setattr(self.engine, "verbose", bool(self.verbose_var.get())))
        self.last_sync_var.trace_add("write", lambda *a: self._refresh_last_sync_style())
        self.calib_status_var.trace_add(
            "write", lambda *a: self._sync_optional_status_label(
                getattr(self, "calib_state_lbl", None), self.calib_status_var))
        self.teleport_status_var.trace_add(
            "write", lambda *a: self._sync_optional_status_label(
                getattr(self, "teleport_state_lbl", None), self.teleport_status_var))

    def _apply_side_sync(self):
        self.engine.set_side_sync(bool(self.side_var.get()))

    def _apply_mouse_sync(self):
        self.engine.set_mouse_sync(bool(self.mouse_var.get()))

    def _apply_auto_resume(self):
        self.engine.set_auto_resume(bool(self.auto_resume_var.get()))
        self._save_config()

    def _apply_auto_start(self):
        self.auto_start_sync = bool(self.auto_start_var.get())
        self._save_config()
        if self.auto_start_sync:
            self._auto_started = False  # 用户主动开启开关，允许本次运行内重新调度
            self._schedule_auto_start()
        else:
            self._cancel_auto_start()

    def _apply_calib(self):
        """应用自动校准设置：阈值与策略保存到配置，开关即时生效。"""
        strategy = CALIB_LABEL_TO_STRATEGY.get(self.calib_strategy_var.get(),
                                               self.calib_strategy_default)
        dev = sanitize_calib_deviation(self.calib_dev_var.get())
        self.calib_dev_var.set("%.1f" % dev)
        self.engine.set_calib(bool(self.calib_var.get()), strategy, dev)
        self._save_config()
        self._refresh_adv_opt_summary()

    def _apply_auto_teleport(self):
        """应用跨图自动传送开关与配置。"""
        self.teleport_auto_default = bool(self.teleport_auto_var.get())
        self.engine.set_auto_teleport(
            self.teleport_auto_default, self.teleport_mods, self.teleport_vk,
            self.teleport_profiles, self.teleport_main_name, self.teleport_alt_name,
            self.teleport_bidirectional)
        self._save_config()
        self._append_log("跨图自动传送已%s" % ("开启" if self.teleport_auto_default else "关闭"))
        self._refresh_adv_opt_summary()

    def _refresh_teleport_summary(self):
        alt_name = getattr(self, "teleport_alt_name", "") or ""
        main_name = getattr(self, "teleport_main_name", "") or ""
        profiles = getattr(self, "teleport_profiles", {}) or {}
        stat_name = alt_name or main_name
        prof = profiles.get(stat_name, {}) if stat_name else {}
        if not prof and main_name:
            prof = profiles.get(main_name, {}) or {}
            stat_name = main_name
        count = len(prof.get("unlocked", []) or [])
        housing_n = len(prof.get("housing", []) or [])
        key_txt = format_binding(getattr(self, "teleport_mods", 0), getattr(self, "teleport_vk", 0))
        if not getattr(self, "teleport_vk", 0):
            key_txt = "未设传送菜单键"
        main_n = main_name or "未绑定主号"
        alt_n = alt_name or "未绑定小号"
        bidirectional = bool(getattr(self, "teleport_bidirectional", False))
        arrow = "⇄" if bidirectional else "→"
        mode = "（双向）" if bidirectional else "（仅单向）"
        if stat_name:
            detail = "%s：已解锁 %d 个以太之光 · %d 处住宅" % (stat_name, count, housing_n)
        else:
            detail = "未配置传送角色"
        extra_n = len([n for n in profiles if n and n not in (main_name, alt_name)])
        extra_txt = (" · 其他角色 %d 个" % extra_n) if extra_n > 0 else ""
        self.teleport_summary_var.set("%s %s %s%s · %s%s · %s" % (
            main_n, arrow, alt_n, mode, detail, extra_txt, key_txt))
        self._refresh_adv_opt_summary()

    def _open_teleport_settings(self):
        if self.teleport_dialog is not None:
            try:
                if self.teleport_dialog.top.winfo_exists():
                    self.teleport_dialog.top.lift()
                    self.teleport_dialog.top.focus_force()
                    return
            except Exception:
                pass
            self.teleport_dialog = None
        self.teleport_dialog = TeleportSettingsDialog(self)

    def apply_teleport_settings(self, profiles, main_name=None, alt_name=None, bidirectional=None):
        self.teleport_profiles = sanitize_teleport_profiles(profiles)
        if main_name is not None:
            self.teleport_main_name = sanitize_character_name(main_name)
        if alt_name is not None:
            self.teleport_alt_name = sanitize_character_name(alt_name)
        if bidirectional is not None:
            self.teleport_bidirectional = bool(bidirectional)
        self.engine.set_auto_teleport(
            bool(self.teleport_auto_var.get()), self.teleport_mods, self.teleport_vk,
            self.teleport_profiles, self.teleport_main_name, self.teleport_alt_name,
            self.teleport_bidirectional)
        self._save_config()
        self._refresh_teleport_summary()
        self._append_log("自动传送设置已更新：主号=%s，小号=%s，模式=%s，角色配置=%d 个" % (
            self.teleport_main_name or "未绑定", self.teleport_alt_name or "未绑定",
            "双向" if self.teleport_bidirectional else "单向", len(self.teleport_profiles)))

    # ---------- 状态与文案 ----------
    @staticmethod
    def _hk_suffix(mods, vk):
        return (" (%s)" % format_hotkey(mods, vk)) if vk else ""

    def _toggle_btn_text(self):
        if self.engine.enabled:
            return "停止同步" + self._hk_suffix(self.hotkey_mods, self.hotkey_vk)
        return "开始同步" + self._hk_suffix(self.hotkey_mods, self.hotkey_vk)

    def _follow_btn_text(self):
        if self.engine.follow_mode:
            return "退出跟随模式" + self._hk_suffix(self.follow_hotkey_mods, self.follow_hotkey_vk)
        return "跟随模式" + self._hk_suffix(self.follow_hotkey_mods, self.follow_hotkey_vk)

    def _main_slot_label(self):
        try:
            fg = user32.GetForegroundWindow()
            for i, h in enumerate(self.win_vars.keys(), start=1):
                if h == fg:
                    return "%d号位" % i
        except Exception:
            pass
        return "当前前台"

    def _update_state_hint(self):
        try:
            hk_sync = format_binding(self.hotkey_mods, self.hotkey_vk)
            hk_follow = format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk)
            hk_park = format_binding(self.park_hotkey_mods, self.park_hotkey_vk)
            parked_n = len(self.engine.parked)
            slot = self._main_slot_label()
            if self.engine.enabled and self.engine.follow_mode:
                text = "当前：跟随中（主控 %s，已暂停键盘/侧键转发） · %s 退出跟随模式 · %s 停止同步" % (
                    slot, hk_follow, hk_sync)
                color = UI_FOLLOW
            elif self.engine.enabled and parked_n:
                text = "当前：定点留守中（主控 %s，已留守 %d 个跟随窗口，仅冻结移动键） · %s 恢复完整同步 · %s 停止同步" % (
                    slot, parked_n, hk_park, hk_sync)
                color = UI_FOLLOW
            elif self.engine.enabled:
                text = "当前：同步中（主控 %s，完整映射） · %s 开启跟随模式 · %s 停止同步" % (
                    slot, hk_follow, hk_sync)
                color = UI_MUTED
            else:
                text = "当前未开启同步：先点「开始同步」，再按 %s 或点「跟随模式」。" % hk_follow
                color = UI_MUTED
            self.state_hint_var.set(text)
            if hasattr(self, "state_hint_lbl"):
                self.state_hint_lbl.configure(fg=color)
        except Exception:
            pass

    def _refresh_follow_tip_text(self):
        hk_follow = format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk)
        hk_macro = format_binding(self.follow_macro_mods, self.follow_macro_vk)
        # 拆成两行短句，避免超长 → 串在窄卡片里换行后糊成一团
        steps = ("① 复制跟随宏 → ② 小号粘贴到游戏宏并绑定热键 → ③ 在「键位设置」录制跟随宏键\n"
                 "④ 设置「跟随模式」快捷键 → ⑤ 开启同步后按跟随模式键")
        macro_set = bool(self.follow_macro_vk)
        follow_set = bool(self.follow_hotkey_vk)
        if not macro_set:
            status = "当前尚未设置「跟随宏键」：请先复制宏并在小号游戏内绑定，再回来录制「跟随宏键」。"
        elif not follow_set:
            status = "当前跟随宏键：%s；下一步请设置「跟随模式」快捷键。" % hk_macro
        else:
            status = "已就绪：跟随宏键 %s，跟随模式键 %s。开启同步后按跟随模式键即可进入跟随模式。" % (
                hk_macro, hk_follow)
        self.follow_tip_text_var.set(steps)
        self.follow_tip_status_var.set(status)
        try:
            if hasattr(self, "follow_tip_status_lbl"):
                self.follow_tip_status_lbl.configure(
                    fg=UI_SUCCESS_TEXT if status.startswith("已就绪") else UI_TEXT)
        except Exception:
            pass
        # 下一步提示为空时隐藏 Label，避免空行占位与正文/状态行粘连
        try:
            next_lbl = getattr(self, "follow_tip_next_lbl", None)
            if self._follow_tip_copied:
                self.follow_tip_next_var.set(FOLLOW_MACRO_TIP_NEXT)
                if next_lbl is not None and next_lbl.winfo_manager() != "pack":
                    next_lbl.pack(fill="x", anchor="w", pady=(scale_px(4), 0))
            else:
                self.follow_tip_next_var.set("")
                if next_lbl is not None and next_lbl.winfo_manager() == "pack":
                    next_lbl.pack_forget()
        except Exception:
            pass
        try:
            if hasattr(self, "follow_copy_btn"):
                if macro_set:
                    self.follow_copy_btn.grid_remove()
                else:
                    self.follow_copy_btn.grid()
            # “打开键位设置”始终保留：已就绪时也方便进入修改键位，避免按钮行残缺
            if hasattr(self, "follow_settings_btn"):
                self.follow_settings_btn.grid()
        except Exception:
            pass

    def _copy_follow_macro_from_tip(self):
        def done():
            self._follow_tip_copied = True
            self._refresh_follow_tip_text()
        copy_follow_macro(self.root, self.follow_copy_btn, self._append_log,
                          restore_text="复制跟随宏", on_done=done)

    def _refresh_follow_tip(self):
        show = ((not self.follow_tip_dismissed) and (not self._tip_hidden_session)
                and (not self.engine.enabled) and (not self._compact_mode))
        try:
            if show and not self._tip_shown:
                self._refresh_follow_tip_text()
                before_w = getattr(self, "win_card", None)
                pack_kwargs = {"fill": "x", "padx": scale_px(16), "pady": (scale_px(2), scale_px(6))}
                if before_w is not None:
                    pack_kwargs["before"] = before_w
                self.follow_tip_card.pack(**pack_kwargs)
                self._tip_shown = True
            elif (not show) and self._tip_shown:
                self.follow_tip_card.pack_forget()
                self._tip_shown = False
        except Exception:
            pass

    def _dismiss_follow_tip(self, permanent=False):
        if permanent:
            self.follow_tip_dismissed = True
            self._save_config()
        else:
            self._tip_hidden_session = True
        self._follow_tip_copied = False
        self._refresh_follow_tip_text()
        self._refresh_follow_tip()
        self._update_state_hint()

    def _refresh_wl_summary(self):
        count = sum(1 for e in self.follow_whitelist if normalize_wl_entry(e)[1])
        self.wl_summary_var.set("单独设置 %d/%d · 空格固定放行" % (count, FOLLOW_WL_SLOTS))

    def _refresh_ground_summary(self):
        count = sum(1 for s in self.ground_macros if s.get("vk"))
        if count:
            self.ground_summary_var.set("已配置 %d/%d · 默认占位符 <t>（选中目标放目标脚下）" % (
                count, GROUND_MACRO_SLOTS))
        else:
            self.ground_summary_var.set("未配置 · 最多 %d 个槽位 · 默认占位符 <t>" % GROUND_MACRO_SLOTS)
        self._refresh_adv_opt_summary()

    def _refresh_shortcut_texts(self):
        self._refresh_wl_summary()
        self._refresh_ground_summary()
        self._refresh_teleport_summary()
        self._refresh_follow_tip_text()
        try:
            if hasattr(self, "scale_btn"):
                self.scale_btn.configure(text="缩放 %d%% ↻" % int(round(get_ui_scale() * 100)))
        except Exception:
            pass
        self._refresh_adv_opt_summary()
        self._update_toggle_ui()

    def _set_btn_style(self, b, bg, active_bg, fg=UI_ON_PRIMARY, border=None, focus_color=None):
        border = border or bg
        focus_color = focus_color or UI_PRIMARY
        try:
            b._ui_style = {"bg": bg, "fg": fg, "active_bg": active_bg,
                           "border": border, "focus": focus_color}
            b.configure(bg=bg, activebackground=active_bg, fg=fg, activeforeground=fg,
                        highlightbackground=border, highlightcolor=focus_color)
        except Exception:
            pass

        def on_enter(_e):
            try:
                if str(b.cget("state")) == "disabled":
                    return
                st = getattr(b, "_ui_style", None)
                if st:
                    b.configure(bg=st["active_bg"])
            except Exception:
                pass

        def on_leave(_e):
            try:
                if str(b.cget("state")) == "disabled":
                    return
                st = getattr(b, "_ui_style", None)
                if st:
                    b.configure(bg=st["bg"])
            except Exception:
                pass

        b.bind("<Enter>", on_enter)
        b.bind("<Leave>", on_leave)

    def _refresh_pill(self):
        warn = time.monotonic() < self._pill_warn_until
        sig = (is_admin(), self._hook_failed, warn, self.engine.enabled, self.engine.follow_mode,
               bool(self.engine.parked))
        if sig == self._pill_sig:
            return
        self._pill_sig = sig
        if is_admin():
            set_pill(self.admin_pill, "quiet_success", "🛡 已获取")
        else:
            set_pill(self.admin_pill, "quiet_warn", "⚠ 未获取")
        if self._hook_failed:
            set_pill(self.status_pill, "danger", "异常")
        elif warn:
            set_pill(self.status_pill, "warning", "异常")
        elif self.engine.enabled and self.engine.follow_mode:
            set_pill(self.status_pill, "follow", "跟随模式")
        elif self.engine.enabled and self.engine.parked:
            set_pill(self.status_pill, "follow", "定点留守")
        elif self.engine.enabled:
            set_pill(self.status_pill, "success", "同步中")
        elif not is_admin():
            set_pill(self.status_pill, "quiet_warn", "权限不足")
        else:
            set_pill(self.status_pill, "neutral", "未开启")

    def _update_toggle_ui(self):
        e = self.engine
        try:
            self.toggle_btn.configure(text=self._toggle_btn_text())
            self.follow_btn.configure(text=self._follow_btn_text())
            # 开始/停止同步始终是唯一实心主按钮
            self._set_btn_style(self.toggle_btn, UI_PRIMARY, UI_PRIMARY_DARK, UI_ON_PRIMARY,
                                border=UI_PRIMARY, focus_color=UI_PRIMARY_DARK)
            if e.enabled and e.follow_mode:
                self._set_btn_style(self.follow_btn, UI_FOLLOW_SOFT, UI_FOLLOW_SOFT_HOVER, UI_FOLLOW_DARK,
                                    border=UI_FOLLOW_BORDER, focus_color=UI_FOLLOW_DARK)
            else:
                self._set_btn_style(self.follow_btn, UI_SURFACE_ALT, UI_SURFACE_PRESSED, UI_TEXT,
                                    border=UI_BORDER_STRONG, focus_color=UI_PRIMARY)
            self._set_btn_style(self.btn_test, UI_SURFACE_ALT, UI_SURFACE_PRESSED, UI_TEXT,
                                border=UI_BORDER_STRONG, focus_color=UI_PRIMARY)
        except Exception:
            pass
        self._update_state_hint()
        self._refresh_follow_tip()
        self._refresh_pill()

    def _update_window_count(self):
        total = len(self.win_vars)
        sel = sum(1 for v in self.win_vars.values() if v.get())
        self.window_count_var.set("已选窗口 %d/%d" % (sel, total))
        self._update_state_hint()

    # ---------- 日志（聚合/高亮） ----------
    @staticmethod
    def _classify_log(text):
        if "已自动解除" in text or "已解除" in text or "已尝试解除" in text or "已保存" in text:
            return "ok"
        if text.startswith("异常检测") or any(k in text for k in ("失败", "异常", "错误", "冲突", "崩溃")):
            return "warn"
        if text.startswith("提示") or "请先" in text or "未检测到" in text:
            return "warn"
        return "info"

    def _render_logs(self):
        if not hasattr(self, "log_text"):
            return
        try:
            self.log_text.config(state="normal")
            self.log_text.delete("1.0", "end")
            for rec in self._log_records:
                self.log_text.insert("end", "[%s] " % rec["t"], ("ts",))
                self.log_text.insert("end", rec["text"], (rec["level"],))
                if rec["count"] > 1:
                    self.log_text.insert("end", "  ×%d" % rec["count"], ("count",))
                if rec.get("resolved"):
                    self.log_text.insert("end", "（已自动解除）", ("ok",))
                self.log_text.insert("end", "\n")
            self.log_text.config(state="disabled")
            self.log_text.see("end")
        except Exception:
            pass
        try:
            if self._log_records:
                rec = self._log_records[-1]
                txt = str(rec.get("text") or "")
                if rec.get("count", 1) > 1:
                    txt += " ×%d" % rec["count"]
                if rec.get("resolved"):
                    txt += "（已自动解除）"
                self.log_summary_var.set("最近：%s" % txt)
            else:
                self.log_summary_var.set("最近：暂无日志")
        except Exception:
            pass

    def _append_log(self, text):
        stamp = time.strftime("%H:%M:%S")
        if _log_fp is not None:
            try:
                _log_fp.write("[%s] %s\n" % (stamp, text))
            except Exception:
                pass
        level = self._classify_log(text)
        now = time.time()
        norm = re.sub(r"\d+", "#", text)
        merged = False
        if level != "info" and self._last_log_norm == norm and now - self._last_log_ts <= 4.0 and self._log_records:
            rec = self._log_records[-1]
            rec["count"] += 1
            rec["t"] = stamp
            rec["ts"] = now
            merged = True
        if not merged:
            if ("已自动解除" in text or "已解除" in text or "已恢复" in text) and self._log_records:
                for rec in reversed(self._log_records[-5:]):
                    if rec["level"] == "warn" and not rec.get("resolved") and now - rec.get("ts", now) <= 5.0:
                        rec["resolved"] = True
                        break
            self._log_seq += 1
            self._log_records.append({
                "t": stamp, "ts": now, "text": text, "level": level,
                "count": 1, "resolved": False, "seq": self._log_seq,
            })
            if len(self._log_records) > 300:
                self._log_records.pop(0)
            self._last_log_norm = norm if level != "info" else None
        self._last_log_ts = now
        self._render_logs()

    def _clear_logs(self):
        self._log_records = []
        self._last_log_norm = None
        self._render_logs()

    def _copy_logs(self):
        lines = []
        for rec in self._log_records:
            line = "[%s] %s" % (rec["t"], rec["text"])
            if rec["count"] > 1:
                line += " ×%d" % rec["count"]
            if rec.get("resolved"):
                line += "（已自动解除）"
            lines.append(line)
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(lines))
            self.root.update()
        except Exception:
            pass

    def _toggle_log_panel(self):
        self._log_collapsed = not self._log_collapsed
        try:
            if self._log_collapsed:
                self.log_text.pack_forget()
                if getattr(self, "log_summary_lbl", None) is not None and \
                        self.log_summary_lbl.winfo_manager() != "pack":
                    self.log_summary_lbl.pack(side="left", padx=(scale_px(6), 0))
                    self._layout_log_summary()
                self.btn_log_toggle.configure(text="展开")
            else:
                if getattr(self, "log_summary_lbl", None) is not None:
                    self.log_summary_lbl.pack_forget()
                self.log_text.pack(fill="x", pady=(scale_px(8), 0))
                self.log_text.configure(height=3 if self._compact_mode else 5)
                self.btn_log_toggle.configure(text="收起")
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
        except Exception:
            pass

    def _toggle_guide_panel(self):
        self._guide_open = not self._guide_open
        try:
            if self._guide_open:
                self.guide_body.pack(fill="x", pady=(scale_px(8), 0))
                self.guide_arrow.configure(text="▾")
                self.guide_btn.configure(text="收起")
            else:
                self.guide_body.pack_forget()
                self.guide_arrow.configure(text="▸")
                self.guide_btn.configure(text="展开")
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
        except Exception:
            pass

    # ---------- 弹窗 ----------
    def _show_guide(self):
        if self._guide_modal is not None:
            try:
                if self._guide_modal.winfo_exists():
                    self._guide_modal.lift()
                    self._guide_modal.focus_force()
                    return
            except Exception:
                pass
            self._guide_modal = None
        top = tk.Toplevel(self.root)
        guard_iconic_repaint_flash(top)
        top.title("使用说明")
        top.configure(bg=UI_BG)
        try:
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                ww, wh = wa_r - wa_x, wa_b - wa_y
            else:
                ww, wh = top.winfo_screenwidth(), top.winfo_screenheight()
            w = min(scale_px(640), max(scale_px(480), ww - scale_px(32)))
            h = min(scale_px(640), max(scale_px(420), wh - scale_px(40)))
            top.geometry("%dx%d+%d+%d" % (w, h, wa_x + max(0, (ww - w) // 2), wa_y + max(0, (wh - h) // 2)))
            top.minsize(min(scale_px(480), w), min(scale_px(420), h))
        except Exception:
            top.geometry("620x620")
        top.transient(self.root)
        self._guide_modal = top
        make_dialog_header(top, "使用说明 / 高级说明",
                           "主界面只保留精简提示，完整说明集中在这里。",
                           bg=UI_BG, padx=20, top_pad=14, bottom_pad=6)
        body_wrap = tk.Frame(top, bg=UI_BG)
        body_wrap.pack(fill="both", expand=True, padx=scale_px(16), pady=(0, scale_px(4)))
        card = Card(body_wrap, padx=UI_CARD_PADX, pady=UI_CARD_PADY)
        card.pack(fill="both", expand=True)
        text_wrap = tk.Frame(card.body, bg=UI_SURFACE_ALT, highlightthickness=1,
                             highlightbackground=UI_BORDER, highlightcolor=UI_BORDER)
        text_wrap.pack(fill="both", expand=True)
        txt = tk.Text(text_wrap, height=20, bg=UI_SURFACE_ALT, fg=UI_TEXT, relief="flat", bd=0,
                      highlightthickness=0, font=UI_FONT_BODY, wrap="word",
                      padx=scale_px(12), pady=scale_px(10), spacing1=1, spacing3=2)
        sb = tk.Scrollbar(text_wrap, orient="vertical", command=txt.yview,
                          width=max(6, scale_px(10)), bg=UI_BORDER, troughcolor=UI_SURFACE_ALT,
                          activebackground=UI_MUTED, relief="flat", bd=0, highlightthickness=0)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        populate_guide_text(txt)
        footer = tk.Frame(top, bg=UI_BG)
        footer.pack(side="bottom", fill="x", padx=scale_px(20), pady=(scale_px(8), scale_px(14)))
        close_btn = make_flat_button(footer, "关闭", top.destroy, "primary",
                                     font=UI_FONT_BUTTON, padx=20, pady=7)
        close_btn.pack(side="right")
        make_focusable(close_btn, focus_color=UI_PRIMARY_DARK)

    def _open_key_settings(self, tab="basic"):
        if self.key_dialog is not None:
            try:
                self.key_dialog.top.lift()
                self.key_dialog._switch_tab(tab)
                self.key_dialog.top.focus_force()
            except Exception:
                self.key_dialog = None
            if self.key_dialog is not None:
                return
        self.key_dialog = KeySettingsDialog(self, tab)

    def apply_key_settings(self, cfg):
        self.hotkey_mods = int(cfg["hotkey_mods"])
        self.hotkey_vk = int(cfg["hotkey_vk"])
        self.follow_hotkey_mods = int(cfg["follow_hotkey_mods"])
        self.follow_hotkey_vk = int(cfg["follow_hotkey_vk"])
        self.park_hotkey_mods = int(cfg.get("park_hotkey_mods", self.park_hotkey_mods))
        self.park_hotkey_vk = int(cfg.get("park_hotkey_vk", self.park_hotkey_vk))
        self.follow_macro_mods = int(cfg["follow_macro_mods"])
        self.follow_macro_vk = int(cfg["follow_macro_vk"])
        self.test_hotkey_mods = int(cfg.get("test_hotkey_mods", 0))
        self.test_hotkey_vk = int(cfg.get("test_hotkey_vk", 0))
        self.teleport_mods = int(cfg.get("teleport_mods", self.teleport_mods))
        self.teleport_vk = int(cfg.get("teleport_vk", self.teleport_vk))
        self.follow_whitelist = sanitize_whitelist(cfg.get("follow_whitelist", []))
        self.move_keys = sanitize_move_keys(cfg.get("move_keys", self.move_keys))
        self.ground_macros = sanitize_ground_macros(cfg.get("ground_macros", self.ground_macros))
        self.engine.set_hotkeys(
            self.hotkey_mods, self.hotkey_vk,
            self.follow_hotkey_mods, self.follow_hotkey_vk,
            self.follow_macro_mods, self.follow_macro_vk,
            self.test_hotkey_mods, self.test_hotkey_vk,
            self.park_hotkey_mods, self.park_hotkey_vk,
        )
        self.engine.set_follow_whitelist(self.follow_whitelist)
        self.engine.set_move_keys(self.move_keys)
        self.engine.set_ground_macros(self.ground_macros)
        self.engine.set_auto_teleport(
            bool(self.teleport_auto_var.get()), self.teleport_mods, self.teleport_vk,
            self.teleport_profiles, self.teleport_main_name, self.teleport_alt_name,
            self.teleport_bidirectional)
        self._save_config()
        self._follow_tip_copied = False
        self._refresh_shortcut_texts()
        wl_desc = "、".join(format_wl_entry(m, v) for m, v in self.follow_whitelist if v) or "无"
        move_desc = "/".join(vk_display_name(v, 0, False) for v in self.move_keys if v) or "无"
        gm_count = sum(1 for s in self.ground_macros if s.get("vk"))
        self._append_log("键位设置已更新：开始/停止=%s，跟随模式=%s，定点留守=%s，跟随宏=%s，发送测试键=%s，传送菜单=%s，放行单键=空格+%s，移动键=%s，场地技能宏=%d 个" % (
            format_binding(self.hotkey_mods, self.hotkey_vk),
            format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk),
            format_binding(self.park_hotkey_mods, self.park_hotkey_vk),
            format_binding(self.follow_macro_mods, self.follow_macro_vk),
            format_binding(self.test_hotkey_mods, self.test_hotkey_vk),
            format_binding(self.teleport_mods, self.teleport_vk),
            wl_desc,
            move_desc,
            gm_count,
        ))
        if gm_count:
            self._append_log("场地技能宏已更新：%s" % "；".join(
                format_ground_slot_brief(i, s) for i, s in enumerate(self.ground_macros) if s.get("vk")))

    # ---------- 引擎启动与事件轮询 ----------
    def _start_engine(self):
        try:
            self.engine.ui_hwnd = int(self.root.wm_frame(), 16)
        except Exception:
            try:
                self.engine.ui_hwnd = int(self.root.winfo_id())
            except Exception:
                self.engine.ui_hwnd = 0
        self.engine.set_side_sync(bool(self.side_var.get()))
        self.engine.set_mouse_sync(bool(self.mouse_var.get()))
        self.engine.start()
        self._append_log("程序已启动，正在监听键盘（%s 开关同步，%s 跟随模式，%s 定点留守）" % (
            format_binding(self.hotkey_mods, self.hotkey_vk),
            format_binding(self.follow_hotkey_mods, self.follow_hotkey_vk),
            format_binding(self.park_hotkey_mods, self.park_hotkey_vk)))
        if not is_admin():
            self._append_log("提示：当前不是管理员身份；若按键发不出去或鼠标同步注入失败，请关闭后用“启动.cmd”重新打开")
        self._refresh_pill()
        self._refresh_windows()
        try:
            self.root.after(80, self._fit_window_height)
        except Exception:
            pass
        # 只读 AI 维护接口：仅在 `--api` 启动时开启；先于自动同步启动，便于外部观察启动状态
        self._start_api_if_needed()
        # 启动时自动开始同步：默认关闭；只有用户在“同步选项”中主动开启才生效，并等待窗口稳定后再开始
        if self.auto_start_sync:
            self._schedule_auto_start()

    def _cancel_auto_start(self):
        job = self._auto_start_job
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
            self._auto_start_job = None

    def _schedule_auto_start(self):
        if not self.auto_start_sync or self._auto_started or self.engine.enabled:
            return
        if self._auto_start_job is not None:
            return
        targets = [h for h, v in self.win_vars.items() if v.get()]
        if len(targets) < 2:
            return
        self._auto_start_job = self.root.after(AUTO_START_DELAY_MS, self._try_auto_start)

    def _try_auto_start(self):
        self._auto_start_job = None
        if not self.auto_start_sync or self._auto_started or self.engine.enabled:
            return
        targets = [h for h, v in self.win_vars.items() if v.get()]
        if len(targets) < 2:
            return
        self._auto_started = True
        self._append_log("自动模式：已等待 %d 秒并确认 %d 个 FF14 窗口，现自动开启同步与坐标校准（可随时手动停止）"
                         % (AUTO_START_DELAY_MS // 1000, len(targets)))
        self.engine.set_enabled(True)
        self._update_toggle_ui()

    # ---------- 只读 AI 维护接口（--api） ----------
    def _start_api_if_needed(self):
        """按 --api 启动只读本机接口；失败只写日志，不影响主程序功能。"""
        if not getattr(self, "_api_enabled", False) or getattr(self, "_api_server", None) is not None:
            return
        try:
            info_path = os.path.join(app_dir(), "keysync_api.json")
            server = LocalApiServer(
                self._api_status, self._api_events, info_path,
                app_name=APP_NAME, app_version=APP_VERSION,
                teleport_provider=self._api_teleport)
            server.start()
            self._api_server = server
            self._append_log("AI 维护接口已开启（只读、仅本机）：%s/ （端口与令牌见 %s）" % (
                server.base_url, info_path))
        except Exception as e:
            self._api_server = None
            self._append_log("AI 维护接口启动失败：%s: %s" % (type(e).__name__, e))

    def _stop_api_if_needed(self):
        server = getattr(self, "_api_server", None)
        if server is None:
            return
        try:
            server.stop()
        except Exception:
            pass
        self._api_server = None

    def _api_status(self):
        """供接口线程调用的只读状态快照：只访问普通字段与 engine 锁内字段，不碰 Tk 对象。"""
        eng = self.engine
        with eng.lock:
            enabled = bool(eng.enabled)
            follow_mode = bool(eng.follow_mode)
            parked_count = len(getattr(eng, "parked", ()) or ())
            targets = [int(h) for h in list(eng.targets)]
            sync_side = bool(getattr(eng, "sync_side", False))
            sync_mouse = bool(getattr(eng, "sync_mouse", False))
            calib_enabled = bool(getattr(eng, "calib_enabled", False))
            calib_strategy = str(getattr(eng, "calib_strategy", "") or "")
            calib_deviation = getattr(eng, "calib_deviation", None)
            calibrating = len(getattr(eng, "calibrating", ()) or ())
            calib_status = str(getattr(eng, "calib_status", "") or "")
            tp_enabled = bool(getattr(eng, "auto_teleport_enabled", False))
            tp_status = str(getattr(eng, "teleport_status", "") or "")
            hold_targets = [int(h) for h in list(getattr(eng, "_teleport_hold", ()) or ())]
            injected_clients = []
            try:
                for c in list(getattr(eng, "_clients", {}).values()):
                    injected_clients.append({
                        "hwnd": int(getattr(c, "hwnd", 0) or 0),
                        "pid": int(getattr(c, "pid", 0) or 0),
                        "role": str(getattr(c, "role", "") or ""),
                        "rbutton_sent": bool(getattr(c, "rbutton_sent", False)),
                        "iat_summary": [[str(n), int(cnt)] for n, cnt in (
                            getattr(c, "iat_summary", []) or [])],
                    })
            except Exception:
                injected_clients = []
            try:
                raw_th = getattr(eng, "_raw_thread", None)
                raw_alive = bool(raw_th is not None and raw_th.is_alive())
            except Exception:
                raw_alive = False
            input_state = {
                "teleport_hold": hold_targets,
                "injected_clients": injected_clients,
                "raw_listener_alive": raw_alive,
                "keyboard_hook": bool(getattr(eng, "_hhook", None)),
                "mouse_hook": bool(getattr(eng, "_mouse_mhook", None)),
                "watchdog": dict(getattr(eng, "watchdog_stats", {}) or {}),
            }
        all_windows = []
        try:
            for hwnd, pid, title in enumerate_ffxiv_windows():
                all_windows.append({"hwnd": int(hwnd), "pid": int(pid), "title": title})
        except Exception:
            pass
        by_hwnd = {w["hwnd"]: w for w in all_windows}
        try:
            fg = int(user32.GetForegroundWindow())
        except Exception:
            fg = 0
        selected = []
        for h in targets:
            info = by_hwnd.get(h, {"hwnd": h, "pid": None, "title": ""})
            item = dict(info)
            item["foreground"] = (h == fg)
            selected.append(item)
        records = list(self._log_records)
        last_record = records[-1] if records else {}
        return {
            "ok": True,
            "api_version": API_VERSION,
            "read_only": True,
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "app": {"name": APP_NAME, "version": APP_VERSION, "admin": bool(is_admin())},
            "sync": {
                "enabled": enabled, "side_sync": sync_side, "mouse_sync": sync_mouse,
                "follow_mode": follow_mode, "park_active": parked_count > 0, "parked_count": parked_count,
            },
            "hooks": {"ok": not bool(getattr(self, "_hook_failed", False))},
            "targets": {"selected": selected, "windows": all_windows, "foreground_hwnd": fg},
            "calibration": {
                "enabled": calib_enabled, "strategy": calib_strategy, "deviation": calib_deviation,
                "calibrating_count": calibrating, "status": calib_status,
            },
            "auto_teleport": {"enabled": tp_enabled, "status": tp_status},
            "input": input_state,
            "events": {
                "last_seq": int(self._log_seq), "retained": len(records),
                "oldest_seq": records[0].get("seq") if records else None,
                "last_text": last_record.get("text", ""),
            },
        }

    def _api_events(self, since, limit):
        result = filter_events(list(self._log_records), self._log_seq, since, limit)
        result["pid"] = os.getpid()
        return result

    def _api_teleport(self):
        """供接口线程调用的只读传送遥测：不读游戏内存、不发送输入、不访问 Tk 对象。"""
        at = getattr(self.engine, "auto_teleporter", None)
        if at is not None and hasattr(at, "telemetry"):
            body = at.telemetry()
        else:
            body = unavailable_snapshot()
        result = {
            "ok": True,
            "api_version": API_VERSION,
            "read_only": True,
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "pid": os.getpid(),
        }
        result.update(body)
        return result

    def _poll_events(self):
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "toggle":
                    self._toggle()
                elif kind == "toggle_follow":
                    self._toggle_follow()
                elif kind == "toggle_park":
                    self._toggle_park()
                elif kind == "follow_mode":
                    self._update_toggle_ui()
                elif kind == "park_mode":
                    self._update_toggle_ui()
                elif kind == "calib":
                    self.calib_status_var.set(ev[1])
                elif kind == "teleport":
                    self.teleport_status_var.set(ev[1])
                elif kind == "sync_auto_stopped":
                    self._auto_started = True
                    self._cancel_auto_start()
                    self._update_toggle_ui()
                elif kind in ("hotkey_captured", "hotkey_cancel", "hotkey_conflict"):
                    dlg = self.key_dialog
                    if dlg is not None:
                        try:
                            dlg.handle_capture(ev)
                        except Exception as e:
                            self._append_log("键位录制处理异常：%s" % e)
                elif kind == "test_key":
                    self.engine.test_key()
                elif kind == "log":
                    text = ev[1]
                    if text.startswith("异常检测"):
                        self._pill_warn_until = time.monotonic() + 4.0
                        self._refresh_pill()
                    self._append_log(text)
                elif kind == "status":
                    msg = ev[1]
                    if msg.startswith("最近同步："):
                        rest = msg[len("最近同步："):]
                        self.last_sync_var.set("最近同步：%s  %s" % (time.strftime("%H:%M:%S"), rest))
                    else:
                        self.last_sync_var.set(msg)
                elif kind == "hook_failed":
                    self._hook_failed = True
                    self._refresh_pill()
        except queue.Empty:
            pass
        try:
            self._refresh_pill()
        except Exception:
            pass
        self.root.after(40, self._poll_events)

    # ---------- 同步开关 ----------
    def _toggle(self):
        # 用户手动开关后，不再执行启动自动开始（避免停止后又自动弹回）
        self._auto_started = True
        self._cancel_auto_start()
        new_state = not self.engine.enabled
        self.engine.set_enabled(new_state)
        self._update_toggle_ui()

    def _toggle_follow(self):
        self.engine.toggle_follow_mode()
        self._update_toggle_ui()

    def _toggle_park(self):
        self.engine.toggle_park()
        self._update_toggle_ui()

    def _save_config(self):
        ok, err = save_config({
            "hotkey_mods": self.hotkey_mods, "hotkey_vk": self.hotkey_vk,
            "follow_hotkey_mods": self.follow_hotkey_mods, "follow_hotkey_vk": self.follow_hotkey_vk,
            "park_hotkey_mods": self.park_hotkey_mods, "park_hotkey_vk": self.park_hotkey_vk,
            "follow_macro_mods": self.follow_macro_mods, "follow_macro_vk": self.follow_macro_vk,
            "test_hotkey_mods": self.test_hotkey_mods, "test_hotkey_vk": self.test_hotkey_vk,
            "follow_whitelist": list(self.follow_whitelist),
            "move_keys": list(self.move_keys),
            "auto_resume": bool(self.auto_resume_var.get()),
            "calib_enabled": bool(self.calib_var.get()),
            "calib_strategy": CALIB_LABEL_TO_STRATEGY.get(
                self.calib_strategy_var.get(), self.calib_strategy_default),
            "calib_deviation": sanitize_calib_deviation(self.calib_dev_var.get()),
            "auto_start_sync": bool(self.auto_start_var.get()),
            "follow_tip_dismissed": bool(self.follow_tip_dismissed),
            "ground_macros": [dict(s) for s in self.ground_macros],
            "teleport_auto": bool(self.teleport_auto_var.get()),
            "teleport_mods": self.teleport_mods,
            "teleport_vk": self.teleport_vk,
            "teleport_unlocked": list((self.teleport_profiles.get(self.teleport_alt_name) or {}).get("unlocked", [])),
            "teleport_housing": [dict(h) for h in (self.teleport_profiles.get(self.teleport_alt_name) or {}).get("housing", [])],
            "teleport_profiles": {
                name: {"unlocked": list(prof.get("unlocked", [])),
                       "housing": [dict(h) for h in prof.get("housing", [])]}
                for name, prof in self.teleport_profiles.items()
            },
            "teleport_main_name": self.teleport_main_name,
            "teleport_alt_name": self.teleport_alt_name,
            "teleport_bidirectional": bool(self.teleport_bidirectional),
            "ui_scale": float(get_ui_scale()),
        })
        if not ok:
            text = "配置保存失败：%s（当前设置仅在本次运行有效，请检查程序目录是否可写）" % err
            if text != getattr(self, "_last_save_error", None):
                self._last_save_error = text
                try:
                    self._append_log(text)
                except Exception:
                    pass
        else:
            self._last_save_error = None
        return ok

    # ---------- 窗口识别 ----------
    def _refresh_windows(self):
        self._scan_windows(False)
        self.root.after(800, self._refresh_windows)

    def _manual_refresh_windows(self):
        self._scan_windows(True)

    def _scan_windows(self, manual=False):
        try:
            wins = enumerate_ffxiv_windows()
            hwnds = [w[0] for w in wins]
            if hwnds != self._last_hwnds:
                self._rebuild_window_rows(wins)
                self._last_hwnds = hwnds
                if wins:
                    self._append_log("检测到 %d 个 FF14 窗口：%s" % (
                        len(wins), "、".join("PID %d" % w[1] for w in wins)))
                else:
                    self._append_log("未检测到 FF14 窗口（class=%s）" % FFXIV_CLASS)
            elif manual:
                self._append_log("已刷新窗口列表：当前 %d 个 FF14 窗口" % len(wins))
            fg = user32.GetForegroundWindow()
            for hwnd, label in self.marker_labels.items():
                active = (hwnd == fg)
                try:
                    label.configure(
                        text="当前前台" if active else "",
                        bg=UI_PRIMARY_SOFT if active else UI_CARD,
                        fg=UI_PRIMARY_DARK,
                        padx=scale_px(6) if active else 0,
                        pady=scale_px(1) if active else 0)
                except Exception:
                    pass
            self._update_window_count()
            if self.auto_start_sync:
                self._schedule_auto_start()
        except Exception as e:
            self._append_log("刷新窗口列表异常：%s" % e)

    def _rebuild_window_rows(self, wins):
        for child in self.win_container.winfo_children():
            child.destroy()
        self.win_vars.clear()
        self.marker_labels.clear()
        if not wins:
            tk.Label(self.win_container, text="未检测到 FF14 窗口，请先启动游戏客户端。",
                     bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL).pack(anchor="w", pady=4)
            self.engine.set_targets([])
            self._update_window_count()
            return
        for idx, (hwnd, pid, title) in enumerate(wins, start=1):
            row = tk.Frame(self.win_container, bg=UI_CARD, padx=scale_px(6), pady=scale_px(4))
            row.pack(fill="x", pady=scale_px(1))
            var = tk.BooleanVar(value=self.checked.get(hwnd, True))
            self.win_vars[hwnd] = var
            cb = tk.Checkbutton(
                row, variable=var, command=lambda h=hwnd: self._on_check_toggled(h),
                bg=UI_CARD, activebackground=UI_CARD, selectcolor=UI_INPUT_BG,
                highlightthickness=1, highlightbackground=UI_CARD, highlightcolor=UI_PRIMARY,
                bd=0, cursor="hand2", takefocus=1)
            cb.pack(side="left", anchor="center")
            rank_lbl = tk.Label(row, text="%d号位" % idx, bg=UI_CARD, fg=UI_TEXT,
                                font=(UI_FONT, 11, "bold"))
            rank_lbl.pack(side="left", anchor="center", padx=(scale_px(4), scale_px(8)))
            right = tk.Frame(row, bg=UI_CARD)
            right.pack(side="right", anchor="center")
            mark = tk.Label(right, text="", bg=UI_CARD, fg=UI_PRIMARY_DARK,
                            font=(UI_FONT, 9, "bold"))
            mark.pack(side="right")
            tech = tk.Entry(
                right, state="readonly", relief="flat", bd=0, highlightthickness=0,
                readonlybackground=UI_CARD, fg=UI_MUTED, font=UI_FONT_MONO_SMALL,
                selectbackground=UI_PRIMARY_SOFT, selectforeground=UI_TEXT,
                takefocus=0, cursor="xterm", width=25)
            tech.pack(side="right", padx=(0, scale_px(8)))
            tech.configure(state="normal")
            tech.delete(0, "end")
            tech.insert(0, "PID %d · 句柄 0x%X" % (pid, hwnd))
            tech.configure(state="readonly")
            self.marker_labels[hwnd] = mark
            hover_widgets = (row, cb, rank_lbl, right, tech)

            def _set_row_bg(on, _widgets=hover_widgets, _cb=cb):
                bg = UI_SURFACE_ALT if on else UI_CARD
                for w in _widgets:
                    try:
                        if isinstance(w, tk.Entry):
                            w.configure(readonlybackground=bg, bg=bg)
                        else:
                            w.configure(bg=bg)
                    except Exception:
                        pass
                try:
                    _cb.configure(activebackground=bg, highlightbackground=bg)
                except Exception:
                    pass

            for w in hover_widgets:
                w.bind("<Enter>", lambda e, f=_set_row_bg: f(True))
                w.bind("<Leave>", lambda e, f=_set_row_bg: f(False))
        self._apply_targets()

    def _on_check_toggled(self, hwnd):
        var = self.win_vars.get(hwnd)
        if var is not None:
            self.checked[hwnd] = bool(var.get())
        self._apply_targets()

    def _apply_targets(self):
        targets = [h for h, v in self.win_vars.items() if v.get()]
        self.engine.set_targets(targets)
        self._update_window_count()

    # ---------- 退出 ----------
    def _on_close(self):
        self._stop_api_if_needed()
        try:
            if self.key_dialog is not None:
                self.key_dialog._on_cancel()
        except Exception:
            pass
        try:
            if self.teleport_dialog is not None:
                self.teleport_dialog._close()
        except Exception:
            pass
        try:
            self.engine.stop()
        except Exception:
            pass
        release_cursor_clip()
        try:
            self.root.destroy()
        except Exception:
            pass


def main():
    global _mutex_handle
    # 启动最早处开启高 DPI 感知（创建任何 Tk 窗口之前）
    enable_dpi_awareness()
    _mutex_handle = kernel32.CreateMutexW(None, False, "Global\\FFXIVKeysync_SingleInstance")
    if not _mutex_handle or ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showinfo(APP_NAME, "%s 已经在运行，请勿重复打开。" % APP_NAME)
            root.destroy()
        except Exception:
            pass
        return
    app = App(api=("--api" in sys.argv[1:]))
    app.root.mainloop()
