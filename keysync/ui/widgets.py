# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""界面共用组件与辅助（按钮、胶囊、开关、卡片、滚动容器、跟随宏复制、内置指南文本）。"""

import re
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from ..common import FOLLOW_MACRO_COPY_LOG, FOLLOW_MACRO_FEEDBACK_MS, FOLLOW_MACRO_TEMPLATE, scale_px
from .theme import UI_BG, UI_BORDER, UI_BORDER_STRONG, UI_CARD, UI_DANGER, UI_DISABLED_BG, UI_DISABLED_FG, UI_FOLLOW, UI_FONT, UI_FONT_BODY, UI_FONT_BUTTON, UI_FONT_SMALL, UI_FONT_TITLE, UI_INPUT_BG, UI_MUTED, UI_MUTED_STRONG, UI_ON_PRIMARY, UI_PRIMARY, UI_PRIMARY_DARK, UI_PRIMARY_SOFT, UI_PRIMARY_SOFT_HOVER, UI_SPACE_LG, UI_SPACE_MD, UI_SPACE_SM, UI_SPACE_XS, UI_SUCCESS_PILL, UI_SUCCESS_SOFT, UI_SUCCESS_TEXT, UI_SURFACE_ALT, UI_SURFACE_HOVER, UI_SURFACE_PRESSED, UI_TEXT, UI_TIP_BORDER, UI_TOGGLE_ON, UI_WARN, UI_WARN_DARK, UI_WARN_SOFT


def copy_follow_macro(widget, button=None, log_func=None, restore_text="复制宏", on_done=None):
    """统一复制跟随宏模板到剪贴板；按钮短暂显示“已复制 ✓”并安全恢复。"""
    try:
        widget.clipboard_clear()
        widget.clipboard_append(FOLLOW_MACRO_TEMPLATE)
        widget.update_idletasks()
    except Exception as e:
        if log_func is not None:
            try:
                log_func("复制跟随宏失败：%s" % e)
            except Exception:
                pass
        return False
    if log_func is not None:
        try:
            log_func(FOLLOW_MACRO_COPY_LOG)
        except Exception:
            pass
    if button is not None:
        try:
            old_job = getattr(button, "_follow_copy_job", None)
            if old_job:
                try:
                    button.after_cancel(old_job)
                except Exception:
                    pass
            button.configure(text="已复制 ✓")

            def _restore():
                try:
                    if button.winfo_exists():
                        button.configure(text=restore_text)
                except Exception:
                    pass
                try:
                    button._follow_copy_job = None
                except Exception:
                    pass

            button._follow_copy_job = button.after(FOLLOW_MACRO_FEEDBACK_MS, _restore)
            if not getattr(button, "_follow_copy_destroy_bound", False):
                def _on_destroy(_e=None):
                    try:
                        job = getattr(button, "_follow_copy_job", None)
                        if job:
                            try:
                                button.after_cancel(job)
                            except Exception:
                                pass
                        button._follow_copy_job = None
                    except Exception:
                        pass

                button.bind("<Destroy>", _on_destroy, add="+")
                button._follow_copy_destroy_bound = True
        except Exception:
            pass
    if on_done is not None:
        try:
            on_done()
        except Exception:
            pass
    return True
def guide_text():
        return """【基本用法】
1. 打开两个 FF14 客户端，程序会自动识别窗口并默认全部勾选。
2. 开始前先把两个窗口的镜头朝向手动对齐一次。
3. 点击“开始同步”（默认 F9）后，点击你要操作的 FF14 窗口：最前面的窗口为主控，其余勾选窗口同步接收键盘、组合键、鼠标侧键、右键拖动镜头与滚轮缩放。
4. 运行日志同时写入程序目录 keysync.log；遇到问题可直接提供该文件。

【设置窗口（⚙ 设置）】
1. 主界面右上角“⚙ 设置”打开设置窗口，分“功能设置 / 键位设置”两个页签。
2. 功能设置收纳：同步（鼠标侧键 / 视角与滚轮 / 启动时自动同步）、跟随模式、场地技能宏、自动校准（坐标纠偏）、自动传送（跨图）、自动同意邀请等全部开关与状态。
3. 键位设置收纳：基础快捷键、跟随放行单键、移动键、场地技能宏（录制键位后统一保存）。

【自动跨图（默认 F10）】
1. 主界面核心操作区的“自动跨图”按钮（显示 F10）或直接按 F10，开关跨图自动传送。
2. 开启前需满足：已在“键位设置 → 基础快捷键 → 传送菜单键”绑定传送菜单键，且已开启同步；不满足会弹提示并引导到对应位置。
3. 具体传送流程见下方“自动传送（跨图）”。

【自动校准（坐标纠偏）】
1. 原理：只读读取各客户端内存（OpenProcess + ReadProcessMemory，不写游戏内存），拿到角色坐标、镜头水平朝向与地图 ID；偏差超过阈值时，短暂接管跟随者的方向键与 W 键把它拉回，回到阈值内立刻交还。
2. 使用条件：同步已开启、两个客户端在同一地图且地图已加载；坐骑/飞行/潜水/读图/过场时不建议依赖（可在“设置 → 功能设置 → 自动校准（坐标纠偏）”临时关闭）。
3. 主从判定：最前面的 FF14 窗口为主号，其余勾选窗口为跟随者；切换前台窗口时校准状态自动重置。
4. 阈值与策略：“偏差阈值”默认 3 码（1.5～10 可调）；“距离策略”选“智能（远距沿轨迹）”时远距离沿主号最近轨迹追赶，选“仅直线纠偏”则始终直线走向主号。
5. 接管期间：只暂停向该跟随者镜像移动/转向键，技能、跳跃、疾跑、修饰键和鼠标侧键仍照常镜像；跟随者被地形挡住或长时间无法靠近会归还控制并暂停 10 秒，请手动挪一下。
6. 安全：需要管理员权限；游戏更新后特征码失效会明确提示并回退为纯镜像同步。

【自动传送（跨图）】
1. 原理：只读读取各窗口角色名、地图 ID 与坐标；按角色名绑定主号/小号，支持单向与双向。控制角色与传送角色持续不同地图且控制角色所在地图有以太之光时，暂停向传送角色转发键鼠并暂停自动校准，向后台传送角色发送传送菜单键打开界面、按可见列表序号选点、小键盘 0 确认，轮询读图并校验地图 ID，成功恢复同步。
2. 游戏内准备：把通用技能「传送」拖到小号热键栏绑定按键，再在“设置 → 键位设置 → 基础快捷键 → 传送菜单键”录制同一按键；传送界面标签页选“全部”、分类方式选“以地区为单位划分”。
3. 角色列表：在“设置 → 功能设置 → 自动传送（跨图）→ 传送角色与目标设置 ›”绑定主号/小号角色名；住宅条目自动识别，实际传送用该角色真实传送列表索引选点。
4. 双向（默认）：谁在前台控制谁留下，另一个传送到它所在地图；取消则只允许主号前台把小号传过来。
5. 限制：控制角色在副本/地图无以太之光、战斗/死亡/读图、被传送角色在副本或住宅区无对应住宅时不会执行；失败进 30 秒冷却并写日志；传送只到以太之光，落地后由自动校准走过去。

【自动同意邀请（默认开启）】
1. 只读识别游戏确认弹窗 SelectYesno；规则满足时向弹窗所在窗口发送“小键盘 4 ×2 选中是 → 小键盘 0 确认”。
2. 队伍邀请：本地主号与小号都在线、且邀请发起者是本地另一绑定角色时才同意。
3. 传送邀请：本地另一绑定角色在队伍内即同意（默认宽松）；可开启“传送邀请仅限本地另一角色（严格）”。开关在“设置 → 功能设置 → 自动传送（跨图）”与“自动同意邀请”。

【跟随模式（兜底功能）】
1. 默认不绑定快捷键；需要时在“设置 → 键位设置 → 基础快捷键 → 跟随模式”手动绑定，并配置跟随宏键与跟随放行单键。
2. 原理：主号按跟随模式键后，程序暂停键盘/侧键转发（视角与滚轮继续同步），向后台小号发送一次跟随宏键，由游戏 /follow 让小队成员自动跟随。
3. 目前主要作为骑乘、飞行、潜水、过场等场景自动跟随的兜底方案，后续继续完善。

【定点留守（默认 G）】
1. 用途：踩塔等“主号去别处、小号留在原地打循环”的场景。同步开启且主号前台时按 G（可在“设置 → 键位设置 → 基础快捷键 → 定点留守”修改）：冻结其他跟随窗口的移动键与方向键，技能、跳跃、修饰键、鼠标侧键、视角/滚轮与场地宏照常同步。
2. 恢复：再按一次 G；切换前台主从、关闭同步或退出程序也会自动解除。临时切到浏览器/聊天窗口不解除。
3. 注意：G 仅在“同步开启且前台是已勾选 FF14 窗口且至少勾选 2 个窗口”时被拦截；若游戏内 G 绑了常用技能，建议改到其他键（如 Alt+G）。

【场地技能宏】
1. 原理：场地目标技能落点由各客户端光标世界坐标决定，无法输入镜像；改为“小号预设 /ac 宏 + 主号按槽位键时程序转发同一按键触发宏”。
2. 设置：在“设置 → 键位设置 → 场地技能宏”配置最多 8 个槽位（官方技能名、键位、占位符、透传主号），点“复制宏”生成模板贴到小号热键栏并绑定相同按键。
3. 占位符：<t> 最常用；<attack1>～<attack8> 需先给敌人打攻击标记；<2>～<8> 为队伍成员位次。
4. 透传主号：勾选=主号正常执行并转发；取消=拦截主号仅转发小号。
5. 手动测试：键位设置每个槽位有“测试”按钮（需先开启同步并保存）。

【鼠标视角 / 滚轮同步原理（高级）】
- 键盘、组合键、鼠标侧键：WH_KEYBOARD_LL / WH_MOUSE_LL 监听 + PostMessage 投递到后台窗口，不抢焦点。
- 鼠标视角 / 滚轮：Raw Input 捕获前台物理鼠标，仅对后台 FF14 进程注入 DirectInput GetDeviceData hook 转发，并打 IAT 补丁（伪造前台、屏蔽光标裁剪/移动/捕获），停止同步或退出自动恢复。
- 需要管理员权限；无法获取时部分同步功能会失败，请用“启动.cmd”或右键以管理员身份运行。

【鼠标异常与排查】
- 内置看门狗每 15ms 采样光标与裁剪区，发现异常自动 ClipCursor(NULL) 解除并写 keysync_diag.log。
- 复现“鼠标钉死/抖动”时可另外以管理员身份运行 鼠标卡死检测.py（加 --no-autofix 只记录不自动解除）。

【作者与协议】
作者：三音 & Trae AI & DeepSeek 大肥鱼 & 千问大小姐    开源协议：MIT License"""


def rounded_rect_points(x1, y1, x2, y2, r):
    r = max(0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


FLAT_BUTTON_STYLES = {
    "primary": (UI_PRIMARY, UI_ON_PRIMARY, UI_PRIMARY_DARK, UI_PRIMARY, UI_PRIMARY_DARK),
    "secondary": (UI_SURFACE_ALT, UI_TEXT, UI_SURFACE_PRESSED, UI_BORDER_STRONG, UI_PRIMARY),
    "ghost": (UI_CARD, UI_PRIMARY, UI_SURFACE_HOVER, UI_CARD, UI_PRIMARY),
    "quiet": (UI_INPUT_BG, UI_TEXT, UI_SURFACE_HOVER, UI_BORDER_STRONG, UI_PRIMARY),
    "recording": (UI_PRIMARY_SOFT, UI_PRIMARY_DARK, UI_PRIMARY_SOFT_HOVER, UI_PRIMARY, UI_PRIMARY_DARK),
}


def _flat_button_style(kind):
    return FLAT_BUTTON_STYLES.get(kind, FLAT_BUTTON_STYLES["secondary"])


def make_flat_button(parent, text, command, kind="secondary", font=None, padx=12, pady=5, **kw):
    bg, fg, active_bg, border, focus_color = _flat_button_style(kind)
    btn = tk.Button(
        parent, text=text, command=command, font=font or UI_FONT_BODY,
        bg=bg, fg=fg, activebackground=active_bg, activeforeground=fg,
        disabledforeground=UI_DISABLED_FG,
        relief="flat", bd=0, highlightthickness=1 if kind in ("secondary", "quiet") else 0,
        highlightbackground=border, highlightcolor=focus_color,
        padx=scale_px(padx), pady=scale_px(pady), cursor="hand2", takefocus=0, **kw
    )
    btn._ui_kind = kind
    btn._ui_base_kind = kind
    btn._ui_style = {"bg": bg, "fg": fg, "active_bg": active_bg,
                     "border": border, "focus": focus_color}
    btn._ui_enabled = True

    def on_enter(_e):
        try:
            if str(btn.cget("state")) == "disabled":
                return
            st = getattr(btn, "_ui_style", None)
            if st:
                btn.configure(bg=st["active_bg"])
        except Exception:
            pass

    def on_leave(_e):
        try:
            if str(btn.cget("state")) == "disabled":
                return
            st = getattr(btn, "_ui_style", None)
            if st:
                btn.configure(bg=st["bg"])
        except Exception:
            pass

    btn.bind("<Enter>", on_enter)
    btn.bind("<Leave>", on_leave)
    return btn


def set_button_kind(btn, kind):
    """切换按钮的展示风格（不改变 command/state 语义；供录制态、动态主次样式复用）。"""
    try:
        bg, fg, active_bg, border, focus_color = _flat_button_style(kind)
        btn._ui_kind = kind
        btn._ui_style = {"bg": bg, "fg": fg, "active_bg": active_bg,
                         "border": border, "focus": focus_color}
        if str(btn.cget("state")) != "disabled":
            btn.configure(bg=bg, fg=fg, activebackground=active_bg, activeforeground=fg,
                          highlightbackground=border if int(str(btn.cget("highlightthickness"))) > 0 else bg,
                          highlightcolor=focus_color, cursor="hand2")
    except Exception:
        pass


def set_button_enabled(btn, enabled):
    """统一按钮可用/禁用外观：禁用时保持文字可读、无手型光标、不响应 hover。"""
    try:
        enabled = bool(enabled)
        btn._ui_enabled = enabled
        if enabled:
            st = getattr(btn, "_ui_style", None) or {}
            bg = st.get("bg", UI_SURFACE_ALT)
            fg = st.get("fg", UI_TEXT)
            active_bg = st.get("active_bg", UI_SURFACE_PRESSED)
            border = st.get("border", UI_BORDER_STRONG)
            focus_color = st.get("focus", UI_PRIMARY)
            btn.configure(state="normal", bg=bg, fg=fg,
                          activebackground=active_bg, activeforeground=fg,
                          highlightbackground=border if int(str(btn.cget("highlightthickness"))) > 0 else bg,
                          highlightcolor=focus_color, cursor="hand2")
        else:
            btn.configure(state="disabled", bg=UI_DISABLED_BG, fg=UI_DISABLED_FG,
                          activebackground=UI_DISABLED_BG, activeforeground=UI_DISABLED_FG,
                          disabledforeground=UI_DISABLED_FG,
                          highlightbackground=UI_DISABLED_BG, cursor="arrow")
    except Exception:
        pass


def _ui_button_can_invoke(widget):
    try:
        if str(widget.cget("state")) == "disabled":
            return False
    except Exception:
        return False
    guard = getattr(widget, "_ui_activate_guard", None)
    if callable(guard):
        try:
            return bool(guard())
        except Exception:
            return False
    return True


def set_activation_guard(widget, guard):
    """为纯展示键盘激活设置守卫（例如键位录制期间不触发普通按钮）。"""
    try:
        widget._ui_activate_guard = guard
    except Exception:
        pass


def make_focusable(widget, base_bg=None, focus_color=UI_PRIMARY, bind_return=True):
    """统一 Tab 焦点、可见焦点圈、Enter/空格触发；保持原 command/invoke 流程。"""
    try:
        widget.configure(takefocus=1)
        if base_bg is None:
            st = getattr(widget, "_ui_style", None)
            if st:
                base_bg = st.get("border") if str(widget.cget("state")) != "disabled" else UI_DISABLED_BG
            else:
                base_bg = widget.cget("bg")
        widget.configure(highlightthickness=2, highlightbackground=base_bg,
                         highlightcolor=focus_color)
    except Exception:
        pass
    if bind_return:
        try:
            widget.bind("<Return>", lambda e, w=widget: (
                w.invoke() if _ui_button_can_invoke(w) else None, "break")[1])
        except Exception:
            pass
        try:
            # 禁用/录制守卫时拦截空格，避免默认 Button 类绑定触发 invoke；正常时交给默认绑定
            widget.bind("<Key-space>", lambda e, w=widget: "break" if not _ui_button_can_invoke(w) else None)
            widget.bind("<KeyRelease-space>", lambda e, w=widget: "break" if not _ui_button_can_invoke(w) else None)
        except Exception:
            pass
    return widget


PILL_STYLES = {
    "neutral": (UI_TEXT, UI_SURFACE_PRESSED),
    "success": (UI_ON_PRIMARY, UI_SUCCESS_PILL),
    "warning": (UI_ON_PRIMARY, UI_WARN),
    "danger": (UI_ON_PRIMARY, UI_DANGER),
    "follow": (UI_ON_PRIMARY, UI_FOLLOW),
    "quiet_success": (UI_SUCCESS_TEXT, UI_SUCCESS_SOFT),
    "quiet_warn": (UI_WARN_DARK, UI_WARN_SOFT),
}


def set_pill(pill, semantic, text):
    fg, fill = PILL_STYLES.get(semantic, PILL_STYLES["neutral"])
    try:
        pill.set(text, fg, fill)
    except Exception:
        pass


def make_keycap(parent, text="", bg=UI_INPUT_BG, font=None, fg=UI_TEXT, **kw):
    """中性描边键帽：用于显示快捷键/键位，不使用主色实心或可点击蓝色。"""
    return tk.Label(
        parent, text=text, bg=bg, fg=fg, font=font or (UI_FONT, 9, "bold"),
        padx=scale_px(UI_SPACE_SM), pady=scale_px(1),
        highlightthickness=1, highlightbackground=UI_BORDER_STRONG,
        highlightcolor=UI_BORDER_STRONG, **kw)


def make_interactive_keycap(parent, text="", bg=UI_INPUT_BG, font=None, fg=UI_TEXT,
                            on_record=None, on_clear=None, **kw):
    """可交互键帽（键位设置基础页）：左键开始录制，右键清除。
    键盘操作路径（Tab/Enter/空格/Delete/Backspace）2026-12-29 经三音决定删除：
    无键盘无障碍需求，只留鼠标交互；录制中物理键由引擎钩子接管。
    纯显示键帽仍用 make_keycap。"""
    lbl = make_keycap(parent, text, bg=bg, font=font, fg=fg, **kw)
    lbl.configure(cursor="hand2", highlightthickness=2,
                  highlightbackground=UI_BORDER_STRONG, highlightcolor=UI_PRIMARY)

    def _record(_event=None):
        if on_record is not None:
            on_record()
        return "break"

    def _clear(_event=None):
        if on_clear is not None:
            on_clear()
        return "break"

    lbl.bind("<Button-1>", _record)
    lbl.bind("<Button-3>", _clear)
    return lbl


def make_info_block(parent, text, bg=UI_SURFACE_ALT, fg=UI_MUTED_STRONG, font=None):
    """轻量说明块：浅底 + 细边框 + 9pt 可读文案，替代低对比小字墙。"""
    box = tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=UI_BORDER,
                   highlightcolor=UI_BORDER)
    lbl = tk.Label(box, text=text, bg=bg, fg=fg, font=font or UI_FONT_SMALL,
                   justify="left", anchor="w")
    lbl.pack(fill="x", padx=scale_px(UI_SPACE_LG), pady=scale_px(UI_SPACE_MD))
    bind_wraplength(lbl, box, margin=UI_SPACE_LG * 2 + 2, initial=scale_px(280))
    return box, lbl


def make_form_row(parent, title, sub=None, bg=UI_CARD, title_width=None, sub_var=None,
                  compact_sub=False, compact_labels=None):
    """统一表单行：左侧标题/说明（自动换行）+ 右侧固定动作列。"""
    row = tk.Frame(parent, bg=bg)
    row.grid_columnconfigure(0, weight=1)
    row.grid_columnconfigure(1, weight=0, minsize=scale_px(64))
    left = tk.Frame(row, bg=bg)
    left.grid(row=0, column=0, sticky="ew", padx=(0, scale_px(UI_SPACE_MD)))
    right = tk.Frame(row, bg=bg)
    right.grid(row=0, column=1, sticky="e")
    if title_width:
        tk.Label(left, text=title, bg=bg, fg=UI_TEXT, font=UI_FONT_BODY,
                 width=title_width, anchor="w").pack(side="left")
    else:
        tk.Label(left, text=title, bg=bg, fg=UI_TEXT, font=UI_FONT_BODY).pack(anchor="w")
    sub_lbl = None
    if sub is not None or sub_var is not None:
        kw = {"textvariable": sub_var} if sub_var is not None else {"text": sub}
        sub_lbl = tk.Label(left, bg=bg, fg=UI_MUTED, font=UI_FONT_SMALL,
                           justify="left", anchor="w", **kw)
        sub_lbl.pack(anchor="w", pady=(scale_px(1), 0))
        bind_wraplength(sub_lbl, row, margin=88)
        if compact_sub and compact_labels is not None:
            compact_labels.append((sub_lbl, {"anchor": "w"}))
    return row, left, right


def style_tab_button(btn, active, indicator=None, indicator_bg=UI_CARD):
    """页签次级选中态：浅蓝底深蓝字 + 底部蓝线；未选中浅中性底深灰字。"""
    try:
        btn.configure(
            bg=UI_PRIMARY_SOFT if active else UI_SURFACE_ALT,
            fg=UI_PRIMARY_DARK if active else UI_MUTED_STRONG,
            activebackground=UI_PRIMARY_SOFT_HOVER if active else UI_SURFACE_HOVER,
            activeforeground=UI_PRIMARY_DARK if active else UI_TEXT,
            font=(UI_FONT, 10, "bold" if active else "normal"),
            highlightbackground=UI_TIP_BORDER if active else UI_BORDER,
            highlightcolor=UI_PRIMARY, cursor="hand2")
    except Exception:
        pass
    if indicator is not None:
        try:
            indicator.configure(bg=UI_PRIMARY if active else indicator_bg)
        except Exception:
            pass


def bind_accordion_header(header, widgets, arrow_label, on_toggle, base_bg=UI_CARD,
                          hover_bg=UI_SURFACE_HOVER, focus_color=UI_PRIMARY):
    """统一手风琴头：整行 hover 浅底、单箭头、Tab 焦点、Enter/Space 切换。"""
    try:
        header.configure(takefocus=1, highlightthickness=2,
                         highlightbackground=base_bg, highlightcolor=focus_color,
                         cursor="hand2")
    except Exception:
        pass
    for w in widgets:
        try:
            w.configure(cursor="hand2")
        except Exception:
            pass

    def _hover(on):
        bg = hover_bg if on else base_bg
        for w in widgets:
            try:
                w.configure(bg=bg)
            except Exception:
                pass
        try:
            header.configure(highlightbackground=bg)
        except Exception:
            pass

    def _activate(_e=None):
        try:
            header.focus_set()
        except Exception:
            pass
        try:
            on_toggle()
        except Exception:
            pass
        return "break"

    for w in widgets:
        w.bind("<Button-1>", _activate)
        w.bind("<Enter>", lambda e: _hover(True))
        w.bind("<Leave>", lambda e: _hover(False))
    header.bind("<Return>", _activate)
    header.bind("<space>", _activate)
    header.bind("<Key-space>", _activate)
    return header


def make_dialog_header(parent, title, subtitle=None, bg=UI_BG, padx=20, top_pad=14,
                       bottom_pad=6, initial_wrap=None):
    """弹窗统一标题区：15bold 主标题 + 10 normal 副标题；返回 (frame, subtitle_label)。"""
    head = tk.Frame(parent, bg=bg)
    head.pack(fill="x", padx=scale_px(padx), pady=(scale_px(top_pad), scale_px(bottom_pad)))
    tk.Label(head, text=title, bg=bg, fg=UI_TEXT, font=UI_FONT_TITLE).pack(anchor="w")
    sub_lbl = None
    if subtitle:
        sub_fg = UI_MUTED_STRONG if bg == UI_BG else UI_MUTED
        sub_lbl = tk.Label(head, text=subtitle, bg=bg, fg=sub_fg, font=UI_FONT_BODY,
                           justify="left", anchor="w")
        sub_lbl.pack(anchor="w", pady=(scale_px(2), 0))
        if initial_wrap is None:
            initial_wrap = max(scale_px(160), scale_px(740) - scale_px(padx * 2 + 4))
        sub_lbl.configure(wraplength=initial_wrap)
        bind_wraplength(sub_lbl, parent, margin=padx * 2 + 4, initial=initial_wrap)
    return head, sub_lbl


def make_dialog_footer(parent, padx=20, top_pad=8, bottom_pad=14, before=None):
    """固定底部操作栏容器（由调用方继续放置按钮，保持原有回调顺序）。"""
    footer = tk.Frame(parent, bg=UI_BG)
    kw = {"side": "bottom", "fill": "x", "padx": scale_px(padx),
          "pady": (scale_px(top_pad), scale_px(bottom_pad))}
    if before is not None:
        kw["before"] = before
    footer.pack(**kw)
    return footer


def ask_confirm(parent, title, message, yes_text="是", no_text="否"):
    """自绘轻量确认框（v2.8.2 K04）：是/否两键，默认焦点「否」，Esc / 右上角 X = 否；返回 True=是。

    原生 messagebox.askyesno 只有 是/否 两键时 Windows 会忽略 Esc（2026-12-29 探针实测），
    无法满足「确认框内 Esc=否」，故用共用 token 自绘；模态（grab_set + wait_window）。
    """
    top = tk.Toplevel(parent)
    top.title(title)
    top.configure(bg=UI_BG)
    top.resizable(False, False)
    top.transient(parent)
    result = {"ok": False}

    def _finish(ok):
        result["ok"] = bool(ok)
        try:
            top.grab_release()
        except Exception:
            pass
        try:
            top.destroy()
        except Exception:
            pass

    top.protocol("WM_DELETE_WINDOW", lambda: _finish(False))
    top.bind("<Escape>", lambda e: _finish(False))
    make_dialog_header(top, title, None, bg=UI_BG, padx=20, top_pad=14, bottom_pad=4)
    lines = message.split("\n")
    for i, line in enumerate(lines):
        lbl = tk.Label(top, text=line, bg=UI_BG, fg=UI_TEXT, font=UI_FONT_BODY,
                       justify="left", anchor="w", wraplength=scale_px(320))
        lbl.pack(fill="x", padx=scale_px(20),
                 pady=(0, scale_px(4 if i < len(lines) - 1 else 12)))
        bind_wraplength(lbl, top, margin=44)
    footer = tk.Frame(top, bg=UI_BG)
    footer.pack(fill="x", padx=scale_px(20), pady=(0, scale_px(14)))
    yes_btn = make_flat_button(footer, yes_text, lambda: _finish(True), "secondary",
                               font=UI_FONT_BUTTON, padx=16, pady=6)
    yes_btn.pack(side="right", padx=(scale_px(8), 0))
    no_btn = make_flat_button(footer, no_text, lambda: _finish(False), "primary",
                              font=UI_FONT_BUTTON, padx=16, pady=6)
    no_btn.pack(side="right")
    make_focusable(yes_btn)
    make_focusable(no_btn, focus_color=UI_PRIMARY_DARK)
    top.update_idletasks()
    w, h = top.winfo_reqwidth(), top.winfo_reqheight()
    try:
        rx, ry = parent.winfo_rootx(), parent.winfo_rooty()
        rw, rh = parent.winfo_width(), parent.winfo_height()
        x, y = rx + (rw - w) // 2, ry + (rh - h) // 2
    except Exception:
        x = y = 100
    top.geometry("%dx%d+%d+%d" % (w, h, max(0, x), max(0, y)))
    top.grab_set()
    no_btn.focus_set()
    parent.wait_window(top)
    return result["ok"]


def setup_ttk_styles(root):
    """集中配置统一输入控件主题；保留 Main.* / Teleport.* 旧样式名兼容映射。"""
    try:
        style = ttk.Style(root)
        pad = (scale_px(UI_SPACE_SM), scale_px(UI_SPACE_XS))
        for name in ("Shared.TCombobox", "Shared.TSpinbox",
                     "Main.TCombobox", "Main.TSpinbox", "Teleport.TCombobox"):
            style.configure(
                name, font=UI_FONT_BODY, padding=pad,
                fieldbackground=UI_INPUT_BG, background=UI_SURFACE_ALT, foreground=UI_TEXT,
                arrowcolor=UI_MUTED, bordercolor=UI_BORDER, lightcolor=UI_BORDER,
                darkcolor=UI_BORDER, relief="flat")
            style.map(
                name,
                fieldbackground=[("readonly", UI_INPUT_BG), ("disabled", UI_DISABLED_BG)],
                foreground=[("readonly", UI_TEXT), ("disabled", UI_DISABLED_FG)],
                selectbackground=[("readonly", UI_INPUT_BG)],
                selectforeground=[("readonly", UI_TEXT)],
                bordercolor=[("focus", UI_PRIMARY), ("hover", UI_MUTED)],
                lightcolor=[("focus", UI_PRIMARY), ("hover", UI_MUTED)],
                darkcolor=[("focus", UI_PRIMARY), ("hover", UI_MUTED)],
                arrowcolor=[("hover", UI_TEXT), ("focus", UI_PRIMARY)])
        root.option_add("*TCombobox*Listbox.font", UI_FONT_BODY)
        root.option_add("*TCombobox*Listbox.background", UI_INPUT_BG)
        root.option_add("*TCombobox*Listbox.foreground", UI_TEXT)
        root.option_add("*TCombobox*Listbox.selectBackground", UI_PRIMARY_SOFT)
        root.option_add("*TCombobox*Listbox.selectForeground", UI_TEXT)
    except Exception:
        pass


GUIDE_HEADING_RE = re.compile(r"^【[^】]+】$")


def populate_guide_text(widget, text=None):
    """使用说明/内置指南统一正文填充与标题加粗（不改 guide_text 内容语义）。"""
    content = guide_text() if text is None else text
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    try:
        widget.tag_configure("heading", font=(UI_FONT, 10, "bold"), foreground=UI_TEXT)
        widget.tag_configure("body", foreground=UI_TEXT)
    except Exception:
        pass
    for line in content.splitlines():
        if GUIDE_HEADING_RE.match(line.strip()):
            widget.insert("end", "%s\n" % line.strip(), ("heading",))
        else:
            widget.insert("end", "%s\n" % line, ("body",))
    widget.configure(state="disabled")


class Card(tk.Canvas):
    """圆角卡片容器：Canvas 画圆角背景，body 放实际内容并自动撑高。"""

    def __init__(self, parent, padx=16, pady=12, radius=14, bg=UI_CARD, border=UI_BORDER, parent_bg=UI_BG):
        super().__init__(parent, bg=parent_bg, highlightthickness=0, bd=0, height=scale_px(20))
        self._padx = scale_px(padx)
        self._pady = scale_px(pady)
        self._radius = scale_px(radius)
        padx, pady = self._padx, self._pady
        self._card_bg = bg
        self._border = border
        self.body = tk.Frame(self, bg=bg)
        self._win = self.create_window(padx, pady, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._sync_height)
        self.bind("<Configure>", self._on_resize)
        try:
            self.after_idle(lambda: self._apply_body_width())
        except Exception:
            pass

    def _apply_body_width(self, canvas_width=None):
        """强制内部 body 宽度跟随 Canvas 可视宽度，不让长文本按请求宽度横向撑出卡片。"""
        try:
            w = canvas_width if canvas_width is not None else self.winfo_width()
            if w > 1:
                self.itemconfigure(self._win, width=max(1, w - 2 * self._padx))
        except Exception:
            pass

    def _sync_height(self, _e=None):
        try:
            self._apply_body_width()
            h = self.body.winfo_reqheight() + 2 * self._pady
            if int(str(self.cget("height"))) != h:
                self.configure(height=h)
        except Exception:
            pass
        self._redraw()

    def _on_resize(self, e):
        self._apply_body_width(e.width)
        self._redraw()

    def _redraw(self):
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 12 or h < 12:
            return
        self.delete("card_bg")
        pts = rounded_rect_points(1, 1, w - 1, h - 1, self._radius)
        self.create_polygon(pts, smooth=True, splinesteps=12, fill=self._card_bg,
                            outline=self._border, width=1, tags="card_bg")
        self.tag_lower("card_bg")


class Pill(tk.Canvas):
    """胶囊徽章（圆角底色 + 文本）。"""

    def __init__(self, parent, bg=UI_CARD, font=(UI_FONT, 10, "bold"), height=26):
        height = scale_px(height)
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0, height=height, width=scale_px(60))
        self._font = tkfont.Font(family=font[0], size=font[1],
                                 weight=font[2] if len(font) > 2 else "normal")
        self._h = height

    def set(self, text, fg=UI_TEXT, fill=UI_SURFACE_PRESSED):
        self.delete("all")
        w = max(scale_px(40), self._font.measure(text) + scale_px(24))
        h = self._h
        self.configure(width=w, height=h)
        pts = rounded_rect_points(1, 1, w - 1, h - 1, h / 2.0)
        self.create_polygon(pts, smooth=True, splinesteps=10, fill=fill, outline="")
        self.create_text(w / 2.0, h / 2.0, text=text, fill=fg, font=self._font)


class Toggle(tk.Canvas):
    """现代开关控件，绑定 BooleanVar。"""

    def __init__(self, parent, variable, bg=UI_CARD, width=44, height=24, on_color=UI_TOGGLE_ON):
        width, height = scale_px(width), scale_px(height)
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0, width=width, height=height,
                         cursor="hand2", takefocus=1)
        self.var = variable
        self._tw = width
        self._th = height
        self._pad = max(2, scale_px(4))
        self._on_color = on_color
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._key_toggle)
        self.bind("<Key-space>", self._key_toggle)
        self.bind("<FocusIn>", lambda e: self._draw())
        self.bind("<FocusOut>", lambda e: self._draw())
        self._trace = variable.trace_add("write", lambda *a: self._draw())
        self.bind("<Destroy>", self._on_destroy)
        self._draw()

    def _on_destroy(self, e):
        try:
            if e.widget is self and self._trace:
                self.var.trace_remove("write", self._trace)
                self._trace = None
        except Exception:
            pass

    def _click(self, _e):
        self.var.set(not bool(self.var.get()))

    def _key_toggle(self, _e=None):
        self.var.set(not bool(self.var.get()))
        return "break"

    def _draw(self):
        try:
            self.delete("all")
        except Exception:
            return
        w, h = self._tw, self._th
        on = bool(self.var.get())
        track = self._on_color if on else UI_BORDER_STRONG
        self.create_polygon(rounded_rect_points(1, 1, w - 1, h - 1, h / 2.0),
                            smooth=True, splinesteps=12, fill=track, outline="")
        pad = self._pad
        d = max(scale_px(8), h - 2 * pad)
        x = (w - d - pad) if on else pad
        self.create_oval(x, pad, x + d, h - pad, fill=UI_ON_PRIMARY, outline="")
        try:
            if self.focus_get() is self:
                self.create_polygon(rounded_rect_points(1.5, 1.5, w - 1.5, h - 1.5, h / 2.0),
                                    smooth=True, splinesteps=12, fill="", outline=UI_TEXT, width=2)
        except Exception:
            pass


def bind_wraplength(label, container, margin=0, initial=None, cap_container=None, cap_margin=0):
    """让 label 的 wraplength 随容器宽度变化，窄窗口下自动换行不截断。

    - cget("wraplength") 在部分 Python/Tk 版本返回 Tcl_Obj，必须用 str() 再转数值，
      否则旧实现会静默异常导致 wraplength 一直为 0（长文本被裁剪的根因）；
    - initial：初始安全换行宽度（缺省 scale_px(180)）；
    - cap_container/cap_margin：可选的可视宽度上限，避免容器宽度异常撑大时不收敛。
    """
    def _safe_int(v):
        try:
            return int(float(str(v).strip() or 0))
        except Exception:
            return 0

    def _update(_e=None):
        try:
            if not label.winfo_exists():
                return
            cur = _safe_int(label.cget("wraplength"))
            if cur <= 0:
                label.configure(wraplength=scale_px(180) if initial is None else initial)
            cw = container.winfo_width()
            if cw <= 1:
                return
            w = cw - scale_px(margin)
            if cap_container is not None:
                try:
                    cap_w = cap_container.winfo_width()
                    if cap_w > 1:
                        w = min(w, cap_w - scale_px(cap_margin))
                except Exception:
                    pass
            if w > scale_px(40):
                label.configure(wraplength=w)
        except Exception:
            pass
    try:
        container.bind("<Configure>", _update, add="+")
        label.after_idle(_update)
        label.after(30, _update)
    except Exception:
        pass


class ScrollFrame(tk.Frame):
    """带右侧细滚动条的垂直滚动容器，内容放在 .body (Frame)。"""

    def __init__(self, parent, bg=UI_BG, autohide_vbar=False):
        super().__init__(parent, bg=bg)
        self._autohide_vbar = bool(autohide_vbar)
        self._vbar_job = None
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, takefocus=0)
        bar_w = max(6, scale_px(10))
        if self._autohide_vbar:
            # 预留固定宽度滚动条槽位：显隐滚动条时正文宽度不变，避免内容重排/闪烁
            self._vbar_gutter = tk.Frame(self, bg=bg, width=bar_w, height=1)
            self._vbar_gutter.pack_propagate(False)
            self.vbar = tk.Scrollbar(
                self._vbar_gutter, orient="vertical", command=self.canvas.yview,
                width=bar_w, bg=UI_BORDER, troughcolor=bg,
                activebackground=UI_MUTED, relief="flat", bd=0, highlightthickness=0)
            self.canvas.configure(yscrollcommand=self.vbar.set)
            self._vbar_gutter.pack(side="right", fill="y")
            self.canvas.pack(side="left", fill="both", expand=True)
        else:
            self.vbar = tk.Scrollbar(
                self, orient="vertical", command=self.canvas.yview,
                width=bar_w, bg=UI_BORDER, troughcolor=bg,
                activebackground=UI_MUTED, relief="flat", bd=0, highlightthickness=0)
            self.canvas.configure(yscrollcommand=self.vbar.set)
            self.canvas.pack(side="left", fill="both", expand=True)
            self.vbar.pack(side="right", fill="y")
        self.body = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self.body.bind("<Configure>", lambda e: self._schedule_vbar_sync(), add="+")
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Configure>", lambda e: self._schedule_vbar_sync(), add="+")
        self.canvas.bind("<Enter>", lambda e: self.canvas.focus_set())
        if self._autohide_vbar:
            self._schedule_vbar_sync()

    def _on_body_configure(self, _e=None):
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        except Exception:
            pass

    def _on_canvas_configure(self, e):
        try:
            self.canvas.itemconfigure(self._win, width=max(10, e.width))
        except Exception:
            pass

    def _schedule_vbar_sync(self):
        if not self._autohide_vbar:
            return
        try:
            if self._vbar_job is not None:
                self.after_cancel(self._vbar_job)
        except Exception:
            pass
        try:
            self._vbar_job = self.after(30, self.sync_scrollbar)
        except Exception:
            self._vbar_job = None

    def sync_scrollbar(self):
        """内容未超出时隐藏滚动条；仅在正文确实需要滚动时显示。"""
        self._vbar_job = None
        if not self._autohide_vbar:
            return
        try:
            self.canvas.update_idletasks()
            self.body.update_idletasks()
            for _ in range(2):
                need = self.body.winfo_reqheight() > max(1, self.canvas.winfo_height()) + 1
                shown = (self.vbar.winfo_manager() == "pack")
                if need == shown:
                    break
                if need:
                    self.vbar.pack(side="top", fill="y", expand=True)
                else:
                    self.vbar.pack_forget()
                    self.canvas.yview_moveto(0.0)
                self.canvas.update_idletasks()
                self.body.update_idletasks()
            self._on_body_configure()
        except Exception:
            pass

    def handle_wheel(self, event):
        """鼠标滚轮滚动；文本/下拉/列表控件保留自身滚动。"""
        try:
            w = self.winfo_containing(event.x_root, event.y_root)
            if w is None:
                return
            if isinstance(w, (tk.Text, tk.Listbox, ttk.Combobox)):
                return
            # 只在指针位于本滚动容器内时滚动
            cur = w
            while cur is not None and cur is not self:
                cur = cur.master
            if cur is None:
                return
            delta = getattr(event, "delta", 0)
            if delta == 0:
                return
            step = int(-delta / 120) * 3
            if step == 0:
                step = -1 if delta > 0 else 1
            self.canvas.yview_scroll(step, "units")
            return "break"
        except Exception:
            return
