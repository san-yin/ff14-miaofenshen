# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""界面共用组件与辅助（按钮、胶囊、开关、卡片、滚动容器、跟随宏复制、内置指南文本）。"""

import re
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from ..common import FOLLOW_MACRO_COPY_LOG, FOLLOW_MACRO_FEEDBACK_MS, FOLLOW_MACRO_TEMPLATE, scale_px
from .theme import UI_BG, UI_BORDER, UI_BORDER_STRONG, UI_CARD, UI_DANGER, UI_DISABLED_BG, UI_DISABLED_FG, UI_FOLLOW, UI_FONT, UI_FONT_BODY, UI_FONT_SMALL, UI_FONT_TITLE, UI_INPUT_BG, UI_MUTED, UI_MUTED_STRONG, UI_ON_PRIMARY, UI_PRIMARY, UI_PRIMARY_DARK, UI_PRIMARY_SOFT, UI_PRIMARY_SOFT_HOVER, UI_SPACE_LG, UI_SPACE_MD, UI_SPACE_SM, UI_SPACE_XS, UI_SUCCESS_PILL, UI_SUCCESS_SOFT, UI_SUCCESS_TEXT, UI_SURFACE_ALT, UI_SURFACE_HOVER, UI_SURFACE_PRESSED, UI_TEXT, UI_TIP_BORDER, UI_TOGGLE_ON, UI_WARN, UI_WARN_DARK, UI_WARN_SOFT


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
3. 点击“开始同步”（或按快捷键）后，点击你要操作的 FF14 窗口：最前面的窗口为主控，其余勾选窗口同步接收键盘、组合键、鼠标侧键、右键拖动镜头与滚轮缩放。
4. 运行日志同时写入程序目录 keysync.log；遇到问题可直接提供该文件。

【跟随模式】
1. 在主界面跟随模式引导条点击“复制跟随宏”，或打开“⚙ 键位设置 → 基础快捷键 → 跟随宏键”点击“复制宏”，得到三行模板：/micon 跟随 pet、/follow <2>、/follow <t>；粘贴到小号客户端新建的宏并拖到小号热键栏绑定一个快捷键（如 F12）；再回到“⚙ 键位设置 → 基础快捷键”，把“跟随宏键”录制为与游戏里该宏相同的按键（默认 F12；主号不要绑这个宏）。<1> 指向自己，/follow <2> 需按队伍中主号所在位次选择 <2>~<8>；/follow <t> 需小号先选中主号；跟随模式仍会进行多人测试、后续可能调整。
2. 同步开启且主号在前台时按“跟随模式”快捷键（主界面按钮显示同一快捷键），或点击主界面“跟随模式”按钮（未同步时点击会提示先开始同步）：程序暂停键盘与鼠标侧键转发（避免打断 /follow），但鼠标视角与滚轮继续同步；同时向后台小号发送一次跟随宏键。跟随模式的多人与不同队伍位次场景仍在测试中，引导中的 <2> 仅为举例，请按实际队伍位次选择。
3. 到达目的地后再按一次跟随模式快捷键恢复完整同步；小号会在收到移动/技能输入时自然停止跟随。
4. 跟随放行单键：空格（跳跃）固定继续同步；另有 5 个自定义槽位（可在“键位设置 → 跟随放行单键”中绑定疾跑等不打断跟随的技能键），支持单键或 Ctrl/Alt/Shift 组合键（例如 Ctrl+Space）。
5. 自动切回同步：主界面“同步选项”中的“跟随中按技能等按键自动切回同步”默认开启。跟随模式下按非白名单、非移动键的键盘按键（如技能/交互键）会自动退出跟随并恢复完全映射，同时补发当前按住的移动键/修饰键；移动键（默认 W/S/A/D，可在“键位设置 → 移动键”自定义）与纯修饰键不会触发自动切回，仍只由主号用于移动/组合键预备。

【定点留守（默认 G）】
1. 用途：踩塔等需要“主号去别处、小号留在原地打循环”的场景。同步开启且主号 FF14 窗口在前台时按 G（可在“⚙ 键位设置 → 基础快捷键 → 定点留守”修改）：程序先释放已按住的键与侧键，然后只冻结其他勾选窗口的移动键（自定义移动键）与方向键转发；技能、跳跃、修饰键、鼠标侧键、鼠标视角/滚轮与场地技能宏仍照常同步。自动校准与自动传送暂停，若处于跟随模式则退出；主号照常操作，状态胶囊显示“定点留守”。
2. 恢复：回到主号 FF14 窗口再按一次 G 恢复完整移动同步；若前台切到另一个已勾选的 FF14 窗口（主从互换）、关闭同步或退出程序也会自动解除留守。临时切到浏览器/聊天窗口不会解除。
3. 注意：G 仅在“同步开启且前台是已勾选的 FF14 窗口”且“至少勾选 2 个窗口”时被程序拦截作为留守键，其他时候按 G 仍正常输入游戏；若游戏内 G 绑定了常用技能，建议把定点留守改到其他不常用按键（例如 Alt+G 或鼠标侧键之外的单键）。

【自动校准（v2.1.2）】
1. 原理：程序以只读方式读取各客户端的内存（OpenProcess + ReadProcessMemory，不写入任何游戏内存），拿到角色坐标、镜头水平朝向与地图 ID；偏差超过阈值时，短暂接管跟随者的方向键与 W 键把它拉回，回到阈值内立刻交还。
2. 使用条件：同步已开启、两个客户端在同一地图且地图已加载、跟随模式未启动；坐骑/飞行/潜水/读图/过场时不建议依赖它（此时请在“同步选项 → 进阶功能 → 自动校准（坐标纠偏）”里临时关闭）。
3. 主从判定：当前位于最前面的 FF14 窗口为主号，其余勾选窗口为跟随者；切换前台窗口时校准状态自动重置，不会反向拉扯旧主号。
4. 阈值与策略：“偏差阈值”默认 3 码（1.5～10 可调）；“距离策略”选“智能（远距沿轨迹）”时，距离较远会沿主号最近走过的轨迹取航点追赶，选“仅直线纠偏”则始终直线走向主号。
5. 接管期间：只暂停向该跟随者镜像移动/转向键（W/A/S/D 与方向键，避免与自动走位冲突），技能、跳跃、疾跑、修饰键和鼠标侧键仍照常镜像，鼠标视角/滚轮同步继续；程序单独发送方向键/W 控制走位。主号输入照旧镜像给其他跟随者。跟随者被地形挡住或长时间无法靠近目标时会归还控制并暂停走位 4 秒，并在日志提示，请手动挪一下。
6. 安全：需要管理员权限；游戏更新后特征码失效会明确提示并自动回退为纯镜像同步；关闭同步（含 F9）会立即释放所有校准按键。

【自动传送（跨图）】
1. 原理：只读读取各窗口角色名与地图 ID/角色坐标；按角色名绑定主号/小号（只读 Character+0x30），支持单向与双向（谁在前台控制，另一个传送到它身边）。当控制角色与传送角色持续不在同一地图且控制角色所在地图有以太之光时，暂停向传送角色转发键鼠并暂停自动校准；向后台传送角色发送传送菜单键打开界面，ESC 关闭后再用快捷键重开（强制回到列表首行），按该角色可见列表序号按小键盘 2 下移 N 次、小键盘 0 确认一次（若 10 秒内既未读图也未变图，再补按一次以兼容费用/使用券弹窗，避免传送咏唱期间多按 0），轮询读图并按地图 ID 校验，成功恢复同步。执行期间看门狗会豁免右键镜头拖动并跳过暂停转发状态，避免误判光标抖动而中止传送。
2. 游戏内准备：将通用技能「传送」拖到小号热键栏并绑定一个按键，然后在「⚙ 键位设置 → 基础快捷键 → 传送菜单键」录制同一按键；传送界面标签页选「全部」，分类方式选「以地区为单位划分」；传送网使用券/费用确认弹窗建议自行调整，否则自动确认可能失败。自动传送执行期间仍可正常操作主号；看门狗会豁免右键镜头拖动，不会因此误判光标抖动。
3. 角色列表配置：主界面「同步选项 → 进阶功能 → 自动传送（跨图）→ 传送角色与目标设置 ›」中绑定主号/小号角色名，用角色标签页切换要编辑的角色；默认界面显示实时解锁摘要 + 自动识别的住宅条目摘要；住宅槽位与静态 107 项都收在「高级/回退设置」折叠区。打开弹窗/切换角色时只读读取角色的完整传送列表 Telepo.TeleportList（含住宅条目）与 UIState 解锁位图：顶部汇总如 三音 107/107 · 希伊·珂琳娜 105/107（缺 2），住宅条目自动从 Telepo 列表识别并填入回退槽位；实际传送时直接使用该角色真实传送列表的索引选点（住宅/静态都不再依赖手填顺序，读取失败才回退配置）。静态 107 项和住宅槽位仍可手动编辑作为回退。已配置过住宅/列表的其他角色会自动加入自动传送队伍（支持多个小号依次传送）。
4. 双向模式（默认开启）：两个绑定角色中谁在前台控制，谁留在原地，另一个角色传送到它所在的地图（使用被传送角色自己的住宅与解锁配置）；取消勾选「允许双向自动传送」则退回单向，只允许主号在前台把绑定小号传过来。双向模式下点击切换窗口会被视为切换控制角色，需注意不要误切。
5. 使用前提与限制：角色名绑定优先于窗口顺序；单向模式当前前台不是绑定主号时暂停并提示切回；双向模式要求前台是绑定角色之一。控制角色在副本内/地图无可用以太之光、战斗中/死亡/传送读图中、被传送角色在副本内或住宅区无对应住宅条目时不会执行；停止同步、开启跟随模式会取消本次传送。传送确认后通过 Telepo.ActiveTeleportRequest 识别咏唱/读图状态，避免多按确认；失败进入 30 秒冷却并写日志；传送只到以太之光，落地后仍需同图自动校准走过去。

【场地技能宏（v1.8.0）】
1. 原理：场地目标技能（如庇护所等需要选落点的技能）的落点由各客户端自己的光标世界坐标决定，无法靠输入镜像同步；因此改为“小号预设 /ac 宏 + 主号按槽位键时程序把同一按键转发给小号触发宏”，不读写游戏内存、不新增注入点。
2. 设置步骤：① 打开“⚙ 键位设置 → 场地技能宏”或主界面“同步选项 → 进阶功能 → 场地技能宏 → 设置 ›”，最多配置 8 个槽位：官方技能名（如 庇护所/野战治疗阵/地星，不要填玩家昵称）、键位（支持单键或 Ctrl/Alt/Shift 组合键）、占位符（默认 <t>）、“透传主号”复选框；② 点击“复制宏”生成完整宏模板并复制到剪贴板（默认占位符 <t> 时为 /micon 技能名 + /ac "技能名" <t> + /ac "技能名" <1> 兜底；若选了 <attackN>/<2>~<8>，第二行换成所选占位符并保留 <1> 兜底行）；③ 在小号客户端新建宏粘贴该模板，拖到小号热键栏并绑定到与槽位相同的按键（主号按需绑定普通技能或留空）。
3. 占位符说明：<t> 最常用（选中目标放目标脚下，未选目标由 <1> 兜底放自己脚下）；<attack1>～<attack8> 需先给敌人打对应攻击标记，否则会报“指定的目标名不正确”；<2>～<8> 为队伍成员位次。
4. 透传主号：勾选=主号正常收到并执行该键，同时转发给小号；取消=拦截主号（主号不执行），仅转发小号。拦截仅在“同步开启且主号 FF14 在前台”时生效，关闭同步时该键完全按普通按键处理；失败提示每个槽位只提示一次，避免刷屏。
5. 与跟随模式：跟随中按透传场地宏键，若未加入“跟随放行单键”白名单，会沿用自动切回同步逻辑（退出跟随并恢复完全映射后转发）；若已加入放行白名单，则照常转发且不退出跟随。拦截键同样遵循白名单/自动切回规则，区别只是主号是否被拦截。
6. 手动测试：键位设置弹窗中每个槽位行内有“测试”按钮（需先开启同步并保存应用），通过程序向后台小号发送一次槽位键；结果见主界面日志。
7. 已知局限：忍者“缩地”等位移类技能的落点依赖各自客户端的位置/朝向，不保证两边落点精确一致；带身位/目标要求的技能需两边状态一致才能生效。

【鼠标视角 / 滚轮同步原理（高级）】
- 键盘、组合键、鼠标侧键：WH_KEYBOARD_LL / WH_MOUSE_LL 监听 + PostMessage 投递到后台窗口，不抢焦点。
- 鼠标视角 / 滚轮：程序用外部 Raw Input 在自己的隐藏窗口捕获前台物理鼠标，前台游戏零注入；仅对后台 FF14 进程注入 DirectInput GetDeviceData hook 转发鼠标事件，并为其 ffxiv_dx11.exe 与 dinput8.dll 打 IAT 补丁（GetForegroundWindow/GetActiveWindow 伪造前台；ClipCursor/SetCursorPos/SetCapture/ReleaseCapture 置空），防止后台游戏裁剪、移动或捕获真实鼠标。停止同步或退出程序时自动恢复。
- 需要管理员权限；无法获取时部分同步功能会失败，请使用“启动.cmd”或右键以管理员身份运行。

【鼠标异常与排查】
- 内置看门狗每 15ms 采样光标与鼠标裁剪区，发现异常会自动调用 ClipCursor(NULL) 解除，并把现场写入 keysync_diag.log。
- 复现“鼠标钉死/抖动”时可另外以管理员身份运行 鼠标卡死检测.py（加 --no-autofix 只记录不自动解除），日志写入 鼠标卡死检测.log。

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
