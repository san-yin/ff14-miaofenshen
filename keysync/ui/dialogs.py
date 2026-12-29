# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""模态弹窗：键位设置 KeySettingsDialog 与自动传送设置 TeleportSettingsDialog。"""

from tkinter import messagebox, ttk
import queue
import threading
import tkinter as tk

from ..common import DEFAULT_MOVE_KEYS, FOLLOW_MACRO_COPY_HINT, FOLLOW_WL_SLOTS, GROUND_MACRO_SLOTS, GROUND_PLACEHOLDERS, MOVE_KEY_SLOTS, VK_BACK, VK_DELETE, VK_F10, VK_G, VK_SPACE, clear_window_layered_style, format_binding, format_hotkey, format_wl_entry, get_work_area, guard_iconic_repaint_flash, normalize_wl_entry, scale_px, vk_display_name
from ..config import AETHERITE_CATALOG, HOUSING_SLOTS, HOUSING_WARDS, HOUSING_WARD_TO_MAP, build_ground_macro_template, build_housing_from_teleport_list, default_config, default_ground_slot, describe_binding_issue, normalize_ground_placeholder, normalize_move_key, sanitize_character_name, sanitize_ground_macros, sanitize_move_keys, sanitize_teleport_housing, sanitize_teleport_profile, sanitize_teleport_profiles, sanitize_whitelist, validate_binding_set
from ..memory import detect_ffxiv_character_names, get_last_detected_character_names, read_character_teleport_data, read_teleport_data_for_names
from .theme import UI_BG, UI_BORDER, UI_BORDER_STRONG, UI_CARD, UI_CARD_PADX, UI_CARD_PADY, UI_FAINT, UI_FONT, UI_FONT_BODY, UI_FONT_BUTTON, UI_FONT_CARD_TITLE, UI_FONT_SMALL, UI_INPUT_BG, UI_MUTED, UI_MUTED_STRONG, UI_ON_PRIMARY, UI_PRIMARY, UI_PRIMARY_DARK, UI_PRIMARY_SOFT, UI_PRIMARY_SOFT_HOVER, UI_SPACE_SM, UI_SUCCESS, UI_SUCCESS_TEXT, UI_SURFACE_ALT, UI_SURFACE_HOVER, UI_TEXT, UI_TIP_BG, UI_TIP_BORDER, UI_WARN, UI_WARN_DARK
from .widgets import Card, Pill, ScrollFrame, ask_confirm, bind_accordion_header, bind_wraplength, copy_follow_macro, make_dialog_footer, make_dialog_header, make_flat_button, make_focusable, make_form_row, make_info_block, make_interactive_keycap, make_keycap, set_activation_guard, set_button_enabled, set_button_kind, set_pill, setup_ttk_styles, style_tab_button


def _hide_window_for_first_layout(win):
    """首次显示前隐藏窗口，避免用户看到中间尺寸/默认位置的闪烁；返回是否使用透明隐藏。"""
    try:
        win.attributes("-alpha", 0.0)
        return True
    except Exception:
        try:
            win.withdraw()
        except Exception:
            pass
        return False


def _reveal_window_after_layout(win, used_alpha):
    try:
        if used_alpha:
            win.attributes("-alpha", 1.0)
            clear_window_layered_style(win)
        else:
            win.deiconify()
    except Exception:
        try:
            win.deiconify()
        except Exception:
            pass


class KeySettingsDialog:
    """模态键位设置弹窗：基础快捷键 + 跟随放行单键 + 移动键 + 场地技能宏，保存前只改草稿。"""

    HOTKEYS = [
        ("toggle", "开始/停止同步", "开启或关闭按键与鼠标同步。"),
        ("follow", "跟随模式", "主号按此键进入/退出跟随模式；主界面「跟随模式」按钮显示同一快捷键。"),
        ("park", "定点留守", "主号在前台按此键冻结/恢复所有跟随窗口的移动键与方向键转发；技能、跳跃、修饰键、鼠标侧键、鼠标视角/滚轮与场地技能宏照常同步，自动校准与自动传送暂停，主号照常操作。默认 G。"),
        ("macro", "跟随宏键", "先在游戏里用小号建宏并绑定按键，点「复制宏」可直接粘贴；再把这里录制为与游戏内宏相同的按键（主号不要绑该宏）。"),
        ("teleport_toggle", "自动过图", "按此键开/关跨图自动传送（默认 F10）。"),
        ("teleport", "传送菜单键", "先在游戏里把通用技能「传送」拖到小号热键栏并绑定一个按键，再在这里录制相同按键；跨图自动传送时用它打开小号传送界面。"),
    ]

    # 底部状态行文案（K03）：基础/放行/移动三页共用空闲默认；反馈短暂显示后回落。
    STATUS_IDLE_DEFAULT = "请选择更改按键的功能。单击右键可以解除设置。"
    STATUS_RECORDING = "请输入更改功能的按键。"
    STATUS_FEEDBACK_MS = 5000

    def _draft_baseline(self):
        """按 app 当前已保存值重建草稿基线（与打开面板时同一套取值）。"""
        app = self.app
        return {
            "toggle": [app.hotkey_mods, app.hotkey_vk],
            "follow": [app.follow_hotkey_mods, app.follow_hotkey_vk],
            "park": [getattr(app, "park_hotkey_mods", 0), getattr(app, "park_hotkey_vk", VK_G)],
            "macro": [app.follow_macro_mods, app.follow_macro_vk],
            "teleport_toggle": [getattr(app, "teleport_toggle_hotkey_mods", 0),
                                getattr(app, "teleport_toggle_hotkey_vk", VK_F10)],
            "teleport": [getattr(app, "teleport_mods", 0), getattr(app, "teleport_vk", 0)],
            "wl": self._pad_wl(app.follow_whitelist),
            "move": self._pad_move(app.move_keys),
            "ground": self._pad_ground(app.ground_macros),
        }

    def __init__(self, app, initial_tab="basic", container=None, top=None):
        self.app = app
        self.engine = app.engine
        self.draft = self._draft_baseline()
        self.recording_target = None
        self._status_timer = None
        self.active_tab = initial_tab
        self.value_labels = {}
        self.follow_copy_btn = None
        self.follow_copy_hint_lbl = None
        self.wl_buttons = {}
        self.move_buttons = {}
        self.ground_buttons = {}
        self.ground_label_vars = []
        self.ground_ph_vars = []
        self.ground_pt_vars = []
        self.tab_frames = {}
        self.tab_btns = {}

        self._closed = False
        self._uniform_content_h = None
        self._fit_geometry = None
        self._embedded = container is not None
        self._container = container
        if self._embedded:
            # 内嵌进设置窗口：不创建独立 Toplevel，内容建在传入的 container 里
            self.top = top if top is not None else app.root
            self._alpha_hidden = False
        else:
            self.top = tk.Toplevel(app.root)
            guard_iconic_repaint_flash(self.top)
            self._alpha_hidden = _hide_window_for_first_layout(self.top)
            self.top.title("键位设置")
            self.top.configure(bg=UI_BG)
            self.top.resizable(True, True)
            self.top.transient(app.root)
            self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self._build()
        self._bind_tab_traversal_block()
        self._refresh()
        self._switch_tab(initial_tab)
        if not self._embedded:
            try:
                self._fit_dialog(initial_tab, measure=False)
                self.top.after(20, self._finish_open)
            except Exception:
                pass

    def _finish_open(self):
        """在透明隐藏状态下完成页签真实内容测量与最终几何设置，再一次性显示。"""
        try:
            if getattr(self, "_closed", False) or not self.top.winfo_exists():
                return
            self.top.update_idletasks()
            self._uniform_content_h = None
            self._fit_dialog(self.active_tab)
            self.top.update_idletasks()
            try:
                self.scroll.sync_scrollbar()
            except Exception:
                pass
            self.top.update_idletasks()
            _reveal_window_after_layout(self.top, self._alpha_hidden)
            try:
                self.top.lift()
                self.top.grab_set()
            except Exception:
                pass
        except Exception:
            _reveal_window_after_layout(self.top, getattr(self, "_alpha_hidden", False))

    def _show_tab_only(self, key):
        """只显示指定页签内容框架（不改变窗口尺寸）。"""
        for k, frame in self.tab_frames.items():
            if k == key:
                if frame.winfo_manager() != "pack":
                    frame.pack(fill="x")
            elif frame.winfo_manager() == "pack":
                frame.pack_forget()

    def _fit_dialog(self, key=None, measure=True):
        """按常规页签（基础/放行/移动）中最高内容确定一次统一高度；测量与首次显隐都在隐藏态完成。"""
        try:
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                wa_w, wa_h = wa_r - wa_x, wa_b - wa_y
            else:
                wa_x = wa_y = 0
                wa_w, wa_h = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
            margin = scale_px(24)
            max_w = max(scale_px(480), wa_w - margin)
            max_h = max(scale_px(400), wa_h - margin)
            w = min(scale_px(780), max_w)
            min_w = min(scale_px(620), max_w)
            min_h = min(scale_px(360), max_h)
            try:
                self.top.minsize(min_w, min_h)
                self.top.maxsize(max_w, max_h)
            except Exception:
                pass

            def _center(h):
                try:
                    rx, ry = self.app.root.winfo_rootx(), self.app.root.winfo_rooty()
                    rw, rh = self.app.root.winfo_width(), self.app.root.winfo_height()
                    x = rx + (rw - w) // 2
                    y = ry + (rh - h) // 2
                except Exception:
                    x = wa_x + (wa_w - w) // 2
                    y = wa_y + (wa_h - h) // 2
                x = min(max(wa_x, x), wa_x + max(0, wa_w - w))
                y = min(max(wa_y, y), wa_y + max(0, wa_h - h))
                return x, y

            cur_w = self.top.winfo_width()
            if cur_w != w:
                x, y = _center(min_h)
                self.top.geometry("%dx%d+%d+%d" % (w, min_h, x, y))
                self.top.update_idletasks()
            if measure and self._uniform_content_h is None:
                # 在窗口隐藏（初始 alpha=0）时完成常规页签高度测量并缓存，避免可见态来回切换页签闪烁
                body = self.scroll.body
                active = self.active_tab
                max_content_h = 0
                try:
                    for k in self.tab_frames:
                        if k == "ground":
                            continue
                        self._show_tab_only(k)
                        self.top.update_idletasks()
                        try:
                            max_content_h = max(max_content_h, int(body.winfo_reqheight()))
                        except Exception:
                            pass
                finally:
                    self._show_tab_only(active)
                    self.top.update_idletasks()
                self._uniform_content_h = max_content_h
            content_h = self._uniform_content_h or 0
            footer_h = 0
            if getattr(self, "footer", None) is not None:
                footer_h = self.footer.winfo_reqheight() + scale_px(8) + scale_px(14) + 1
            desired = content_h + footer_h + scale_px(4) if measure else min_h
            h = min(max(desired, min_h), max_h)
            x, y = _center(h)
            geom = "%dx%d+%d+%d" % (w, h, x, y)
            if getattr(self, "_fit_geometry", None) != geom:
                self._fit_geometry = geom
                self.top.geometry(geom)
            self.top.update_idletasks()
            try:
                self.scroll.sync_scrollbar()
            except Exception:
                pass
            self.top.update_idletasks()
        except Exception:
            pass

    def _focus_btn(self, btn, base_bg=None, focus_color=UI_PRIMARY, always_active=False):
        make_focusable(btn, base_bg=base_bg, focus_color=focus_color)
        if always_active:
            # 取消类按钮不套录制守卫：录制中也要能用键盘退出
            set_activation_guard(btn, lambda: True)
        else:
            set_activation_guard(btn, lambda: self.recording_target is None)
        return btn

    def _bind_tab_traversal_block(self):
        """键位设置窗不做 Tab 焦点导航：窗口级吞掉 Tab / Shift-Tab。

        内嵌进设置窗时只在键位页签可见期间生效，功能设置页签的 Tab 遍历不受影响。
        """
        for seq in ("<Tab>", "<Shift-Tab>"):
            try:
                self.top.bind(seq, self._block_tab_traversal, add="+")
            except Exception:
                pass

    def _block_tab_traversal(self, _event=None):
        if self._embedded:
            try:
                if not self._container.winfo_ismapped():
                    return None
            except Exception:
                return None
        return "break"

    @staticmethod
    def _pad_wl(values):
        out = [normalize_wl_entry(v) for v in list(values)[:FOLLOW_WL_SLOTS]]
        while len(out) < FOLLOW_WL_SLOTS:
            out.append((0, 0))
        return out

    @staticmethod
    def _pad_move(values):
        out = [normalize_move_key(v) for v in list(values)[:MOVE_KEY_SLOTS]]
        while len(out) < MOVE_KEY_SLOTS:
            out.append(0)
        return out

    @staticmethod
    def _pad_ground(values):
        out = sanitize_ground_macros(values)[:GROUND_MACRO_SLOTS]
        while len(out) < GROUND_MACRO_SLOTS:
            out.append(default_ground_slot())
        return out

    def _build(self):
        top = self.top
        parent = self._container if self._embedded else top
        setup_ttk_styles(top)
        self.scroll = ScrollFrame(parent, bg=UI_BG, autohide_vbar=True)
        self.scroll.pack(fill="both", expand=True)
        try:
            parent.bind("<MouseWheel>", self.scroll.handle_wheel)
        except Exception:
            pass
        content = self.scroll.body
        make_dialog_header(content, "键位设置",
                           "录制键位后统一保存；同步运行中请先停止同步再保存。",
                           bg=UI_BG, padx=20, top_pad=14, bottom_pad=8)

        tabs = tk.Frame(content, bg=UI_BG)
        tabs.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(8)))
        self.tab_indicators = {}
        for key, label in (("basic", "基础快捷键"), ("whitelist", "跟随放行单键"),
                           ("move", "移动键"), ("ground", "场地技能宏")):
            holder = tk.Frame(tabs, bg=UI_BG)
            holder.pack(side="left", padx=(0, scale_px(UI_SPACE_SM)))
            btn = tk.Button(holder, text=label, command=lambda k=key: self._switch_tab(k),
                            font=(UI_FONT, 10), relief="flat", bd=0, highlightthickness=1,
                            highlightbackground=UI_BORDER, highlightcolor=UI_PRIMARY,
                            padx=scale_px(14), pady=scale_px(6), cursor="hand2", takefocus=1)
            btn.pack()
            self._focus_btn(btn, base_bg=UI_BORDER_STRONG)
            ind = tk.Frame(holder, bg=UI_BG, height=scale_px(2))
            ind.pack(fill="x")
            self.tab_btns[key] = btn
            self.tab_indicators[key] = ind

        card = Card(content, padx=UI_CARD_PADX, pady=UI_CARD_PADY)
        card.pack(fill="x", padx=scale_px(20))

        # ---------- 基础快捷键 ----------
        basic = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["basic"] = basic
        basic.grid_columnconfigure(0, weight=1)
        basic.grid_columnconfigure(2, minsize=scale_px(66))
        for row_idx, (key, title, sub) in enumerate(self.HOTKEYS):
            left = tk.Frame(basic, bg=UI_CARD)
            left.grid(row=row_idx, column=0, sticky="ew", padx=(0, scale_px(8)), pady=scale_px(5))
            tk.Label(left, text=title, bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_BODY).pack(anchor="w")
            if sub:
                sub_lbl = tk.Label(left, text=sub, bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL,
                                   justify="left", anchor="w", wraplength=scale_px(180))
                sub_lbl.pack(fill="x", anchor="w")
                bind_wraplength(sub_lbl, left, margin=4)
            val = make_interactive_keycap(
                basic, "未设置", width=18, anchor="center", font=(UI_FONT, 9, "bold"),
                on_record=lambda k=key: self._begin_record(k),
                on_clear=lambda k=key: self._on_clear_request(k))
            val.grid(row=row_idx, column=1, sticky="e", padx=(scale_px(8), scale_px(8)),
                     pady=scale_px(5))
            self.value_labels[key] = val
            if key == "macro":
                copy_btn = make_flat_button(basic, "复制宏", self._copy_follow_macro,
                                            "secondary", font=UI_FONT_SMALL, padx=8, pady=4,
                                            width=6)
                copy_btn.grid(row=row_idx, column=2, sticky="e", padx=(0, scale_px(4)),
                              pady=scale_px(5))
                self._focus_btn(copy_btn)
                self.follow_copy_btn = copy_btn
            else:
                tk.Frame(basic, bg=UI_CARD, width=1, height=1).grid(
                    row=row_idx, column=2, sticky="e", padx=(0, scale_px(4)))
        self.follow_copy_hint_lbl = tk.Label(basic, text="", bg=UI_CARD, fg=UI_SUCCESS_TEXT,
                                             font=UI_FONT_SMALL, justify="left", anchor="w")
        self.follow_copy_hint_lbl.grid(row=len(self.HOTKEYS), column=0, columnspan=3, sticky="ew",
                                       pady=(scale_px(2), 0))
        bind_wraplength(self.follow_copy_hint_lbl, basic, margin=4)

        # ---------- 跟随放行单键 ----------
        wl_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["whitelist"] = wl_tab
        fx = tk.Frame(wl_tab, bg=UI_CARD)
        fx.pack(fill="x", pady=scale_px(4))
        tk.Label(fx, text="空格（跳跃）", bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_BODY).pack(side="left")
        p_fix = Pill(fx, bg=UI_CARD, font=(UI_FONT, 9), height=22)
        set_pill(p_fix, "quiet_success", "固定放行")
        p_fix.pack(side="right")
        tk.Label(wl_tab, text="自定义槽位（1~5）", bg=UI_CARD, fg=UI_TEXT,
                 font=(UI_FONT, 10, "bold")).pack(anchor="w", pady=(scale_px(8), scale_px(2)))
        for i in range(FOLLOW_WL_SLOTS):
            r, _left, right = make_form_row(wl_tab, "槽位 %d" % (i + 1), title_width=7)
            r.pack(fill="x", pady=scale_px(3))
            b = make_flat_button(right, "未设置", lambda idx=i: self._begin_record("wl%d" % idx),
                                 "secondary", font=UI_FONT_SMALL, padx=10, pady=4, width=16)
            b.pack(side="left", padx=(0, scale_px(8)))
            self._focus_btn(b)
            b.bind("<Button-3>", lambda e, idx=i: self._on_clear_request("wl%d" % idx))
            self.wl_buttons[i] = b
        wl_box, _ = make_info_block(
            wl_tab,
            "点击槽位后按任意单键或 Ctrl/Alt/Shift 组合键加入白名单（例如 Ctrl + Space）；录制时按 Delete/Backspace 清空该槽，Esc 取消。\n"
            "这些白名单键在跟随模式下也会同步给后台小号（空格单键已固定放行）。")
        wl_box.pack(fill="x", pady=(scale_px(8), 0))

        # ---------- 移动键 ----------
        move_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["move"] = move_tab
        mv_box, _ = make_info_block(
            move_tab, "跟随模式下这些键只用于主号移动：不会触发自动切回完全映射，也不会转发给小号。")
        mv_box.pack(fill="x", pady=(0, scale_px(6)))
        dir_names = ("向前移动", "向后移动", "向左移动", "向右移动")
        for i in range(MOVE_KEY_SLOTS):
            r, _left, right = make_form_row(move_tab, dir_names[i], title_width=8)
            r.pack(fill="x", pady=scale_px(3))
            b = make_flat_button(right, "未设置", lambda idx=i: self._begin_record("mv%d" % idx),
                                 "secondary", font=UI_FONT_SMALL, padx=10, pady=4, width=16)
            b.pack(side="left", padx=(0, scale_px(8)))
            self._focus_btn(b)
            b.bind("<Button-3>", lambda e, idx=i: self._on_clear_request("mv%d" % idx))
            self.move_buttons[i] = b
        mv_box2, _ = make_info_block(
            move_tab,
            "点击槽位后按任意单键录制（仅单键，不支持组合键）；录制时按 Delete/Backspace 清空该槽，Esc 取消。\n"
            "默认 W / S / A / D；使用方向键或 ESDF 等自定义移动方式的玩家可在此修改。")
        mv_box2.pack(fill="x", pady=(scale_px(8), 0))

        # ---------- 场地技能宏（两行紧凑子卡，不折叠隐藏字段） ----------
        ground_tab = tk.Frame(card.body, bg=UI_CARD)
        self.tab_frames["ground"] = ground_tab
        gm_box, _ = make_info_block(
            ground_tab,
            "小号预设宏（点击“复制宏”生成 /micon + /ac 模板）并绑定到小号热键栏同一按键；主号按槽位键时程序把该键发给后台小号触发宏。最多 8 个槽位。")
        gm_box.pack(fill="x", pady=(0, scale_px(4)))
        tk.Label(ground_tab,
                 text="官方技能名（如 庇护所/野战治疗阵/地星），不要填玩家昵称",
                 bg=UI_CARD, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL, anchor="w").pack(
                     fill="x", pady=(0, scale_px(4)))
        ph_values = ["<%s>" % p for p in GROUND_PLACEHOLDERS]
        for i in range(GROUND_MACRO_SLOTS):
            slot = self.draft["ground"][i]
            slot_card = tk.Frame(ground_tab, bg=UI_INPUT_BG, highlightthickness=1,
                                 highlightbackground=UI_BORDER, highlightcolor=UI_BORDER,
                                 padx=scale_px(10), pady=scale_px(8))
            slot_card.pack(fill="x", pady=scale_px(4))
            row1 = tk.Frame(slot_card, bg=UI_INPUT_BG)
            row1.pack(fill="x")
            tk.Label(row1, text="槽位 %d" % (i + 1), bg=UI_INPUT_BG, fg=UI_TEXT,
                     font=UI_FONT_BODY, width=6, anchor="w").pack(side="left")
            lv = tk.StringVar(value=slot.get("label", ""))
            self.ground_label_vars.append(lv)
            entry = tk.Entry(row1, textvariable=lv, width=22, font=UI_FONT_BODY,
                             relief="flat", bd=0, highlightthickness=1,
                             highlightbackground=UI_BORDER_STRONG, highlightcolor=UI_PRIMARY,
                             bg=UI_INPUT_BG, fg=UI_TEXT, insertbackground=UI_TEXT)
            entry.pack(side="left", padx=(0, scale_px(8)), ipady=scale_px(3))
            b = make_flat_button(row1, "未设置", lambda idx=i: self._begin_record("gm%d" % idx),
                                 "secondary", font=UI_FONT_SMALL, padx=8, pady=4, width=14)
            b.pack(side="left")
            self._focus_btn(b)
            self.ground_buttons[i] = b
            row2 = tk.Frame(slot_card, bg=UI_INPUT_BG)
            row2.pack(fill="x", pady=(scale_px(6), 0))
            tk.Label(row2, text="占位符", bg=UI_INPUT_BG, fg=UI_MUTED_STRONG,
                     font=UI_FONT_SMALL).pack(side="left")
            pv = tk.StringVar(value="<%s>" % normalize_ground_placeholder(slot.get("placeholder")))
            self.ground_ph_vars.append(pv)
            ttk.Combobox(row2, textvariable=pv, values=ph_values, state="readonly", width=11,
                         font=UI_FONT_BODY, style="Shared.TCombobox",
                         takefocus=1).pack(side="left", padx=(scale_px(4), scale_px(10)))
            ptv = tk.BooleanVar(value=bool(slot.get("passthrough", True)))
            self.ground_pt_vars.append(ptv)
            chk = tk.Checkbutton(row2, text="透传主号", variable=ptv, bg=UI_INPUT_BG, fg=UI_TEXT,
                                 activebackground=UI_INPUT_BG, activeforeground=UI_TEXT,
                                 selectcolor=UI_INPUT_BG, highlightthickness=1,
                                 highlightbackground=UI_INPUT_BG, highlightcolor=UI_PRIMARY,
                                 bd=0, font=UI_FONT_SMALL, takefocus=1)
            chk.pack(side="left")
            make_focusable(chk, base_bg=UI_INPUT_BG)
            set_activation_guard(chk, lambda: self.recording_target is None)
            right_btn = tk.Frame(row2, bg=UI_INPUT_BG)
            right_btn.pack(side="right")
            copy_btn = make_flat_button(right_btn, "复制宏", lambda idx=i: self._copy_ground_macro(idx),
                                        "ghost", font=UI_FONT_SMALL, padx=8, pady=3)
            copy_btn.pack(side="left", padx=(0, scale_px(2)))
            self._focus_btn(copy_btn, base_bg=UI_INPUT_BG)
            test_btn = make_flat_button(right_btn, "测试", lambda idx=i: self._test_ground(idx),
                                        "ghost", font=UI_FONT_SMALL, padx=8, pady=3)
            test_btn.pack(side="left")
            self._focus_btn(test_btn, base_bg=UI_INPUT_BG)
        gm_box2, _ = make_info_block(
            ground_tab,
            "<t> 最常用（选中目标放目标脚下，未选目标由 <1> 兜底放自己脚下）；<attack1>～<attack8> 需先给敌人打对应攻击标记，否则会报“指定的目标名不正确”；<2>～<8> 为队伍成员位次。\n"
            "透传主号：勾选=主号正常执行并转发小号；取消=拦截主号、仅转发小号（仅在同步开启且主号在前台时生效）。\n"
            "点击槽位键位按钮录制（支持单键或 Ctrl/Alt/Shift 组合键），录制时按 Delete/Backspace 清空该槽，Esc 取消。\n"
            "跟随模式中：未加入放行白名单的透传键会触发自动切回同步；已加入白名单则照常转发且不退出跟随。忍者“缩地”等位移落点不保证精确。")
        gm_box2.pack(fill="x", pady=(scale_px(8), 0))

        tk.Label(content, text="提示：鼠标侧键 4/5 请在游戏内绑定为对应快捷键（不属于软件键位）。",
                 bg=UI_BG, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL, anchor="w").pack(
                     fill="x", padx=scale_px(20), pady=(scale_px(4), scale_px(10)))

        # 固定底部操作栏（内容创建后布局，保证 Tab 顺序与焦点）
        self.footer = make_dialog_footer(parent, before=self.scroll)
        restore_btn = make_flat_button(self.footer, "恢复默认键位", self._restore_defaults, "quiet",
                                       font=UI_FONT_BODY, padx=10, pady=6)
        restore_btn.pack(side="left")
        self._focus_btn(restore_btn)
        save_btn = make_flat_button(self.footer, "保存并应用", self._save, "primary",
                                    font=UI_FONT_BUTTON, padx=16, pady=7)
        save_btn.pack(side="right")
        self._focus_btn(save_btn, focus_color=UI_PRIMARY_DARK)
        cancel_btn = make_flat_button(self.footer, "取消", self._on_cancel, "secondary",
                                      font=UI_FONT_BODY, padx=14, pady=7)
        cancel_btn.pack(side="right", padx=(0, 8))
        self._focus_btn(cancel_btn, always_active=True)
        tk.Frame(parent, bg=UI_BORDER, height=1).pack(side="bottom", fill="x",
                                                    padx=scale_px(20), before=self.scroll)
        # 状态行常驻底框：放在按钮栏上方、分隔线之上，任何页签与滚动位置都可见
        self.status_lbl = tk.Label(parent, text="", bg=UI_BG, fg=UI_MUTED_STRONG,
                                   font=UI_FONT_SMALL, anchor="w", justify="left")
        self.status_lbl.pack(side="bottom", fill="x", padx=scale_px(20),
                             pady=(scale_px(6), scale_px(2)), before=self.scroll)
        bind_wraplength(self.status_lbl, parent, margin=40)

    def _switch_tab(self, key):
        self.active_tab = key
        self._show_tab_only(key)
        indicators = getattr(self, "tab_indicators", {})
        for k, btn in self.tab_btns.items():
            style_tab_button(btn, k == key, indicators.get(k), indicator_bg=UI_BG)
        try:
            self.top.update_idletasks()
            if hasattr(self.scroll, "canvas"):
                self.scroll.canvas.yview_moveto(0.0)
            self.scroll.sync_scrollbar()
        except Exception:
            pass
        if self.recording_target is not None:
            self._set_status(self.STATUS_RECORDING, UI_PRIMARY, transient=False)
        else:
            self._set_status(self._status_default(), UI_MUTED, transient=False)

    def _status_default(self):
        if self.active_tab in ("basic", "whitelist", "move"):
            return self.STATUS_IDLE_DEFAULT
        return ""

    def _cancel_status_timer(self):
        if getattr(self, "_status_timer", None) is not None:
            try:
                self.top.after_cancel(self._status_timer)
            except Exception:
                pass
            self._status_timer = None

    def _set_status(self, text, color=UI_MUTED, transient=True):
        try:
            if color == UI_MUTED:
                color = UI_MUTED_STRONG
            elif color == UI_SUCCESS:
                color = UI_SUCCESS_TEXT
            elif color == UI_WARN:
                color = UI_WARN_DARK
            self.status_lbl.configure(text=text, fg=color)
        except Exception:
            pass
        self._cancel_status_timer()
        if transient and text:
            try:
                self._status_timer = self.top.after(self.STATUS_FEEDBACK_MS, self._status_revert)
            except Exception:
                self._status_timer = None

    def _status_revert(self):
        self._status_timer = None
        try:
            if getattr(self, "_closed", False) or not self.top.winfo_exists():
                return
        except Exception:
            return
        if self.recording_target is not None:
            self._set_status(self.STATUS_RECORDING, UI_PRIMARY, transient=False)
        else:
            self._set_status(self._status_default(), UI_MUTED, transient=False)

    def _name(self, target):
        if target.startswith("wl"):
            return "槽位 %d" % (int(target[2:]) + 1)
        if target.startswith("gm"):
            return "场地技能宏槽位 %d" % (int(target[2:]) + 1)
        if target.startswith("mv"):
            names = ("向前移动", "向后移动", "向左移动", "向右移动")
            idx = int(target[2:])
            return names[idx] if 0 <= idx < len(names) else "移动键"
        for key, title, _sub in self.HOTKEYS:
            if key == target:
                return title
        return target

    def _refresh(self):
        for key, _title, _sub in self.HOTKEYS:
            mods, vk = self.draft[key]
            lbl = self.value_labels[key]
            rec = (self.recording_target == key)
            if rec:
                lbl.configure(text="请按快捷键…", bg=UI_PRIMARY_SOFT, fg=UI_PRIMARY_DARK,
                              highlightbackground=UI_PRIMARY)
            else:
                if vk:
                    lbl.configure(text=format_binding(mods, vk), bg=UI_INPUT_BG, fg=UI_TEXT,
                                  highlightbackground=UI_BORDER_STRONG)
                else:
                    lbl.configure(text="未设置", bg=UI_INPUT_BG, fg=UI_MUTED_STRONG,
                                  highlightbackground=UI_BORDER_STRONG)
        for i in range(FOLLOW_WL_SLOTS):
            entry = self.draft["wl"][i] if i < len(self.draft["wl"]) else (0, 0)
            m, vk = entry
            rec = (self.recording_target == "wl%d" % i)
            b = self.wl_buttons[i]
            if rec:
                set_button_kind(b, "recording")
                b.configure(text="请按按键…")
            else:
                set_button_kind(b, getattr(b, "_ui_base_kind", "secondary"))
                if vk:
                    b.configure(text=format_wl_entry(m, vk), fg=UI_TEXT)
                else:
                    b.configure(text="未设置", fg=UI_MUTED_STRONG)
        for i in range(MOVE_KEY_SLOTS):
            vk = self.draft["move"][i] if i < len(self.draft["move"]) else 0
            rec = (self.recording_target == "mv%d" % i)
            b = self.move_buttons[i]
            if rec:
                set_button_kind(b, "recording")
                b.configure(text="请按按键…")
            else:
                set_button_kind(b, getattr(b, "_ui_base_kind", "secondary"))
                if vk:
                    b.configure(text=vk_display_name(vk, 0, False), fg=UI_TEXT)
                else:
                    b.configure(text="未设置", fg=UI_MUTED_STRONG)
        for i in range(GROUND_MACRO_SLOTS):
            slot = self.draft["ground"][i] if i < len(self.draft["ground"]) else default_ground_slot()
            rec = (self.recording_target == "gm%d" % i)
            vk = slot.get("vk", 0)
            b = self.ground_buttons[i]
            if rec:
                set_button_kind(b, "recording")
                b.configure(text="请按按键…")
            else:
                set_button_kind(b, getattr(b, "_ui_base_kind", "secondary"))
                if vk:
                    b.configure(text=format_wl_entry(slot.get("mods", 0), vk), fg=UI_TEXT)
                else:
                    b.configure(text="未设置", fg=UI_MUTED_STRONG)

    def _other_bindings(self, exclude=None):
        out = []
        for key, _title, _sub in self.HOTKEYS:
            if key == exclude:
                continue
            mods, vk = self.draft[key]
            if vk:
                out.append((key, mods, vk))
        return out

    def _binding_issues(self, target, mods, vk):
        """目标键位的全部校验问题（唯一事实源 config.validate_binding_set）。"""
        bindings = {key: tuple(self.draft[key]) for key, _t, _s in self.HOTKEYS}
        bindings[target] = (int(mods) & 7, int(vk))
        return [issue for issue in validate_binding_set(
            bindings, self.draft["move"], self.draft["wl"], self.draft["ground"])
            if issue["key"] == target]

    def _check_hotkey_conflict(self, target, mods, vk):
        """冲突判定统一走 config.validate_binding_set（与配置加载、引擎 setter 共用一套规则）。"""
        issues = self._binding_issues(target, mods, vk)
        if issues:
            return describe_binding_issue(issues[0])
        return None

    def _check_wl_conflict(self, idx, mods, vk):
        if mods == 0 and vk == VK_SPACE:
            return "空格已固定放行，无需占用槽位（可录制 Ctrl + Space 等组合键）"
        if mods == 0 and vk in self.draft["move"]:
            return "该按键是移动键，不能作为放行单键"
        for i, (m, v) in enumerate(self.draft["wl"]):
            if i != idx and (m, v) == (mods, vk):
                return "该按键已在槽位 %d 中" % (i + 1)
        for key, m, v in self._other_bindings(None):
            if (m, v) == (mods, vk):
                return "该按键与“%s”快捷键冲突" % self._name(key)
        for i, slot in enumerate(self.draft["ground"]):
            if slot.get("vk") and (slot.get("mods", 0), slot.get("vk")) == (mods, vk):
                return "该按键与场地技能宏槽位 %d 冲突" % (i + 1)
        return None

    def _check_move_conflict(self, idx, vk):
        if vk == VK_SPACE:
            return "空格已固定放行，不能设为移动键"
        for i, v in enumerate(self.draft["move"]):
            if i != idx and v == vk:
                return "该按键已在移动键槽位 %d 中" % (i + 1)
        for m, v in self.draft["wl"]:
            if v and m == 0 and v == vk:
                return "该按键与跟随放行单键冲突"
        for key, m, v in self._other_bindings(None):
            if v and m == 0 and v == vk:
                return "该按键与“%s”快捷键冲突" % self._name(key)
        for i, slot in enumerate(self.draft["ground"]):
            if slot.get("vk") and slot.get("mods", 0) == 0 and slot.get("vk") == vk:
                return "该按键与场地技能宏槽位 %d 冲突" % (i + 1)
        return None

    def _check_ground_conflict(self, idx, mods, vk):
        mods &= 7
        if mods == 0 and vk == VK_SPACE:
            return "空格在跟随模式下固定放行，不能设为场地技能宏键（可录制 Ctrl + Space 等组合键）"
        if mods == 0 and vk in self.draft["move"]:
            return "该按键是移动键，不能设为场地技能宏键（可在“移动键”分页修改）"
        for i, slot in enumerate(self.draft["ground"]):
            if i != idx and slot.get("vk") and (slot.get("mods", 0), slot.get("vk")) == (mods, vk):
                return "该按键已在场地技能宏槽位 %d 中" % (i + 1)
        for key, m, v in self._other_bindings(None):
            if (m, v) == (mods, vk):
                return "该按键与“%s”快捷键冲突" % self._name(key)
        for i, (m, v) in enumerate(self.draft["wl"]):
            if v and (m, v) == (mods, vk):
                return "该按键与跟随放行单键槽位 %d 冲突" % (i + 1)
        return None

    def _begin_record(self, target):
        self.recording_target = target
        self.engine.begin_hotkey_capture(target)
        self._refresh()
        self._set_status(self.STATUS_RECORDING, UI_PRIMARY, transient=False)

    def _on_clear_request(self, target):
        """右键清除统一入口：录制中右键=取消录制（不误清旧键位）；
        其他目标录制进行中忽略；已绑定才清除，未绑定无动作。"""
        if self.recording_target == target:
            self._stop_recording()
            self._set_status("已取消录制", UI_MUTED)
            return
        if self.recording_target is not None:
            return
        if target.startswith("wl"):
            idx = int(target[2:])
            if self.draft["wl"][idx][1]:
                self._clear_slot(idx)
        elif target.startswith("mv"):
            idx = int(target[2:])
            if self.draft["move"][idx]:
                self._clear_move(idx)
        elif self.draft.get(target, [0, 0])[1]:
            self._clear_binding(target)

    def _reject_capture(self, target, err):
        """拒绝提示：状态行显示 + 主界面日志留痕（K05，便于事后追溯）。"""
        self._set_status(err, UI_WARN)
        self.app._append_log("键位录制拒绝（%s）：%s" % (self._name(target), err))

    def _clear_binding(self, key):
        if self.recording_target == key:
            self._stop_recording()
        self.draft[key] = [0, 0]
        self._refresh()
        self._set_status("%s 已清除（尚未保存）" % self._name(key), UI_MUTED)

    def _clear_slot(self, idx):
        if self.recording_target == "wl%d" % idx:
            self._stop_recording()
        self.draft["wl"][idx] = (0, 0)
        self._refresh()
        self._set_status("槽位 %d 已清空（尚未保存）" % (idx + 1), UI_MUTED)

    def _clear_move(self, idx):
        if self.recording_target == "mv%d" % idx:
            self._stop_recording()
        self.draft["move"][idx] = 0
        self._refresh()
        self._set_status("%s 已清空（尚未保存）" % self._name("mv%d" % idx), UI_MUTED)

    def handle_capture(self, ev):
        kind = ev[0]
        target = ev[1] if len(ev) > 1 else None
        if target != self.recording_target:
            return
        if kind == "hotkey_cancel":
            self.recording_target = None
            self._refresh()
            self._set_status("已取消录制", UI_MUTED)
            return
        if kind != "hotkey_captured":
            return
        mods, vk = ev[2], ev[3]
        self.recording_target = None
        if target.startswith("wl"):
            idx = int(target[2:])
            if vk == 0:
                self.draft["wl"][idx] = (0, 0)
                self._set_status("槽位 %d 已清空（尚未保存）" % (idx + 1), UI_MUTED)
            else:
                mods &= 7
                err = self._check_wl_conflict(idx, mods, vk)
                if err:
                    self._reject_capture(target, err)
                else:
                    self.draft["wl"][idx] = (mods, vk)
                    self._set_status("槽位 %d 已录制为：%s（尚未保存）" % (
                        idx + 1, format_wl_entry(mods, vk)), UI_SUCCESS)
        elif target.startswith("mv"):
            idx = int(target[2:])
            if vk == 0:
                self.draft["move"][idx] = 0
                self._set_status("%s 已清空（尚未保存）" % self._name(target), UI_MUTED)
            else:
                err = self._check_move_conflict(idx, vk)
                if err:
                    self._reject_capture(target, err)
                else:
                    self.draft["move"][idx] = vk
                    self._set_status("%s 已录制为：%s（尚未保存）" % (
                        self._name(target), vk_display_name(vk, 0, False)), UI_SUCCESS)
        elif target.startswith("gm"):
            idx = int(target[2:])
            if vk == 0 or ((mods & 7) == 0 and vk in (VK_BACK, VK_DELETE)):
                self.draft["ground"][idx]["mods"] = 0
                self.draft["ground"][idx]["vk"] = 0
                self._set_status("场地技能宏槽位 %d 键位已清空（尚未保存）" % (idx + 1), UI_MUTED)
            else:
                mods &= 7
                err = self._check_ground_conflict(idx, mods, vk)
                if err:
                    self._reject_capture(target, err)
                else:
                    self.draft["ground"][idx]["mods"] = mods
                    self.draft["ground"][idx]["vk"] = vk
                    self._set_status("场地技能宏槽位 %d 已录制为：%s（尚未保存）" % (
                        idx + 1, format_wl_entry(mods, vk)), UI_SUCCESS)
        else:
            mods &= 7
            issues = self._binding_issues(target, mods, vk)
            cross = [i for i in issues if i.get("kind") != "duplicate"]
            if cross:
                # 跨页签冲突（放行/移动/场地宏/空格固定规则）：维持拒绝提示，不弹覆盖框
                self._reject_capture(target, describe_binding_issue(cross[0]))
            elif issues:
                # 仅基础页内部冲突：弹覆盖确认框（默认取消），确定=清空原占用功能并改绑
                occupant = issues[0].get("other")
                ok = ask_confirm(
                    self.top, "键位冲突",
                    "当前键位已设为其他功能。要更改设置吗？\n键位：%s\n当前功能：%s" % (
                        format_hotkey(mods, vk), self._name(occupant)),
                    yes_text="确定", no_text="取消")
                if ok:
                    self.draft[occupant] = [0, 0]
                    self.draft[target] = [mods, vk]
                    self._set_status("%s 已录制为：%s（“%s”已清除，尚未保存）" % (
                        self._name(target), format_hotkey(mods, vk), self._name(occupant)), UI_SUCCESS)
                    self.app._append_log("键位覆盖：%s 改绑 %s，原占用功能“%s”已清除（尚未保存）" % (
                        self._name(target), format_hotkey(mods, vk), self._name(occupant)))
                else:
                    self._set_status("已取消更改，两边键位均保持原设置", UI_MUTED)
                    self.app._append_log("键位覆盖已取消：%s 与“%s”冲突（%s），两边均未更改" % (
                        self._name(target), self._name(occupant), format_hotkey(mods, vk)))
            else:
                self.draft[target] = [mods, vk]
                self._set_status("%s 已录制为：%s（尚未保存）" % (
                    self._name(target), format_hotkey(mods, vk)), UI_SUCCESS)
        self._refresh()

    def _stop_recording(self):
        if self.recording_target is not None:
            self.recording_target = None
            try:
                self.engine.cancel_hotkey_capture()
            except Exception:
                pass
            # 取消录制也要恢复键帽/槽位外观：右键取消与 Esc 兜底分支只改状态行，
            # 刷新统一收在这个幂等出口里（调用方再 _refresh 一次也无副作用）。
            self._refresh()

    def _sync_ground_draft_from_vars(self, idx=None):
        """把场地技能宏分页的输入框/下拉框/复选框同步回草稿（仅未保存状态）。"""
        idxs = range(GROUND_MACRO_SLOTS) if idx is None else (idx,)
        for i in idxs:
            slot = self.draft["ground"][i]
            slot["label"] = self.ground_label_vars[i].get().strip()
            slot["placeholder"] = normalize_ground_placeholder(self.ground_ph_vars[i].get())
            slot["passthrough"] = bool(self.ground_pt_vars[i].get())

    def _sync_ground_vars_from_draft(self):
        for i in range(GROUND_MACRO_SLOTS):
            slot = self.draft["ground"][i] if i < len(self.draft["ground"]) else default_ground_slot()
            self.ground_label_vars[i].set(slot.get("label", ""))
            self.ground_ph_vars[i].set("<%s>" % normalize_ground_placeholder(slot.get("placeholder")))
            self.ground_pt_vars[i].set(bool(slot.get("passthrough", True)))

    def _copy_follow_macro(self):
        def done():
            try:
                if self.follow_copy_hint_lbl is not None and self.follow_copy_hint_lbl.winfo_exists():
                    self.follow_copy_hint_lbl.configure(text=FOLLOW_MACRO_COPY_HINT)
            except Exception:
                pass
            self._set_status(FOLLOW_MACRO_COPY_HINT, UI_SUCCESS)
        copy_follow_macro(self.top, self.follow_copy_btn, self.app._append_log,
                          restore_text="复制宏", on_done=done)

    def _copy_ground_macro(self, idx):
        self._sync_ground_draft_from_vars(idx)
        slot = self.draft["ground"][idx]
        if not (slot.get("label") or "").strip():
            self._set_status("请先填写槽位 %d 的官方技能名（如 庇护所/野战治疗阵/地星），再复制宏" % (idx + 1), UI_WARN)
            return
        text = build_ground_macro_template(slot)
        try:
            self.top.clipboard_clear()
            self.top.clipboard_append(text)
            self.top.update_idletasks()
        except Exception as e:
            self._set_status("复制宏失败：%s" % e, UI_WARN)
            return
        self._set_status("已复制槽位 %d 的宏模板到剪贴板（/micon + /ac 两行）" % (idx + 1), UI_SUCCESS)

    def _test_ground(self, idx):
        self._sync_ground_draft_from_vars(idx)
        cur = self.draft["ground"][idx]
        if not cur.get("vk"):
            self._set_status("槽位 %d 尚未设置键位" % (idx + 1), UI_WARN)
            return
        applied = self.app.ground_macros[idx] if idx < len(self.app.ground_macros) else None
        if applied is None or applied.get("vk") != cur.get("vk") or applied.get("mods", 0) != cur.get("mods", 0):
            self._set_status("槽位 %d 的键位尚未保存，请先点击“保存并应用”再测试" % (idx + 1), UI_WARN)
            return
        if not self.engine.enabled:
            self._set_status("请先开启同步，再测试场地技能宏（详见主界面日志）", UI_WARN)
            return
        self.engine.trigger_ground_macro(idx)
        self._set_status("已发送测试请求：槽位 %d（结果见主界面日志）" % (idx + 1), UI_PRIMARY)

    def _restore_defaults(self):
        self._stop_recording()
        dc = default_config()
        self.draft["toggle"] = [dc["hotkey_mods"], dc["hotkey_vk"]]
        self.draft["follow"] = [dc["follow_hotkey_mods"], dc["follow_hotkey_vk"]]
        self.draft["park"] = [dc["park_hotkey_mods"], dc["park_hotkey_vk"]]
        self.draft["macro"] = [dc["follow_macro_mods"], dc["follow_macro_vk"]]
        self.draft["teleport_toggle"] = [dc.get("teleport_toggle_hotkey_mods", 0),
                                        dc.get("teleport_toggle_hotkey_vk", VK_F10)]
        self.draft["teleport"] = [dc.get("teleport_mods", 0), dc.get("teleport_vk", 0)]
        self.draft["wl"] = self._pad_wl(dc.get("follow_whitelist", []))
        self.draft["move"] = self._pad_move(dc.get("move_keys", DEFAULT_MOVE_KEYS))
        self.draft["ground"] = self._pad_ground(dc.get("ground_macros", []))
        self._sync_ground_vars_from_draft()
        self._refresh()
        self._set_status("已恢复默认键位（点击“保存并应用”后生效）", UI_MUTED)

    def _save(self):
        self._stop_recording()
        if self.app.engine.enabled:
            messagebox.showwarning("请先停止同步", "同步正在运行，请先停止同步后再保存键位。", parent=self.top)
            return
        self._sync_ground_draft_from_vars()
        ok, err = self.app.apply_key_settings({
            "hotkey_mods": self.draft["toggle"][0], "hotkey_vk": self.draft["toggle"][1],
            "follow_hotkey_mods": self.draft["follow"][0], "follow_hotkey_vk": self.draft["follow"][1],
            "park_hotkey_mods": self.draft["park"][0], "park_hotkey_vk": self.draft["park"][1],
            "follow_macro_mods": self.draft["macro"][0], "follow_macro_vk": self.draft["macro"][1],
            "teleport_toggle_hotkey_mods": self.draft["teleport_toggle"][0],
            "teleport_toggle_hotkey_vk": self.draft["teleport_toggle"][1],
            "teleport_mods": self.draft["teleport"][0], "teleport_vk": self.draft["teleport"][1],
            "follow_whitelist": sanitize_whitelist(self.draft["wl"]),
            "move_keys": sanitize_move_keys(self.draft["move"]),
            "ground_macros": sanitize_ground_macros(self.draft["ground"]),
        })
        if not ok:
            msg = "键位已应用，但保存失败：%s（重启后会丢失，请检查程序目录是否可写）" % (err or "未知原因")
            if self._embedded:
                self._set_status(msg, UI_WARN)
            else:
                messagebox.showwarning("保存失败", msg, parent=self.top)
            return
        if self._embedded:
            self._set_status("键位已保存并应用", UI_SUCCESS)
            return
        self._close()

    def _on_cancel(self):
        """取消：结束录制并放弃未保存修改；内嵌模式关闭整个设置窗口，独立模式销毁弹窗。"""
        self._stop_recording()
        if self._embedded:
            self.app._close_settings()
            return
        self._close()

    def _close(self):
        """统一关闭出口：先结束录制；内嵌面板只刷新，窗口由设置窗口的拥有者销毁。"""
        self._stop_recording()
        if self._embedded:
            self._refresh()
            return
        self._closed = True
        self.app.key_dialog = None
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass

    def _draft_dirty(self):
        """草稿与已保存基线是否有差异（场地宏输入框先同步回草稿）。"""
        self._sync_ground_draft_from_vars()
        base = self._draft_baseline()
        for key, val in base.items():
            if key == "ground":
                for i, slot in enumerate(val):
                    cur = self.draft["ground"][i] if i < len(self.draft["ground"]) else {}
                    for f in ("label", "placeholder", "passthrough", "mods", "vk"):
                        if cur.get(f) != slot.get(f):
                            return True
            elif list(self.draft.get(key, [])) != list(val):
                return True
        return False

    def _on_esc(self):
        """Esc 出口：录制中只取消录制；有未保存草稿先确认（默认否）；否则走现有取消出口。"""
        if self.recording_target is not None:
            self._stop_recording()
            self._set_status("已取消录制", UI_MUTED)
            return
        if self._draft_dirty():
            ok = ask_confirm(self.top, "确认关闭",
                             "确定要关闭吗？关闭后会放弃所有已变更的设置。")
            if not ok:
                return
        self._on_cancel()


class TeleportSettingsDialog:
    """自动传送设置弹窗：配置小号可见的住宅条目与已解锁静态以太之光。"""

    def __init__(self, app):
        self.app = app
        self.top = tk.Toplevel(app.root)
        guard_iconic_repaint_flash(self.top)
        self._alpha_hidden = _hide_window_for_first_layout(self.top)
        self._closed = False
        self._initializing = True
        self._initial_read_pending = True
        self._auto_fit_pending = False
        self._suppress_scroll_until_fit = False
        self._fit_geometry = None
        self._vbar_spacer = None
        self.top.title("自动传送设置")
        self.top.configure(bg=UI_BG)
        self.top.resizable(True, True)
        self.top.transient(app.root)
        self.top.protocol("WM_DELETE_WINDOW", self._close)
        self.top.bind("<Escape>", self._on_esc)
        self.draft_profiles = sanitize_teleport_profiles(getattr(app, "teleport_profiles", {}) or {})
        self._detect_job_seq = 0
        self._live_job_seq = 0
        self._static_built = False
        # 先用上次检测缓存立即填充候选角色，避免打开时同步扫描内存卡界面；后台会再刷新一次
        self.detected_names = []
        try:
            for _hwnd, _pid, nm in get_last_detected_character_names():
                nm = sanitize_character_name(nm)
                if nm and nm not in self.detected_names:
                    self.detected_names.append(nm)
        except Exception:
            self.detected_names = []
        self.main_cur = sanitize_character_name(getattr(app, "teleport_main_name", "")) or "未绑定"
        self.alt_cur = sanitize_character_name(getattr(app, "teleport_alt_name", "")) or "未绑定"
        self.name_values = ["未绑定"] + list(self.detected_names)
        for cur in (self.main_cur, self.alt_cur):
            if cur != "未绑定" and cur not in self.name_values:
                self.name_values.append(cur)
        if self.main_cur not in self.name_values:
            self.main_cur = "未绑定"
        if self.alt_cur not in self.name_values:
            self.alt_cur = "未绑定"
        profile_names = []
        for nm in list(self.detected_names) + [self.main_cur, self.alt_cur] + list(self.draft_profiles.keys()):
            nm = sanitize_character_name(nm)
            if nm and nm != "未绑定" and nm not in profile_names:
                profile_names.append(nm)
        if not profile_names:
            profile_names = ["未绑定"]
        self.profile_values = profile_names
        default_profile = self.alt_cur if self.alt_cur in profile_names else (
            self.main_cur if self.main_cur in profile_names else profile_names[0])
        self.profile_cur = default_profile
        self.profile_var = tk.StringVar(value=default_profile)
        self.main_name_var = tk.StringVar(value=self.main_cur)
        self.alt_name_var = tk.StringVar(value=self.alt_cur)
        self.bidirectional_var = tk.BooleanVar(value=bool(getattr(app, "teleport_bidirectional", False)))
        self.vars = {}
        for _order, aid, _name, _region, _zone, _mid, _terr in AETHERITE_CATALOG:
            self.vars[aid] = tk.BooleanVar(value=False)
        self.housing_vars = {slot_key: tk.StringVar(value="未设置")
                             for slot_key, _slot_title, _type_label in HOUSING_SLOTS}
        self.verify_var = tk.StringVar(value="实时解锁：等待读取…")
        self.live_summary_var = tk.StringVar(value="实时读取：等待读取…")
        self.profile_title_var = tk.StringVar(value="")
        self.housing_status_var = tk.StringVar(value="自动识别住宅：等待读取…")
        self.live_status = {}
        self.advanced_open = False
        self.profile_tabs = {}
        self.profile_tab_indicators = {}
        self._scroll_job = None
        self._auto_fit_job = None
        self._auto_size = None
        self._auto_sizes = set()
        self._user_resized = False
        self._swap_tip_win = None
        self._swap_tip_job = None
        self._load_profile_into_ui(default_profile)
        self._build()
        self._fit()
        try:
            self.top.bind("<Configure>", self._on_top_configure, add="+")
        except Exception:
            pass
        try:
            self.top.after(20, self._finish_open)
        except Exception:
            self._finish_open()

    def _finish_open(self):
        """在透明隐藏状态下完成最终布局与滚动条同步，再一次性显示并启动后台读取。"""
        try:
            if getattr(self, "_closed", False) or not self.top.winfo_exists():
                return
            self.top.update_idletasks()
            self._fit()
            self.top.update_idletasks()
            try:
                self._sync_scrollbar(force=True)
            except Exception:
                pass
            self.top.update_idletasks()
            self._initializing = False
            self._revealed = True
            _reveal_window_after_layout(self.top, self._alpha_hidden)
            try:
                self.top.lift()
                self.top.grab_set()
            except Exception:
                pass
            try:
                self.top.after(10, self._start_initial_detect)
            except Exception:
                pass
        except Exception:
            self._initializing = False
            _reveal_window_after_layout(self.top, getattr(self, "_alpha_hidden", False))

    def _load_profile_into_ui(self, name):
        name = sanitize_character_name(name)
        self.profile_cur = name
        try:
            self.profile_var.set(name)
        except Exception:
            pass
        prof = self.draft_profiles.get(name) or {"unlocked": [], "housing": []}
        uset = set(prof.get("unlocked", []) or [])
        for aid, var in self.vars.items():
            var.set(aid in uset)
        by_type = {h.get("type"): h for h in sanitize_teleport_housing(prof.get("housing", []))
                   if isinstance(h, dict)}
        for slot_key, _slot_title, _type_label in HOUSING_SLOTS:
            cur = str((by_type.get(slot_key) or {}).get("ward", "") or "未设置")
            if cur not in HOUSING_WARD_TO_MAP:
                cur = "未设置"
            var = self.housing_vars.get(slot_key)
            if var is not None:
                var.set(cur)
        try:
            self.profile_title_var.set("当前角色：%s" % (name or "未绑定"))
            self.housing_status_var.set(self._housing_summary_text(prof))
        except Exception:
            pass
        try:
            self._refresh_profile_tabs()
        except Exception:
            pass

    def _housing_summary_text(self, prof):
        housing = sanitize_teleport_housing((prof or {}).get("housing", []))
        by_type = {h.get("type"): h for h in housing if isinstance(h, dict)}
        parts = []
        for slot_key, slot_title, _type_label in HOUSING_SLOTS:
            h = by_type.get(slot_key)
            if not h:
                continue
            label = str(h.get("label") or "").strip()
            if not label:
                label = "%s %s" % (h.get("ward", ""), slot_title)
            parts.append("%s：%s" % (slot_title, label))
        if parts:
            return "自动识别住宅：" + "；".join(parts)
        return "自动识别住宅：未检测到住宅条目"

    def _refresh_profile_tabs(self):
        indicators = getattr(self, "profile_tab_indicators", {})
        for name, btn in getattr(self, "profile_tabs", {}).items():
            active = (name == self.profile_cur)
            style_tab_button(btn, active, indicators.get(name), indicator_bg=UI_CARD)

    def _rebuild_profile_tab_buttons(self):
        row = getattr(self, "tabs_row", None)
        if row is None:
            return
        try:
            for child in row.winfo_children():
                child.destroy()
        except Exception:
            pass
        self.profile_tabs = {}
        self.profile_tab_indicators = {}
        for name in self.profile_values:
            if name == "未绑定":
                continue
            holder = tk.Frame(row, bg=UI_CARD)
            holder.pack(side="left", padx=(0, scale_px(4)))
            btn = tk.Button(holder, text=name, command=lambda n=name: self._select_profile(n),
                            font=(UI_FONT, 10, "bold"), relief="flat", bd=0,
                            highlightthickness=1, highlightbackground=UI_BORDER, highlightcolor=UI_PRIMARY,
                            padx=scale_px(12), pady=scale_px(5), cursor="hand2", takefocus=1)
            btn.pack()
            self._bind_return_invoke(btn)
            ind = tk.Frame(holder, bg=UI_CARD, height=scale_px(2))
            ind.pack(fill="x")
            self.profile_tabs[name] = btn
            self.profile_tab_indicators[name] = ind
        self._refresh_profile_tabs()

    def _apply_detected_names(self, detected_names):
        """后台检测完成后在主线程刷新候选下拉与角色页签，不阻塞界面。"""
        if getattr(self, "_closed", False):
            return
        names = []
        for raw in detected_names or []:
            nm = sanitize_character_name(raw)
            if nm and nm not in names:
                names.append(nm)
        self.detected_names = names
        main_n = str(self.main_name_var.get() or "").strip()
        alt_n = str(self.alt_name_var.get() or "").strip()
        name_values = ["未绑定"] + list(names)
        for cur in (main_n, alt_n):
            if cur and cur != "未绑定" and cur not in name_values:
                name_values.append(cur)
        self.name_values = name_values
        for combo in (getattr(self, "main_combo", None), getattr(self, "alt_combo", None)):
            if combo is not None:
                try:
                    combo.configure(values=name_values)
                except Exception:
                    pass
        profile_names = []
        for nm in list(names) + [main_n, alt_n] + list(self.draft_profiles.keys()):
            nm = sanitize_character_name(nm)
            if nm and nm != "未绑定" and nm not in profile_names:
                profile_names.append(nm)
        if not profile_names:
            profile_names = ["未绑定"]
        changed = (profile_names != self.profile_values)
        self.profile_values = profile_names
        cur = sanitize_character_name(self.profile_cur) or "未绑定"
        if cur not in profile_names:
            if cur != "未绑定":
                self._flush_ui_to_draft()
            default_profile = alt_n if alt_n in profile_names else (
                main_n if main_n in profile_names else profile_names[0])
            self._load_profile_into_ui(default_profile)
            changed = True
        if changed:
            self._rebuild_profile_tab_buttons()
        self._refresh_binding_hint()
        self._refresh_profile_tabs()

    def _select_profile(self, name):
        name = sanitize_character_name(name)
        if not name or name == self.profile_cur:
            return
        self._flush_ui_to_draft()
        self._load_profile_into_ui(name)
        if name not in self.live_status:
            self._auto_verify()
        else:
            self._apply_live_status_to_current()

    def _collect_ui_profile(self):
        unlocked = [item[1] for item in AETHERITE_CATALOG if self.vars[item[1]].get()]
        housing = []
        for slot_key, _slot_title, type_label in HOUSING_SLOTS:
            var = self.housing_vars.get(slot_key)
            ward = str((var.get() if var is not None else "") or "").strip()
            if ward in HOUSING_WARD_TO_MAP:
                housing.append({
                    "label": "%s %s" % (ward, type_label),
                    "map_id": HOUSING_WARD_TO_MAP[ward],
                    "type": slot_key,
                    "ward": ward,
                })
        return {"unlocked": unlocked, "housing": housing}

    def _flush_ui_to_draft(self):
        name = self.profile_cur
        if name and name != "未绑定":
            self.draft_profiles[name] = self._collect_ui_profile()

    def _on_profile_changed(self, _event=None):
        new = str(self.profile_var.get() or "").strip()
        if new == self.profile_cur:
            return
        self._flush_ui_to_draft()
        self._load_profile_into_ui(new)
        self._auto_verify()

    # ---------- 纯展示辅助（不改业务数据与保存逻辑） ----------
    def _make_focusable(self, widget, primary=False, base_bg=None):
        return make_focusable(widget, base_bg=base_bg,
                              focus_color=(UI_PRIMARY_DARK if primary else UI_PRIMARY))

    def _bind_return_invoke(self, widget):
        return make_focusable(widget)

    def _make_keycap(self, parent, text, bg=UI_INPUT_BG):
        return make_keycap(parent, text, bg=bg)

    def _swap_roles(self):
        """互换主号/小号两个下拉框当前选中的角色名（仅调整界面选择）。"""
        self._hide_swap_tip()
        try:
            main_n = str(self.main_name_var.get() or "")
            alt_n = str(self.alt_name_var.get() or "")
            if main_n == alt_n:
                return
            self.main_name_var.set(alt_n)
            self.alt_name_var.set(main_n)
        except Exception:
            pass

    def _schedule_swap_tip(self, delay=260):
        try:
            if self._swap_tip_job is not None:
                self.top.after_cancel(self._swap_tip_job)
        except Exception:
            pass
        try:
            self._swap_tip_job = self.top.after(delay, self._show_swap_tip)
        except Exception:
            self._swap_tip_job = None

    def _show_swap_tip(self):
        self._swap_tip_job = None
        try:
            if not self.top.winfo_exists() or not self.swap_btn.winfo_exists():
                return
            tw = self._swap_tip_win
            if tw is not None and tw.winfo_exists():
                return
            tw = tk.Toplevel(self.top)
            tw.withdraw()
            tw.overrideredirect(True)
            try:
                tw.transient(self.top)
            except Exception:
                pass
            tk.Label(tw, text="互换主号与小号", bg=UI_TEXT, fg=UI_ON_PRIMARY,
                     font=UI_FONT_SMALL, padx=scale_px(8), pady=scale_px(4)).pack()
            tw.update_idletasks()
            bx = self.swap_btn.winfo_rootx()
            by = self.swap_btn.winfo_rooty()
            bw = max(1, self.swap_btn.winfo_width())
            bh = max(1, self.swap_btn.winfo_height())
            w = tw.winfo_reqwidth()
            h = tw.winfo_reqheight()
            x = bx + bw // 2 - w // 2
            y = by + bh + scale_px(4)
            sw = self.top.winfo_screenwidth()
            sh = self.top.winfo_screenheight()
            x = max(scale_px(4), min(x, sw - w - scale_px(4)))
            if y + h > sh - scale_px(4):
                y = by - h - scale_px(4)
            tw.geometry("+%d+%d" % (x, max(scale_px(4), y)))
            tw.deiconify()
            self._swap_tip_win = tw
        except Exception:
            try:
                self._swap_tip_win = None
            except Exception:
                pass

    def _hide_swap_tip(self):
        try:
            if self._swap_tip_job is not None:
                self.top.after_cancel(self._swap_tip_job)
        except Exception:
            pass
        self._swap_tip_job = None
        try:
            tw = self._swap_tip_win
            if tw is not None and tw.winfo_exists():
                tw.destroy()
        except Exception:
            pass
        self._swap_tip_win = None

    def _setup_ttk_style(self):
        setup_ttk_styles(self.top)

    def _refresh_binding_hint(self):
        try:
            lbl = getattr(self, "binding_hint_lbl", None)
            if lbl is None or not lbl.winfo_exists():
                return
            detected = list(self.detected_names or [])
            main_n = str(self.main_name_var.get() or "").strip()
            alt_n = str(self.alt_name_var.get() or "").strip()
            main_n = "" if main_n == "未绑定" else main_n
            alt_n = "" if alt_n == "未绑定" else alt_n
            msg = ""
            color = UI_WARN
            if not detected:
                msg = "未检测到角色：请登录游戏并以管理员身份运行后，点「重新读取」。"
            else:
                invalid = []
                unbound = []
                for label, nm in (("主号", main_n), ("小号", alt_n)):
                    if not nm:
                        unbound.append(label)
                    elif nm not in detected:
                        invalid.append("%s「%s」" % (label, nm))
                if invalid:
                    msg = "绑定的%s当前未检测到，请从下拉框重新选择。" % "、".join(invalid)
                elif unbound:
                    msg = "%s尚未绑定，请从下拉框选择角色。" % "、".join(unbound)
            if msg:
                lbl.configure(text=msg, fg=color)
                if lbl.winfo_manager() != "pack":
                    lbl.pack(anchor="w", after=self.role_row, pady=(scale_px(4), 0))
            else:
                if lbl.winfo_manager() == "pack":
                    lbl.pack_forget()
        except Exception:
            pass

    def _refresh_direction_ui(self):
        try:
            val = bool(self.bidirectional_var.get())
            labels = ((self.bidir_btn, val, "双向：谁在前台谁留下，另一个传过来（默认）"),
                      (self.uni_btn, not val, "仅单向：只有主号在前台时才传送小号"))
            for btn, active, label in labels:
                btn.configure(
                    text=("● " if active else "○ ") + label,
                    bg=UI_PRIMARY_SOFT if active else UI_SURFACE_ALT,
                    fg=UI_PRIMARY_DARK if active else UI_MUTED_STRONG,
                    activebackground=UI_PRIMARY_SOFT_HOVER if active else UI_SURFACE_HOVER,
                    activeforeground=UI_PRIMARY_DARK if active else UI_TEXT,
                    font=(UI_FONT, 10, "bold" if active else "normal"),
                    highlightbackground=UI_TIP_BORDER if active else UI_BORDER,
                    highlightcolor=UI_PRIMARY)
        except Exception:
            pass

    def _sync_direction_wrap(self, width=None):
        try:
            w = width if width and width > 1 else self.dir_seg.winfo_width()
            if w <= 1:
                return
            each = max(scale_px(120), (w - scale_px(8)) // 2 - scale_px(22))
            for btn in (self.bidir_btn, self.uni_btn):
                btn.configure(wraplength=each)
        except Exception:
            pass

    def _add_read_line(self, text, color, suffix_text=None, suffix_color=UI_MUTED):
        row = tk.Frame(self.read_status_box, bg=UI_CARD)
        row.pack(fill="x", pady=(0, scale_px(1)))
        tk.Label(row, text=text, bg=UI_CARD, fg=color, font=(UI_FONT, 10),
                 justify="left", anchor="w").pack(side="left")
        if suffix_text:
            tk.Label(row, text=suffix_text, bg=UI_CARD, fg=suffix_color,
                     font=(UI_FONT, 10)).pack(side="left")
        return row

    def _layout_read_status_cells(self, width=None):
        try:
            flow = getattr(self, "_read_status_flow", None)
            cells = getattr(self, "_read_status_cells", [])
            if flow is None or not cells:
                return
            w = width if width and width > 1 else flow.winfo_width()
            if w <= 1:
                w = scale_px(660)
            gap = scale_px(18)
            total = sum(c.winfo_reqwidth() for c in cells) + gap * max(0, len(cells) - 1)
            cols = len(cells) if total <= w else 1
            for idx, cell in enumerate(cells):
                cell.grid_forget()
                cell.grid(row=idx // cols, column=idx % cols, sticky="w",
                          padx=(0, gap if (idx % cols) < cols - 1 else 0),
                          pady=(0, scale_px(1)))
        except Exception:
            pass

    def _refresh_read_status(self):
        try:
            box = getattr(self, "read_status_box", None)
            if box is None or not box.winfo_exists():
                return
            for child in list(box.winfo_children()):
                child.destroy()
            self._read_status_cells = []
            self._read_status_flow = None
            names = [n for n in self.profile_values if n and n != "未绑定"]
            raw = str(self.live_summary_var.get() or "")
            busy = ("等待读取" in raw or "正在读取" in raw)
            try:
                if hasattr(self, "reload_btn"):
                    set_button_enabled(self.reload_btn, not busy)
                    self.reload_btn.configure(text="↻ 正在读取…" if busy else "↻ 重新读取")
            except Exception:
                pass
            if not names or "未检测到可绑定角色" in raw:
                self._add_read_line("⚠ 未检测到可绑定角色", UI_WARN_DARK)
                return
            if busy:
                self._add_read_line("正在读取角色传送信息…", UI_MUTED)
                return
            failed = []
            for name in names:
                if name not in self.live_status:
                    self._add_read_line("… %s · 等待读取" % name, UI_MUTED)
                    continue
                status = self.live_status.get(name)
                if status is None:
                    failed.append(name)
                    self._add_read_line("⚠ %s · 读取失败" % name, UI_WARN)
                    continue
                if not isinstance(status, dict):
                    self._add_read_line("… %s · 尚未读取" % name, UI_MUTED)
                    continue
                count = len(status.get("unlocked", set()))
                total = len(AETHERITE_CATALOG)
                missing = status.get("missing", []) or []
                if self._read_status_flow is None:
                    self._read_status_flow = tk.Frame(box, bg=UI_CARD)
                    self._read_status_flow.pack(fill="x")
                cell = tk.Frame(self._read_status_flow, bg=UI_CARD)
                if not missing:
                    tk.Label(cell, text="✓ %s · 已解锁 %d/%d" % (name, count, total), bg=UI_CARD,
                             fg=UI_SUCCESS_TEXT, font=UI_FONT_BODY, justify="left", anchor="w").pack(side="left")
                else:
                    tk.Label(cell, text="•", bg=UI_CARD, fg=UI_MUTED,
                             font=UI_FONT_BODY, justify="left", anchor="w").pack(
                                 side="left", padx=(0, scale_px(4)))
                    tk.Label(cell, text="%s · 已解锁 %d/%d" % (name, count, total), bg=UI_CARD,
                             fg=UI_TEXT, font=UI_FONT_BODY, justify="left", anchor="w").pack(side="left")
                    tk.Label(cell, text="（%d 个尚未解锁）" % len(missing), bg=UI_CARD,
                             fg=UI_MUTED, font=UI_FONT_BODY).pack(side="left")
                self._read_status_cells.append(cell)
            if self._read_status_cells:
                self._layout_read_status_cells()
            if failed:
                hint = tk.Label(box,
                                text="可点右上角「重新读取」重试，或展开下方「高级 / 回退设置」手动填写。",
                                bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
                hint.pack(fill="x", pady=(scale_px(2), 0))
                bind_wraplength(hint, box, margin=4)
            self._schedule_auto_height_fit()
        except Exception:
            pass

    def _housing_location_text(self, slot_key, raw, by_type):
        h = by_type.get(slot_key)
        if isinstance(h, dict):
            try:
                h_ward = str(h.get("ward") or "").strip()
                label = str(h.get("label") or "").strip()
            except Exception:
                h_ward, label = "", ""
            if label and (not h_ward or h_ward == raw):
                loc = label
                for word in ("公寓", "个人房屋", "部队房屋", "共享房屋"):
                    loc = loc.replace(word, "")
                loc = " ".join(loc.split()).replace(" （", "（").strip(" ·-")
                if loc:
                    return loc
        return raw

    def _refresh_housing_view(self):
        try:
            if not hasattr(self, "housing_grid"):
                return
            prof = self.draft_profiles.get(self.profile_cur) or {}
            by_type = {h.get("type"): h for h in sanitize_teleport_housing(prof.get("housing", []))
                       if isinstance(h, dict)}
            count = 0
            for slot_key, _slot_title, _type_label in HOUSING_SLOTS:
                info = self.housing_cells.get(slot_key)
                if not info:
                    continue
                _cell, type_lbl, dot_lbl, place_lbl = info
                var = self.housing_vars.get(slot_key)
                raw = str((var.get() if var is not None else "") or "").strip()
                if raw in HOUSING_WARD_TO_MAP:
                    count += 1
                    loc = self._housing_location_text(slot_key, raw, by_type)
                    type_lbl.configure(fg=UI_MUTED)
                    dot_lbl.configure(fg=UI_FAINT)
                    place_lbl.configure(text=loc or raw, fg=UI_TEXT)
                else:
                    type_lbl.configure(fg=UI_MUTED)
                    dot_lbl.configure(fg=UI_BORDER_STRONG)
                    place_lbl.configure(text="—", fg=UI_MUTED)
            failed = False
            try:
                failed = str(self.housing_status_var.get() or "").startswith("自动识别住宅：读取失败")
            except Exception:
                failed = False
            if self.profile_cur == "未绑定":
                self.housing_title_lbl.configure(text="住宅（自动识别）", fg=UI_MUTED)
            elif failed:
                self.housing_title_lbl.configure(text="住宅 · 自动读取失败", fg=UI_WARN)
            else:
                self.housing_title_lbl.configure(text="住宅 %d 处（自动识别）" % count, fg=UI_TEXT)
            self._relayout_housing()
            self._schedule_auto_height_fit()
        except Exception:
            pass

    def _relayout_housing(self, width=None):
        try:
            grid = getattr(self, "housing_grid", None)
            if grid is None:
                return
            w = width if width and width > 1 else grid.winfo_width()
            if w <= 1:
                w = scale_px(660)
            gap = scale_px(16)
            cols = 3 if w >= scale_px(560) else (2 if w >= scale_px(360) else 1)
            col_w = max(scale_px(120), (w - gap * (cols - 1)) // max(1, cols))
            for col in range(3):
                grid.grid_columnconfigure(col, weight=(1 if col < cols else 0),
                                          uniform=("hcol" if col < cols else ""))
            for idx, (slot_key, _slot_title, _type_label) in enumerate(HOUSING_SLOTS):
                info = self.housing_cells.get(slot_key)
                if not info:
                    continue
                cell, type_lbl, dot_lbl, place_lbl = info
                cell.grid_forget()
                cell.grid(row=idx // cols, column=idx % cols, sticky="w",
                          padx=(0, gap if (idx % cols) < cols - 1 else 0),
                          pady=(0, scale_px(3)))
                wrap = max(scale_px(72), col_w - type_lbl.winfo_reqwidth()
                           - dot_lbl.winfo_reqwidth() - scale_px(8))
                place_lbl.configure(wraplength=wrap)
        except Exception:
            pass

    def _schedule_scrollbar_sync(self):
        try:
            if self._scroll_job is not None:
                self.top.after_cancel(self._scroll_job)
        except Exception:
            pass
        try:
            self._scroll_job = self.top.after(30, self._run_scrollbar_sync)
        except Exception:
            self._scroll_job = None

    def _run_scrollbar_sync(self):
        self._scroll_job = None
        self._sync_scrollbar()

    def _on_top_configure(self, event):
        try:
            if event.widget is not self.top:
                return
            if self._initializing or not getattr(self, "_revealed", True) and self._alpha_hidden:
                return
            if event.width <= 1 or event.height <= 1:
                return
            size = (event.width, event.height)
            if self._auto_size == size or size in self._auto_sizes:
                return
            if self._auto_size is not None:
                self._user_resized = True
        except Exception:
            pass

    def _schedule_auto_height_fit(self):
        try:
            if self._auto_fit_job is not None:
                self.top.after_cancel(self._auto_fit_job)
        except Exception:
            pass
        try:
            self._auto_fit_job = self.top.after(30, self._run_auto_height_fit)
        except Exception:
            self._auto_fit_job = None

    def _run_auto_height_fit(self):
        self._auto_fit_job = None
        self._auto_fit_height()

    def _auto_fit_height(self):
        """状态行变化时仅调整窗口高度（保持顶部位置不动）；首轮读取完成前不调整，避免打开时连续跳动。"""
        try:
            if getattr(self, "_initializing", False) or getattr(self, "_initial_read_pending", False):
                self._auto_fit_pending = True
                return
            if self._user_resized or self.advanced_open:
                self._suppress_scroll_until_fit = False
                self._sync_scrollbar()
                return
            if not self.top.winfo_exists():
                return
            cur_w, cur_h = self.top.winfo_width(), self.top.winfo_height()
            if cur_w <= 1 or cur_h <= 1:
                return
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                work_h = wa_b - wa_y
            else:
                work_h = self.top.winfo_screenheight()
            max_h = max(scale_px(420), work_h - scale_px(40))
            self.top.update_idletasks()
            body_h = self.scroll.body.winfo_reqheight()
            footer_h = self.footer.winfo_reqheight() + scale_px(22)
            desired = min(max(scale_px(380), body_h + footer_h + scale_px(4)), max_h)
            if abs(desired - cur_h) < 2:
                self._suppress_scroll_until_fit = False
                self._schedule_scrollbar_sync()
                return
            x, y = self.top.winfo_x(), self.top.winfo_y()
            self._auto_size = (cur_w, desired)
            self._auto_sizes.add((cur_w, desired))
            self._fit_geometry = "%dx%d+%d+%d" % (cur_w, desired, x, y)
            self.top.geometry(self._fit_geometry)
            self.top.update_idletasks()
            self._suppress_scroll_until_fit = False
            # 等几何与卡片宽度稳定后再决定是否显示滚动条，避免先显后隐的闪烁
            self._schedule_scrollbar_sync()
        except Exception:
            pass

    def _sync_scrollbar(self, force=False):
        """内容未超出可视区域时隐藏滚动条；使用固定宽度占位槽，显隐不改变正文宽度。"""
        try:
            if not force and (getattr(self, "_initializing", False)
                              or getattr(self, "_initial_read_pending", False)
                              or getattr(self, "_suppress_scroll_until_fit", False)):
                return
            canvas = self.scroll.canvas
            body = self.scroll.body
            vbar = self.scroll.vbar
            if not canvas.winfo_exists() or not body.winfo_exists():
                return
            if self._vbar_spacer is None:
                try:
                    bar_w = int(float(vbar.cget("width")))
                except Exception:
                    bar_w = max(6, scale_px(10))
                self._vbar_spacer = tk.Frame(self.scroll, bg=UI_BG, width=bar_w, height=1)
                self._vbar_spacer.pack_propagate(False)
            spacer = self._vbar_spacer
            canvas.update_idletasks()
            body.update_idletasks()
            for _ in range(2):
                need = body.winfo_reqheight() > max(1, canvas.winfo_height()) + 1
                vbar_shown = (vbar.winfo_manager() == "pack")
                spacer_shown = (spacer.winfo_manager() == "pack")
                if need == vbar_shown and (not need) == spacer_shown:
                    break
                if need:
                    if spacer_shown:
                        spacer.pack_forget()
                    if not vbar_shown:
                        vbar.pack(side="right", fill="y")
                else:
                    if vbar_shown:
                        vbar.pack_forget()
                    if not spacer_shown:
                        spacer.pack(side="right", fill="y")
                    canvas.yview_moveto(0.0)
                canvas.update_idletasks()
                body.update_idletasks()
            self.scroll._on_body_configure()
        except Exception:
            pass

    def _fit(self):
        try:
            wa = get_work_area()
            if wa:
                wa_x, wa_y, wa_r, wa_b = wa
                wa_w, wa_h = wa_r - wa_x, wa_b - wa_y
            else:
                wa_x = wa_y = 0
                wa_w, wa_h = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
            w = min(scale_px(780), max(scale_px(520), wa_w - scale_px(32)))
            max_h = max(scale_px(420), wa_h - scale_px(40))
            min_h = min(scale_px(380), max_h)
            x = wa_x + max(0, (wa_w - w) // 2)
            cur_w, cur_h = self.top.winfo_width(), self.top.winfo_height()
            if cur_w != w:
                y = wa_y + max(0, (wa_h - min_h) // 2)
                self._auto_size = (w, min_h)
                self._auto_sizes.add((w, min_h))
                self.top.geometry("%dx%d+%d+%d" % (w, min_h, x, y))
                self.top.update_idletasks()
            body_h = self.scroll.body.winfo_reqheight()
            footer_h = self.footer.winfo_reqheight() + scale_px(22)
            desired = max(min_h, body_h + footer_h + scale_px(4))
            h = min(desired, max_h)
            y = wa_y + max(0, (wa_h - h) // 2)
            geom = "%dx%d+%d+%d" % (w, h, x, y)
            self._auto_size = (w, h)
            self._auto_sizes.add((w, h))
            if getattr(self, "_fit_geometry", None) != geom or (abs(cur_h - h) > 1 and cur_w == w):
                self._fit_geometry = geom
                self.top.geometry(geom)
            self.top.update_idletasks()
            self._sync_scrollbar(force=True)
        except Exception:
            pass

    def _settle_layout(self):
        try:
            if not self.top.winfo_exists():
                return
            self._fit()
        except Exception:
            pass

    def _build(self):
        top = self.top
        self._setup_ttk_style()
        self.scroll = ScrollFrame(top, bg=UI_BG)
        self.scroll.pack(fill="both", expand=True)
        try:
            top.bind("<MouseWheel>", self.scroll.handle_wheel)
        except Exception:
            pass
        content = self.scroll.body

        # ---------- 顶部：标题 + 一句目的 + 开始前确认条 ----------
        make_dialog_header(content, "自动传送设置",
                           "不同地图时，自动把另一个角色传到控制角色身边，仅传送至以太之光。",
                           bg=UI_BG, padx=20, top_pad=6, bottom_pad=3)

        confirm = Card(content, padx=12, pady=5, bg=UI_TIP_BG, border=UI_TIP_BORDER)
        confirm.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(4)))
        cbody = confirm.body
        tk.Label(cbody, text="开始前确认", bg=UI_TIP_BG, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(anchor="w")
        step1 = tk.Label(cbody, text="① 游戏内传送界面：标签页选「全部」，分类方式选「以地区为单位划分」。",
                         bg=UI_TIP_BG, fg=UI_TEXT, font=UI_FONT_BODY, justify="left", anchor="w")
        step1.pack(anchor="w", pady=(scale_px(2), 0))
        bind_wraplength(step1, cbody, margin=4)
        key_row = tk.Frame(cbody, bg=UI_TIP_BG)
        key_row.pack(fill="x", pady=(scale_px(3), 0))
        tk.Label(key_row, text="② 传送菜单键：", bg=UI_TIP_BG, fg=UI_TEXT,
                 font=UI_FONT_BODY).pack(side="left")
        key_mods = getattr(self.app, "teleport_mods", 0)
        key_vk = getattr(self.app, "teleport_vk", 0)
        if key_vk:
            tokens = format_hotkey(key_mods, key_vk).split(" + ")
            for idx, token in enumerate(tokens):
                if idx:
                    tk.Label(key_row, text="+", bg=UI_TIP_BG, fg=UI_MUTED_STRONG,
                             font=UI_FONT_BODY).pack(side="left", padx=scale_px(3))
                self._make_keycap(key_row, token).pack(side="left")
            tk.Label(key_row, text="✓ 已设置", bg=UI_TIP_BG, fg=UI_SUCCESS_TEXT,
                     font=(UI_FONT, 10, "bold")).pack(side="left", padx=(scale_px(8), 0))
        else:
            tk.Label(key_row, text="⚠ 未设置", bg=UI_TIP_BG, fg=UI_WARN_DARK,
                     font=(UI_FONT, 10, "bold")).pack(side="left")
            key_path = tk.Label(cbody,
                                text="请到 键位设置 → 基础快捷键 → 传送菜单键 设置。",
                                bg=UI_TIP_BG, fg=UI_MUTED_STRONG, font=UI_FONT_SMALL,
                                justify="left", anchor="w")
            key_path.pack(anchor="w", pady=(scale_px(2), 0))
            bind_wraplength(key_path, cbody, margin=4)

        # ---------- 卡一：角色绑定 ----------
        role_card = Card(content, padx=UI_CARD_PADX, pady=7)
        role_card.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(4)))
        rbody = role_card.body
        tk.Label(rbody, text="角色绑定", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(anchor="w")
        role_desc = tk.Label(rbody, text="按角色名绑定，不随窗口切换改变。",
                             bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        role_desc.pack(anchor="w", pady=(scale_px(1), scale_px(4)))
        bind_wraplength(role_desc, rbody, margin=4)

        role_row = tk.Frame(rbody, bg=UI_CARD)
        role_row.pack(fill="x")
        self.role_row = role_row
        role_row.grid_columnconfigure(0, weight=1, uniform="role")
        role_row.grid_columnconfigure(1, weight=0)
        role_row.grid_columnconfigure(2, weight=1, uniform="role")
        left_role = tk.Frame(role_row, bg=UI_CARD)
        left_role.grid(row=0, column=0, sticky="ew")
        tk.Label(left_role, text="主号角色名", bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9), anchor="w").pack(anchor="w")
        self.main_combo = ttk.Combobox(left_role, textvariable=self.main_name_var,
                                       values=self.name_values, state="readonly",
                                       style="Teleport.TCombobox", font=(UI_FONT, 10), takefocus=1)
        self.main_combo.pack(fill="x", pady=(scale_px(3), 0))
        self.swap_btn = tk.Button(
            role_row, text="⇄", command=self._swap_roles,
            font=(UI_FONT, 12), bg=UI_CARD, fg=UI_MUTED,
            activebackground=UI_SURFACE_HOVER, activeforeground=UI_PRIMARY,
            relief="flat", bd=0, highlightthickness=2,
            highlightbackground=UI_CARD, highlightcolor=UI_PRIMARY,
            padx=scale_px(6), pady=scale_px(3), cursor="hand2", takefocus=1)
        self.swap_btn.grid(row=0, column=1, sticky="s", padx=scale_px(6), pady=(0, scale_px(1)))
        self._bind_return_invoke(self.swap_btn)
        self.swap_btn.bind("<Enter>", lambda e: (self.swap_btn.configure(bg=UI_SURFACE_HOVER, fg=UI_PRIMARY),
                                                 self._schedule_swap_tip()))
        self.swap_btn.bind("<Leave>", lambda e: (self.swap_btn.configure(bg=UI_CARD, fg=UI_MUTED),
                                                 self._hide_swap_tip()))
        self.swap_btn.bind("<FocusIn>", lambda e: self._schedule_swap_tip(120))
        self.swap_btn.bind("<FocusOut>", lambda e: self._hide_swap_tip())
        self.swap_btn.bind("<Escape>", lambda e: (self._hide_swap_tip(), "break")[1])
        right_role = tk.Frame(role_row, bg=UI_CARD)
        right_role.grid(row=0, column=2, sticky="ew")
        tk.Label(right_role, text="小号角色名", bg=UI_CARD, fg=UI_MUTED,
                 font=(UI_FONT, 9), anchor="w").pack(anchor="w")
        self.alt_combo = ttk.Combobox(right_role, textvariable=self.alt_name_var,
                                      values=self.name_values, state="readonly",
                                      style="Teleport.TCombobox", font=(UI_FONT, 10), takefocus=1)
        self.alt_combo.pack(fill="x", pady=(scale_px(3), 0))

        self.binding_hint_lbl = tk.Label(rbody, text="", bg=UI_CARD, fg=UI_WARN,
                                         font=(UI_FONT, 9), justify="left", anchor="w")

        direction = tk.Frame(rbody, bg=UI_CARD)
        direction.pack(fill="x", pady=(scale_px(6), 0))
        self.dir_seg = tk.Frame(direction, bg=UI_CARD)
        self.dir_seg.pack(fill="x")
        self.dir_seg.grid_columnconfigure(0, weight=1, uniform="dir")
        self.dir_seg.grid_columnconfigure(1, weight=1, uniform="dir")
        self.bidir_btn = tk.Button(
            self.dir_seg, text="● 双向：谁在前台谁留下，另一个传过来（默认）",
            command=lambda: self.bidirectional_var.set(True),
            font=(UI_FONT, 10, "bold"), relief="flat", bd=0, highlightthickness=2,
            padx=scale_px(10), pady=scale_px(5), cursor="hand2", takefocus=1, justify="center")
        self.bidir_btn.grid(row=0, column=0, sticky="nsew", padx=(0, scale_px(4)))
        self.uni_btn = tk.Button(
            self.dir_seg, text="○ 仅单向：只有主号在前台时才传送小号",
            command=lambda: self.bidirectional_var.set(False),
            font=(UI_FONT, 10), relief="flat", bd=0, highlightthickness=2,
            padx=scale_px(10), pady=scale_px(5), cursor="hand2", takefocus=1, justify="center")
        self.uni_btn.grid(row=0, column=1, sticky="nsew", padx=(scale_px(4), 0))
        self._bind_return_invoke(self.bidir_btn)
        self._bind_return_invoke(self.uni_btn)
        self.dir_seg.bind("<Configure>", lambda e: self._sync_direction_wrap(e.width))

        team_hint = tk.Label(rbody, text="已配置过住宅或传送点的其他角色会自动加入传送队伍。",
                             bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        team_hint.pack(anchor="w", pady=(scale_px(4), 0))
        bind_wraplength(team_hint, rbody, margin=4)

        # ---------- 卡二：自动读取结果 ----------
        res_card = Card(content, padx=UI_CARD_PADX, pady=7)
        res_card.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(2)))
        rbody2 = res_card.body

        title_row = tk.Frame(rbody2, bg=UI_CARD)
        title_row.pack(fill="x")
        tk.Label(title_row, text="自动读取结果", bg=UI_CARD, fg=UI_TEXT,
                 font=UI_FONT_CARD_TITLE).pack(side="left")
        self.reload_btn = make_flat_button(title_row, "↻ 重新读取", self._auto_verify, "ghost",
                                           font=UI_FONT_SMALL, padx=8, pady=2)
        self.reload_btn.pack(side="right")
        self._make_focusable(self.reload_btn, base_bg=UI_CARD)

        self.read_status_box = tk.Frame(rbody2, bg=UI_CARD)
        self.read_status_box.pack(fill="x", pady=(scale_px(3), 0))
        self.read_status_box.bind("<Configure>",
                                  lambda e: self._layout_read_status_cells(e.width))

        tabs_row = tk.Frame(rbody2, bg=UI_CARD)
        tabs_row.pack(fill="x", pady=(scale_px(4), scale_px(2)))
        self.tabs_row = tabs_row
        self._rebuild_profile_tab_buttons()

        housing_head = tk.Frame(rbody2, bg=UI_CARD)
        housing_head.pack(fill="x", pady=(scale_px(3), scale_px(1)))
        self.housing_title_lbl = tk.Label(housing_head, text="住宅（自动识别）", bg=UI_CARD, fg=UI_TEXT,
                                          font=UI_FONT_CARD_TITLE, justify="left", anchor="w")
        self.housing_title_lbl.pack(side="left")
        bind_wraplength(self.housing_title_lbl, housing_head, margin=4)
        self.housing_grid = tk.Frame(rbody2, bg=UI_CARD)
        self.housing_grid.pack(fill="x")
        self.housing_grid.bind("<Configure>", lambda e: self._relayout_housing(e.width))
        self.housing_cells = {}
        for slot_key, slot_title, _type_label in HOUSING_SLOTS:
            cell = tk.Frame(self.housing_grid, bg=UI_CARD)
            type_lbl = tk.Label(cell, text=slot_title, bg=UI_CARD, fg=UI_MUTED,
                                font=UI_FONT_BODY, anchor="nw")
            type_lbl.pack(side="left", anchor="nw")
            dot_lbl = tk.Label(cell, text="·", bg=UI_CARD, fg=UI_FAINT,
                               font=UI_FONT_BODY, anchor="nw")
            dot_lbl.pack(side="left", anchor="nw", padx=scale_px(4))
            place_lbl = tk.Label(cell, text="—", bg=UI_CARD, fg=UI_MUTED,
                                 font=UI_FONT_BODY, justify="left", anchor="w")
            place_lbl.pack(side="left", anchor="w")
            self.housing_cells[slot_key] = (cell, type_lbl, dot_lbl, place_lbl)

        # ---------- 高级 / 回退设置（手风琴） ----------
        tk.Frame(rbody2, bg=UI_BORDER, height=1).pack(fill="x", pady=(scale_px(5), scale_px(2)))
        adv_hdr = tk.Frame(rbody2, bg=UI_CARD, cursor="hand2", takefocus=1,
                           highlightthickness=2, highlightbackground=UI_CARD,
                           highlightcolor=UI_PRIMARY, padx=scale_px(4), pady=scale_px(3))
        adv_hdr.pack(fill="x")
        self.adv_arrow = tk.Label(adv_hdr, text="▸", bg=UI_CARD, fg=UI_MUTED,
                                  font=UI_FONT_CARD_TITLE, cursor="hand2")
        self.adv_arrow.pack(side="left")
        adv_title = tk.Label(adv_hdr, text="高级 / 回退设置", bg=UI_CARD, fg=UI_TEXT,
                             font=UI_FONT_CARD_TITLE, cursor="hand2")
        adv_title.pack(side="left", padx=(scale_px(6), scale_px(10)))
        adv_sub = tk.Label(adv_hdr, text="仅在自动读取失败时需要手动填写", bg=UI_CARD,
                           fg=UI_MUTED, font=UI_FONT_SMALL, cursor="hand2")
        adv_sub.pack(side="left")
        self._adv_hdr_widgets = (adv_hdr, self.adv_arrow, adv_title, adv_sub)
        self.adv_hdr = adv_hdr
        bind_accordion_header(adv_hdr, self._adv_hdr_widgets, self.adv_arrow,
                              self._toggle_advanced)

        self.advanced_body = tk.Frame(rbody2, bg=UI_CARD)
        adv_hint = tk.Label(self.advanced_body,
                            text="以下为手动回退项：自动读取失败或需要覆盖时再填写，修改随「保存并应用」生效。",
                            bg=UI_CARD, fg=UI_MUTED, font=UI_FONT_SMALL, justify="left", anchor="w")
        adv_hint.pack(anchor="w", pady=(scale_px(4), scale_px(2)))
        bind_wraplength(adv_hint, rbody2, margin=4)
        tk.Label(self.advanced_body, text="住宅（手动回退）",
                 bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_CARD_TITLE, justify="left", anchor="w").pack(
                     anchor="w", pady=(scale_px(6), scale_px(2)))
        ward_values = ["未设置"] + [name for name, _map_id in HOUSING_WARDS]
        for slot_key, slot_title, _type_label in HOUSING_SLOTS:
            row = tk.Frame(self.advanced_body, bg=UI_CARD)
            row.pack(fill="x", pady=scale_px(2))
            tk.Label(row, text=slot_title, bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_BODY,
                     width=10, anchor="w").pack(side="left")
            cb = ttk.Combobox(row, textvariable=self.housing_vars[slot_key], values=ward_values,
                              state="readonly", width=18, style="Teleport.TCombobox",
                              font=UI_FONT_BODY, takefocus=1)
            cb.pack(side="left", padx=(scale_px(4), 0))
        # 静态以太之光 107 个复选框延迟到首次展开“高级 / 回退设置”时再创建，避免打开弹窗时白卡顿
        self._static_host = tk.Frame(self.advanced_body, bg=UI_CARD)
        self._static_host.pack(fill="x")

        # 监听展示相关变量变化，只刷新展示层
        self.bidirectional_var.trace_add("write", lambda *a: self._refresh_direction_ui())
        self.main_name_var.trace_add("write", lambda *a: self._refresh_binding_hint())
        self.alt_name_var.trace_add("write", lambda *a: self._refresh_binding_hint())
        self.live_summary_var.trace_add("write", lambda *a: self._refresh_read_status())
        self.housing_status_var.trace_add("write", lambda *a: self._refresh_housing_view())
        for _var in self.housing_vars.values():
            _var.trace_add("write", lambda *a: self._refresh_housing_view())
        self._refresh_profile_tabs()
        self._refresh_direction_ui()
        self._refresh_binding_hint()
        self._refresh_read_status()
        self._refresh_housing_view()
        self._sync_direction_wrap()
        self.scroll.canvas.bind("<Configure>", lambda e: self._schedule_scrollbar_sync(), add="+")
        self.scroll.body.bind("<Configure>", lambda e: self._schedule_scrollbar_sync(), add="+")

        # 底部操作区后创建，保证 Tab 焦点从内容区自然走到 [取消] → [保存并应用]
        footer = make_dialog_footer(top, padx=20, top_pad=4, bottom_pad=8, before=self.scroll)
        self.footer = footer
        cancel_btn = make_flat_button(footer, "取消", self._close, "secondary",
                                      font=UI_FONT_BODY, padx=14, pady=6)
        save_btn = make_flat_button(footer, "保存并应用", self._save, "primary",
                                    font=UI_FONT_BUTTON, padx=16, pady=7)
        save_btn.pack(side="right")
        cancel_btn.pack(side="right", padx=(0, 8))
        self._make_focusable(save_btn, primary=True)
        self._make_focusable(cancel_btn)

    def _ensure_static_grid(self):
        """首次展开高级/回退设置时再创建 107 个静态以太之光复选框，避免打开弹窗时卡顿。"""
        if getattr(self, "_static_built", False):
            return
        self._static_built = True
        host = getattr(self, "_static_host", None)
        if host is None:
            return
        tk.Label(host, text="静态以太之光（手动回退）",
                 bg=UI_CARD, fg=UI_TEXT, font=UI_FONT_CARD_TITLE).pack(
                     anchor="w", pady=(scale_px(8), scale_px(2)))
        adv_btns = tk.Frame(host, bg=UI_CARD)
        adv_btns.pack(fill="x", pady=(scale_px(2), scale_px(4)))
        sel_all = make_flat_button(adv_btns, "全选静态条目", self._select_all, "secondary",
                                   font=UI_FONT_SMALL, padx=8, pady=3)
        sel_all.pack(side="left")
        self._make_focusable(sel_all)
        clr_all = make_flat_button(adv_btns, "清空静态条目", self._clear_all, "ghost",
                                   font=UI_FONT_SMALL, padx=8, pady=3)
        clr_all.pack(side="left", padx=(scale_px(5), 0))
        self._make_focusable(clr_all, base_bg=UI_CARD)
        current_region = None
        grid = None
        col = 0
        row_i = 0
        for order, aid, name, region, zone, map_id, territory in AETHERITE_CATALOG:
            if region != current_region:
                current_region = region
                tk.Label(host, text="%s" % region, bg=UI_CARD, fg=UI_MUTED_STRONG,
                         font=(UI_FONT, 9, "bold")).pack(anchor="w", pady=(scale_px(6), 0))
                grid = tk.Frame(host, bg=UI_CARD)
                grid.pack(fill="x")
                grid.grid_columnconfigure(0, weight=1)
                grid.grid_columnconfigure(1, weight=1)
                col = 0
                row_i = 0
            text = "%s（%s）" % (name, zone) if zone and zone != name else name
            cb = tk.Checkbutton(grid, text=text, variable=self.vars[aid], bg=UI_CARD,
                                activebackground=UI_CARD, activeforeground=UI_TEXT,
                                selectcolor=UI_INPUT_BG, highlightthickness=0, bd=0,
                                font=UI_FONT_SMALL, anchor="w", justify="left", takefocus=0)
            cb.grid(row=row_i, column=col, sticky="w", padx=(0, scale_px(10)), pady=scale_px(1))
            col += 1
            if col >= 2:
                col = 0
                row_i += 1

    def _toggle_advanced(self):
        self.advanced_open = not self.advanced_open
        try:
            if self.advanced_open:
                self._ensure_static_grid()
                self.advanced_body.pack(fill="x", pady=(scale_px(4), 0))
                self.adv_arrow.configure(text="▾")
            else:
                self.advanced_body.pack_forget()
                self.adv_arrow.configure(text="▸")
            self.scroll.body.update_idletasks()
            self.scroll._on_body_configure()
            self._sync_scrollbar()
        except Exception:
            pass

    def _live_status_text(self, name, status):
        if status is None:
            return "%s 读取失败" % name
        if not isinstance(status, dict):
            return "%s 未读取" % name
        count = len(status.get("unlocked", set()))
        missing = status.get("missing", [])
        extra = "（缺 %d）" % len(missing) if missing else ""
        return "%s %d/%d%s" % (name, count, len(AETHERITE_CATALOG), extra)

    def _update_live_summary(self):
        names = [n for n in self.profile_values if n and n != "未绑定"]
        if not names:
            self.live_summary_var.set("实时读取：未检测到可绑定角色")
            return
        parts = [self._live_status_text(n, self.live_status.get(n)) for n in names]
        self.live_summary_var.set("实时读取：" + " · ".join(parts))

    def _apply_live_status_to_current(self):
        name = self.profile_cur
        if not name or name == "未绑定":
            self.verify_var.set("实时解锁：请先选择或绑定角色")
            return
        if name not in self.live_status:
            self.verify_var.set("实时解锁：尚未读取")
            return
        status = self.live_status.get(name)
        if status is None:
            self.verify_var.set("实时读取失败：未读取到角色 %s 的解锁/传送列表数据（可展开下方高级回退手动编辑；确认已登录、管理员权限）" % name)
            self.housing_status_var.set("自动识别住宅：读取失败（可在高级/回退设置手动配置）")
            return
        uset = status.get("unlocked", set())
        for aid, var in self.vars.items():
            var.set(aid in uset)
        prof = self.draft_profiles.get(name) or {}
        by_type = {h.get("type"): h for h in sanitize_teleport_housing(prof.get("housing", []))
                   if isinstance(h, dict)}
        for slot_key, _slot_title, _type_label in HOUSING_SLOTS:
            var = self.housing_vars.get(slot_key)
            if var is None:
                continue
            cur = str((by_type.get(slot_key) or {}).get("ward", "") or "未设置")
            var.set(cur if cur in HOUSING_WARD_TO_MAP else "未设置")
        missing = status.get("missing", [])
        msg = "已按角色 %s 自动校验：静态解锁 %d/%d" % (name, len(uset), len(AETHERITE_CATALOG))
        if missing:
            shown = missing[:8]
            msg += "；未解锁：" + "、".join(shown) + (
                " 等 %d 个" % len(missing) if len(missing) > len(shown) else "")
        if status.get("housing_detected"):
            msg += "；住宅条目 %d 条（已从游戏传送列表自动识别）" % status.get("housing_count", 0)
        self.housing_status_var.set(self._housing_summary_text(prof))
        self.verify_var.set(msg)

    def _apply_live_result(self, name, ids, entries):
        if ids is None and entries is None:
            self.live_status[name] = None
            return
        prof = self.draft_profiles.setdefault(name, {"unlocked": [], "housing": []})
        status = {"unlocked": set(), "missing": [], "housing_detected": False, "housing_count": 0}
        if ids is not None:
            uset = {item[1] for item in AETHERITE_CATALOG if item[1] in ids}
            status["unlocked"] = uset
            status["missing"] = [item[2] for item in AETHERITE_CATALOG if item[1] not in uset]
            prof["unlocked"] = [item[1] for item in AETHERITE_CATALOG if item[1] in uset]
        if entries:
            housing = build_housing_from_teleport_list(entries)
            prof["housing"] = housing
            status["housing_detected"] = True
            status["housing_count"] = len(housing)
        self.live_status[name] = status

    def _run_bg(self, work, on_done):
        """在主线程外执行只读/探测任务，回到 Tk 主线程再更新界面。"""
        q = queue.Queue()

        def worker():
            try:
                res = work()
            except Exception as e:
                res = {"__error__": repr(e)}
            try:
                q.put(res)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

        def poll():
            if getattr(self, "_closed", False):
                return
            try:
                if not self.top.winfo_exists():
                    return
            except Exception:
                return
            try:
                res = q.get_nowait()
            except queue.Empty:
                try:
                    self.top.after(25, poll)
                except Exception:
                    pass
                return
            try:
                on_done(res)
            except Exception:
                pass

        try:
            self.top.after(20, poll)
        except Exception:
            pass

    def _start_initial_detect(self):
        if getattr(self, "_closed", False):
            return
        self._detect_job_seq = getattr(self, "_detect_job_seq", 0) + 1
        job = self._detect_job_seq

        def done(res):
            if getattr(self, "_closed", False) or job != self._detect_job_seq:
                return
            names = []
            if isinstance(res, list):
                for item in res:
                    try:
                        _h, _p, nm = item
                        names.append(nm)
                    except Exception:
                        pass
            self._apply_detected_names(names)
            self._refresh_live_statuses()

        self._run_bg(detect_ffxiv_character_names, done)

    def _finish_initial_live(self):
        """首轮异步读取完成后解除高度/滚动条抑制，并最多做一次稳定适配。"""
        if not getattr(self, "_initial_read_pending", False):
            return
        try:
            if getattr(self, "_auto_fit_pending", False):
                # 先保持滚动条状态不变，等这一次高度适配完成后再统一同步
                self._suppress_scroll_until_fit = True
                self._initial_read_pending = False
                self._auto_fit_pending = False
                self._schedule_auto_height_fit()
            else:
                self._initial_read_pending = False
                self._schedule_scrollbar_sync()
        except Exception:
            self._initial_read_pending = False

    def _refresh_live_statuses(self):
        names = [n for n in self.profile_values if n and n != "未绑定"]
        if not names:
            self.live_summary_var.set("实时读取：未检测到可绑定角色")
            self._apply_live_status_to_current()
            self._finish_initial_live()
            return
        self.live_summary_var.set("实时读取：正在读取…")
        self._live_job_seq = getattr(self, "_live_job_seq", 0) + 1
        job = self._live_job_seq

        def done(res):
            if getattr(self, "_closed", False) or job != self._live_job_seq:
                return
            data = res if isinstance(res, dict) and "__error__" not in res else {}
            for name in names:
                pair = data.get(name) if isinstance(data, dict) else None
                if isinstance(pair, tuple) and len(pair) == 2:
                    ids, entries = pair
                else:
                    ids, entries = None, None
                self._apply_live_result(name, ids, entries)
            self._update_live_summary()
            self._apply_live_status_to_current()
            self._finish_initial_live()

        self._run_bg(lambda: read_teleport_data_for_names(names), done)

    def _auto_verify(self):
        """按当前配置角色名只读读取解锁位图与 Telepo 传送列表，自动校验静态与住宅条目。"""
        try:
            name = str(self.profile_var.get() or "").strip()
        except Exception:
            name = ""
        if not name or name == "未绑定":
            self.verify_var.set("实时解锁：请先选择或绑定角色")
            self._finish_initial_live()
            return
        self.live_summary_var.set("实时读取：正在读取…")
        self._live_job_seq = getattr(self, "_live_job_seq", 0) + 1
        job = self._live_job_seq

        def done(res):
            if getattr(self, "_closed", False) or job != self._live_job_seq:
                return
            ids, entries = (None, None)
            if isinstance(res, tuple) and len(res) == 2:
                ids, entries = res
            self._apply_live_result(name, ids, entries)
            self._update_live_summary()
            self._apply_live_status_to_current()
            self._finish_initial_live()

        self._run_bg(lambda: read_character_teleport_data(name), done)

    def _select_all(self):
        for v in self.vars.values():
            v.set(True)

    def _clear_all(self):
        for v in self.vars.values():
            v.set(False)

    def _save(self):
        self._flush_ui_to_draft()
        main_name = self.main_name_var.get() if hasattr(self, "main_name_var") else ""
        alt_name = self.alt_name_var.get() if hasattr(self, "alt_name_var") else ""
        if main_name == "未绑定":
            main_name = ""
        if alt_name == "未绑定":
            alt_name = ""
        profiles = {}
        for name, prof in self.draft_profiles.items():
            sp = sanitize_teleport_profile(prof)
            if sp["unlocked"] or sp["housing"] or name in (main_name, alt_name, self.profile_cur):
                profiles[name] = sp
        self.app.apply_teleport_settings(
            profiles, main_name, alt_name, bool(self.bidirectional_var.get()))
        self._close()

    def _draft_dirty(self):
        """草稿（含当前页输入框）与 app 已保存值是否有差异。"""
        self._flush_ui_to_draft()
        cur = sanitize_teleport_profiles(self.draft_profiles)
        base = sanitize_teleport_profiles(getattr(self.app, "teleport_profiles", {}) or {})
        if cur != base:
            return True

        def _norm(v):
            v = str(v or "").strip()
            return "" if v == "未绑定" else sanitize_character_name(v)

        if _norm(self.main_name_var.get()) != sanitize_character_name(
                getattr(self.app, "teleport_main_name", "") or ""):
            return True
        if _norm(self.alt_name_var.get()) != sanitize_character_name(
                getattr(self.app, "teleport_alt_name", "") or ""):
            return True
        return bool(self.bidirectional_var.get()) != bool(getattr(self.app, "teleport_bidirectional", False))

    def _on_esc(self, _event=None):
        """Esc 出口：有未保存草稿先确认（默认否），否则走现有关闭出口；X 保持直接关闭。"""
        if self._draft_dirty():
            ok = ask_confirm(self.top, "确认关闭",
                             "确定要关闭吗？关闭后会放弃所有已变更的设置。")
            if not ok:
                return
        self._close()

    def _close(self):
        self._closed = True
        self._detect_job_seq = getattr(self, "_detect_job_seq", 0) + 1
        self._live_job_seq = getattr(self, "_live_job_seq", 0) + 1
        try:
            self._hide_swap_tip()
        except Exception:
            pass
        try:
            self.app.teleport_dialog = None
        except Exception:
            pass
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
