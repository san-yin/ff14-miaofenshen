# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""同步引擎 SyncEngine、自动校准 AutoCalibrator、跨图自动传送 AutoTeleporter。"""

import collections
import ctypes
import math
import struct
import threading
import time
import traceback
import ctypes.wintypes as wintypes

from .common import APP_NAME, APP_VERSION, DEFAULT_MOVE_KEYS, D_CALLS, D_FEED, D_VALID, HC_ACTION, HOOKPROC, HOTKEY_MOD_ALT, HOTKEY_MOD_CTRL, HOTKEY_MOD_SHIFT, HWND_MESSAGE, KBDLLHOOKSTRUCT, LLMHF_INJECTED, MK_RBUTTON, MK_XBUTTON1, MK_XBUTTON2, MSLLHOOKSTRUCT, RAWINPUTDEVICE, RIDEV_INPUTSINK, RID_INPUT, VK_BACK, VK_DELETE, VK_ESCAPE, VK_F10, VK_F12, VK_F9, VK_G, VK_RCONTROL, VK_RMENU, VK_SPACE, WATCHDOG_MIN_RAW_NET, WATCHDOG_WINDOW_SEC, WH_KEYBOARD_LL, WH_MOUSE_LL, WM_INPUT, WM_MOUSEWHEEL, WM_QUIT, WM_RBUTTONDOWN, WM_RBUTTONUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_XBUTTONDOWN, WM_XBUTTONUP, WNDCLASSEXW, WNDPROC, analyze_cursor_samples, clip_confined, cursor_showing, describe_hwnd, diag_log, enumerate_ffxiv_windows, format_binding, format_hotkey, force_foreground_window, get_clip_rect, get_fg_capture_hwnd, get_virtual_screen_rect, get_work_area, hotkey_mod_bit, kernel32, post_key_message, release_cursor_clip, release_window_mouse, user32, vk_display_name, window_pid, winmm
from .config import CALIB_DEFAULT_DEVIATION, HOUSING_MAP_NAMES, HOUSING_TERRITORY_WARDS, AUTO_DELAY_MODES_LABELS, auto_delay_seconds_for, build_ground_macro_text, describe_binding_issue, format_aetherite_entry, is_duty_territory, is_open_world_territory, maps_share_city, normalize_calib_strategy, resolve_fc_house_teleport, resolve_teleport_target_from_teleport_list, sanitize_auto_delay_mode, sanitize_auto_delay_seconds, sanitize_calib_deviation, sanitize_character_name, sanitize_ground_macros, sanitize_move_keys, sanitize_teleport_profiles, sanitize_whitelist, teleport_entry_matches_map, validate_binding_set
from .inject import InjectedClient, discover_dinput_vtables, probe_target_vtable
from .memory import CALIB_BLOCKED_VKS, CALIB_CONNECT_BACKOFF, CALIB_READ_BACKOFF, CALIB_STOP_DIST, CALIB_STUCK_COOLDOWN, CALIB_SWITCH_GRACE, CALIB_TICK, CALIB_TRAIL_GAP, CALIB_TRAIL_MAX_AGE, CALIB_TURN_PIVOT, CALIB_TURN_START, CALIB_TURN_STOP, CALIB_TURN_WALK_ON, FF14Memory, INVITE_CONFIRM_POLL, INVITE_CONFIRM_RETRIES, INVITE_CONFIRM_VK, INVITE_CONFIRM_WAIT, INVITE_RETRY_GAP, INVITE_SELECT_GAP, INVITE_SELECT_PRESSES, INVITE_SELECT_VK, INVITE_STABLE_READS, INVITE_STATUS_HOLD, INVITE_TICK, TELEPORT_CLOSE_WAIT, TELEPORT_CONFIRM_RETRIES, TELEPORT_CONFIRM_WAIT, TELEPORT_FAIL_COOLDOWN, TELEPORT_LAND_TIMEOUT, TELEPORT_MENU_TIMEOUT, TELEPORT_NAV_DOWN_VK, TELEPORT_NAV_GAP, TELEPORT_NAV_HOLD, TELEPORT_NAV_OK_VK, TELEPORT_NAV_RETRIES, TELEPORT_NAV_SETTLE, TELEPORT_OPEN_WAIT, TELEPORT_RETRY_GRACE, TELEPORT_SELECTION_TIMEOUT, TELEPORT_STABLE, TELEPORT_TICK, TELEPORT_FLAG_STALE, VK_LEFT, VK_RIGHT, VK_W, _wrap_pi, parse_select_yesno_prompt
from .telemetry import TeleportTelemetry
from .perception_observer import PerceptionObserver
from .memory import (CAMERA_ABORT_COOLDOWN, CAMERA_ALIGN_ROUNDS, CAMERA_ALIGN_TIMEOUT,
                     CAMERA_CONFIRM, CAMERA_DIST_ALIGN_RANGE, CAMERA_DIST_DEAD_RATIO,
                     CAMERA_DIST_CONFIRM, CAMERA_DIST_COOLDOWN, CAMERA_DIST_EPS,
                     CAMERA_DIST_MAX, CAMERA_DIST_MIN,
                     CAMERA_DIST_MIN_NOTCHES, CAMERA_DIST_QUIET, CAMERA_DIST_RATIO_OPEN,
                     CAMERA_DIST_RATIO_RESTRICTED, CAMERA_DIST_SETTLE, CAMERA_DIST_STEP,
                     CAMERA_DIST_TICK_MAX, CAMERA_DIST_TIMEOUT, CAMERA_DIST_WHEEL_GAIN,
                     CAMERA_DIST_GAIN_MIN, CAMERA_FAIL_COOLDOWN,
                     CAMERA_FAIL_GIVEUP, CAMERA_GAIN_H, CAMERA_GAIN_V,
                     CAMERA_GIVEUP_RETRY_DIST, CAMERA_GIVEUP_RETRY_VIEW,
                     CAMERA_HOLD_SEC, CAMERA_INIT_ROUNDS, CAMERA_INIT_SETTLE,
                     CAMERA_OK_COOLDOWN, CAMERA_PITCH_MAX, CAMERA_PITCH_MIN,
                     CAMERA_SERVO_DEAD, CAMERA_SERVO_MAX_PX, CAMERA_STEADY,
                     CAMERA_STEADY_EPS, CAMERA_STEP_MAX_RAD, CAMERA_TICK,
                     CAMERA_WHEEL_MAX_STEP)
from .memory import (ADDON_DUTY_MENU_NAMES, DUTY_ARM_SETTLE, DUTY_CONFIRM_RETRIES, DUTY_CONFIRM_WAIT,
                     DUTY_ENTER_VKS, DUTY_FOREGROUND_SETTLE, DUTY_LEAVE_NAV_VKS,
                     DUTY_LEAVE_VERIFY_WAIT, DUTY_MAIN_GONE_GRACE, DUTY_MAIN_GONE_LEAVE,
                     DUTY_MENU_OPEN_WAIT, DUTY_POLL, DUTY_RETRY_GAP, DUTY_STABLE_READS,
                     DUTY_STATUS_HOLD, DUTY_TICK)

# 房区同房屋判定：小号传送到部队房的默认落点站在地块外圈（HouseUnit=0xFF/plot=0，实测距大号门口约 10 码），
# 与主号在同一区且水平距离该值内视为已在同一房屋附近（覆盖主号在领地内移动），避免落地后反复触发传送。
HOUSING_SAME_HOUSE_DISTANCE = 35.0


def housing_calibration_gate(main_hs_status, main_housing, target_hs_status, target_housing):
    """房区自动校准准入：仅当主号与跟随者同住宅区、同小区且室内外状态一致时允许自动走位。
    返回 (allowed, reason)。避免旧版跨小区/跨室内外按坐标硬走卡地形或干扰房区自动传送。"""
    if main_hs_status != "ok" or target_hs_status != "ok":
        return False, "住宅区信息不可用"
    if not isinstance(main_housing, dict) or not isinstance(target_housing, dict):
        return False, "住宅区信息不可用"
    try:
        mt = int(main_housing.get("territory") or 0)
        tt = int(target_housing.get("territory") or 0)
        mw = int(main_housing.get("ward") or 0)
        tw = int(target_housing.get("ward") or 0)
    except Exception:
        return False, "住宅区信息异常"
    if not mt or mt != tt or not mw or mw != tw:
        return False, "不同住宅区/小区"
    if bool(main_housing.get("indoor")) != bool(target_housing.get("indoor")):
        return False, "室内外不同区域"
    return True, ""


def decide_party_invite(sender, target_name, main_name, alt_name):
    """自动同意队伍邀请规则：仅当接收角色与邀请发起者正好是本地绑定的主/小号两个角色时允许。
    返回 (allowed, reason)。"""
    sender = str(sender or "").strip()
    target = str(target_name or "").strip()
    main = sanitize_character_name(main_name)
    alt = sanitize_character_name(alt_name)
    if not main or not alt or main == alt:
        return False, "本地绑定主号/小号角色不完整"
    if target not in (main, alt):
        return False, "接收角色 %s 不是本地绑定角色" % (target or "未知")
    other = alt if target == main else main
    if not sender:
        return False, "无法读取邀请发起者"
    if sender != other:
        return False, "邀请发起者 %s 不是本地另一绑定角色 %s" % (sender, other)
    return True, "邀请发起者 %s 是本地另一绑定角色" % sender


def decide_teleport_invite(target_name, main_name, alt_name, member_names, local_only=False):
    """自动同意传送邀请规则：弹窗文本不含发起者，只能按队伍成员校验。
    宽松（默认）：本地另一绑定角色在队伍内即允许（队伍内任何成员的传送邀请都接受）；
    严格（local_only=True）：仅当队伍里只有本地两个绑定角色时允许。返回 (allowed, reason)。"""
    target = str(target_name or "").strip()
    main = sanitize_character_name(main_name)
    alt = sanitize_character_name(alt_name)
    if not main or not alt or main == alt:
        return False, "本地绑定主号/小号角色不完整"
    if target not in (main, alt):
        return False, "接收角色 %s 不是本地绑定角色" % (target or "未知")
    other = alt if target == main else main
    names = [str(n or "").strip() for n in (member_names or []) if str(n or "").strip()]
    if not names:
        return False, "接收角色 %s 当前不在队伍中" % target
    if target not in names:
        return False, "接收角色 %s 不在队伍成员列表中" % target
    if other not in names:
        return False, "本地另一绑定角色 %s 不在队伍内" % other
    if local_only:
        if len(names) != 2 or set(names) != {main, alt}:
            return False, "严格模式：队伍内还有其他成员（当前 %d 人）" % len(names)
        return True, "严格模式：队伍仅含本地两个绑定角色"
    return True, "本地另一绑定角色 %s 在队伍内" % other


def snapshot_block_reason(snap, label):
    """角色快照是否处于不可自动操作的忙状态：空串=可操作；读不到一律按忙处理（fail-closed）。"""
    if not isinstance(snap, dict) or not snap.get("ok"):
        return "%s 状态无法读取（安全不按）" % label
    if not snap.get("loaded"):
        return "%s 正在读图/地图未就绪" % label
    if snap.get("dead") is None or snap.get("in_combat") is None:
        return "%s 生死/战斗状态无法读取（安全不按）" % label
    if snap.get("dead"):
        return "%s 已死亡" % label
    if snap.get("in_combat"):
        return "%s 正在战斗中" % label
    return ""


def duty_zone_armed(main_snap, alt_snap):
    """自动退本布防判定：两个绑定角色都在同一受限区域（副本内），状态可读且非死亡/战斗。

    过图瞬间队伍信息会读成“无”，所以这里只用地图/加载状态，队伍校验由调用方在布防时单独做一次。
    返回 (armed, territory, reason)。
    """
    for snap, label in ((main_snap, "主号"), (alt_snap, "小号")):
        if not isinstance(snap, dict) or not snap.get("ok"):
            return False, 0, "%s状态无法读取（安全不动）" % label
        if not snap.get("loaded"):
            return False, 0, "%s正在读图/地图未就绪" % label
        if snap.get("dead") is None or snap.get("in_combat") is None:
            return False, 0, "%s生死/战斗状态无法读取（安全不动）" % label
        if snap.get("dead"):
            return False, 0, "%s已死亡" % label
        if snap.get("in_combat"):
            return False, 0, "%s正在战斗中" % label
    try:
        main_terr = int(main_snap.get("territory") or 0)
        alt_terr = int(alt_snap.get("territory") or 0)
    except (TypeError, ValueError):
        return False, 0, "地图 ID 异常"
    if not main_terr or main_terr != alt_terr:
        return False, 0, "两个角色不在同一地图"
    if not is_duty_territory(main_terr):
        return False, 0, "当前不在副本内（开放地图/住宅区）"
    return True, main_terr, ""


# Raw Input 队列软上限：满后丢弃最新事件（F19 诊断点，改语义前先看 raw_dropped）
RAW_QUEUE_LIMIT = 4000

# 状态日志只把关键状态并入主日志（待命/暂停/不可用/冷却）；成功/失败与“跳过”已有专门日志，
# 进度类（正在…/确认中…）不写，避免每 tick 刷屏或重复。
_STATUS_LOG_KEYWORDS = ("待命", "暂停", "不可用", "冷却")


def _should_log_status(text):
    return bool(text) and any(key in text for key in _STATUS_LOG_KEYWORDS)


# -------------------- 同步引擎 --------------------
class SyncEngine:
    """负责全局键盘/鼠标监听、后台消息转发与 DirectInput 原生鼠标同步。"""

    def __init__(self, events):
        self.events = events  # 发往界面线程的事件队列
        self.lock = threading.RLock()
        self.targets = []  # 已勾选的 FF14 窗口句柄列表
        self.enabled = False
        self.verbose = False

        # 鼠标侧键同步
        self.sync_side = True
        self._sent_side = {}  # 已转发给各目标且尚未抬起的侧键：hwnd -> set(1/2)

        # 鼠标视角/滚轮原生同步（外部 Raw Input 捕获前台鼠标 -> 注入后台 GetDeviceData 喂事件）
        self.sync_mouse = True
        self._clients = {}  # hwnd -> InjectedClient（读写统一受 _clients_lock 保护）
        self._clients_lock = threading.RLock()
        # 鼠标同步诊断（只读统计，用于排查“注入成功但不跟随”；不参与任何判断）
        self._diag = {"raw_events": 0, "motion_events": 0, "fed_events": 0,
                      "feed_pids": [], "feed_at": 0.0, "raw_dropped": 0}
        self._fg_rbutton_down = False
        self._raw_rbutton_down = False  # Raw Input 捕获的物理右键状态（看门狗豁免用，不依赖 GetAsyncKeyState）
        self._inject_fail_until = {}
        self._inject_delay_until = {}
        # F21：DirectInput vtable 发现失败会让原生鼠标同步整体不可用，按全局状态聚合，不按窗口刷屏
        self._dinput_state = "unknown"   # unknown（还没试过）/ ok / error（偶发失败）/ unavailable（持续失败）
        self._dinput_fails = 0
        self._dinput_last_error = ""
        self._dinput_retry_at = 0.0
        self._dinput_retry_delay = 15.0
        self._dinput_unavailable_after = 3
        # 残留注入自检（F24）：目标进程留着上一位死进程的补丁时按 PID 冷却跳过，避免反复失败刷日志
        self._leftover_until = {}
        self._leftover_warned = set()
        self._raw_events = collections.deque(maxlen=4096)
        self._raw_drop_log_at = 0.0  # F19：队列满丢弃提示的节流时间
        # F20：键盘 LL 回调耗时统计（只读诊断，不参与任何按键判断）
        self._hook_timing = {"calls": 0, "total": 0.0, "max": 0.0,
                             "over_5ms": 0, "over_20ms": 0}
        self._raw_thread = None
        self._raw_hwnd = None
        self._raw_wp = None
        self._raw_ready = threading.Event()
        self._last_fg = None
        self._fg_changed_at = 0.0
        self._raw_move_px = 0  # Raw Input 累计绝对位移量（看门狗诊断用）
        self._raw_dx = 0       # Raw Input 累计水平净位移（区分方向性移动与来回抖动）
        self._raw_dy = 0       # Raw Input 累计垂直净位移
        self._watchdog_thread = None

        self._last_down = {}  # 物理键盘当前按住的键：vk -> (scan, ext, sys_key)
        self._sent_down = {}  # 已转发给各目标且尚未抬起的键：hwnd -> {vk: (scan, ext, sys_key)}
        # 自定义同步开关快捷键（默认 F9）
        self.hotkey_mods = 0
        self.hotkey_vk = VK_F9
        self._hotkey_down = False
        # 跟随模式：快捷键（默认空置，兜底功能）与小号预设宏键（默认 F12）
        self.follow_hotkey_mods = 0
        self.follow_hotkey_vk = 0
        # 自动过图：快捷键（默认 F10，开关跨图自动传送）
        self.teleport_toggle_hotkey_mods = 0
        self.teleport_toggle_hotkey_vk = VK_F10
        self._teleport_toggle_down = False
        self.park_hotkey_mods = 0
        self.park_hotkey_vk = VK_G
        self._park_down = False
        self.parked = set()  # 定点留守：被冻结的跟随窗口
        self._park_main_hwnd = None
        self.follow_macro_mods = 0
        self.follow_macro_vk = VK_F12
        self.follow_whitelist = []  # 跟随模式下仍转发给后台的白名单 [(mods, vk)]（空格单键固定放行）
        self.move_keys = list(DEFAULT_MOVE_KEYS)  # 跟随模式下不触发自动切回的移动键（默认 W/S/A/D）
        self.auto_resume = True  # 跟随模式下检测到非白名单非移动键的键盘按下时自动切回完全映射
        self.follow_mode = False
        self._follow_down = False
        self.ground_macros = []  # 场地技能宏槽位（最多 8 个，见 sanitize_ground_macros）
        self._ground_swallowed = set()  # 被拦截吞掉按下的键 vk（抬起时对应吞掉，避免主号卡键）
        self._ground_warned = set()  # 已提示过的场地宏槽位号（失败首次提示，避免刷屏）
        self._last_ffxiv_fg = None  # 最近一次处于前台的 FF14 窗口句柄（界面手动触发时识别主号）
        self._capture_target = None
        self._capture_up_vk = None
        self._held_mods = set()
        self._was_active = False

        # 自动校准（只读坐标 + 短暂接管跟随者走位）
        self.calib_enabled = True
        self.calib_strategy = "hybrid"
        self.calib_deviation = CALIB_DEFAULT_DEVIATION
        self.calib_status = ""
        self.calibrating = set()  # 正在被自动校准接管的窗口（仅暂停向这些窗口镜像移动/转向键）
        self.calibrator = None
        # 镜头/相机距离校准（内置默认开启；向后台跟随窗口补发相对鼠标与滚轮）
        self.calib_camera_enabled = True
        self.calib_camera_thresholds = {
            "yaw_trigger": 15.0, "yaw_dead": 5.0,
            "pitch_trigger": 20.0, "pitch_dead": 7.0,
            "dist_trigger": 35.0, "dist_dead": 12.0,
        }
        self.calib_camera_status = ""
        self.camera_calibrator = None
        self._camera_hold = set()  # 正被镜头校准临时按住右键的窗口
        # 跨图自动传送：对正在传送的跟随者暂停键鼠转发与校准，传送完成/失败后恢复
        self.auto_teleport_enabled = False
        self.teleport_mods = 0
        self.teleport_vk = 0
        self.teleport_profiles = {}
        self.teleport_main_name = ""
        self.teleport_alt_name = ""
        self.teleport_bidirectional = False
        self._teleport_hold = set()
        # 自动流程的后台光标固定：hwnd -> 持有者集合（teleport / invite / duty_confirm / leave_duty）。
        # 用集合做引用计数，多个流程同时锁同一窗口时不会被彼此提前解除；前台窗口绝不固定。
        self._cursor_guards = {}
        self.auto_teleporter = None
        self.teleport_status = ""
        # 自动同意邀请（SelectYesno 弹窗；默认开启，传送邀请默认宽松版）
        self.auto_accept_party_invite = True
        self.auto_accept_teleport_invite = True
        self.auto_accept_teleport_local_only = False
        self.invite_accepter = None
        self.invite_status = ""
        # 自动确认进入副本 / 自动退本（AutoDutyHelper；默认关闭）
        self.duty_helper = None
        self.enter_duty_status = ""
        self.leave_duty_status = ""
        # 自动应答统一延迟（同意邀请 / 确认进入副本 / 自动退本共用）
        self.auto_confirm_enter_duty = False
        self.auto_leave_duty = False
        self.leave_duty_menu_mods = 0
        self.leave_duty_menu_vk = 0x55  # 默认 U：游戏默认的任务搜索器/任务菜单键（可在配置里改）
        self.auto_action_delay_mode = "immediate"
        self.auto_action_delay_seconds = 3
        self._auto_delay_epoch = 0  # 延迟模式/秒数每次变化 +1，各流程据此取消未执行的等待
        # 只读感知后台观测（默认关；只读采样写诊断日志，不参与任何同步/自动判断）
        self.perception_enabled = False
        self.perception_observer = None

        self._running = False
        self._hook_thread = None
        self._hook_tid = None
        self._hook_leak = False  # 停止超时后钩子线程仍未退出（F12 诊断，不参与行为）
        self._hhook = None
        self._hook_callback = None
        self._mouse_thread = None
        self._mouse_tid = None
        self._mouse_hhook = None
        self._mouse_callback = None
        self._sync_thread = None
        self._last_status_time = 0.0
        self._post_fail_count = 0
        self._post_fail_last = {}
        self.ui_hwnd = 0  # 主程序窗口句柄（光标锁定应急恢复时用于强制切换前台）
        self.watchdog_stats = {
            "last_kind": "", "last_at": 0.0, "last_recovery_at": 0.0,
            "auto_stopped_count": 0, "last_recovery": "",
        }

    # ---------- 生命周期 ----------
    def start(self):
        self._running = True
        if winmm is not None:
            try:
                winmm.timeBeginPeriod(1)  # 提高 sleep 精度，降低鼠标转发延迟
            except Exception:
                pass
        self.calibrator = AutoCalibrator(self)
        self.calibrator.start()
        self.camera_calibrator = CameraCalibrator(self)
        self.camera_calibrator.start()
        self.auto_teleporter = AutoTeleporter(self)
        self.auto_teleporter.start()
        self.invite_accepter = AutoInviteAccepter(self)
        self.invite_accepter.start()
        self.duty_helper = AutoDutyHelper(self)
        self.duty_helper.start()
        self.perception_observer = PerceptionObserver(self)
        self.perception_observer.start()
        self._start_raw_listener()
        self._sync_thread = threading.Thread(target=self._sync_worker_loop, name="keysync-mouse-sync", daemon=True)
        self._sync_thread.start()
        self._watchdog_thread = threading.Thread(target=self._watchdog_loop, name="keysync-watchdog", daemon=True)
        self._watchdog_thread.start()
        diag_log("==== 启动 %s %s ====" % (APP_NAME, APP_VERSION))
        self._hook_thread = threading.Thread(target=self._hook_thread_main, name="keysync-hook", daemon=True)
        self._hook_thread.start()
        if self.sync_side:
            self._start_mouse_hook()

    def stop(self):
        self._running = False
        if self.camera_calibrator is not None:
            self.camera_calibrator.stop()
            self.camera_calibrator = None
        with self.lock:
            self._camera_hold.clear()
        # F14：退出 / 异常兜底路径（atexit、excepthook）不经界面取消，这里显式结束录制态，
        # 否则残留 _capture_target 会让钩子继续按“录制中”吞键，也违反“录制进出同一出口”。
        with self.lock:
            self._capture_target = None
            self._capture_up_vk = None
        if self.invite_accepter is not None:
            self.invite_accepter.stop()
            self.invite_accepter = None
        if self.duty_helper is not None:
            self.duty_helper.stop()
            self.duty_helper = None
        if self.perception_observer is not None:
            self.perception_observer.stop()
            self.perception_observer = None
        if self.auto_teleporter is not None:
            self.auto_teleporter.stop()
            self.auto_teleporter = None
        with self.lock:
            self._teleport_hold.clear()
        self._clear_all_cursor_pins()
        if self.calibrator is not None:
            self.calibrator.stop()
            self.calibrator = None
        self.set_enabled(False)
        self._stop_raw_listener()
        self._stop_mouse_hook()
        tid = self._hook_tid
        th = self._hook_thread
        if tid and th:
            for _ in range(10):
                if not th.is_alive():
                    break
                user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
                th.join(0.1)
        if th is not None and th.is_alive():
            # 键盘钩子线程没按时退出：保留 tid/线程引用，让下次 stop() 或重新 start 前还能再等一次，
            # 不强行从别的线程 UnhookWindowsHookEx（跨线程摘钩容易留下悬挂回调）。
            self._hook_leak = True
            diag_log("键盘钩子线程未在超时内退出（tid=%s）" % tid)
            self.log("键盘钩子线程未按时退出，已保留稍后重试")
        else:
            self._hook_thread = None
            self._hook_tid = None
        if self._sync_thread:
            self._sync_thread.join(2.0)
            self._sync_thread = None
        if self._watchdog_thread:
            self._watchdog_thread.join(1.0)
            self._watchdog_thread = None
        release_cursor_clip()
        diag_log("==== 停止 ====")
        if winmm is not None:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass

    def set_follow_whitelist(self, vks):
        with self.lock:
            self.follow_whitelist = sanitize_whitelist(vks)

    def set_move_keys(self, vks):
        with self.lock:
            self.move_keys = sanitize_move_keys(vks)

    def set_auto_resume(self, enabled):
        enabled = bool(enabled)
        with self.lock:
            if self.auto_resume == enabled:
                return
            self.auto_resume = enabled
        self.log("跟随中按技能等按键自动切回同步已%s" % ("开启" if enabled else "关闭"))

    def set_calib(self, enabled, strategy, deviation):
        """自动校准配置（界面线程调用）。"""
        with self.lock:
            self.calib_enabled = bool(enabled)
            self.calib_strategy = normalize_calib_strategy(strategy)
            self.calib_deviation = sanitize_calib_deviation(deviation)

    def set_calib_camera(self, enabled, thresholds):
        """镜头/相机距离校准配置（界面线程调用）：开关 + 六个阈值（度/百分比）。"""
        with self.lock:
            was = self.calib_camera_enabled
            self.calib_camera_enabled = bool(enabled)
            if isinstance(thresholds, dict):
                t = dict(self.calib_camera_thresholds)
                for key in t:
                    try:
                        val = float(thresholds.get(key, t[key]))
                    except (TypeError, ValueError):
                        continue
                    if val > 0:
                        t[key] = val
                self.calib_camera_thresholds = t
            cal = self.camera_calibrator
        if cal is not None and (not enabled or not was):
            try:
                cal.reset_state("镜头校准已关闭" if not enabled else "")
            except Exception:
                pass

    def set_auto_teleport(self, enabled, mods, vk, profiles, main_name="", alt_name="", bidirectional=False):
        """跨图自动传送配置（界面线程调用）。profiles 为按角色名保存的配置字典；关闭/重新开启会立即重置冷却与进行中的传送。"""
        enabled = bool(enabled)
        with self.lock:
            was_enabled = self.auto_teleport_enabled
            self.auto_teleport_enabled = enabled
            self.teleport_mods = int(mods) & 7
            self.teleport_vk = int(vk)
            self.teleport_profiles = sanitize_teleport_profiles(profiles)
            self.teleport_main_name = sanitize_character_name(main_name)
            self.teleport_alt_name = sanitize_character_name(alt_name)
            self.teleport_bidirectional = bool(bidirectional)
            at = self.auto_teleporter
        if at is not None and (not enabled or not was_enabled):
            try:
                at.reset_state("自动传送已关闭" if not enabled else "")
            except Exception:
                pass

    def set_auto_accept(self, party_enabled, teleport_enabled, teleport_local_only=False):
        """自动同意邀请配置（界面线程调用）：队伍邀请 / 传送邀请主开关 + 传送邀请严格模式开关。"""
        with self.lock:
            self.auto_accept_party_invite = bool(party_enabled)
            self.auto_accept_teleport_invite = bool(teleport_enabled)
            self.auto_accept_teleport_local_only = bool(teleport_local_only)

    def set_auto_actions(self, confirm_enter_duty, leave_duty, delay_mode, delay_seconds):
        """自动确认进入副本 / 自动退本 / 统一延迟配置（界面线程调用）。
        延迟模式或秒数变化时 +1 版本号，各自动流程据此取消尚未执行的等待（不影响已发出的按键）。"""
        mode = sanitize_auto_delay_mode(delay_mode)
        seconds = sanitize_auto_delay_seconds(delay_seconds)
        with self.lock:
            self.auto_confirm_enter_duty = bool(confirm_enter_duty)
            self.auto_leave_duty = bool(leave_duty)
            if mode != self.auto_action_delay_mode or seconds != self.auto_action_delay_seconds:
                self._auto_delay_epoch += 1
            self.auto_action_delay_mode = mode
            self.auto_action_delay_seconds = seconds

    def set_perception(self, enabled):
        """只读感知后台观测开关（界面线程调用）；关闭时观测线程只睡不读，不触碰任何同步状态。"""
        with self.lock:
            self.perception_enabled = bool(enabled)

    def set_leave_duty_key(self, mods, vk):
        """自动退本的任务菜单键（界面线程调用）；vk=0 表示未设置，退本会跳过并在状态行提示。"""
        try:
            mods = int(mods) & 7
            vk = int(vk)
        except (TypeError, ValueError):
            mods, vk = 0, 0x55
        if vk < 0 or vk > 0xFF:
            mods, vk = 0, 0x55
        with self.lock:
            self.leave_duty_menu_mods = mods if vk else 0
            self.leave_duty_menu_vk = vk

    def auto_delay_for_action(self):
        """当前配置下，一次新的自动应答事件需要等待的秒数（立即=0）。"""
        with self.lock:
            mode = self.auto_action_delay_mode
            seconds = self.auto_action_delay_seconds
        return auto_delay_seconds_for(mode, seconds)

    def begin_teleport_hold(self, hwnd):
        """自动传送开始：只隔离目标窗口 hwnd 的同步输入（键鼠/侧键/视角/校准），其他跟随窗口照常同步；
        传送期间只有自动传送线程向目标窗口代发菜单/导航/确认键，end_teleport_hold 后恢复映射。"""
        with self.lock:
            if not user32.IsWindow(hwnd):
                return False
            self._teleport_hold.add(hwnd)
            self.calibrating.discard(hwnd)
        # 立即让校准器释放目标窗口自行发送的移动/转向键，避免传送导航被后台走位打断
        cal = self.calibrator
        if cal is not None:
            try:
                cal.disengage_window(hwnd, "自动传送中")
            except Exception:
                pass
        # 隔离期间固定该窗口进程读到的系统光标：主号移动鼠标时小号的传送列表高亮不再被抢走
        self.begin_cursor_guard(hwnd, "teleport")
        self._release_target(hwnd, "自动传送隔离目标窗口")
        return True

    def end_teleport_hold(self, hwnd):
        with self.lock:
            was_held = hwnd in self._teleport_hold
            self._teleport_hold.discard(hwnd)
        if was_held:
            self.end_cursor_guard(hwnd, "teleport")
            release_cursor_clip()  # 清理传送期间可能残留的系统光标裁剪
            self.log("自动传送：已释放目标窗口隔离，恢复同步")

    # ---------- 自动流程的后台光标固定（邀请/副本确认/退本/传送共用） ----------
    def begin_cursor_guard(self, hwnd, owner):
        """开始向某窗口发送选择/确认键前调用：只固定“后台目标窗口”进程读到的光标。

        前台窗口不固定（真人在操作）；同一窗口多个流程用 owner 分别持有，互不提前解除。
        返回当前是否真正固定（窗口无效或在后台未注入时可能暂不固定，注入完成后自动补设）。
        """
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        with self.lock:
            owners = self._cursor_guards.get(hwnd)
            if owners is None:
                owners = set()
                self._cursor_guards[hwnd] = owners
            owners.add(owner)
        return self._sync_cursor_guard(hwnd)

    def end_cursor_guard(self, hwnd, owner):
        """流程结束调用（成功/失败/取消/停止都要走）：释放本流程的持有，全部释放后才解除固定。"""
        with self.lock:
            owners = self._cursor_guards.get(hwnd)
            if owners is not None:
                owners.discard(owner)
                if not owners:
                    self._cursor_guards.pop(hwnd, None)
            still_guarded = hwnd in self._cursor_guards
        if not still_guarded:
            self._set_client_cursor_pin(hwnd, False)
        return still_guarded

    def cursor_guard_active(self, hwnd):
        with self.lock:
            return hwnd in self._cursor_guards

    def _drop_cursor_guards(self, hwnds, reason=""):
        """窗口被取消勾选/关闭时清掉它的全部持有并解除固定，避免残留固定标志。"""
        for h in list(hwnds or ()):
            with self.lock:
                self._cursor_guards.pop(h, None)
            self._set_client_cursor_pin(h, False)

    def _foreground_window(self):
        """读取当前前台窗口；取不到时返回 None（按“不确定”处理，绝不当成后台去固定）。"""
        fn = getattr(user32, "GetForegroundWindow", None)
        if fn is None:
            return None
        try:
            return fn()
        except Exception:
            return None

    def _sync_cursor_guard(self, hwnd, fg=None):
        """按“是否有流程持有 + 是否前台”决定该窗口的光标固定状态；注入完成时也复用它补设。"""
        guarded = self.cursor_guard_active(hwnd)
        if fg is None:
            fg = self._foreground_window()
        # 前台未知时不固定：宁可少锁一次，也不能把真人正在操作的窗口锁住
        pin = bool(guarded and fg is not None and user32.IsWindow(hwnd) and hwnd != fg)
        self._set_client_cursor_pin(hwnd, pin)
        return pin

    def _sync_all_cursor_guards(self, fg=None):
        """鼠标同步线程每 tick 调用：窗口在等待/发送期间变成前台时立即解除固定，回到后台再恢复。"""
        with self.lock:
            targets = list(self._cursor_guards.keys())
        if not targets:
            return
        if fg is None:
            fg = self._foreground_window()
        for h in targets:
            self._sync_cursor_guard(h, fg)

    def _set_client_cursor_pin(self, hwnd, enabled):
        """给已注入的后台客户端设置/解除光标固定；客户端尚未注入时跳过（注入后会按隔离状态补设）。"""
        with self._clients_lock:
            client = self._clients.get(hwnd)
        if client is not None:
            try:
                client.set_cursor_pin(enabled)
            except Exception:
                pass

    def _clear_all_cursor_pins(self):
        guards = getattr(self, "_cursor_guards", None)
        if guards is not None:
            with self.lock:
                guards.clear()
        lock = getattr(self, "_clients_lock", None)
        clients_map = getattr(self, "_clients", None)
        if lock is None or not clients_map:
            return
        with lock:
            clients = list(clients_map.values())
        for client in clients:
            try:
                client.set_cursor_pin(False)
            except Exception:
                pass

    def is_teleport_held(self, hwnd):
        with self.lock:
            return hwnd in self._teleport_hold

    def begin_calibration(self, hwnd):
        """校准线程接管某个跟随者：只释放与走位冲突的移动/转向键，其余按键继续镜像。"""
        to_release = {}
        with self.lock:
            keys = self._sent_down.get(hwnd)
            if keys:
                for vk in list(keys.keys()):
                    if vk in CALIB_BLOCKED_VKS:
                        to_release[vk] = keys.pop(vk)
                if not keys:
                    self._sent_down.pop(hwnd, None)
            self.calibrating.add(hwnd)
        if to_release:
            items = [(hwnd, vk, s, e, sy, True) for vk, (s, e, sy) in to_release.items()]
            self._report_post_failures(self._dispatch_post(items), "校准接管释放走位键")
            self.log("自动校准接管走位：已释放窗口 PID %d 的 %d 个移动键" % (
                window_pid(hwnd), len(items)))

    def end_calibration(self, hwnd):
        """归还控制：恢复镜像，并补发当前仍按住的键，避免主号按键丢失。"""
        with self.lock:
            self.calibrating.discard(hwnd)
            enabled = self.enabled
            in_targets = hwnd in self.targets
            follow = self.follow_mode
            held = bool(self._last_down)
        # 仅当同步仍有效且该窗口仍为后台目标时补发，避免停止同步/取消勾选/切成主号后误发按键
        if enabled and not follow and in_targets and held and user32.GetForegroundWindow() != hwnd:
            try:
                self._replay_held_keys([hwnd])
            except Exception:
                pass

    def set_ground_macros(self, values):
        with self.lock:
            self.ground_macros = sanitize_ground_macros(values)
            self._ground_swallowed.clear()
            self._ground_warned.clear()

    def set_hotkeys(self, hotkey_mods, hotkey_vk, follow_mods, follow_vk, macro_mods, macro_vk,
                    park_mods=0, park_vk=VK_G,
                    teleport_toggle_mods=0, teleport_toggle_vk=VK_F10):
        bindings = {
            "toggle": (hotkey_mods, hotkey_vk),
            "follow": (follow_mods, follow_vk),
            "park": (park_mods, park_vk),
            "macro": (macro_mods, macro_vk),
            "teleport_toggle": (teleport_toggle_mods, teleport_toggle_vk),
        }
        with self.lock:
            bindings["teleport"] = (self.teleport_mods, self.teleport_vk)
            self._warn_binding_conflicts(validate_binding_set(
                bindings, self.move_keys, self.follow_whitelist, self.ground_macros))
        with self.lock:
            self.hotkey_mods = hotkey_mods & 7
            self.hotkey_vk = hotkey_vk
            self.follow_hotkey_mods = follow_mods & 7
            self.follow_hotkey_vk = follow_vk
            self.teleport_toggle_hotkey_mods = teleport_toggle_mods & 7
            self.teleport_toggle_hotkey_vk = teleport_toggle_vk
            self.park_hotkey_mods = park_mods & 7
            self.park_hotkey_vk = park_vk
            self.follow_macro_mods = macro_mods & 7
            self.follow_macro_vk = macro_vk
            self._hotkey_down = False
            self._follow_down = False
            self._teleport_toggle_down = False
            self._park_down = False
            self._capture_target = None
            self._capture_up_vk = None

    def _warn_binding_conflicts(self, issues):
        """键位 setter 的校验提示：与配置加载、键位面板共用同一套判定与文案。"""
        if not issues:
            return
        seen = set()
        for issue in issues:
            msg = "键位设置校验：%s" % describe_binding_issue(issue)
            if msg in seen:
                continue
            seen.add(msg)
            self.log(msg)

    def begin_hotkey_capture(self, target="toggle"):
        # 进入录制前对称清理：仍在转发的按键先补抬起，再清按键/吞键状态，
        # 否则录制期间松开的按键被吞掉，游戏里会留下“幽灵按住”。
        self._reset_capture_state("进入快捷键录制")
        with self.lock:
            self._capture_target = target
            self._capture_up_vk = None
            self._hotkey_down = False
            self._follow_down = False
            self._park_down = False
            self._teleport_toggle_down = False
            self._held_mods.clear()

    def cancel_hotkey_capture(self):
        self._reset_capture_state("退出快捷键录制")
        with self.lock:
            self._capture_target = None
            self._capture_up_vk = None

    def _reset_capture_state(self, reason):
        """录制态进/出共用的幂等清理：抬起残留按键并重置按键状态。"""
        self._release_all(reason)
        with self.lock:
            self._last_down.clear()
            self._ground_swallowed.clear()
            self._hotkey_down = False
            self._follow_down = False
            self._park_down = False
            self._teleport_toggle_down = False

    def _current_mods(self):
        mods = 0
        for vk in self._held_mods:
            mods |= hotkey_mod_bit(vk)
        return mods

    def _post_key_combo(self, hwnd, mods, vk, slow=False):
        """向指定后台窗口投递一次按键组合（用于跟随宏/场地宏/传送菜单键）；slow=True 用于自动传送菜单键，避免后台低帧率吞键。"""
        if not user32.IsWindow(hwnd):
            return False
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        ext = vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x90, 0x2C, 0x91)
        sys_main = bool(mods & HOTKEY_MOD_ALT)
        mod_down = 0.05 if slow else 0.02
        key_hold = 0.08 if slow else 0.03
        key_gap = 0.04 if slow else 0.02
        mod_up = 0.03 if slow else 0.02
        mod_list = []
        if mods & HOTKEY_MOD_CTRL:
            mod_list.append((0x11, 0x1D, False, False))
        if mods & HOTKEY_MOD_ALT:
            mod_list.append((0x12, 0x38, False, True))
        if mods & HOTKEY_MOD_SHIFT:
            mod_list.append((0x10, 0x2A, False, False))
        try:
            for mv, ms, me, msy in mod_list:
                post_key_message(hwnd, mv, ms, me, msy, False)
                time.sleep(mod_down)
            post_key_message(hwnd, vk, scan, ext, sys_main, False)
            time.sleep(key_hold)
            post_key_message(hwnd, vk, scan, ext, sys_main, True)
            time.sleep(key_gap)
            for mv, ms, me, msy in reversed(mod_list):
                post_key_message(hwnd, mv, ms, me, msy, True)
                time.sleep(mod_up)
            return True
        except Exception:
            return False

    def _send_follow_macro(self, followers, mods, vk):
        txt = format_hotkey(mods, vk)
        for h in followers:
            if not user32.IsWindow(h):
                continue
            pid = window_pid(h)
            ok = self._post_key_combo(h, mods, vk)
            if ok:
                self.log("跟随模式：已向后台窗口 PID %d 发送跟随宏键（%s）" % (pid, txt))
            else:
                self.log("跟随模式：向后台窗口 PID %d 发送跟随宏键失败" % pid)
            time.sleep(0.03)

    def toggle_follow_mode(self):
        self.set_follow_mode(not self.follow_mode)

    def set_follow_mode(self, on):
        followers = []
        with self.lock:
            was_parked = False
            if on:
                if not self.enabled:
                    hk_tip = format_hotkey(self.hotkey_mods, self.hotkey_vk) if self.hotkey_vk else "主按钮"
                    self.log("提示：请先开启同步（%s），再使用跟随模式" % hk_tip)
                    return
                if self.follow_mode:
                    return
                targets = list(self.targets)
                fg = user32.GetForegroundWindow()
                if fg not in targets:
                    self.log("跟随模式：请先点击主号所在的 FF14 窗口，再按 %s" % format_hotkey(
                        self.follow_hotkey_mods, self.follow_hotkey_vk))
                    return
                followers = [h for h in targets if h != fg and user32.IsWindow(h)]
                if not followers:
                    self.log("跟随模式：没有勾选其他可作为跟随者的 FF14 窗口")
                    return
                was_parked = bool(self.parked)
                self.parked.clear()
                self._park_main_hwnd = None
                self.follow_mode = True
                macro_mods, macro_vk = self.follow_macro_mods, self.follow_macro_vk
            else:
                if not self.follow_mode:
                    return
                self.follow_mode = False
        if on:
            self._release_all("进入跟随模式")
            self._release_side_buttons(None, "进入跟随模式")
            if was_parked:
                self.events.put(("park_mode", False))
            self.events.put(("follow_mode", True))
            self.log("跟随模式已开启：已暂停键盘与侧键转发，鼠标视角/滚轮继续同步；向后台发送跟随宏键 %s；再按 %s 退出并恢复完整同步" % (
                format_hotkey(macro_mods, macro_vk),
                format_hotkey(self.follow_hotkey_mods, self.follow_hotkey_vk) if self.follow_hotkey_vk else "主按钮"))
            threading.Thread(target=self._send_follow_macro, args=(followers, macro_mods, macro_vk),
                             name="keysync-follow-macro", daemon=True).start()
        else:
            self.events.put(("follow_mode", False))
            self.log("跟随模式已关闭：恢复键盘/侧键同步（小号会在下次移动/操作时停止跟随）")

    def toggle_park(self):
        self.set_park(not bool(self.parked))

    def set_park(self, on):
        """定点留守：只冻结所有非前台跟随窗口的移动键/方向键转发；技能、跳跃、修饰键、侧键、鼠标视角/滚轮与场地宏照常同步。
        自动校准与自动传送仍暂停、跟随模式退出，主号照常操作。"""
        with self.lock:
            if on:
                if not self.enabled:
                    self.log("提示：请先开启同步（%s），再使用定点留守" % (
                        format_hotkey(self.hotkey_mods, self.hotkey_vk) if self.hotkey_vk else "主按钮"))
                    return
                targets = [h for h in self.targets if user32.IsWindow(h)]
                fg = user32.GetForegroundWindow()
                if fg not in targets:
                    self.log("定点留守：请先点击主号所在的 FF14 窗口，再按 %s" % (
                        format_hotkey(self.park_hotkey_mods, self.park_hotkey_vk) if self.park_hotkey_vk else "定点留守键"))
                    return
                followers = [h for h in targets if h != fg]
                if not followers:
                    self.log("定点留守：没有勾选其他可作为跟随者的 FF14 窗口")
                    return
                was_follow = self.follow_mode
                if was_follow:
                    self.follow_mode = False
                self.parked.clear()
                self.parked.update(followers)
                self._park_main_hwnd = fg
                self.calibrating.difference_update(followers)
                self._fg_rbutton_down = False
                self._raw_events.clear()
                count = len(followers)
            else:
                if not self.parked:
                    return
                was_follow = False
                count = len(self.parked)
                self.parked.clear()
                self._park_main_hwnd = None
                self._fg_rbutton_down = False
                self._raw_events.clear()
        if on:
            at = self.auto_teleporter
            if at is not None:
                try:
                    at.cancel_current("进入定点留守")
                except Exception:
                    pass
            if was_follow:
                self.events.put(("follow_mode", False))
            self._release_all("进入定点留守")
            self._release_side_buttons(None, "进入定点留守")
            release_cursor_clip()
            self.events.put(("park_mode", True))
            self.log("定点留守已开启：已冻结 %d 个跟随窗口的移动键/方向键（技能、跳跃、侧键、鼠标视角/滚轮与场地宏照常同步），自动校准与自动传送暂停；主号照常操作，再按 %s 恢复完整移动同步" % (
                count,
                format_hotkey(self.park_hotkey_mods, self.park_hotkey_vk) if self.park_hotkey_vk else "定点留守键"))
        else:
            self.events.put(("park_mode", False))
            self.log("定点留守已关闭：已恢复全部跟随窗口的完整移动同步与自动校准")

    def trigger_follow_macro(self):
        """手动向当前跟随者重新发送一次跟随宏键（供主界面次级按钮调用）。"""
        with self.lock:
            enabled = self.enabled
            targets = list(self.targets)
            fg = user32.GetForegroundWindow()
            macro_mods, macro_vk = self.follow_macro_mods, self.follow_macro_vk
        if not enabled:
            self.log("提示：请先开启同步，再重发跟随宏")
            return
        if fg not in targets:
            self.log("提示：请先点击主号所在的 FF14 窗口，再重发跟随宏")
            return
        followers = [h for h in targets if h != fg and user32.IsWindow(h)]
        if not followers:
            self.log("提示：没有其他已勾选的 FF14 窗口可接收跟随宏")
            return
        self.log("已手动重发跟随宏：向 %d 个后台窗口发送 %s" % (
            len(followers), format_binding(macro_mods, macro_vk)))
        threading.Thread(target=self._send_follow_macro, args=(followers, macro_mods, macro_vk),
                         name="keysync-follow-macro-manual", daemon=True).start()

    def _send_ground_macro(self, followers, slot, idx):
        """向后台窗口逐个发送场地技能宏键（按下+抬起，供手动触发/测试）。"""
        name = slot.get("label") or "未命名"
        key_txt = format_binding(slot.get("mods", 0), slot.get("vk", 0))
        macro_txt = build_ground_macro_text(slot)
        for h in followers:
            if not user32.IsWindow(h):
                continue
            pid = window_pid(h)
            ok = self._post_key_combo(h, slot.get("mods", 0), slot.get("vk", 0))
            if ok:
                self.log("场地技能宏[槽位 %d %s]：已向后台窗口 PID %d 发送 %s（%s）" % (
                    idx + 1, name, pid, key_txt, macro_txt))
            else:
                self.log("场地技能宏[槽位 %d %s]：向后台窗口 PID %d 发送失败" % (idx + 1, name, pid))
            time.sleep(0.03)

    def trigger_ground_macro(self, slot_index):
        """手动向后台 FF14 窗口触发指定槽位的场地技能宏键（供键位设置弹窗“测试”按钮调用）。"""
        with self.lock:
            enabled = self.enabled
            targets = [h for h in self.targets if user32.IsWindow(h)]
            slots = list(self.ground_macros)
            last_fg = self._last_ffxiv_fg
            teleport_held = set(self._teleport_hold)
        if not (0 <= slot_index < len(slots)) or not slots[slot_index].get("vk"):
            self.log("提示：场地技能宏槽位 %d 尚未设置键位" % (slot_index + 1))
            return
        slot = slots[slot_index]
        name = slot.get("label") or "未命名"
        if not enabled:
            self.log("提示：请先开启同步，再手动触发场地技能宏")
            return
        fg = user32.GetForegroundWindow()
        # 从界面按钮触发时前台通常是本程序窗口，回退到最近一次处于前台的 FF14 窗口作为主号
        main = fg if fg in targets else last_fg
        if main not in targets or not user32.IsWindow(main):
            self.log("提示：请先点击主号所在的 FF14 窗口，再触发场地技能宏")
            return
        # 定点留守只冻结移动键，场地技能宏照常发给包括留守窗口在内的其他后台窗口；正在传送的目标窗口除外
        followers = [h for h in targets if h != main and h not in teleport_held]
        if not followers:
            self.log("提示：没有其他已勾选的 FF14 窗口可接收场地技能宏")
            return
        self.log("已手动触发场地技能宏[槽位 %d %s]：向 %d 个后台窗口发送 %s（%s）" % (
            slot_index + 1, name, len(followers),
            format_binding(slot.get("mods", 0), slot.get("vk", 0)), build_ground_macro_text(slot)))
        threading.Thread(target=self._send_ground_macro, args=(followers, slot, slot_index),
                         name="keysync-ground-macro-manual", daemon=True).start()

    def log(self, msg):
        self.events.put(("log", msg))

    # ---------- 配置接口（界面线程调用） ----------
    def set_targets(self, targets):
        targets = list(targets)
        with self.lock:
            old = set(self.targets)
            self.targets = targets
            removed = old - set(targets)
            self.calibrating.difference_update(removed)
            self._teleport_hold.difference_update(removed)
            if self.parked.intersection(removed):
                self.parked.difference_update(removed)
                if not self.parked:
                    self._park_main_hwnd = None
                    self.events.put(("park_mode", False))
        for h in removed:
            cal = self.calibrator
            if cal is not None:
                try:
                    cal.release_window(h, "目标窗口已取消勾选或已关闭")
                except Exception:
                    pass
            self._release_target(h, "目标窗口已取消勾选或已关闭")
        self._drop_cursor_guards(removed, "目标窗口已取消勾选或已关闭")

    def set_enabled(self, enabled):
        with self.lock:
            if self.enabled == enabled:
                return
            self.enabled = enabled
            targets = list(self.targets)
            if enabled:
                self._ground_warned.clear()
            else:
                self._ground_swallowed.clear()
        if enabled:
            if len(targets) < 2:
                self.log("提示：需要至少勾选 2 个 FF14 窗口才能互相同步")
            else:
                if self.hotkey_vk:
                    self.log("同步已开启（%s 可关闭）" % format_hotkey(self.hotkey_mods, self.hotkey_vk))
                else:
                    self.log("同步已开启")
        else:
            self.log("同步已关闭")
            at = self.auto_teleporter
            if at is not None:
                try:
                    at.reset_state("同步关闭")
                except Exception:
                    pass
            with self.lock:
                was_follow = self.follow_mode
                self.follow_mode = False
                self._teleport_hold.clear()
                was_parked = bool(self.parked)
                self.parked.clear()
                self._park_main_hwnd = None
            self._clear_all_cursor_pins()
            if was_follow:
                self.events.put(("follow_mode", False))
            if was_parked:
                self.events.put(("park_mode", False))
            self._was_active = False
            self._release_all("同步关闭")
            self._release_side_buttons(None, "同步关闭")
            release_cursor_clip()
            if self.calibrator is not None:
                self.calibrator.disengage_all("同步关闭")

    def _update_mouse_hook(self):
        with self.lock:
            need = self._running and self.sync_side
        if need:
            self._start_mouse_hook()
        else:
            self._stop_mouse_hook()

    def set_mouse_sync(self, enabled):
        with self.lock:
            if self.sync_mouse == enabled:
                return
            self.sync_mouse = enabled
        if enabled:
            self.log("鼠标视角/滚轮同步已开启（原生同步）")
        else:
            self.log("鼠标视角/滚轮同步已关闭")

    def set_side_sync(self, enabled):
        with self.lock:
            if self.sync_side == enabled:
                return
            self.sync_side = enabled
        if enabled:
            self._update_mouse_hook()
            self.log("鼠标侧键同步已开启（鼠标按键 4 / 5）")
        else:
            self._release_side_buttons(None, "侧键同步关闭")
            self._update_mouse_hook()
            self.log("鼠标侧键同步已关闭")

    # ---------- 键盘钩子线程 ----------
    def _hook_thread_main(self):
        self._hook_callback = HOOKPROC(self._hook_proc)
        self._hook_tid = kernel32.GetCurrentThreadId()
        hhook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_callback, kernel32.GetModuleHandleW(None), 0)
        if not hhook:
            err = ctypes.get_last_error()
            self.log("键盘钩子安装失败（错误码 %d），请尝试以管理员身份运行" % err)
            self.events.put(("hook_failed",))
            return
        self._hhook = hhook
        self.log("键盘监听已启动")
        if not self._running:
            user32.UnhookWindowsHookEx(hhook)
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hhook)
        self._hhook = None

    def _hook_proc(self, nCode, wParam, lParam):
        """键盘 LL 回调入口：只做耗时采样，实际处理在 _hook_proc_inner。

        包裹层为 F20 真机 4.9 采集“回调总工作量”，包裹自身开销（微秒级）同样计入统计，
        不影响任何按键判断与转发结果。
        """
        t0 = time.perf_counter()
        try:
            return self._hook_proc_inner(nCode, wParam, lParam)
        finally:
            self._note_hook_elapsed(time.perf_counter() - t0)

    def _hook_proc_inner(self, nCode, wParam, lParam):
        try:
            if nCode == HC_ACTION:
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                flags = kb.flags
                if not (flags & 0x10):  # 忽略程序注入的按键，避免回环
                    vk = kb.vkCode
                    scan = kb.scanCode & 0xFF
                    ext = bool(flags & 0x01)
                    is_up = bool(flags & 0x80)
                    modbit = hotkey_mod_bit(vk)
                    if modbit:
                        if is_up:
                            self._held_mods.discard(vk)
                        else:
                            self._held_mods.add(vk)
                    if self._capture_target is not None:
                        # 录制新快捷键期间拦截所有物理按键，避免输入到游戏
                        if is_up:
                            if vk == self._capture_up_vk:
                                self._capture_up_vk = None
                                if vk == self.hotkey_vk:
                                    self._hotkey_down = False
                                if vk == self.follow_hotkey_vk:
                                    self._follow_down = False
                                if vk == self.park_hotkey_vk:
                                    self._park_down = False
                            return 1
                        if modbit:
                            return 1
                        target = self._capture_target
                        self._capture_target = None
                        self._capture_up_vk = vk
                        if vk == VK_ESCAPE:
                            self.events.put(("hotkey_cancel", target))
                        elif target.startswith("wl"):
                            # 放行槽位：支持单键或 Ctrl/Alt/Shift 组合键（如 Ctrl+Space）；
                            # 无修饰键时按 Backspace/Delete 清空该槽
                            mods = self._current_mods()
                            if vk in (VK_BACK, VK_DELETE) and mods == 0:
                                self.events.put(("hotkey_captured", target, 0, 0))
                            else:
                                self.events.put(("hotkey_captured", target, mods, vk))
                        elif target.startswith("mv"):
                            # 移动键槽位：只记录单键（忽略修饰键）；无修饰键时 Backspace/Delete 清空该槽
                            mods = self._current_mods()
                            if vk in (VK_BACK, VK_DELETE) and mods == 0:
                                self.events.put(("hotkey_captured", target, 0, 0))
                            else:
                                self.events.put(("hotkey_captured", target, 0, vk))
                        else:
                            # 只上报捕获结果，由界面键位设置弹窗做冲突检测并统一保存
                            mods = self._current_mods()
                            self.events.put(("hotkey_captured", target, mods, vk))
                        return 1
                    if self._capture_up_vk is not None and is_up and vk == self._capture_up_vk:
                        self._capture_up_vk = None
                        if vk == self.hotkey_vk:
                            self._hotkey_down = False
                        if vk == self.follow_hotkey_vk:
                            self._follow_down = False
                        if vk == self.park_hotkey_vk:
                            self._park_down = False
                        return 1
                    if vk == self.hotkey_vk:
                        if is_up:
                            if self._hotkey_down:
                                self._hotkey_down = False
                                return 1
                        elif not self._hotkey_down and self._current_mods() == self.hotkey_mods:
                            self._hotkey_down = True
                            self.events.put(("toggle",))
                            return 1
                    if self.follow_hotkey_vk and vk == self.follow_hotkey_vk:
                        if is_up:
                            if self._follow_down:
                                self._follow_down = False
                                return 1
                        elif not self._follow_down and self._current_mods() == self.follow_hotkey_mods:
                            self._follow_down = True
                            self.events.put(("toggle_follow",))
                            return 1
                    if self.teleport_toggle_hotkey_vk and vk == self.teleport_toggle_hotkey_vk:
                        if is_up:
                            if self._teleport_toggle_down:
                                self._teleport_toggle_down = False
                                return 1
                        elif (not self._teleport_toggle_down
                              and self._current_mods() == self.teleport_toggle_hotkey_mods):
                            self._teleport_toggle_down = True
                            self.events.put(("toggle_teleport",))
                            return 1
                    if self.park_hotkey_vk and vk == self.park_hotkey_vk:
                        if is_up:
                            if self._park_down:
                                self._park_down = False
                                return 1
                        else:
                            fg_now = user32.GetForegroundWindow()
                            with self.lock:
                                can_park = (self.enabled and len(self.targets) >= 2
                                            and fg_now in self.targets)
                            if (not self._park_down and can_park
                                    and self._current_mods() == self.park_hotkey_mods):
                                self._park_down = True
                                self.events.put(("toggle_park",))
                                return 1
                    sys_key = wParam in (WM_SYSKEYDOWN, WM_SYSKEYUP) or (
                        ext and vk in (VK_RMENU, VK_RCONTROL)
                    )
                    if self._handle_key(vk, scan, ext, sys_key, is_up):
                        return 1
        except Exception as e:
            self.events.put(("log", "钩子处理异常：%s" % e))
        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    # ---------- 按键处理 ----------
    def _handle_key(self, vk, scan, ext, sys_key, is_up):
        """处理单个键盘事件；返回 True 表示吞掉该事件（不传给前台窗口）。"""
        if is_up:
            self._last_down.pop(vk, None)
        else:
            self._last_down[vk] = (scan, ext, sys_key)

        with self.lock:
            enabled = self.enabled
            follow_mode = self.follow_mode
            whitelist = list(self.follow_whitelist)
            move_keys = list(self.move_keys)
            auto_resume = self.auto_resume
            targets = list(self.targets)
            parked = set(self.parked)
            ground_macros = list(self.ground_macros)
        fg = user32.GetForegroundWindow()
        active = enabled and fg in targets and len(targets) >= 2

        # 场地技能宏拦截键：按下被吞掉后，抬起也要对应吞掉，避免主号残留按键
        swallow = False
        if is_up:
            if vk in self._ground_swallowed:
                self._ground_swallowed.discard(vk)
                swallow = True

        # 场地技能宏：仅非修饰键按下时按（当前修饰键 + vk）匹配槽位
        ground_idx = -1
        ground_slot = None
        if (not is_up) and not hotkey_mod_bit(vk):
            mods_now = self._current_mods()
            for idx, slot in enumerate(ground_macros):
                if slot.get("vk") and slot.get("mods") == mods_now and slot.get("vk") == vk:
                    ground_idx, ground_slot = idx, slot
                    break

        did_auto_exit = False
        if follow_mode:
            # 跟随模式期间暂停大部分键盘转发（避免打断 /follow），
            # 但空格键（跳跃）与白名单按键（单键或 Ctrl/Alt/Shift 组合）仍正常转发给后台小号；
            # 组合键所需的修饰键也一并放行，保证后台能识别出组合键。
            wl_mods = 0
            wl_entries = set()
            for m, v in whitelist:
                if v:
                    wl_mods |= m
                    wl_entries.add((m, v))
            modbit = hotkey_mod_bit(vk)
            if modbit:
                if not (wl_mods & modbit):
                    return swallow
            else:
                mods_now = self._current_mods()
                matched = (vk == VK_SPACE) or ((mods_now, vk) in wl_entries)
                if not matched and is_up:
                    # 修饰键先于主键松开时，抬起仍需放行，避免后台按键卡住
                    with self.lock:
                        matched = any(vk in d for d in self._sent_down.values())
                if not matched:
                    # 自动切回完全映射：非白名单、非移动键、非纯修饰键的键盘按下才触发
                    if auto_resume and active and (not is_up) and vk not in move_keys:
                        with self.lock:
                            if self.follow_mode:
                                self.follow_mode = False
                                did_auto_exit = True
                        if did_auto_exit:
                            self.events.put(("follow_mode", False))
                        else:
                            return swallow
                    else:
                        return swallow
        if not active:
            if self._sent_down:
                self._release_all("焦点不在已勾选的游戏窗口")
            if ground_slot is not None:
                self._warn_ground_unavailable(ground_idx, ground_slot, fg, enabled, targets)
            return swallow

        if fg in self._sent_down:
            self._release_target(fg, "切换了前台窗口")

        if did_auto_exit:
            with self.lock:
                held = set(self._teleport_hold) | set(self.parked)
            dests = [h for h in targets if h != fg and h not in held and user32.IsWindow(h)]
            replayed_names = self._replay_held_keys(dests, exclude_vk=vk)
            self.log("跟随模式已自动关闭：检测到按键 %s，已恢复完全映射%s" % (
                vk_display_name(vk, scan, ext),
                ("（已补发按住键：%s）" % "、".join(replayed_names)) if replayed_names else ""))

        if is_up:
            items = []
            with self.lock:
                for h in list(self._sent_down.keys()):
                    info = self._sent_down[h].pop(vk, None)
                    if info:
                        s, e, sy = info
                        items.append((h, vk, s, e, sy, True))
                    if h in self._sent_down and not self._sent_down[h]:
                        self._sent_down.pop(h, None)
            if items:
                self._report_post_failures(self._dispatch_post(items), "按键抬起转发")
                self._debug_log(vk, scan, ext, items, True)
            return swallow

        with self.lock:
            calibrating = set(self.calibrating)
            held = set(self._teleport_hold)
        # 定点留守只冻结移动/转向键（自定义移动键 + 方向键）；其余操作照常同步给被留守窗口
        park_blocked = parked if ((vk in move_keys) or (vk in (VK_LEFT, VK_RIGHT, 0x26, 0x28))) else set()
        if vk in CALIB_BLOCKED_VKS:
            dests = [h for h in targets if h != fg and h not in calibrating
                     and h not in held and h not in park_blocked and user32.IsWindow(h)]
        else:
            # 技能、跳跃、疾跑、修饰键等在校准接管期间仍照常镜像给跟随者
            dests = [h for h in targets if h != fg and h not in held
                     and h not in park_blocked and user32.IsWindow(h)]
        if not dests:
            if ground_slot is not None:
                name = ground_slot.get("label") or "未命名"
                self._warn_ground_once(ground_idx, "场地技能宏[槽位 %d %s]：没有可用的后台 FF14 窗口，未转发" % (
                    ground_idx + 1, name))
            return swallow

        items = [(h, vk, scan, ext, sys_key, False) for h in dests]
        with self.lock:
            for h in dests:
                self._sent_down.setdefault(h, {})[vk] = (scan, ext, sys_key)
        # 拦截键（透传主号=关闭）：前台不放行，仅转发后台
        if ground_slot is not None and not ground_slot.get("passthrough", True):
            self._ground_swallowed.add(vk)
            swallow = True
        failed = self._dispatch_post(items)
        if ground_slot is not None:
            self._after_ground_forward(ground_idx, ground_slot, failed)
        else:
            self._report_post_failures(failed, "按键转发")
        self._emit_status(vk, scan, ext, dests)
        self._debug_log(vk, scan, ext, items, False)
        return swallow

    def _warn_ground_once(self, idx, msg):
        """场地技能宏失败提示：同一槽位只提示一次，成功转发后重置。"""
        with self.lock:
            if idx in self._ground_warned:
                return
            self._ground_warned.add(idx)
        self.log(msg)

    def _warn_ground_unavailable(self, idx, slot, fg, enabled, targets):
        name = slot.get("label") or "未命名"
        if enabled and fg in targets and len(targets) < 2:
            self._warn_ground_once(idx, "场地技能宏[槽位 %d %s]：需要至少勾选 2 个 FF14 窗口才能转发" % (
                idx + 1, name))
        elif not slot.get("passthrough", True):
            self._warn_ground_once(idx, "场地技能宏[槽位 %d %s]：同步未开启或主号不在前台，本次按普通按键放行（未转发小号）" % (
                idx + 1, name))

    def _after_ground_forward(self, idx, slot, failed):
        name = slot.get("label") or "未命名"
        if failed:
            pids = "、".join(str(window_pid(h)) for h in failed)
            self._warn_ground_once(idx, "场地技能宏[槽位 %d %s]：向后台窗口 PID %s 发送按键失败（首次提示，后续不再重复）" % (
                idx + 1, name, pids))
        else:
            with self.lock:
                self._ground_warned.discard(idx)

    def _replay_held_keys(self, dests, exclude_vk=0):
        """自动切回完全映射时，把主号当前仍按住的物理键补发给后台窗口（修饰键优先）；
        已在 _sent_down 中的键（如跟随模式白名单已转发的键）不会重复发送。"""
        if not dests:
            return []
        items = []
        names = []
        with self.lock:
            held = dict(self._last_down)
            order = [v for v in held if hotkey_mod_bit(v)] + [
                v for v in held if not hotkey_mod_bit(v) and v != exclude_vk]
            for key_vk in order:
                scan, ext, sys_key = held[key_vk]
                sent_any = False
                for h in dests:
                    sent = self._sent_down.get(h)
                    if sent is not None and key_vk in sent:
                        continue
                    self._sent_down.setdefault(h, {})[key_vk] = (scan, ext, sys_key)
                    items.append((h, key_vk, scan, ext, sys_key, False))
                    sent_any = True
                if sent_any:
                    names.append(vk_display_name(key_vk, scan, ext))
        if items:
            self._report_post_failures(self._dispatch_post(items), "补发按住键")
        return names

    def _debug_log(self, vk, scan, ext, items, is_up):
        if not self.verbose:
            return
        name = vk_display_name(vk, scan, ext)
        pids = ",".join(str(window_pid(it[0])) for it in items)
        self.log("同步 %s %s → PID %s" % (name, "抬起" if is_up else "按下", pids))

    def _emit_status(self, vk, scan, ext, dests):
        now = time.time()
        if now - self._last_status_time < 0.12:
            return
        self._last_status_time = now
        name = vk_display_name(vk, scan, ext)
        self.events.put(("status", "最近同步：%s → %d 个窗口" % (name, len(dests))))

    def _dispatch_post(self, items):
        """批量投递按键消息，返回发送失败的窗口句柄列表（调用方须交给 _report_post_failures）。"""
        failed = []
        for h, vk, s, e, sy, up in items:
            if user32.IsWindow(h):
                if not post_key_message(h, vk, s, e, sy, up):
                    failed.append(h)
        return failed

    def _report_post_failures(self, failed, context):
        """发送失败的统一出口：累计计数 + 节流日志（同一 context 5 秒内只记一条）。"""
        if not failed:
            return
        with self.lock:
            self._post_fail_count += len(failed)
            now = time.time()
            if now - self._post_fail_last.get(context, 0.0) < 5.0:
                return
            self._post_fail_last[context] = now
            total = self._post_fail_count
        pids = "、".join(str(window_pid(h)) for h in failed)
        self.log("%s：向窗口 PID %s 发送按键失败（累计 %d 次，5 秒内同类不再重复）" % (context, pids, total))

    def _release_target(self, hwnd, reason):
        self._release_side_buttons(hwnd, reason)
        with self.lock:
            keys = self._sent_down.pop(hwnd, None)
        if not keys:
            return
        items = [(hwnd, vk, s, e, sy, True) for vk, (s, e, sy) in keys.items()]
        self._report_post_failures(self._dispatch_post(items), "释放残留按键")
        if reason:
            self.log("%s：已释放窗口 PID %d 的 %d 个残留按键" % (reason, window_pid(hwnd), len(items)))

    def _release_all(self, reason):
        with self.lock:
            snapshot = self._sent_down
            self._sent_down = {}
        if not snapshot:
            return
        items = []
        for h, keys in snapshot.items():
            if not user32.IsWindow(h):
                continue
            for vk, (s, e, sy) in keys.items():
                items.append((h, vk, s, e, sy, True))
        if items:
            self.log("%s：已释放 %d 个未抬起的按键" % (reason, len(items)))
            self._report_post_failures(self._dispatch_post(items), "批量释放按键")

    # ---------- 鼠标侧键钩子（按键 4 / 5） ----------
    def _start_mouse_hook(self):
        th = self._mouse_thread
        if th is not None and th.is_alive():
            return
        self._mouse_thread = threading.Thread(target=self._mouse_hook_thread_main, name="keysync-mouse-hook", daemon=True)
        self._mouse_thread.start()

    def _stop_mouse_hook(self):
        th = self._mouse_thread
        tid = self._mouse_tid
        if th is not None and th.is_alive():
            for _ in range(10):
                if not th.is_alive():
                    break
                if tid:
                    user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
                th.join(0.1)
        if th is not None and th.is_alive():
            # 线程仍在跑：保留线程/钩子引用，不摘句柄也不重复安装；下一次停止再试，
            # 避免“旧回调还活着、新回调已装上”导致侧键被转发两次。
            self._hook_leak = True
            diag_log("鼠标钩子线程未在超时内退出（tid=%s），保留引用稍后重试" % tid)
            self.log("鼠标钩子线程未按时退出，已保留稍后重试")
            return
        self._mouse_thread = None
        self._mouse_tid = None

    def _mouse_hook_thread_main(self):
        self._mouse_callback = HOOKPROC(self._mouse_proc)
        self._mouse_tid = kernel32.GetCurrentThreadId()
        hhook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_callback, kernel32.GetModuleHandleW(None), 0)
        if not hhook:
            err = ctypes.get_last_error()
            self.log("鼠标侧键钩子安装失败（错误码 %d）" % err)
            self.events.put(("mouse_hook_failed",))
            return
        self._mouse_hhook = hhook
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hhook)
        self._mouse_hhook = None
        self._mouse_tid = None

    def _mouse_proc(self, nCode, wParam, lParam):
        try:
            if nCode == HC_ACTION:
                ms = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if not (ms.flags & LLMHF_INJECTED):
                    self._handle_mouse(wParam, ms)
        except Exception as e:
            self.events.put(("log", "鼠标钩子处理异常：%s" % e))
        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    def _handle_mouse(self, msg, ms):
        with self.lock:
            enabled = self.enabled
            sync_side = self.sync_side
            follow_mode = self.follow_mode
            targets = list(self.targets)
            held = set(self._teleport_hold)  # 只隔离被传送目标窗口；定点留守不冻结鼠标
        fg = user32.GetForegroundWindow()
        # 跟随模式只暂停键盘与鼠标侧键（避免打断 /follow），鼠标视角/滚轮由原生同步继续转发
        game_active = enabled and not follow_mode and fg in targets and len(targets) >= 2
        if not game_active:
            if self._sent_side:
                self._release_side_buttons(None, "焦点不在已勾选的游戏窗口")
            return
        # 校准接管期间照常转发鼠标侧键（通常绑定技能）与同步主号鼠标视角/滚轮
        dests = [h for h in targets if h != fg and h not in held and user32.IsWindow(h)]

        if msg in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            if not sync_side:
                return
            xbutton_id = (ms.mouseData >> 16) & 0xFFFF
            if xbutton_id not in (1, 2):
                return
            is_up = (msg == WM_XBUTTONUP)
            if fg in self._sent_side:
                self._release_side_buttons(fg, "切换了前台窗口")
            if is_up:
                with self.lock:
                    for h in list(self._sent_side.keys()):
                        if xbutton_id in self._sent_side.get(h, set()):
                            self._sent_side[h].discard(xbutton_id)
                            if not self._sent_side[h]:
                                self._sent_side.pop(h, None)
                            if user32.IsWindow(h):
                                self._post_xbutton(h, ms.pt.x, ms.pt.y, xbutton_id, True)
            else:
                if not dests:
                    return
                with self.lock:
                    for h in dests:
                        self._sent_side.setdefault(h, set()).add(xbutton_id)
                for h in dests:
                    self._post_xbutton(h, ms.pt.x, ms.pt.y, xbutton_id, False)
            if self.verbose:
                pids = ",".join(str(window_pid(h)) for h in (self._sent_side.keys() if is_up else dests))
                self.log("同步鼠标侧键 %d %s → PID %s" % (xbutton_id, "抬起" if is_up else "按下", pids))

    def _post_xbutton(self, hwnd, screen_x, screen_y, xbutton_id, is_up):
        pt = wintypes.POINT(screen_x, screen_y)
        user32.ScreenToClient(hwnd, ctypes.byref(pt))
        lparam = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        if is_up:
            wparam = (xbutton_id & 0xFFFF) << 16
            msg = WM_XBUTTONUP
        else:
            flag = MK_XBUTTON1 if xbutton_id == 1 else MK_XBUTTON2
            wparam = ((xbutton_id & 0xFFFF) << 16) | flag
            msg = WM_XBUTTONDOWN
        user32.PostMessageW(hwnd, msg, wparam, lparam)

    def _release_side_buttons(self, hwnd=None, reason=""):
        with self.lock:
            if hwnd is None:
                snapshot = self._sent_side
                self._sent_side = {}
            else:
                keys = self._sent_side.pop(hwnd, None)
                snapshot = {hwnd: keys} if keys else {}
        count = 0
        for h, xids in snapshot.items():
            if not user32.IsWindow(h):
                continue
            for xid in xids:
                self._post_xbutton(h, 0, 0, xid, True)
                count += 1
        if count and reason:
            self.log("%s：已释放 %d 个鼠标侧键" % (reason, count))

    # ---------- 原生鼠标同步：工作线程 ----------
    def _sync_worker_loop(self):
        try:
            while self._running:
                try:
                    self._sync_tick()
                except Exception as e:
                    self.log("鼠标同步异常：%s\n%s" % (e, traceback.format_exc()))
                    try:
                        self._restore_all_clients()
                    except Exception:
                        pass
                time.sleep(0.003)
        finally:
            self._restore_all_clients()

    def _sync_tick(self):
        # 看门狗：Raw Input 监听线程若意外退出则自动重启，避免鼠标同步静默失效
        if self._running and (self._raw_thread is None or not self._raw_thread.is_alive()):
            self.log("Raw Input 监听线程未运行，正在重启")
            self._start_raw_listener()
        fg = user32.GetForegroundWindow()
        with self.lock:
            # 只有前台切到另一个已勾选的 FF14 窗口（主从互换）时才解除留守；
            # 临时切到浏览器/聊天窗口等不解除，避免回到游戏后跟随者被自动校准拉走。
            need_unpark = bool(self.parked and self._park_main_hwnd
                               and fg in self.targets and fg != self._park_main_hwnd)
        if need_unpark:
            self.set_park(False)
        if fg != self._last_fg:
            if self._last_fg is not None:
                release_cursor_clip()  # 焦点切换时顺手清掉可能残留的鼠标裁剪
            self._last_fg = fg
            self._fg_changed_at = time.perf_counter()  # 供看门狗避开切窗口瞬间的误判
            self._fg_rbutton_down = False
            with self.lock:
                self._raw_events.clear()
        # 自动流程持有光标固定时：窗口在等待/发送期间变成前台就立即解除，回到后台再恢复
        self._sync_all_cursor_guards(fg)
        with self.lock:
            # 跟随模式期间鼠标视角/滚轮同步保持开启（只暂停键盘与侧键转发）
            enabled = self.enabled and self.sync_mouse
            targets = list(self.targets)
            held = set(self._teleport_hold)  # 只隔离被传送目标窗口；定点留守不冻结鼠标视角/滚轮
            guarded = set(self._cursor_guards)  # 自动流程持有光标固定的窗口（注入完成时补设）
            if fg in targets:
                self._last_ffxiv_fg = fg  # 记录最近前台的 FF14 窗口，供界面手动触发场地宏识别主号
            raws = list(self._raw_events)
            if raws:
                self._raw_events.clear()
        active = enabled and fg in targets and len(targets) >= 2
        if self._was_active and not active:
            release_cursor_clip()  # 离开游戏/停止同步时顺手释放可能残留的鼠标限制
        self._was_active = active
        if not active:
            with self._clients_lock:
                has_clients = bool(self._clients)
            if has_clients:
                self._restore_all_clients()
            self._fg_rbutton_down = False
            return

        # 只为后台窗口注入（前台完全不注入，鼠标由外部 Raw Input 捕获）。
        # 自动传送隔离的目标窗口仍需保留注入客户端：它负责屏蔽后台游戏真实的
        # DirectInput Acquire / ClipCursor / SetCapture，避免传送菜单打开时劫持系统光标；
        # 隔离期间只把该窗口从鼠标事件 feed 列表排除（不喂任何镜头/滚轮/侧键）。
        desired = {}
        for h in targets:
            if h != fg and user32.IsWindow(h):
                desired[h] = "feed"

        # 移除不再需要的客户端（被取消勾选、关闭或变成前台）
        with self._clients_lock:
            client_hwnds = list(self._clients.keys())
        for h in client_hwnds:
            if h not in desired:
                self._remove_client(h)
                self._inject_delay_until.pop(h, None)
        for h in list(self._inject_delay_until.keys()):
            if h not in desired:
                self._inject_delay_until.pop(h, None)

        # 注入缺少的后台客户端（失败后退避 2 秒重试）
        now = time.perf_counter()
        for h in desired:
            with self._clients_lock:
                if h in self._clients:
                    continue
            if self._inject_fail_until.get(h, 0.0) > now:
                continue
            due = self._inject_delay_until.get(h)
            if due is None:
                # 刚切换前台时，先让刚变成后台的游戏处理失焦并释放 DirectInput 独占鼠标，
                # 稍后再注入伪造前台/伪 Acquire 补丁，避免光标被独占冻结。
                self._inject_delay_until[h] = now + 0.30
                continue
            if now < due:
                continue
            if now < self._dinput_retry_at:
                continue  # F21：vtable 发现失败后全局退避，避免每个目标窗口各刷一条失败
            try:
                vt = discover_dinput_vtables()
            except Exception as e:
                self._note_dinput_failure(e, now)
                continue
            self._note_dinput_ok()
            try:
                pid = window_pid(h)
                if self._leftover_skip(pid, vt, now):
                    continue
                c = InjectedClient(h, pid, vt)
                with self._clients_lock:
                    self._clients[h] = c
                c.set_role("feed")
                if h in guarded:
                    # 注入完成时该窗口正被自动流程持有：立即补上光标固定
                    c.set_cursor_pin(True)
                # 预热：刚注入时游戏多半还没恢复鼠标轮询（真机实测 calls 从 0 起跳要几百毫秒），
                # 先喂一条零位移事件把它叫醒，避免切窗口后按下右键的头几帧被丢掉。
                c.queue.append((0, 0, None, None))
                self._inject_fail_until.pop(h, None)
                self._inject_delay_until.pop(h, None)
                patch_txt = "，".join("%s %d 项" % it for it in getattr(c, "iat_summary", [])) or "无"
                self.log("原生鼠标同步：已注入后台窗口 PID %d（IAT 补丁：%s）" % (c.pid, patch_txt))
                diag_log("注入后台窗口 PID %d：IAT 补丁 %s；前台=%s" % (
                    c.pid, patch_txt, describe_hwnd(fg)))
            except Exception as e:
                self._inject_fail_until[h] = now + 2.0
                self._inject_delay_until.pop(h, None)
                self.log("鼠标视角同步注入失败（窗口 PID %d）：%s" % (window_pid(h), e))

        # 校准接管期间仍同步主号鼠标视角/滚轮与鼠标侧键（与方向键闭环同时工作，先实测是否冲突）
        with self._clients_lock:
            clients = list(self._clients.values())
        for c in clients:
            if c.hwnd not in held:
                continue
            # 被隔离窗口：不喂鼠标事件；若之前发过右键按下则先补抬起，清掉待发队列避免恢复后补发旧位移
            if c.rbutton_sent:
                self._release_client_rbutton(c)
            c.queue.clear()
            c.pending_dx = 0
            c.pending_dy = 0
        feeds = [c for c in clients
                 if c.role == "feed" and c.hwnd not in held]
        with self.lock:
            self._diag["feed_pids"] = [int(c.pid) for c in feeds]
            self._diag["feed_at"] = time.time()
        # 先补“按下”：按住右键切前台时不会再有按下事件，不补的话游戏端不认镜头拖拽
        if feeds:
            self._sync_rbutton_state(feeds, down_only=True)
        if raws:
            if feeds:
                self._consume_raw(raws, feeds)
            else:
                # 没有可接收事件的后台窗口时清掉旧的右键按住状态
                self._fg_rbutton_down = False
        # 再补“抬起”：漏采抬起时清掉卡住的按下态，避免后台卡在拖动镜头
        if feeds:
            self._sync_rbutton_state(feeds)
        # 把队列中的事件按游戏轮询节奏喂给后台
        for c in feeds:
            self._feed_client(c)

    @staticmethod
    def _flush_pending_axes(feeds):
        for c in feeds:
            if c.pending_dx:
                c.queue.append((0, c.pending_dx & 0xFFFFFFFF, None, None))
                c.pending_dx = 0
            if c.pending_dy:
                c.queue.append((4, c.pending_dy & 0xFFFFFFFF, None, None))
                c.pending_dy = 0

    def _apply_rbutton_state(self, down, feeds):
        """统一处理右键按下/抬起：改门控标志 + 向后台上报对应事件（幂等，重复调用不重复发）。
        镜头位移要靠 `_fg_rbutton_down` 放行，但游戏端也必须真收到按下事件才会转镜头，
        所以校准补状态时同样要把事件补出去。"""
        down = bool(down)
        if down == self._fg_rbutton_down:
            return
        self._fg_rbutton_down = down
        if down:
            for c in feeds:
                if getattr(c, "calib_hold", False):
                    continue  # 镜头校准正按住该窗口：不重复按下，也不覆盖它的抬起时机
                c.queue.append((13, 0x80, "rbuttondown", None))
                c.rbutton_sent = True
            return
        self._flush_pending_axes([c for c in feeds if not getattr(c, "calib_hold", False)])
        for c in feeds:
            if getattr(c, "calib_hold", False):
                continue
            c.queue.append((13, 0x00, None, "rbuttonup"))
            c.rbutton_sent = False

    def _consume_raw(self, raws, feeds):
        """把外部 Raw Input 捕获到的鼠标事件转换为后台要喂的 DirectInput 事件。"""
        self._bump_diag(raw=len(raws))
        for us_flags, dx, dy, wheel, bflags in raws:
            # 右键按下
            if bflags & 0x0004:
                self._apply_rbutton_state(True, feeds)
            # 相对位移（仅右键按住时用于转镜头）
            if self._fg_rbutton_down and (dx or dy) and not (us_flags & 0x01):
                for c in feeds:
                    c.pending_dx += dx
                    c.pending_dy += dy
                self._bump_diag(motion=1)
            # 滚轮
            if (bflags & 0x0400) and wheel:
                for c in feeds:
                    c.queue.append((8, wheel & 0xFFFFFFFF, "wheel", None))
            # 右键抬起：先把还没发出的位移放进队列，再发抬起事件
            if bflags & 0x0008:
                self._apply_rbutton_state(False, feeds)

    def _leftover_skip(self, pid, vt, now):
        """注入前只读自检（F24）：目标进程 vtable 被私有内存占用说明上一位进程被强杀、补丁没归还，
        此时注入必然失败且该进程鼠标事件已被清空，只能让用户重启游戏客户端。命中后按 PID 冷却 60 秒，
        同一次运行里每个 PID 只提示一次。"""
        if self._leftover_until.get(pid, 0.0) > now:
            return True
        try:
            state, detail = probe_target_vtable(pid, vt)
        except Exception:
            return False
        if state != "leftover":
            return False
        self._leftover_until[pid] = now + 60.0
        if pid not in self._leftover_warned:
            self._leftover_warned.add(pid)
            self.log("鼠标视角同步：PID %d 上次未正常退出，残留的鼠标 hook 还在拦截该客户端"
                     "（%s），本次已跳过；请关闭并重开这个游戏客户端" % (pid, detail or "vtable 异常"))
        return True

    def _remove_client(self, hwnd, release_msg=True):
        with self._clients_lock:
            c = self._clients.pop(hwnd, None)
        if c is None:
            return
        if release_msg and c.rbutton_sent:
            self._release_client_rbutton(c)
        try:
            c.restore()
        except Exception:
            pass
        if self.verbose:
            self.log("原生鼠标同步：已恢复窗口 PID %d 的 DirectInput" % c.pid)

    def _restore_all_clients(self):
        with self._clients_lock:
            client_hwnds = list(self._clients.keys())
        for h in client_hwnds:
            self._remove_client(h, release_msg=True)
        self._fg_rbutton_down = False
        self._inject_fail_until.clear()
        self._inject_delay_until.clear()

    # ---------- 鼠标异常看门狗（检测光标被钉死/抖动/裁剪并抓取诊断快照） ----------
    def _diag_dump(self, reason):
        try:
            lines = ["---- 诊断快照：%s ----" % reason]
            fg = user32.GetForegroundWindow()
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            clip = get_clip_rect()
            with self.lock:
                enabled = self.enabled
                sync_mouse = self.sync_mouse
                sync_side = self.sync_side
                follow_mode = self.follow_mode
                targets = list(self.targets)
            lines.append("前台窗口: %s" % describe_hwnd(fg))
            lines.append("前台抓取窗口: %s" % describe_hwnd(get_fg_capture_hwnd()))
            lines.append("光标位置: (%d,%d)  光标可见: %s  裁剪区: %s  工作区: %s  虚拟屏幕: %s" % (
                pt.x, pt.y, cursor_showing(), clip, get_work_area(), get_virtual_screen_rect()))
            lines.append("引擎状态: 同步=%s 跟随模式=%s 鼠标视角同步=%s 侧键同步=%s 键盘钩子=%s 鼠标钩子=%s Raw监听=%s" % (
                enabled, follow_mode, sync_mouse, sync_side,
                bool(self._hhook), bool(self._mouse_hhook),
                bool(self._raw_thread and self._raw_thread.is_alive())))
            lines.append("目标窗口: %s" % ("; ".join(describe_hwnd(h) for h in targets) if targets else "无"))
            try:
                with self._clients_lock:
                    clients = list(self._clients.items())
            except Exception:
                clients = []
            if clients:
                for h, c in clients:
                    lines.append("注入客户端: hwnd=0x%X pid=%d 角色=%s 已发右键=%s 补丁=%s" % (
                        c.hwnd, c.pid, c.role, c.rbutton_sent, getattr(c, "iat_summary", [])))
            else:
                lines.append("注入客户端: 无")
            for h, pid, title in enumerate_ffxiv_windows():
                rc = wintypes.RECT()
                user32.GetWindowRect(h, ctypes.byref(rc))
                lines.append("FF14窗口: 0x%X pid=%d rect=(%d,%d,%d,%d) title=%s" % (
                    h, pid, rc.left, rc.top, rc.right, rc.bottom, title))
            for line in lines:
                diag_log(line)
        except Exception as e:
            diag_log("诊断快照异常：%s" % e)

    def _watchdog_loop(self):
        """每 ~15ms 采样光标/裁剪区/Raw 位移；发现钉子或抖动时写 keysync_diag.log 并自动解除裁剪。"""
        samples = collections.deque(maxlen=80)
        last_clip = None
        clip_bad_since = 0.0
        last_clip_heal = 0.0
        last_clip_log = 0.0
        jitter_episode = False
        last_jitter_log = 0.0
        while self._running:
            time.sleep(0.015)
            try:
                if not self._running:
                    break
                pt = wintypes.POINT()
                if not user32.GetCursorPos(ctypes.byref(pt)):
                    continue
                now = time.perf_counter()
                with self.lock:
                    raw_px = self._raw_move_px
                    raw_dx = self._raw_dx
                    raw_dy = self._raw_dy
                    raw_rbutton = self._raw_rbutton_down
                samples.append((now, pt.x, pt.y, raw_px, raw_dx, raw_dy))
                while samples and now - samples[0][0] > WATCHDOG_WINDOW_SEC:
                    samples.popleft()
                clip = get_clip_rect()
                work = get_work_area()
                confined = clip_confined(clip, work)
                if clip != last_clip:
                    if confined:
                        clip_bad_since = now
                        last_clip_log = now
                        last_clip_heal = 0.0
                        diag_log("检测到系统鼠标裁剪区异常：clip=%s 工作区=%s 虚拟屏幕=%s" % (
                            clip, work, get_virtual_screen_rect()))
                        self._diag_dump("检测到鼠标裁剪区异常")
                        self.log("异常检测：鼠标被限制在区域 %s 内，正在尝试自动解除" % (clip,))
                    elif last_clip is not None:
                        diag_log("鼠标裁剪区已变化/恢复：clip=%s" % (clip,))
                        if clip_bad_since:
                            self.log("异常检测：鼠标窗口限制已解除")
                        clip_bad_since = 0.0
                    last_clip = clip
                if confined:
                    if not clip_bad_since:
                        clip_bad_since = now
                    # 裁剪区持续异常超过 0.15s 就自动调用 ClipCursor(NULL) 解除，并记录结果
                    if now - clip_bad_since >= 0.15 and now - last_clip_heal >= 0.5:
                        last_clip_heal = now
                        release_cursor_clip()
                        time.sleep(0.02)
                        after = get_clip_rect()
                        diag_log("已尝试解除鼠标裁剪：之前=%s 之后=%s 前台=%s 抓取窗口=%s" % (
                            clip, after, describe_hwnd(user32.GetForegroundWindow()),
                            describe_hwnd(get_fg_capture_hwnd())))
                        if after != clip:
                            self.log("异常检测：已自动解除鼠标窗口限制")
                        elif now - last_clip_log >= 3.0:
                            last_clip_log = now
                            diag_log("鼠标裁剪仍存在：clip=%s" % (after,))
                else:
                    clip_bad_since = 0.0

                # 光标抖动/钉死检测：用户确实在朝某方向移动鼠标（Raw 净位移足够大），
                # 但光标几乎不动或来回抖。高 DPI 鼠标手部微颤、光标贴屏幕边缘被夹紧时
                # Raw 绝对位移也会累积，但方向抵消或属正常夹紧，由 analyze_cursor_samples 排除。
                # 仅在同步开启且未按住左右键（游戏内拖动镜头会正常隐藏/锁定光标）时检测，避免把正常鼠标视角当成钉死。
                try:
                    rbutton_down = bool(user32.GetAsyncKeyState(0x02) & 0x8000)
                except Exception:
                    rbutton_down = False
                try:
                    lbutton_down = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
                except Exception:
                    lbutton_down = False
                if not self.enabled or rbutton_down or raw_rbutton or lbutton_down:
                    # 右键拖动镜头时 Raw 位移累积但光标会被游戏固定。
                    # 自动传送隔离期间也要保持检测：若目标窗口 UI 仍导致光标被锁，可由看门狗兜底恢复。
                    samples.clear()
                    jitter_episode = False
                elif now - getattr(self, "_fg_changed_at", 0.0) < 1.2:
                    # 切窗口瞬间光标会被系统/游戏短暂夹紧，Raw 位移与光标位移不匹配，属正常过渡
                    samples.clear()
                    jitter_episode = False
                elif len(samples) >= 8:
                    kind, st = analyze_cursor_samples(samples)
                    if st is not None:
                        if kind and not jitter_episode and now - last_jitter_log >= 1.5:
                            jitter_episode = True
                            last_jitter_log = now
                            label = "光标钉死" if kind == "stuck" else "光标抖动"
                            diag_log("检测到%s迹象：Raw位移=%d(净=%.0f) 光标净位移=%.1f 路径=%.1f 反向=%d 采样时长=%.2fs cursor=(%d,%d) 光标可见=%s clip=%s" % (
                                label, st["raw_delta"], st["raw_net"], st["net"], st["path"],
                                st["reversals"], st["span"], st["x"], st["y"],
                                st.get("cursor_showing"), clip))
                            self._diag_dump("疑似%s" % label)
                            with self.lock:
                                self.watchdog_stats["last_kind"] = kind
                                self.watchdog_stats["last_at"] = time.time()
                            self.log("异常检测：检测到%s，正在停止同步并尝试释放鼠标…" % label)
                            self._recover_from_cursor_lock(fg=user32.GetForegroundWindow())
                        elif not kind and (
                                st["at_edge"] or st["raw_net"] < WATCHDOG_MIN_RAW_NET * 0.5
                                or st["net"] > 12):
                            jitter_episode = False
            except Exception as e:
                diag_log("看门狗异常：%s" % e)

    def _recover_from_cursor_lock(self, fg=None):
        """看门狗确认光标被锁定/抖动时自动恢复：
        停止同步并还原注入 → 给所有目标（含前台）发释放鼠标消息 → 强制切回本程序窗口让前台游戏失焦释放
        （切回失败时最小化前台游戏窗口兜底），避免出现“看门狗停了同步但光标仍被独占，必须手动切窗才脱身”。"""
        try:
            with self.lock:
                targets = list(self.targets)
                ui_hwnd = int(getattr(self, "ui_hwnd", 0) or 0)
            self.set_enabled(False)
            if fg is None:
                fg = user32.GetForegroundWindow()
            for h in targets:
                release_window_mouse(h)
            if fg and fg not in targets:
                release_window_mouse(fg)
            release_cursor_clip()
            time.sleep(0.05)  # 给同步线程还原注入客户端一点时间
            switched = False
            try:
                switched = bool(force_foreground_window(ui_hwnd)) if ui_hwnd else False
            except Exception:
                switched = False
            minimized = False
            if not switched and fg and fg in targets:
                try:
                    user32.ShowWindow(fg, 6)  # SW_MINIMIZE：打断前台游戏可能持有的鼠标独占
                    minimized = True
                except Exception:
                    minimized = False
            release_cursor_clip()
            if switched:
                msg = "异常检测：已停止同步并切回本程序窗口以强制释放鼠标；请点击游戏窗口恢复后重新开启同步"
            elif minimized:
                msg = "异常检测：已停止同步并最小化前台游戏窗口以强制释放鼠标；请恢复游戏窗口后重新开启同步"
            else:
                msg = "异常检测：已停止同步并尝试释放鼠标抓取；如仍无法移动鼠标请按 Ctrl+Alt+Del"
            self.log(msg)
            with self.lock:
                now_ts = time.time()
                self.watchdog_stats["last_recovery_at"] = now_ts
                self.watchdog_stats["auto_stopped_count"] = int(
                    self.watchdog_stats.get("auto_stopped_count", 0)) + 1
                self.watchdog_stats["last_recovery"] = msg
            self.events.put(("sync_auto_stopped",))
            diag_log("已执行光标锁定自动恢复：停止同步并还原后台注入；前台=0x%X 切回程序=%s 最小化前台=%s" % (
                int(fg or 0), switched, minimized))
        except Exception as e:
            diag_log("光标锁定自动恢复异常：%s" % e)

    def _release_client_rbutton(self, c):
        """结束该后台窗口上可能残留的右键拖动（发抬起消息 + 喂抬起事件）。"""
        try:
            if user32.IsWindow(c.hwnd):
                c.write_header(enabled=1, valid=1, ofs=13, data=0, capture=0)
                t0 = time.perf_counter()
                while time.perf_counter() - t0 < 0.15:
                    v = c.read_valid()
                    if v is None or v == 0:
                        break
                    time.sleep(0.002)
            if user32.IsWindow(c.hwnd):
                self._post_rbutton_msg(c.hwnd, up=True)
        except Exception:
            pass
        c.rbutton_sent = False
        c.calib_hold = False  # 隔离/移除路径统一收尾：镜头循环不能继续以为还按着
        c.queue.clear()
        c.inflight = None
        c.pending_dx = 0
        c.pending_dy = 0

    # ---------- 外部 Raw Input 鼠标捕获（自己的隐藏窗口，不注入游戏） ----------
    def _start_raw_listener(self):
        th = self._raw_thread
        if th is not None and th.is_alive():
            return
        self._raw_ready.clear()
        self._raw_thread = threading.Thread(target=self._raw_loop, name="keysync-raw-mouse", daemon=True)
        self._raw_thread.start()
        self._raw_ready.wait(1.0)

    def _stop_raw_listener(self):
        th = self._raw_thread
        if th is not None and th.is_alive():
            hwnd = self._raw_hwnd
            if hwnd:
                try:
                    user32.PostMessageW(hwnd, WM_QUIT, 0, 0)
                except Exception:
                    pass
            th.join(0.5)
        self._raw_thread = None
        self._raw_hwnd = None
        self._raw_wp = None

    def _raw_loop(self):
        try:
            hinst = kernel32.GetModuleHandleW(None)
            self._raw_wp = WNDPROC(self._raw_wndproc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._raw_wp
            wc.hInstance = hinst
            wc.lpszClassName = "FFXIVKeysyncRawMouse"
            atom = user32.RegisterClassExW(ctypes.byref(wc))
            if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                self.log("Raw Input 窗口类注册失败（错误码 %d）" % ctypes.get_last_error())
            hwnd = user32.CreateWindowExW(0, "FFXIVKeysyncRawMouse", "keysync-raw", 0,
                                          0, 0, 0, 0, HWND_MESSAGE, None, hinst, None)
            if not hwnd:
                self.log("Raw Input 隐藏窗口创建失败（错误码 %d）" % ctypes.get_last_error())
                return
            self._raw_hwnd = hwnd
            rid = RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK, hwnd)  # 通用桌面 / 鼠标
            ok = user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE))
            if not ok:
                self.log("Raw Input 鼠标注册失败（错误码 %d）" % ctypes.get_last_error())
            self._raw_ready.set()
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            self.log("Raw Input 监听异常：%s" % e)
        finally:
            if self._running:
                self.log("Raw Input 监听线程意外退出")
            self._raw_ready.set()
            self._raw_hwnd = None

    def _raw_wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                buf = (ctypes.c_ubyte * 48)()
                size = wintypes.UINT(48)
                n = user32.GetRawInputData(lparam, RID_INPUT, buf, ctypes.byref(size), 24)
                if n == 48:
                    raw = bytes(buf)
                    if struct.unpack_from("<I", raw, 0)[0] == 0:  # RIM_TYPEMOUSE
                        us_flags = struct.unpack_from("<H", raw, 24)[0]
                        bflags = struct.unpack_from("<H", raw, 28)[0]
                        bdata = struct.unpack_from("<h", raw, 30)[0]
                        dx, dy = struct.unpack_from("<ii", raw, 36)
                        if self._running:
                            dropped = 0
                            with self.lock:
                                if bflags & 0x0004:
                                    self._raw_rbutton_down = True
                                if bflags & 0x0008:
                                    self._raw_rbutton_down = False
                                self._raw_move_px += abs(dx) + abs(dy)
                                self._raw_dx += dx
                                self._raw_dy += dy
                                if not self._enqueue_raw_event(us_flags, dx, dy, bdata, bflags):
                                    dropped = self._diag["raw_dropped"]
                            if dropped:
                                self._maybe_log_raw_drop(dropped)
            except Exception:
                pass
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _enqueue_raw_event(self, us_flags, dx, dy, bdata, bflags):
        """把一条 Raw 鼠标事件放进队列；满则丢弃最新事件并计数（调用方需持 self.lock）。

        F19 只统计丢弃量，不改变“满时丢最新”的既有语义。
        """
        if len(self._raw_events) < RAW_QUEUE_LIMIT:
            self._raw_events.append((us_flags, dx, dy, bdata, bflags))
            return True
        self._diag["raw_dropped"] = int(self._diag.get("raw_dropped", 0)) + 1
        return False

    def _maybe_log_raw_drop(self, dropped):
        """Raw 队列满丢弃事件时节流提示（F19 诊断，不改变队列语义）。

        只有首个丢弃与之后每 5 秒各提示一次，避免高负载时刷日志。
        """
        now = time.perf_counter()
        with self.lock:
            if now - self._raw_drop_log_at < 5.0:
                return
            self._raw_drop_log_at = now
        self.log("鼠标事件队列已满（上限 %d 条），已累计丢弃 %d 条输入；"
                 "若视角或镜头异常，请记录这个数字（同步线程可能被阻塞）"
                 % (RAW_QUEUE_LIMIT, dropped))

    def _feed_client(self, c):
        if not user32.IsWindow(c.hwnd):
            return
        # 上一帧事件已被游戏消费后，再执行它的收尾动作/发下一条
        if c.inflight is not None:
            v = c.read_valid()
            if v is None or v != 0:
                self._report_inflight_stuck(c)
                return
            item = c.inflight
            c.inflight = None
            c._stuck_logged = False
            c.inflight_at = 0.0
            if item[3] == "rbuttonup":
                self._post_rbutton_msg(c.hwnd, up=True)
        if c.queue:
            item = c.queue.popleft()
        else:
            # 队列空时发累积的鼠标位移（拖动镜头期间）
            if not (self._fg_rbutton_down or getattr(c, "calib_hold", False)):
                c.pending_dx = 0
                c.pending_dy = 0
                return
            if c.pending_dx:
                val = c.pending_dx
                c.pending_dx = 0
                item = (0, val & 0xFFFFFFFF, None, None)
            elif c.pending_dy:
                val = c.pending_dy
                c.pending_dy = 0
                item = (4, val & 0xFFFFFFFF, None, None)
            else:
                return
        ofs, data, pre, post = item
        if pre == "rbuttondown":
            self._post_rbutton_msg(c.hwnd, up=False)
        elif pre == "wheel":
            self._post_wheel_msg(c.hwnd, data)
        try:
            c.write_header(enabled=1, valid=1, ofs=ofs, data=data, capture=0)
            c._write_fail_logged = False
        except Exception as e:
            if not getattr(c, "_write_fail_logged", False):
                c._write_fail_logged = True
                self.log("鼠标同步写入后台事件失败（PID %d）：%s" % (c.pid, e))
            c.queue.clear()
            c.inflight = None
            c.pending_dx = 0
            c.pending_dy = 0
            return
        c.inflight = item
        c.inflight_at = time.perf_counter()
        self._bump_diag(fed=1)

    def _report_inflight_stuck(self, c):
        """后台窗口长时间不来取事件时留一条诊断：calls 不涨说明它根本没轮询鼠标，
        多半是切前台后游戏还没被“唤醒”。"""
        if getattr(c, "_stuck_logged", False):
            return
        at = getattr(c, "inflight_at", 0.0) or 0.0
        if not at or time.perf_counter() - at < 0.8:
            return
        c._stuck_logged = True
        calls = None
        try:
            hdr = c.read_header()
            if hdr:
                calls = struct.unpack_from("<Q", hdr, D_CALLS)[0]
        except Exception:
            pass
        self.log("鼠标同步：后台窗口 PID %d 迟迟不读取鼠标事件（已等待 %.1f 秒，calls=%s），"
                 "游戏可能还没恢复鼠标轮询" % (
                     c.pid, time.perf_counter() - at, "未知" if calls is None else calls))

    def _sync_rbutton_state(self, feeds, down_only=False):
        """用物理右键状态校准门控（Raw Input 状态优先，回落 GetAsyncKeyState）。
        `down_only=True` 只补“按住”这一侧（用在消费事件之前），否则只补“松开”（用在之后），
        避免打乱同一批事件里的先后顺序。"""
        down = bool(getattr(self, "_raw_rbutton_down", False))
        if not down:
            try:
                down = bool(user32.GetAsyncKeyState(0x02) & 0x8000)
            except Exception:
                return  # 读不到时保留原值，不清门控
        if down_only and not down:
            return
        if not down_only and down:
            return
        self._apply_rbutton_state(down, feeds)

    def _bump_diag(self, raw=0, fed=0, motion=0):
        if not raw and not fed and not motion:
            return
        with self.lock:
            if raw:
                self._diag["raw_events"] += raw
            if fed:
                self._diag["fed_events"] += fed
            if motion:
                self._diag["motion_events"] += motion

    def _client_diag(self):
        """每个注入客户端的收发计数：calls 涨说明游戏在轮询，feed 涨说明事件被吃掉了。"""
        out = []
        try:
            with self._clients_lock:
                clients = list(self._clients.values())
        except Exception:
            return out
        for c in clients:
            item = {
                "pid": int(getattr(c, "pid", 0) or 0),
                "role": str(getattr(c, "role", "") or ""),
                "queue": len(getattr(c, "queue", ()) or ()),
                "inflight": getattr(c, "inflight", None) is not None,
                "pending_dx": int(getattr(c, "pending_dx", 0) or 0),
                "pending_dy": int(getattr(c, "pending_dy", 0) or 0),
                "rbutton_sent": bool(getattr(c, "rbutton_sent", False)),
            }
            try:
                hdr = c.read_header()
                if hdr:
                    item["calls"] = struct.unpack_from("<Q", hdr, D_CALLS)[0]
                    item["feed"] = struct.unpack_from("<Q", hdr, D_FEED)[0]
                    item["valid"] = struct.unpack_from("<I", hdr, D_VALID)[0]
            except Exception:
                pass
            out.append(item)
        return out

    def mouse_diag(self):
        """鼠标同步诊断快照：判断“没抓到 / 没喂 / 喂了但游戏不吃”。"""
        with self.lock:
            diag = {
                "raw_events": int(self._diag["raw_events"]),
                "motion_events": int(self._diag.get("motion_events", 0)),
                "fed_events": int(self._diag["fed_events"]),
                "feed_pids": list(self._diag["feed_pids"]),
                "feed_at": float(self._diag["feed_at"]),
                "rbutton_down": bool(self._fg_rbutton_down),
                "raw_rbutton_down": bool(getattr(self, "_raw_rbutton_down", False)),
                "raw_dropped": int(self._diag.get("raw_dropped", 0)),
                "raw_queue": len(getattr(self, "_raw_events", ()) or ()),
            }
        diag["clients"] = self._client_diag()
        return diag

    # ---------- F21：DirectInput vtable 发现状态（只读诊断，不参与同步判断） ----------
    def _note_dinput_failure(self, err, now):
        """记录一次 vtable 发现失败：全局退避 + 状态聚合，避免按窗口刷屏。"""
        msg = str(err) or err.__class__.__name__
        with self.lock:
            self._dinput_fails += 1
            self._dinput_last_error = msg
            self._dinput_retry_at = now + self._dinput_retry_delay
            fails = self._dinput_fails
            self._dinput_state = ("unavailable" if fails >= self._dinput_unavailable_after
                                  else "error")
        if fails == 1:
            self.log("原生鼠标同步初始化失败：%s（%d 秒后重试，其他功能不受影响）"
                     % (msg, int(self._dinput_retry_delay)))
        elif fails == self._dinput_unavailable_after:
            self.log("原生鼠标同步暂不可用：当前系统无法创建 DirectInput 鼠标设备（%s）。"
                     "键鼠同步、自动校准 / 传送 / 邀请照常可用；程序每 %d 秒重试一次。"
                     % (msg, int(self._dinput_retry_delay)))

    def _note_dinput_ok(self):
        """vtable 发现成功：状态回到 ok，之前失败过则提示恢复一次。"""
        with self.lock:
            fails = self._dinput_fails
            self._dinput_fails = 0
            self._dinput_last_error = ""
            self._dinput_retry_at = 0.0
            self._dinput_state = "ok"
        if fails:
            self.log("原生鼠标同步已恢复（DirectInput 鼠标设备可创建）")

    def native_mouse_diag(self):
        """DirectInput vtable 发现状态快照；供 `/api/status` 与真机 4.10 判读。"""
        with self.lock:
            return {
                "state": self._dinput_state,
                "fails": int(self._dinput_fails),
                "last_error": self._dinput_last_error,
                "retry_in": round(max(0.0, self._dinput_retry_at - time.perf_counter()), 1),
            }

    def _note_hook_elapsed(self, elapsed):
        """累计一次键盘 LL 回调耗时（F20 只读诊断，不参与任何同步判断）。"""
        with self.lock:
            st = self._hook_timing
            st["calls"] += 1
            st["total"] += elapsed
            if elapsed > st["max"]:
                st["max"] = elapsed
            if elapsed > 0.005:
                st["over_5ms"] += 1
            if elapsed > 0.020:
                st["over_20ms"] += 1

    def hook_timing(self):
        """键盘 LL 回调耗时快照（毫秒）；供 /api/status 与真机 4.9 采样读取。"""
        with self.lock:
            st = dict(self._hook_timing)
        calls = int(st.get("calls", 0))
        total = float(st.get("total", 0.0))
        return {
            "calls": calls,
            "avg_ms": round(total * 1000.0 / calls, 3) if calls else 0.0,
            "max_ms": round(float(st.get("max", 0.0)) * 1000.0, 3),
            "over_5ms": int(st.get("over_5ms", 0)),
            "over_20ms": int(st.get("over_20ms", 0)),
        }

    def _post_rbutton_msg(self, hwnd, up):
        rc = wintypes.RECT()
        if user32.GetClientRect(hwnd, ctypes.byref(rc)):
            cx, cy = (rc.right - rc.left) // 2, (rc.bottom - rc.top) // 2
            lparam = ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)
        else:
            lparam = 0
        if up:
            user32.PostMessageW(hwnd, WM_RBUTTONUP, 0, lparam)
        else:
            user32.PostMessageW(hwnd, WM_RBUTTONDOWN, MK_RBUTTON, lparam)

    def _post_wheel_msg(self, hwnd, data):
        rc = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            sx, sy = (rc.left + rc.right) // 2, (rc.top + rc.bottom) // 2
            lparam = ((sy & 0xFFFF) << 16) | (sx & 0xFFFF)
        else:
            lparam = 0
        wparam = ((data & 0xFFFF) << 16)
        user32.PostMessageW(hwnd, WM_MOUSEWHEEL, wparam, lparam)

    # ---------- 镜头校准用的临时右键保持（只作用于后台跟随窗口） ----------
    def _client_for(self, hwnd):
        with self._clients_lock:
            return self._clients.get(hwnd)

    def camera_hold_begin(self, hwnd):
        """为镜头校准临时按住目标窗口右键：只对已注入的后台跟随窗口生效，前台窗口绝不代按。"""
        if not hwnd or hwnd == user32.GetForegroundWindow():
            return False
        c = self._client_for(hwnd)
        if c is None or getattr(c, "role", "") != "feed":
            return False
        if self._fg_rbutton_down or getattr(c, "rbutton_sent", False):
            return False
        c.calib_hold = True
        # 标记成“已按下”：让 _remove_client / 传送隔离 / _release_client_rbutton 这些既有出口
        # 能识别并补发抬起，避免保活期间窗口被移除后游戏端残留右键按下
        c.rbutton_sent = True
        c.queue.append((13, 0x80, "rbuttondown", None))
        with self.lock:
            self._camera_hold.add(hwnd)
        return True

    def camera_feed(self, hwnd, dx, dy, wheel_notches=0):
        """向正在被镜头校准按住的窗口喂相对位移与滚轮（与真实视角同步同一出口）。"""
        c = self._client_for(hwnd)
        if c is None or not getattr(c, "calib_hold", False):
            return False
        if dx:
            c.pending_dx += int(dx)
        if dy:
            c.pending_dy += int(dy)
        if wheel_notches:
            c.queue.append((8, (int(wheel_notches) * 120) & 0xFFFFFFFF, "wheel", None))
        return True

    def camera_wheel(self, hwnd, notches):
        """向后台跟随窗口喂滚轮（相机距离校准用）：不需要伪造右键，因此可在视角拖动期间工作。"""
        c = self._client_for(hwnd)
        if c is None or getattr(c, "role", "") != "feed":
            return False
        if notches:
            c.queue.append((8, (int(notches) * 120) & 0xFFFFFFFF, "wheel", None))
        return True

    def camera_nudge(self, hwnd, dx, dy):
        """真人按住右键时补一点相对位移：游戏已处于拖动状态，无需再伪造按下，也不会打断镜像。"""
        c = self._client_for(hwnd)
        if c is None or getattr(c, "role", "") != "feed":
            return False
        if not (getattr(c, "calib_hold", False) or getattr(c, "rbutton_sent", False)):
            return False
        if dx:
            c.pending_dx += int(dx)
        if dy:
            c.pending_dy += int(dy)
        return True

    def camera_hold_end(self, hwnd):
        """结束镜头校准的临时按住：先补发未发出的位移，再按真人右键状态收尾（幂等）。
        真人仍按住右键时补“按下”而不是“抬起”，否则该窗口此后收不到拖动（
        _apply_rbutton_state 在状态未变时不会补发）。"""
        with self.lock:
            self._camera_hold.discard(hwnd)
        c = self._client_for(hwnd)
        if c is None or not getattr(c, "calib_hold", False):
            return
        try:
            # 先冲洗位移再清标志：标志一清，空队列时的门控分支会直接把 pending 归零
            self._flush_pending_axes([c])
        except Exception:
            pass
        c.calib_hold = False
        if self._fg_rbutton_down:
            c.queue.append((13, 0x80, "rbuttondown", None))
            c.rbutton_sent = True
        else:
            c.queue.append((13, 0x00, None, "rbuttonup"))
            c.rbutton_sent = False

    def camera_hold_release_all(self, reason=""):
        for hwnd in list(self._camera_hold):
            try:
                self.camera_hold_end(hwnd)
            except Exception:
                pass
        with self.lock:
            self._camera_hold.clear()


class CameraCalibrator:
    """镜头/相机距离自动校准：只读主/从镜头数据，偏差超阈值时向后台跟随者补发相对鼠标与滚轮。"""

    def __init__(self, engine):
        self.engine = engine
        self._thread = None
        self._stop = threading.Event()
        self._memory = {}      # pid -> FF14Memory
        self._fail_until = {}  # pid -> 下次允许重连时间
        self._states = {}      # hwnd -> 状态字典
        self._last_fg = None
        self._sync_since = 0.0
        self._main_cam = None  # (dh, dv, dist)
        self._main_steady = False   # 视角通路：主号松手且视角安静
        self._view_move_at = 0.0    # 最近一次主号视角转动时间
        self._dist_move_at = 0.0    # 最近一次主号滚轮/距离变化时间
        self._last_msg = 0.0
        self._last_msg_text = ""
        self._last_fail = 0.0
        self._last_fail_text = ""

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="keysync-camera-calib",
                                        daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        th = self._thread
        if th is not None:
            th.join(1.5)
        self._thread = None
        self.reset_state("")
        for mem in list(self._memory.values()):
            try:
                mem.close()
            except Exception:
                pass
        self._memory.clear()
        self._fail_until.clear()
        self._states.clear()

    def reset_state(self, reason="", soft=False):
        """所有出口统一收尾：解除临时右键、清两条通路的对齐进度（幂等）。
        soft=True 用于读图/条件不满足等临时暂停，不追加失败静默。"""
        try:
            self.engine.camera_hold_release_all(reason)
        except Exception:
            pass
        now = time.perf_counter()
        for st in self._states.values():
            if st.get("engaged"):
                st["engaged"] = False
                if not soft:
                    st["cooldown"] = now + CAMERA_FAIL_COOLDOWN
            st["rounds"] = 0
            st["hold_until"] = 0.0
            st["excess_since"] = 0.0
            st["sent"] = None
            if st.get("dist_engaged"):
                st["dist_engaged"] = False
                if not soft:
                    st["dist_cooldown"] = now + CAMERA_FAIL_COOLDOWN
            st["dist_rounds"] = 0
            st["dist_settle_until"] = 0.0
            st["dist_excess_since"] = 0.0
            st["view_fails"] = 0
            st["dist_fails"] = 0
            st["giveup_view"] = False
            st["giveup_dist"] = False
            st["giveup_until_view"] = 0.0
            st["giveup_until_dist"] = 0.0
            st["servo"] = False
            st["dist_last_err"] = None
        self._main_cam = None
        self._main_steady = False
        self._view_move_at = 0.0
        self._dist_move_at = 0.0

    def disengage_window(self, hwnd, reason=""):
        st = self._states.get(hwnd)
        try:
            self.engine.camera_hold_end(hwnd)
        except Exception:
            pass
        if st is None:
            return
        now = time.perf_counter()
        if st.get("engaged"):
            st["engaged"] = False
            st["cooldown"] = now + CAMERA_FAIL_COOLDOWN
        if st.get("dist_engaged"):
            st["dist_engaged"] = False
            st["dist_cooldown"] = now + CAMERA_FAIL_COOLDOWN

    # ---------- 主循环 ----------
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                self._log_fail("镜头校准异常：%s" % e)
                self.reset_state("异常")
            self._stop.wait(CAMERA_TICK)

    def _tick(self):
        eng = self.engine
        with eng.lock:
            enabled = bool(eng.enabled and eng.calib_camera_enabled)
            targets = [h for h in eng.targets if user32.IsWindow(h)]
            follow = eng.follow_mode
            parked = set(eng.parked)
            teleport_held = set(eng._teleport_hold)
            calibrating = set(eng.calibrating)
            thresholds = dict(eng.calib_camera_thresholds)
            rbutton = bool(eng._fg_rbutton_down)
        now = time.perf_counter()
        fg = user32.GetForegroundWindow()
        if fg != self._last_fg:
            self._last_fg = fg
            self.reset_state("主号切换")
            self._sync_since = 0.0
        if not enabled or follow or fg not in targets or len(targets) < 2:
            self.reset_state("条件不满足", soft=True)
            self._sync_since = 0.0
            self._set_status("")
            return
        main = self._snapshot(fg)
        if not main or not main.get("ok") or not main.get("loaded"):
            self.reset_state("读取主号失败", soft=True)
            self._set_status("")
            return
        if main.get("dir_v") is None or main.get("cam_dist") is None:
            self.reset_state("镜头字段不可用", soft=True)
            self._set_status("镜头校准不可用：读不到主号的俯仰/相机距离（游戏更新后偏移可能失效）")
            return
        if not self._sync_since:
            self._sync_since = now
        self._update_main_steady(main, now, rbutton)
        view_quiet = self._main_steady
        dist_quiet = (now - self._dist_move_at) >= CAMERA_DIST_QUIET
        th = {
            "yaw_t": math.radians(thresholds.get("yaw_trigger", 15.0)),
            "yaw_d": math.radians(thresholds.get("yaw_dead", 5.0)),
            "pitch_t": math.radians(thresholds.get("pitch_trigger", 20.0)),
            "pitch_d": math.radians(thresholds.get("pitch_dead", 7.0)),
            "dist_ratio": dist_trigger_ratio(main.get("territory"), thresholds),
        }

        status = ""
        for h in targets:
            if h == fg:
                continue
            st = self._state(h)
            if h in teleport_held:
                self.disengage_window(h, "自动传送中")
                continue
            if h in parked:
                self.disengage_window(h, "定点留守中")
                continue
            if h in calibrating:
                self.disengage_window(h, "坐标校准中")
                continue
            if user32.IsIconic(h):
                self.disengage_window(h, "窗口已最小化")
                continue
            snap = self._snapshot(h)
            if not snap or not snap.get("ok"):
                self.disengage_window(h, "读取跟随者失败")
                continue
            if not snap.get("loaded") or snap.get("territory") != main.get("territory"):
                self.disengage_window(h, "不在同一地图")
                st["init_done"] = False
                st["dist_init_done"] = False
                st["dead_seen"] = None
                continue
            if snap.get("teleporting"):
                self.disengage_window(h, "传送/读图中")
                continue
            if snap.get("dir_v") is None or snap.get("cam_dist") is None:
                self.disengage_window(h, "镜头字段不可用")
                continue
            client = eng._client_for(h)
            if client is None or getattr(client, "role", "") != "feed":
                self.disengage_window(h, "未注入")
                status = "镜头校准不可用：需同时开启鼠标视角同步（跟随窗口未注入）"
                continue
            # 死亡→存活：复活后两条通路都做一次完整对齐，并解除之前的放弃状态
            dead = snap.get("dead")
            if dead is True:
                if st.get("engaged"):
                    self._finish_view(h, st, now, ok=None)
                if st.get("dist_engaged"):
                    self._finish_dist(h, st, now, ok=None)
                st["dead_seen"] = True
            elif dead is False and st.get("dead_seen"):
                st["dead_seen"] = False
                st["respawn"] = True
                st["giveup_view"] = False
                st["view_fails"] = 0
                st["dist_init_done"] = False
                st["giveup_dist"] = False
                st["dist_fails"] = 0

            msg = self._tick_view(h, st, client, snap, main, now, th, view_quiet)
            if msg:
                status = msg
            msg = self._tick_dist(h, st, client, snap, main, now, th, dist_quiet)
            if msg:
                status = msg
        self._set_status(status)

    # ---------- 视角通路（需要伪造右键，只在主号松手时工作） ----------
    def _tick_view(self, hwnd, st, client, snap, main, now, th, quiet):
        yaw_err = _wrap_pi(main["dir_h"] - snap["dir_h"])
        pitch_err = (_clamp(main["dir_v"], CAMERA_PITCH_MIN, CAMERA_PITCH_MAX)
                     - snap["dir_v"])
        in_dead = abs(yaw_err) <= th["yaw_d"] and abs(pitch_err) <= th["pitch_d"]

        if not quiet:
            # 主号正按着右键（或视角刚动过）：游戏本来就处于拖动状态，
            # 直接补一点相对位移把跟随窗口拉回来，不伪造按下、不定轮次。
            if st["engaged"]:
                self._finish_view(hwnd, st, now, ok=None)
            return self._servo_view(hwnd, st, client, yaw_err, pitch_err)

        st["servo"] = False
        if st["engaged"]:
            if in_dead:
                self._finish_view(hwnd, st, now, ok=True)
                return ""
            if (now - st["started"] > CAMERA_ALIGN_TIMEOUT
                    or st["rounds"] >= st["round_limit"]):
                self._finish_view(hwnd, st, now, ok=False)
                self._log_fail("镜头校准未在限定时间内收敛（窗口 PID %d），已停止；"
                               "请确认该窗口鼠标视角同步是否生效" % window_pid(hwnd))
                return ""
            res = self._step(hwnd, st, client, yaw_err, pitch_err, snap, now)
            if res == "no-inject":
                self._finish_view(hwnd, st, now, ok=False)
                return "镜头校准不可用：后台窗口未能注入鼠标（请检查鼠标视角同步）"
            return "镜头校准中：朝向 %.0f°、俯仰 %.0f°" % (
                math.degrees(abs(yaw_err)), math.degrees(abs(pitch_err)))

        if self._giveup_blocked(st, "view", now) or now < st["cooldown"]:
            return ""
        need = False
        initial = False
        if st.get("respawn"):
            st["respawn"] = False
            need = initial = True
        if not st["init_done"]:
            if now - self._sync_since >= CAMERA_INIT_SETTLE:
                st["init_done"] = True
                if not in_dead:
                    need = initial = True
        elif not initial and (abs(yaw_err) > th["yaw_t"] or abs(pitch_err) > th["pitch_t"]):
            if not st["excess_since"]:
                st["excess_since"] = now
            elif now - st["excess_since"] >= CAMERA_CONFIRM:
                need = True
        elif not initial:
            st["excess_since"] = 0.0
        if not need:
            return ""
        st["engaged"] = True
        st["started"] = now
        st["rounds"] = 0
        st["excess_since"] = 0.0
        st["sent"] = None
        st["round_limit"] = CAMERA_INIT_ROUNDS if initial else CAMERA_ALIGN_ROUNDS
        self._log("镜头校准开始：跟随窗口 PID %d（偏差 朝向 %.0f° / 俯仰 %.0f°）"
                  % (window_pid(hwnd), math.degrees(abs(yaw_err)),
                     math.degrees(abs(pitch_err))), force=True)
        res = self._step(hwnd, st, client, yaw_err, pitch_err, snap, now)
        if res == "no-inject":
            self._finish_view(hwnd, st, now, ok=False)
            return "镜头校准不可用：后台窗口未能注入鼠标（请检查鼠标视角同步）"
        return ""

    def _servo_view(self, hwnd, st, client, yaw_err, pitch_err):
        """连续跟随：真人按着右键时每 tick 补一点位移，不用伪造按下、无轮次与静默期。"""
        if not getattr(client, "rbutton_sent", False):
            return ""
        if abs(yaw_err) <= CAMERA_SERVO_DEAD and abs(pitch_err) <= CAMERA_SERVO_DEAD:
            st["servo"] = False
            return ""
        px = int(max(-CAMERA_SERVO_MAX_PX,
                     min(CAMERA_SERVO_MAX_PX, -yaw_err / max(1e-6, st["gain_h"]))))
        py = int(max(-CAMERA_SERVO_MAX_PX,
                     min(CAMERA_SERVO_MAX_PX, -pitch_err / max(1e-6, st["gain_v"]))))
        if not px and not py:
            return ""
        if not self.engine.camera_nudge(hwnd, px, py):
            return ""
        st["servo"] = True
        return "镜头跟随微调中：朝向 %.0f°、俯仰 %.0f°" % (
            math.degrees(abs(yaw_err)), math.degrees(abs(pitch_err)))

    @staticmethod
    def _giveup_blocked(st, prefix, now):
        """放弃状态到点自动解除，避免“只有换图/复活才恢复”的过保守行为。"""
        if not st["giveup_" + prefix]:
            return False
        if now < st["giveup_until_" + prefix]:
            return True
        st["giveup_" + prefix] = False
        st[prefix + "_fails"] = 0
        return False

    # ---------- 距离通路（只滚轮，不看主号视角是否安静） ----------
    def _tick_dist(self, hwnd, st, client, snap, main, now, th, quiet):
        target = _clamp(main["cam_dist"], CAMERA_DIST_MIN, CAMERA_DIST_MAX)
        err = target - snap["cam_dist"]
        trig, dead = dist_thresholds(th["dist_ratio"], target)

        if st["dist_engaged"]:
            if abs(err) <= dead:
                self._finish_dist(hwnd, st, now, ok=True)
                return ""
            if now - st["dist_started"] > CAMERA_DIST_TIMEOUT:
                self._finish_dist(hwnd, st, now, ok=False)
                return ""
            if now < st["dist_settle_until"]:
                return "镜头距离校准中：差 %.2f" % abs(err)
            return self._dist_round(hwnd, st, err, now)

        if self._giveup_blocked(st, "dist", now) or now < st["dist_cooldown"]:
            return ""
        if not quiet:
            st["dist_excess_since"] = 0.0
            return ""
        place = _horizontal_distance(main.get("pos"), snap.get("pos"))
        if place is None or place > CAMERA_DIST_ALIGN_RANGE:
            st["dist_excess_since"] = 0.0
            return ""
        need = False
        if not st["dist_init_done"]:
            if now - self._sync_since >= CAMERA_INIT_SETTLE:
                st["dist_init_done"] = True
                need = abs(err) > dead
        elif abs(err) > trig:
            if not st["dist_excess_since"]:
                st["dist_excess_since"] = now
            elif now - st["dist_excess_since"] >= CAMERA_DIST_CONFIRM:
                need = True
        else:
            st["dist_excess_since"] = 0.0
        if not need:
            return ""
        st["dist_engaged"] = True
        st["dist_started"] = now
        st["dist_rounds"] = 0
        st["dist_excess_since"] = 0.0
        st["dist_settle_until"] = 0.0
        self._log("镜头距离校准开始：跟随窗口 PID %d（差 %.2f）" % (window_pid(hwnd), abs(err)),
                  force=True)
        return self._dist_round(hwnd, st, err, now)

    def _dist_round(self, hwnd, st, err, now):
        prev = st.get("dist_last_err")
        if prev is not None and abs(err) > abs(prev) + CAMERA_DIST_STEP:
            # 上一轮滚完偏差反而更大：说明倍率打过头了，按窗口下调一半再试
            st["wheel_gain"] = max(CAMERA_DIST_GAIN_MIN, st["wheel_gain"] / 2.0)
            self._log_fail("镜头距离校准：窗口 PID %d 单轮过冲，滚轮倍率下调到 %.1f 倍"
                           % (window_pid(hwnd), st["wheel_gain"]))
        notches = self._wheel_notches(err, st["wheel_gain"])
        notches = max(-CAMERA_DIST_TICK_MAX, min(CAMERA_DIST_TICK_MAX, notches))
        if not notches:
            self._finish_dist(hwnd, st, now, ok=True)
            return ""
        if not self.engine.camera_wheel(hwnd, -notches):
            self._finish_dist(hwnd, st, now, ok=False)
            return "镜头校准不可用：后台窗口未能注入鼠标（请检查鼠标视角同步）"
        st["dist_last_err"] = err
        st["dist_rounds"] += 1
        st["dist_settle_until"] = now + CAMERA_DIST_SETTLE
        return "镜头距离校准中：差 %.2f" % abs(err)

    @staticmethod
    def _wheel_notches(err, gain=1.0):
        """距离误差（格）换算成滚轮格数：需要拉远为正，调用方取负后下发。"""
        n = int(round(err / CAMERA_DIST_STEP * gain))
        return max(-CAMERA_WHEEL_MAX_STEP, min(CAMERA_WHEEL_MAX_STEP, n))

    def _step(self, hwnd, st, client, yaw_err, pitch_err, snap, now):
        """视角通路的一轮小步修正：到点先松手并结算上一轮的实际增益，再发下一轮。"""
        if getattr(client, "calib_hold", False):
            if now < st.get("hold_until", 0.0):
                return "holding"
            self.engine.camera_hold_end(hwnd)
            self._settle_gain(st, snap)
            st["rounds"] += 1
            return "released"
        # 新一轮：先临时按住该窗口右键，再喂相对位移（游戏只有在右键按住时才转镜头）
        if not self.engine.camera_hold_begin(hwnd):
            return "no-inject"
        px = -yaw_err / max(1e-6, st["gain_h"])
        py = -pitch_err / max(1e-6, st["gain_v"])
        cap = CAMERA_STEP_MAX_RAD / max(1e-6, min(st["gain_h"], st["gain_v"]))
        px = int(max(-cap, min(cap, px)))
        py = int(max(-cap, min(cap, py)))
        if not self.engine.camera_feed(hwnd, px, py):
            return "no-inject"
        st["sent"] = {
            "px": px, "py": py,
            "dh": snap.get("dir_h"), "dv": snap.get("dir_v"),
        }
        st["hold_until"] = now + CAMERA_HOLD_SEC
        return "sent"

    def _settle_gain(self, st, snap):
        """用一轮的实际响应自适应修正“像素→角度”系数（两个账号灵敏度不同也能收敛）。"""
        sent = st.get("sent")
        st["sent"] = None
        if not sent:
            return
        if sent.get("px") and abs(sent["px"]) >= 30 and sent.get("dh") is not None:
            actual = _wrap_pi(snap.get("dir_h", 0.0) - sent["dh"])
            if abs(actual) > 0.004:
                g = -actual / sent["px"]
                if 0.0004 <= g <= 0.01:
                    st["gain_h"] = 0.7 * st["gain_h"] + 0.3 * g
        if sent.get("py") and abs(sent["py"]) >= 30 and sent.get("dv") is not None:
            actual = snap.get("dir_v", 0.0) - sent["dv"]
            if abs(actual) > 0.004:
                g = -actual / sent["py"]
                if 0.0004 <= g <= 0.01:
                    st["gain_v"] = 0.7 * st["gain_v"] + 0.3 * g

    def _finish_view(self, hwnd, st, now, ok):
        """视角通路收尾：ok=True 成功 / False 失败 / None 中止（不算失败）。"""
        try:
            self.engine.camera_hold_end(hwnd)
        except Exception:
            pass
        st["engaged"] = False
        st["rounds"] = 0
        st["hold_until"] = 0.0
        st["excess_since"] = 0.0
        st["sent"] = None
        st["round_limit"] = CAMERA_ALIGN_ROUNDS
        if ok is None:
            st["cooldown"] = now + CAMERA_ABORT_COOLDOWN
            return
        st["cooldown"] = now + (CAMERA_OK_COOLDOWN if ok else CAMERA_FAIL_COOLDOWN)
        if ok:
            st["view_fails"] = 0
            return
        st["view_fails"] += 1
        if st["view_fails"] >= CAMERA_FAIL_GIVEUP:
            st["giveup_view"] = True
            st["giveup_until_view"] = now + CAMERA_GIVEUP_RETRY_VIEW
            self._log_fail("镜头校准：窗口 PID %d 连续 %d 次未收敛，已暂停该窗口的视角校准"
                           "（%d 秒后或换图/复活再试）"
                           % (window_pid(hwnd), st["view_fails"], int(CAMERA_GIVEUP_RETRY_VIEW)))

    def _finish_dist(self, hwnd, st, now, ok):
        """距离通路收尾：ok=True 成功 / False 失败 / None 中止（不算失败）。"""
        st["dist_engaged"] = False
        st["dist_rounds"] = 0
        st["dist_settle_until"] = 0.0
        st["dist_excess_since"] = 0.0
        st["dist_last_err"] = None
        if ok is None:
            return
        st["dist_cooldown"] = now + (CAMERA_DIST_COOLDOWN if ok else CAMERA_FAIL_COOLDOWN)
        if ok:
            st["dist_fails"] = 0
            return
        st["dist_fails"] += 1
        if st["dist_fails"] >= CAMERA_FAIL_GIVEUP:
            st["giveup_dist"] = True
            st["giveup_until_dist"] = now + CAMERA_GIVEUP_RETRY_DIST
            self._log_fail("镜头距离校准：窗口 PID %d 连续 %d 次未收敛（多为地形压近），"
                           "已暂停该窗口的距离校准（%d 秒后或换图/复活再试）"
                           % (window_pid(hwnd), st["dist_fails"], int(CAMERA_GIVEUP_RETRY_DIST)))

    # ---------- 主号视角安静判定 ----------
    def _update_main_steady(self, main, now, rbutton=False):
        """主号视角是否“安静”（右键松开且视角没有转动）；距离通路不依赖该判定。"""
        cur = (main.get("dir_h"), main.get("dir_v"), main.get("cam_dist"))
        prev = self._main_cam
        self._main_cam = cur
        if prev is None:
            self._view_move_at = now
            self._dist_move_at = now
            self._main_steady = False
            return
        if (abs(_wrap_pi(cur[0] - prev[0])) > CAMERA_STEADY_EPS
                or abs(cur[1] - prev[1]) > CAMERA_STEADY_EPS):
            self._view_move_at = now
        if abs(cur[2] - prev[2]) > CAMERA_DIST_EPS:
            self._dist_move_at = now
        self._main_steady = (not rbutton) and (now - self._view_move_at) >= CAMERA_STEADY

    # ---------- 状态 / 读取 ----------
    def _state(self, hwnd):
        st = self._states.get(hwnd)
        if st is None:
            st = {
                "engaged": False, "started": 0.0, "rounds": 0, "cooldown": 0.0,
                "hold_until": 0.0, "excess_since": 0.0, "dead_seen": None,
                "init_done": False, "respawn": False, "sent": None,
                "round_limit": CAMERA_ALIGN_ROUNDS,
                "gain_h": CAMERA_GAIN_H, "gain_v": CAMERA_GAIN_V,
                "view_fails": 0, "giveup_view": False, "giveup_until_view": 0.0,
                "servo": False,
                "dist_engaged": False, "dist_started": 0.0, "dist_rounds": 0,
                "dist_cooldown": 0.0, "dist_settle_until": 0.0, "dist_excess_since": 0.0,
                "dist_init_done": False, "dist_fails": 0, "giveup_dist": False,
                "giveup_until_dist": 0.0, "wheel_gain": CAMERA_DIST_WHEEL_GAIN,
                "dist_last_err": None,
            }
            self._states[hwnd] = st
        return st

    def _snapshot(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.snapshot()
        except Exception as e:
            pid = getattr(mem, "pid", None)
            try:
                mem.close()
            except Exception:
                pass
            if pid:
                self._memory.pop(pid, None)
                self._fail_until[pid] = time.perf_counter() + 3.0
            self._log_fail("镜头校准：读取快照失败：%s" % e)
            return None

    def _memory_for(self, hwnd):
        pid = window_pid(hwnd)
        if not pid:
            return None
        mem = self._memory.get(pid)
        if mem is not None:
            return mem
        until = self._fail_until.get(pid)
        if until is not None and time.perf_counter() < until:
            return None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
        except Exception as e:
            self._fail_until[pid] = time.perf_counter() + 5.0
            self._log_fail("镜头校准：连接 PID %d 失败：%s" % (pid, e))
            return None
        self._memory[pid] = mem
        return mem

    def _set_status(self, text):
        try:
            if text == getattr(self.engine, "calib_camera_status", None):
                return
            self.engine.calib_camera_status = text
            self.engine.events.put(("camera_calib", text))
        except Exception:
            pass

    def _log(self, msg, force=False):
        now = time.perf_counter()
        if not force and msg == self._last_msg_text and now - self._last_msg < 3.0:
            return
        self._last_msg = now
        self._last_msg_text = msg
        self.engine.log(msg)

    def _log_fail(self, msg):
        now = time.perf_counter()
        if msg == self._last_fail_text and now - self._last_fail < 15.0:
            return
        self._last_fail = now
        self._last_fail_text = msg
        self.engine.log(msg)


def _clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def _horizontal_distance(a, b):
    """两个坐标快照的水平距离（码）；任一不可用时返回 None。"""
    try:
        return math.hypot(float(a[0]) - float(b[0]), float(a[2]) - float(b[2]))
    except (TypeError, IndexError, ValueError):
        return None


def dist_trigger_ratio(territory, thresholds):
    """距离校准触发比例：开放世界用配置值（默认 35%），副本/室内等受限空间用更严格的 15%。"""
    try:
        open_ratio = float(thresholds.get("dist_trigger", CAMERA_DIST_RATIO_OPEN * 100.0)) / 100.0
    except (TypeError, ValueError):
        open_ratio = CAMERA_DIST_RATIO_OPEN
    open_ratio = max(0.05, min(1.0, open_ratio))
    if is_open_world_territory(territory):
        return open_ratio
    return min(CAMERA_DIST_RATIO_RESTRICTED, open_ratio)


def dist_thresholds(ratio, target):
    """距离通路的 (触发阈值, 死区)，单位为格；带绝对下限，避免小距离时来回滚。"""
    ref = max(1.0, abs(target))
    trig = max(ratio * ref, CAMERA_DIST_MIN_NOTCHES * CAMERA_DIST_STEP)
    dead = max(ratio * CAMERA_DIST_DEAD_RATIO * ref, CAMERA_DIST_STEP)
    return trig, dead


class AutoCalibrator:
    """自动校准：读取主号与跟随者坐标，偏差超阈值时短暂接管跟随者走位纠偏。"""

    def __init__(self, engine):
        self.engine = engine
        self._thread = None
        self._stop = threading.Event()
        self._memory = {}   # pid -> FF14Memory
        self._states = {}   # hwnd -> 状态字典
        self._trail = collections.deque(maxlen=400)  # 主号轨迹 (t, x, z)
        self._last_trail = 0.0
        self._last_msg = 0.0
        self._last_msg_text = ""
        self._last_fail = 0.0
        self._last_fail_text = ""
        self._last_fg = None       # 上一轮前台窗口，用于切换主号时重置校准状态
        self._fail_until = {}      # pid -> 连接/读取失败后的下次重试时间
        self._fail_reason = {}     # pid -> 最近一次失败原因
        self._blocked = set()      # 已释放的窗口（禁止再向其发送校准按键）
        self._grace_until = 0.0    # 切换主号后的稳定期截止时间
        self._main_pos = None      # 主号上一帧坐标（判断主号是否在移动）
        self._main_move_t = 0.0
        self._main_stationary = False

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="keysync-calibrator", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        th = self._thread
        if th is not None:
            th.join(1.5)
        self._thread = None
        self.disengage_all("")
        for mem in list(self._memory.values()):
            try:
                mem.close()
            except Exception:
                pass
        self._memory.clear()
        self._states.clear()
        self._fail_until.clear()
        self._fail_reason.clear()
        self._blocked.clear()
        self._last_fg = None

    # ---------- 主循环 ----------
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                self._log_throttle("自动校准异常：%s" % e)
            self._stop.wait(CALIB_TICK)

    def _tick(self):
        eng = self.engine
        with eng.lock:
            enabled = bool(eng.enabled and eng.calib_enabled)
            targets = [h for h in eng.targets if user32.IsWindow(h)]
            strategy = eng.calib_strategy
            limit = eng.calib_deviation
            follow = eng.follow_mode
            parked = set(eng.parked)
            teleport_held = set(eng._teleport_hold)
            auto_tp_enabled = bool(getattr(eng, "auto_teleport_enabled", False))
            auto_tp = getattr(eng, "auto_teleporter", None)
        self._blocked.clear()
        fg = user32.GetForegroundWindow()
        if fg != self._last_fg:
            prev_fg = self._last_fg
            self._last_fg = fg
            switched_main = prev_fg is not None and prev_fg in targets and fg in targets
            self.disengage_all("")
            self._main_pos = None
            self._main_move_t = 0.0
            self._main_stationary = False
            if switched_main:
                self._grace_until = time.perf_counter() + CALIB_SWITCH_GRACE
                self._log("自动校准：主号切换为 PID %d，已重置校准状态" % window_pid(fg), force=True)
        if not enabled or follow or fg not in targets or len(targets) < 2:
            self.disengage_all("条件不满足")
            self._set_status("")
            return
        main = self._snapshot(fg)
        if not main or not main.get("ok") or not main.get("loaded") or not main.get("camera"):
            self.disengage_all("读取主号坐标失败")
            self._set_status("自动校准不可用：无法读取游戏内存或镜头未就绪（请以管理员身份运行；游戏更新后特征码可能失效）")
            return
        # 房区自动校准准入：主号与跟随者同住宅区、同小区、室内外状态一致时才允许走位；
        # 跨小区/室内外不同交给房区自动传送或手动处理，避免旧版按坐标跨区走位/卡地形/打断传送。
        main_hs_status = "outside"
        main_housing = None
        try:
            main_mem = self._memory.get(window_pid(fg))
            if main_mem is not None:
                main_hs_status, main_housing = main_mem.housing_lookup()
        except Exception:
            main_hs_status, main_housing = "unavailable", None
        in_housing_zone = (
            main.get("map_id") in HOUSING_MAP_NAMES
            or int(main.get("map_id") or 0) == 0
            or main.get("territory") in HOUSING_TERRITORY_WARDS
        )
        if main_hs_status == "unavailable" and in_housing_zone:
            self.disengage_all("住宅区信息读取失败")
            self._set_status("")
            return
        if main_hs_status == "outside" and in_housing_zone:
            self.disengage_all("住宅区边界状态")
            self._set_status("")
            return
        now = time.perf_counter()
        self._update_main_motion(main, now)
        if now < self._grace_until:
            self._set_status("")
            return
        self._record_trail(main)
        status = ""
        for h in targets:
            if h == fg:
                continue
            if h in teleport_held:
                self._disengage(h, "自动传送中")
                continue
            if h in parked:
                self._disengage(h, "定点留守中")
                continue
            if user32.IsIconic(h):
                self._disengage(h, "跟随者窗口已最小化")
                continue
            snap = self._snapshot(h)
            if not snap or not snap.get("ok"):
                self._disengage(h, "读取跟随者坐标失败")
                continue
            if not snap.get("camera"):
                self._disengage(h, "跟随者镜头未就绪")
                continue
            if not snap.get("loaded") or snap["territory"] != main["territory"]:
                self._disengage(h, "不在同一地图")
                continue
            if main_hs_status == "ok":
                target_hs_status, target_housing = self._housing_for_calib(h)
                allowed, gate_reason = housing_calibration_gate(
                    main_hs_status, main_housing, target_hs_status, target_housing)
                if not allowed:
                    self._disengage(h, gate_reason)
                    continue
                main_key = main_housing.get("house_key") if isinstance(main_housing, dict) else None
                if main_key and auto_tp_enabled and auto_tp is not None:
                    try:
                        # 主号在有效房屋且自动传送开启：小号还没到同一房屋附近时让自动传送优先，避免被自动校准带走
                        if not auto_tp._target_at_house(snap, target_housing, main_key, main_housing, main):
                            self._disengage(h, "房区自动传送等待中")
                            continue
                    except Exception:
                        pass
            dist = math.hypot(snap["pos"][0] - main["pos"][0],
                              snap["pos"][2] - main["pos"][2])
            st = self._state(h)
            resume_dist = max(1.2, limit * 0.4)
            if not st["engaged"]:
                if dist <= limit:
                    if dist <= resume_dist:
                        st["cooldown"] = 0.0
                    continue
                if now < st["cooldown"]:
                    continue
                self._engage(h)
            elif dist <= resume_dist:
                self._disengage(h, "已回到阈值内")
                continue
            target = (main["pos"][0], main["pos"][2])
            if strategy == "hybrid" and dist > 10.0:
                wp = self._waypoint(snap["pos"])
                if wp is not None:
                    target = wp
            self._correct(h, snap, target, now)
            status = "自动校准中：跟随者偏差 %.1f 码" % dist
        self._set_status(status)

    def _update_main_motion(self, main, now):
        """记录主号是否在移动，用于区分“跟着主号跑”和“主号站定时原地打转”。"""
        p = (main["pos"][0], main["pos"][2])
        if self._main_pos is None or math.hypot(
                p[0] - self._main_pos[0], p[1] - self._main_pos[1]) > 0.2:
            self._main_pos = p
            self._main_move_t = now
        self._main_stationary = (now - self._main_move_t) > 0.8

    def _record_trail(self, main):
        now = time.perf_counter()
        if now - self._last_trail < CALIB_TRAIL_GAP:
            return
        self._last_trail = now
        p = main["pos"]
        if self._trail:
            _t, lx, lz = self._trail[-1]
            if abs(p[0] - lx) + abs(p[2] - lz) < 0.05:
                return
        self._trail.append((now, p[0], p[2]))
        while self._trail and now - self._trail[0][0] > CALIB_TRAIL_MAX_AGE:
            self._trail.popleft()

    # ---------- 纠偏动作 ----------
    def _correct(self, hwnd, snap, target, now):
        st = self._state(hwnd)
        if now < st["cooldown"]:
            self._stop_motion(hwnd, st)
            self._disengage(hwnd, "")
            return
        x, z = snap["pos"][0], snap["pos"][2]
        dx, dz = target[0] - x, target[1] - z
        remain = math.hypot(dx, dz)
        if remain <= CALIB_STOP_DIST:
            self._stop_motion(hwnd, st)
            return
        # 主号站定时，若持续无法靠近目标（被挡、原地打转、视角被外部输入干扰），中止接管避免无限“左右看”
        last_target = st.get("last_target")
        if last_target is None or math.hypot(target[0] - last_target[0],
                                             target[1] - last_target[1]) > 0.5:
            st["last_target"] = (target[0], target[1])
            st["best_dist"] = remain
            st["best_dist_t"] = now
        elif remain < st["best_dist"] - 0.25:
            st["best_dist"] = remain
            st["best_dist_t"] = now
        if self._main_stationary and now - st["best_dist_t"] > 2.5:
            self._stop_motion(hwnd, st)
            st["cooldown"] = now + CALIB_STUCK_COOLDOWN
            self._disengage(hwnd, "")
            self._log("自动校准：长时间无法靠近目标（可能被地形或其他输入干扰），已归还控制并暂停自动走位 %d 秒；请手动挪一下或稍等" % int(CALIB_STUCK_COOLDOWN),
                      force=True)
            return
        desired = math.atan2(-dx, -dz)  # 实测：W 位移方向 = (-sin(DirH), -cos(DirH))
        err = _wrap_pi(desired - snap["dir_h"])

        # 方向键转向使用滞回阈值，并允许在按住 W 行走时同时微调方向（边走边转）
        cur_turn = st["turn_key"]
        if cur_turn:
            need = 0 if abs(err) <= CALIB_TURN_STOP else (VK_LEFT if err > 0 else VK_RIGHT)
        else:
            need = (VK_LEFT if err > 0 else VK_RIGHT) if abs(err) > CALIB_TURN_START else 0
        if need != cur_turn:
            if cur_turn:
                self._key(hwnd, cur_turn, False)
            if need:
                self._key(hwnd, need, True)
            st["turn_key"] = need

        # 只有大角度偏差才停下原地转；小偏差保持 W 连续按住，避免“走一下停一下”
        if st["w"]:
            want_walk = abs(err) <= CALIB_TURN_PIVOT
        else:
            want_walk = abs(err) <= CALIB_TURN_WALK_ON
        if want_walk and not st["w"]:
            self._key(hwnd, VK_W, True)
            st["w"] = True
            st["progress_t"] = now
            st["progress_pos"] = (x, z)
        elif not want_walk and st["w"]:
            self._stop_walk(hwnd, st)

        if st["w"] and now - st["progress_t"] >= 1.0:
            if math.hypot(x - st["progress_pos"][0], z - st["progress_pos"][1]) < 0.30:
                self._stop_motion(hwnd, st)
                st["cooldown"] = now + CALIB_STUCK_COOLDOWN
                # 先归还控制（恢复键盘镜像），冷却结束后再由偏差重新触发接管
                self._disengage(hwnd, "")
                self._log("自动校准：跟随者被地形挡住，已归还控制并暂停自动走位 %d 秒；请手动挪一下或稍等" % int(CALIB_STUCK_COOLDOWN),
                          force=True)
            else:
                st["progress_t"] = now
                st["progress_pos"] = (x, z)

    def _stop_turn(self, hwnd, st):
        vk = st.get("turn_key")
        if vk:
            self._key(hwnd, vk, False)
            st["turn_key"] = 0

    def _stop_motion(self, hwnd, st):
        self._stop_walk(hwnd, st)
        self._stop_turn(hwnd, st)

    def _stop_walk(self, hwnd, st):
        if st["w"]:
            self._key(hwnd, VK_W, False)
            st["w"] = False

    def _key(self, hwnd, vk, down):
        if down and hwnd in self._blocked:
            return
        if not user32.IsWindow(hwnd):
            return
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        ext = vk in (VK_LEFT, VK_RIGHT, 0x26, 0x28)
        try:
            post_key_message(hwnd, vk, scan, ext, False, not down)
        except Exception:
            pass

    # ---------- 接管/归还 ----------
    def _engage(self, hwnd):
        st = self._state(hwnd)
        if st["engaged"]:
            return
        st["engaged"] = True
        st["best_dist"] = None
        st["best_dist_t"] = time.perf_counter()
        st["last_target"] = None
        self.engine.begin_calibration(hwnd)
        self._log("自动校准：跟随者偏差超出阈值，开始短暂接管走位", force=True)

    def _disengage(self, hwnd, reason=""):
        st = self._state(hwnd)
        if not st["engaged"]:
            return
        self._stop_motion(hwnd, st)
        st["engaged"] = False
        self.engine.end_calibration(hwnd)
        if reason:
            self._log("自动校准：已归还控制（%s）" % reason, force=True)

    def disengage_all(self, reason=""):
        for hwnd in list(self._states.keys()):
            try:
                self._disengage(hwnd, reason)
            except Exception:
                pass
        self._trail.clear()

    def disengage_window(self, hwnd, reason=""):
        """只让指定跟随窗口归还校准控制（自动传送只隔离目标窗口，不影响其他跟随者）。"""
        self._disengage(hwnd, reason)

    def release_window(self, hwnd, reason=""):
        """目标窗口被取消勾选或关闭时，立即释放校准按键并移除接管状态。"""
        self._blocked.add(hwnd)
        st = self._states.pop(hwnd, None)
        if st is None:
            self.engine.end_calibration(hwnd)
            return
        self._stop_motion(hwnd, st)
        was_engaged = st["engaged"]
        st["engaged"] = False
        self.engine.end_calibration(hwnd)
        if was_engaged and reason:
            self._log("自动校准：已归还控制（%s）" % reason, force=True)

    def _state(self, hwnd):
        st = self._states.get(hwnd)
        if st is None:
            st = {
                "engaged": False, "w": False, "turn_key": 0,
                "cooldown": 0.0, "progress_t": 0.0, "progress_pos": (0.0, 0.0),
                "best_dist": None, "best_dist_t": 0.0, "last_target": None,
            }
            self._states[hwnd] = st
        return st

    # ---------- 读取 ----------
    def _snapshot(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.snapshot()
        except Exception as e:
            self._log_fail("自动校准：读取坐标失败：%s" % e)
            try:
                mem.close()
            except Exception:
                pass
            pid = getattr(mem, "pid", None)
            if pid:
                self._memory.pop(pid, None)
                self._fail_until[pid] = time.perf_counter() + CALIB_READ_BACKOFF
                self._fail_reason[pid] = str(e)
            return None

    def _housing_for_calib(self, hwnd):
        """读取跟随窗口的住宅区状态（复用校准器自己的只读内存连接）。"""
        pid = window_pid(hwnd)
        mem = self._memory.get(pid) if pid else None
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return "unavailable", None
        try:
            return mem.housing_lookup()
        except Exception:
            return "unavailable", None

    def _memory_for(self, hwnd):
        pid = window_pid(hwnd)
        if not pid:
            return None
        mem = self._memory.get(pid)
        if mem is not None:
            return mem
        now = time.perf_counter()
        until = self._fail_until.get(pid)
        if until is not None:
            if now < until:
                return None
            self._fail_until.pop(pid, None)
            self._fail_reason.pop(pid, None)
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            self._memory[pid] = mem
            self._fail_until.pop(pid, None)
            self._fail_reason.pop(pid, None)
            self.engine.log("自动校准：已连接游戏进程 PID %d（只读坐标，不写游戏内存）" % pid)
            return mem
        except Exception as e:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
            self._fail_until[pid] = time.perf_counter() + CALIB_CONNECT_BACKOFF
            self._fail_reason[pid] = str(e)
            self._log_fail("自动校准：连接 PID %d 失败：%s（%.0f 秒后重试）" % (
                pid, e, CALIB_CONNECT_BACKOFF))
            return None

    def _waypoint(self, pos):
        """沿主号最近走过的轨迹取一个前方航点，避免远距离直线撞墙。"""
        if len(self._trail) < 3:
            return None
        x, z = pos[0], pos[2]
        best_i, best_d = 0, 1e9
        for i, (_t, tx, tz) in enumerate(self._trail):
            d = math.hypot(tx - x, tz - z)
            if d < best_d:
                best_i, best_d = i, d
        for j in range(best_i, len(self._trail)):
            _t, tx, tz = self._trail[j]
            if math.hypot(tx - x, tz - z) >= 4.0:
                return (tx, tz)
        _t, tx, tz = self._trail[-1]
        return (tx, tz)

    # ---------- 输出 ----------
    def _set_status(self, text):
        try:
            if text == getattr(self.engine, "calib_status", None):
                return
            self.engine.calib_status = text
            self.engine.events.put(("calib", text))
        except Exception:
            pass

    def _log(self, msg, force=False):
        now = time.perf_counter()
        if not force and msg == self._last_msg_text and now - self._last_msg < 3.0:
            return
        self._last_msg = now
        self._last_msg_text = msg
        self.engine.log(msg)

    def _log_throttle(self, msg):
        self._log(msg, force=False)

    def _log_fail(self, msg):
        """失败日志：同一错误 15 秒内不重复刷屏。"""
        now = time.perf_counter()
        if msg == self._last_fail_text and now - self._last_fail < 15.0:
            return
        self._last_fail = now
        self._last_fail_text = msg
        self.engine.log(msg)
class AutoTeleporter:
    """跨图自动传送：按角色名绑定主/小号 → 暂停转发 → 打开/ESC/重开归位到列表首行 → 下移序号 → 确认 → 落地校验 → 恢复同步。"""

    def __init__(self, engine):
        self.engine = engine
        self._thread = None
        self._stop = threading.Event()
        self._abort = threading.Event()
        self._memory = {}
        self._fail_until = {}
        self._mismatch = {}
        self._cooldowns = {}   # hwnd -> (mismatch key, cooldown_until)
        self._cooldown_until = 0.0
        self._cooldown_key = None
        self._active_hwnd = None
        self._main_hwnd = None
        self._last_fail_log = 0.0
        self._last_fail_text = ""
        self._status_hold_until = 0.0
        self._reset_epoch = 0   # 关闭/重置计数：长流程返回后若已变化则不再记录旧冷却
        self._tp_flag_seen = {}  # hwnd -> (map_id, first_seen_at, logged) 用于识别滞留的 teleporting 标志
        self._telemetry = TeleportTelemetry()

    def telemetry(self):
        """返回供本机只读 API 使用的传送遥测；不读游戏内存、不发送输入。"""
        eng = self.engine
        with eng.lock:
            sync_enabled = bool(getattr(eng, "enabled", False))
            auto_enabled = bool(getattr(eng, "auto_teleport_enabled", False))
            follow_mode = bool(getattr(eng, "follow_mode", False))
            park_active = bool(getattr(eng, "parked", None))
            targets_count = len(list(getattr(eng, "targets", ()) or ()))
            hold_targets = sorted(int(h) for h in list(getattr(eng, "_teleport_hold", ()) or ()))
            configured = {
                "main_bound": bool(getattr(eng, "teleport_main_name", "")),
                "alt_bound": bool(getattr(eng, "teleport_alt_name", "")),
                "teleport_hotkey_set": bool(getattr(eng, "teleport_vk", 0)),
            }
            bidirectional = bool(getattr(eng, "teleport_bidirectional", False))
            status_text = str(getattr(eng, "teleport_status", "") or "")
        th = self._thread
        body = self._telemetry.snapshot()
        try:
            remaining = max(0.0, float(self._cooldown_until) - time.perf_counter())
        except Exception:
            remaining = 0.0
        body.update({
            "available": True,
            "worker_running": bool(th is not None and th.is_alive()),
            "sync_enabled": sync_enabled,
            "auto_enabled": auto_enabled,
            "paused": {"follow_mode": follow_mode, "park_active": park_active},
            "targets_count": targets_count,
            "hold_targets": hold_targets,
            "configured": configured,
            "bidirectional": bidirectional,
            "status_text": status_text,
            "cooldown": {
                "active": remaining > 0.0,
                "seconds_remaining": round(remaining, 3),
            },
            "active": body.get("active_attempt") is not None,
        })
        return body

    @staticmethod
    def _telemetry_window(name, hwnd, snap):
        snap = snap if isinstance(snap, dict) else {}
        try:
            map_id = int(snap.get("map_id") or 0)
        except Exception:
            map_id = 0
        try:
            territory = int(snap.get("territory") or 0)
        except Exception:
            territory = 0
        return {
            "name": str(name or snap.get("name") or ""),
            "hwnd": int(hwnd) if hwnd else None,
            "map_id": map_id,
            "territory": territory,
        }

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._abort.clear()
        self._thread = threading.Thread(target=self._loop, name="keysync-autoteleport", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.cancel_current("程序退出")
        th = self._thread
        if th is not None:
            th.join(2.0)
        self._thread = None
        for mem in list(self._memory.values()):
            try:
                mem.close()
            except Exception:
                pass
        self._memory.clear()
        self._fail_until.clear()
        self._mismatch.clear()
        h = self._active_hwnd
        if h is not None:
            try:
                self.engine.end_teleport_hold(h)
            except Exception:
                pass
        self._active_hwnd = None

    def cancel_current(self, reason=""):
        self._abort.set()
        h = self._active_hwnd
        if h is not None:
            try:
                self.engine.end_teleport_hold(h)
            except Exception:
                pass
        if reason:
            diag_log("自动传送取消：%s" % reason)

    def reset_state(self, reason=""):
        """立即清空异图识别/失败冷却/状态保持，并取消进行中的传送（关闭或重新开启开关时调用）。"""
        self._reset_epoch += 1
        if self._active_hwnd is not None:
            self.cancel_current(reason or "自动传送已关闭")
        self._mismatch.clear()
        self._cooldowns.clear()
        self._cooldown_until = 0.0
        self._cooldown_key = None
        self._status_hold_until = 0.0
        self._set_status("")

    # ---------- 主循环 ----------
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                self._log_fail("自动传送异常：%s" % e)
            self._stop.wait(TELEPORT_TICK)

    def _tick(self):
        eng = self.engine
        with eng.lock:
            enabled = bool(eng.enabled)
            auto = bool(eng.auto_teleport_enabled)
            targets = [h for h in eng.targets if user32.IsWindow(h)]
            follow = eng.follow_mode
            tp_mods, tp_vk = eng.teleport_mods, eng.teleport_vk
            profiles = sanitize_teleport_profiles(getattr(eng, "teleport_profiles", {}) or {})
            main_name = eng.teleport_main_name
            alt_name = eng.teleport_alt_name
            bidirectional = bool(getattr(eng, "teleport_bidirectional", False))
            parked = bool(getattr(eng, "parked", None))
        if not enabled or not auto:
            self._mismatch.clear()
            self._cooldowns.clear()
            self._cooldown_until = 0.0
            self._cooldown_key = None
            self._set_status("")
            if not auto:
                self._telemetry.set_phase("disabled", "auto teleport disabled")
            else:
                self._telemetry.set_phase("paused", "sync disabled")
            return
        epoch = self._reset_epoch
        if follow or len(targets) < 2:
            self._mismatch.clear()
            self._set_status("自动传送暂停：跟随模式中" if follow else "")
            if follow:
                self._telemetry.set_phase("paused", "follow mode")
            else:
                self._telemetry.set_phase("waiting", "fewer than two target windows")
            return
        if parked:
            self._mismatch.clear()
            self._set_status("自动传送暂停：定点留守中")
            self._telemetry.set_phase("paused", "park mode")
            return
        if not main_name or not alt_name:
            self._mismatch.clear()
            self._set_status("自动传送不可用：请先在自动传送设置中绑定主号与小号角色名")
            self._telemetry.set_phase("waiting", "character bindings missing")
            return
        group_names = []
        for nm in [main_name, alt_name] + list(profiles.keys()):
            nm = sanitize_character_name(nm)
            if nm and nm not in group_names:
                group_names.append(nm)
        fg = user32.GetForegroundWindow()
        win_by_name = {}
        h_to_name = {}
        for h in targets:
            snap = self._snapshot(h)
            if not snap or not snap.get("ok"):
                continue
            nm = str(snap.get("name") or "").strip()
            if nm in group_names and nm not in win_by_name:
                win_by_name[nm] = (h, snap)
                h_to_name[h] = nm
        if main_name not in win_by_name or alt_name not in win_by_name:
            self._mismatch.clear()
            missing = []
            if main_name not in win_by_name:
                missing.append("主号 %s" % main_name)
            if alt_name not in win_by_name:
                missing.append("小号 %s" % alt_name)
            self._set_status("自动传送待命：未找到绑定角色（%s；请确认已登录并勾选对应窗口）" % "、".join(missing))
            self._telemetry.set_phase("waiting", "bound character windows not found")
            return
        main_h, main_snap = win_by_name[main_name]
        alt_h, alt_snap = win_by_name[alt_name]
        # 副本规则：任一绑定角色处于副本区域时，自动传送整体暂停（退出副本后自动恢复），
        # 避免它和“自动确认进入副本 / 自动退本”抢同一个窗口的按键。
        for snap, nm in ((main_snap, main_name), (alt_snap, alt_name)):
            try:
                terr = int((snap or {}).get("territory") or 0)
            except (TypeError, ValueError):
                terr = 0
            if is_duty_territory(terr):
                self._mismatch.clear()
                self._set_status("自动传送待命：%s 还在副本内，副本期间不自动传送（退出后自动恢复）" % nm)
                self._telemetry.set_phase("waiting", "bound character inside duty")
                return
        # 让位：自动确认进入副本 / 自动退本正在操作某个窗口时不做跨图传送，
        # 否则两套流程会抢同一个窗口的按键（真机实测会互相打断）。
        duty_helper = getattr(eng, "duty_helper", None)
        if duty_helper is not None and duty_helper.busy():
            self._mismatch.clear()
            self._set_status("自动传送待命：自动确认/自动退本进行中，稍后再传送")
            self._telemetry.set_phase("waiting", "auto duty action in progress")
            return
        if bidirectional:
            if fg not in h_to_name:
                self._mismatch.clear()
                self._set_status("自动传送待命：请将前台切到已绑定/已配置的角色（%s）" % " / ".join(group_names))
                self._telemetry.set_phase("waiting", "foreground is not a bound character")
                return
            controller_name = h_to_name[fg]
            controller_h, controller_snap = win_by_name[controller_name]
        else:
            controller_name = main_name
            controller_h, controller_snap = main_h, main_snap
            if fg != main_h:
                self._mismatch.clear()
                if fg in h_to_name:
                    self._set_status("自动传送暂停：当前前台是 %s，请切回主号 %s（或开启双向模式）" % (
                        h_to_name[fg], main_name))
                else:
                    self._set_status("自动传送待命：请切回绑定主号 %s 的窗口" % main_name)
                self._telemetry.set_phase("paused" if fg in h_to_name else "waiting",
                                          "foreground is not the bound main character")
                return
        if not controller_snap or not controller_snap.get("loaded"):
            self._mismatch.clear()
            self._set_status("自动传送待命：控制角色地图尚未就绪")
            self._telemetry.set_phase("waiting", "controller map not ready")
            return
        controller_tp = self._effective_teleporting(controller_h, controller_snap)
        if controller_tp is None:
            self._mismatch.clear()
            self._set_status("自动传送暂停：无法读取控制角色传送状态（安全停止）")
            self._telemetry.set_phase("waiting", "controller teleport state unknown")
            return
        if controller_tp:
            self._mismatch.clear()
            self._set_status("自动传送暂停：控制角色 %s 正在传送/读图中…" % controller_name)
            self._telemetry.set_phase("waiting", "controller is teleporting")
            return
        if controller_snap.get("dead") is None or controller_snap.get("in_combat") is None:
            self._mismatch.clear()
            self._set_status("自动传送暂停：无法读取控制角色 %s 的生死/战斗状态（安全停止，不自动传送）" % controller_name)
            self._telemetry.set_phase("waiting", "controller hp state unknown")
            return
        if controller_snap.get("dead"):
            self._mismatch.clear()
            self._set_status("自动传送暂停：控制角色 %s 已死亡，等待复活…" % controller_name)
            self._telemetry.set_phase("waiting", "controller is dead")
            return
        if controller_snap.get("in_combat"):
            self._mismatch.clear()
            self._set_status("自动传送暂停：控制角色 %s 正在战斗中，等待脱战…" % controller_name)
            self._telemetry.set_phase("waiting", "controller is in combat")
            return
        controller_hs_status, controller_housing = self._housing_lookup_for(controller_h)
        try:
            controller_map = int(controller_snap.get("map_id") or 0)
            controller_terr = int(controller_snap.get("territory") or 0)
        except Exception:
            controller_map = controller_terr = 0
        in_housing_zone = (controller_map in HOUSING_MAP_NAMES
                           or controller_terr in HOUSING_TERRITORY_WARDS)
        if controller_hs_status == "unavailable":
            # 住宅区信息读不到时 fail-closed：住宅地图/室内(地图0)/住宅 Territory 都不猜、不走普通回退
            if in_housing_zone or controller_map == 0:
                self._mismatch.clear()
                self._set_status("自动传送暂停：无法读取住宅区信息（安全停止，不自动传送）")
                self._telemetry.set_phase("waiting", "controller housing state unavailable")
                return
            controller_housing = None
        housing_mode = controller_hs_status == "ok"
        controller_house_key = (controller_housing or {}).get("house_key") if housing_mode else None
        if housing_mode and (not controller_house_key or controller_housing.get("apartment")):
            self._mismatch.clear()
            if controller_housing.get("apartment"):
                self._set_status("自动传送待命：公寓暂不支持自动传送（不传送）")
            else:
                self._set_status("自动传送待命：控制角色在住宅区但不在房屋门口/屋内（不传送）")
            self._telemetry.set_phase("waiting", "controller is not at a supported house")
            return
        if not housing_mode and in_housing_zone:
            # 控制角色仍在住宅地图/领地但 HousingManager 未给出有效门牌（如站在住宅区边界/过渡态）：
            # 不再掉回普通跨图传送，避免“走出房屋范围后又呼出传送菜单”。
            self._mismatch.clear()
            self._set_status("自动传送待命：控制角色在住宅区但未读取到有效房屋门牌（不传送）")
            self._telemetry.set_phase("waiting", "controller house key unavailable")
            return
        if not housing_mode and controller_map == 0:
            self._mismatch.clear()
            self._set_status("自动传送待命：控制角色地图 ID 为 0（地图过渡中），等待就绪")
            self._telemetry.set_phase("waiting", "controller map id is zero")
            return
        cand_names = [nm for nm in group_names if nm != controller_name] if bidirectional else [
            nm for nm in group_names if nm != main_name]
        candidate_items = []
        busy_reason = ""
        for nm in cand_names:
            item = win_by_name.get(nm)
            if not item:
                continue
            th, ts = item
            if not ts or not ts.get("loaded"):
                busy_reason = "自动传送待命：传送角色 %s 地图尚未就绪" % nm
                continue
            target_tp = self._effective_teleporting(th, ts)
            if target_tp is None:
                busy_reason = "自动传送暂停：无法读取传送角色 %s 传送状态（安全停止）" % nm
                continue
            if target_tp:
                busy_reason = "自动传送暂停：传送角色 %s 正在传送/读图中，稍后自动接管" % nm
                continue
            if ts.get("dead") is None or ts.get("in_combat") is None:
                busy_reason = "自动传送暂停：无法读取传送角色 %s 的生死/战斗状态（安全停止）" % nm
                continue
            if ts.get("dead"):
                busy_reason = "自动传送暂停：传送角色 %s 已死亡，等待复活" % nm
                continue
            if ts.get("in_combat"):
                busy_reason = "自动传送暂停：传送角色 %s 正在战斗中，等待脱战" % nm
                continue
            candidate_items.append((nm, th, ts))
        if not candidate_items:
            self._mismatch.clear()
            self._set_status(busy_reason or "自动传送待命：没有可传送的角色窗口")
            self._telemetry.set_phase("waiting", "no eligible target window")
            return
        now = time.perf_counter()
        chosen = None
        confirming = cooling = same_any = same_city_any = housing_no_match = housing_unknown = False
        for nm, th, ts in candidate_items:
            if housing_mode:
                # 房区传送（一期仅部队房）：按大号当前房屋 HouseId 与小号名下部队房门牌精确匹配；
                # 只有同区同号才触发，同住宅区不同小区/空地都不传送。
                target_hs_status, target_home = self._housing_lookup_for(th)
                if target_hs_status == "unavailable":
                    self._mismatch.pop(th, None)
                    housing_unknown = True
                    continue
                if self._target_at_house(ts, target_home, controller_house_key,
                                         controller_housing, controller_snap):
                    self._mismatch.pop(th, None)
                    self._cooldowns.pop(th, None)
                    same_any = True
                    continue
                owned = self._owned_housing_for(th) or {}
                fc = owned.get("fc")
                try:
                    fc_key = (int(fc.get("territory") or 0), int(fc.get("ward") or 0), int(fc.get("plot") or 0)) if fc else None
                except Exception:
                    fc_key = None
                if fc_key != controller_house_key:
                    self._mismatch.pop(th, None)
                    housing_no_match = True
                    continue
                # 冷却 key 只用控制角色门牌 + 角色名：避免小号落地门牌字段在 0/精确门牌间抖动时绕过冷却反复触发
                key = ("house", controller_house_key, nm)
            else:
                same_map = (ts.get("map_id") == controller_snap.get("map_id")
                            and ts.get("territory") == controller_snap.get("territory"))
                if not same_map and maps_share_city(ts.get("map_id"), controller_snap.get("map_id")):
                    # 同一主城的另一侧街区（海都上层/下层、森都旧街/新街等）：没有可传送的以太之光，
                    # 视为已同城，不再反复传送（否则回退传送到邻街后会一直来回触发）。
                    same_map = True
                    same_city_any = True
                if same_map:
                    self._mismatch.pop(th, None)
                    self._cooldowns.pop(th, None)
                    same_any = True
                    continue
                key = (controller_snap.get("map_id"), controller_snap.get("territory"),
                       ts.get("map_id"), ts.get("territory"), nm)
            rec = self._mismatch.get(th)
            if rec is None or rec[0] != key:
                self._mismatch[th] = (key, now)
                confirming = True
                continue
            if now - rec[1] < TELEPORT_STABLE:
                confirming = True
                continue
            cd = self._cooldowns.get(th)
            if cd and cd[0] == key and now < cd[1]:
                cooling = True
                continue
            chosen = (nm, th, ts, key)
            break
        if chosen is None:
            if housing_mode:
                if confirming:
                    self._set_status("自动传送检测：房区门牌匹配，确认中…")
                    self._telemetry.set_phase("debouncing", "housing match pending stability window")
                elif cooling:
                    self._set_status("自动传送冷却中：上次失败，稍后自动重试或请手动处理")
                    self._telemetry.set_phase("cooling_down", "housing target cooling down")
                elif housing_unknown:
                    self._set_status("自动传送待命：无法读取传送角色住宅区信息（安全停止）")
                    self._telemetry.set_phase("waiting", "target housing state unavailable")
                elif housing_no_match:
                    self._set_status("自动传送待命：主号所在房屋与小号名下部队房不在同一区/门牌（不传送）")
                    self._telemetry.set_phase("waiting", "no matching fc house")
                elif same_any and time.perf_counter() >= self._status_hold_until:
                    self._set_status("自动传送待命：两个角色已在同一房屋")
                    self._telemetry.set_phase("waiting", "already at the same house")
                return
            if confirming:
                self._set_status("自动传送检测：控制与传送角色不同地图，确认中…")
                self._telemetry.set_phase("debouncing", "map mismatch pending stability window")
            elif cooling:
                self._set_status("自动传送冷却中：上次失败，稍后自动重试或请手动处理")
                self._telemetry.set_phase("cooling_down", "target cooling down")
            elif same_any and time.perf_counter() >= self._status_hold_until:
                if same_city_any:
                    self._set_status("自动传送待命：两个角色已同城（同一主城不同街区，无需传送）")
                    self._telemetry.set_phase("waiting", "all eligible followers are in the same city")
                else:
                    self._set_status("自动传送待命：两个角色同图" if len(candidate_items) == 1 else "自动传送待命：所有跟随角色同图")
                    self._telemetry.set_phase("waiting", "all eligible followers are on the same map")
            return
        target_name, h, snap, key = chosen
        if not tp_vk:
            self._set_status("自动传送不可用：未设置传送菜单键（键位设置 → 传送菜单键）")
            self._telemetry.set_phase("waiting", "teleport hotkey not configured")
            return
        list_entries = self._teleport_list_for(h)
        # fail-closed：自动执行必须依赖实时 TeleportList；配置回退列表只用于界面展示，不驱动自动按键
        # 读取失败（None）与列表为空（[]）归因分开：前者是偏移/内存读取问题，后者多是角色没打开过传送菜单
        if list_entries is None:
            self._set_status("自动传送不可用：无法读取被传送角色传送列表（读取失败，安全停止，不自动按键）")
            self._telemetry.set_phase("waiting", "live teleport list read failed")
            return
        if not list_entries:
            self._set_status("自动传送待命：被传送角色传送列表为空，请在该角色上打开一次传送菜单（安全停止，不自动按键）")
            self._telemetry.set_phase("waiting", "live teleport list empty")
            return
        if housing_mode:
            entry, idx, total, reason = resolve_fc_house_teleport(
                controller_housing, list_entries, self._owned_housing_for(h) or {})
        else:
            # 直接用 Telepo 完整可见列表（住宅条目 + 静态条目，索引与游戏界面完全一致）
            entry, idx, total, reason = resolve_teleport_target_from_teleport_list(controller_snap, list_entries)
        if entry is None:
            self._set_status(reason)
            self._telemetry.set_phase("waiting", "destination resolution failed")
            return
        if epoch != self._reset_epoch or not self.engine.auto_teleport_enabled:
            return
        if entry.get("fallback_from"):
            diag_log("自动传送步骤：控制角色所在地图 %s 无以太之光，按同城街区回退传送到 %s（地图 %s）" % (
                entry.get("fallback_from"), format_aetherite_entry(entry), entry.get("map_id")))
        expect_house_key = controller_house_key if housing_mode else None
        destination = {
            "label": format_aetherite_entry(entry),
            "key": str(entry.get("key", "")),
            "aetheryte_id": entry.get("id"),
            "map_id": entry.get("map_id"),
            "territory": entry.get("territory"),
            "custom": bool(entry.get("custom", False)),
            "fallback_from": entry.get("fallback_from"),
            "index_zero_based": int(idx),
            "index_one_based": int(idx) + 1,
            "visible_total": int(total),
        }
        self._telemetry.begin_attempt(
            controller=self._telemetry_window(controller_name, controller_h, controller_snap),
            target=self._telemetry_window(target_name, h, snap),
            destination=destination,
            list_source="telepo_live",
            housing_mode=housing_mode,
            expect_house_key=expect_house_key,
        )
        self._active_hwnd = h
        self._main_hwnd = controller_h
        self._abort.clear()
        ok = False
        msg = "自动传送已取消"
        try:
            try:
                self.engine.begin_teleport_hold(h)
                ok, msg = self._run_teleport(
                    h, entry, idx, total, tp_mods, tp_vk, controller_snap, snap,
                    expect_house_key=expect_house_key)
            except Exception as e:
                ok = False
                msg = "自动传送异常：%s" % e
                raise
        finally:
            try:
                self.engine.end_teleport_hold(h)
            except Exception:
                pass
            outcome = "succeeded" if ok else (
                "cancelled" if msg.startswith("自动传送已取消") else "failed")
            self._telemetry.finish_attempt(outcome, msg)
            self._active_hwnd = None
            self._main_hwnd = None
            self._mismatch.pop(h, None)
        if epoch != self._reset_epoch or not self.engine.auto_teleport_enabled:
            # 执行期间关闭/重置了自动传送：不再记录失败冷却，避免重新开启后仍被旧冷却拖住
            self._status_hold_until = 0.0
            return
        self._status_hold_until = time.perf_counter() + 5.0
        if ok:
            self._cooldowns.pop(h, None)
            self._cooldown_until = 0.0
            self._cooldown_key = None
            self._set_status(msg)
            self._log(msg, force=True)
        elif msg.startswith("自动传送已取消"):
            # 用户取消（切窗/关闭同步等）不计入失败冷却，回到控制窗口后可立即重试
            self._cooldowns.pop(h, None)
            self._cooldown_until = 0.0
            self._cooldown_key = None
            self._set_status(msg)
            self._log(msg, force=True)
        else:
            until = time.perf_counter() + TELEPORT_FAIL_COOLDOWN
            self._cooldowns[h] = (key, until)
            self._cooldown_until = until
            self._cooldown_key = key
            self._set_status(msg)
            self._log(msg, force=True)

    # ---------- 执行序列 ----------
    def _run_teleport(self, hwnd, entry, idx, total, mods, vk, main_snap, follower_snap,
                      expect_house_key=None):
        target_name = format_aetherite_entry(entry)
        if self._combat_aborted():
            return False, "自动传送已取消（检测到战斗/死亡，已中止传送并释放目标窗口）"
        self._set_status("自动传送中：正在打开发送角色的传送菜单…")
        self._log("自动传送：控制 %s（地图 ID %s）→ 传送 %s（地图 ID %s），目标 %s（可见列表第 %d/%d 项）" % (
            main_snap.get("name") or "?", main_snap.get("map_id"),
            follower_snap.get("name") or "?", follower_snap.get("map_id"),
            target_name, idx + 1, total), force=True)
        self._log("自动传送：仅隔离目标窗口 %s 的同步输入（其他跟随者照常同步）" % (
            follower_snap.get("name") or "?"), force=True)
        menu_state = {"open": False}
        try:
            # 先打开一次；随后 ESC 关闭再用快捷键重开，强制回到键盘导航的列表首行状态，
            # 避免首次打开时 A（鼠标模式）/B（列表首行）不确定导致向下次数差一行。
            # 菜单键与导航键使用较慢的按下/间隔时长：后台窗口帧率低时，过短按键会在两帧之间被吞掉。
            diag_log("自动传送步骤：开始发送传送菜单键（hwnd=0x%X，目标索引=%d/%d）" % (hwnd, idx + 1, total))
            self._telemetry.set_phase("opening_menu", "send teleport menu hotkey (first open)")
            posted = self.engine._post_key_combo(hwnd, mods, vk, slow=True)
            self._telemetry.record_action("open_teleport_menu", posted,
                                          key="teleport_hotkey", detail="first_open")
            if not posted:
                return False, "自动传送失败：向小号窗口发送传送菜单键失败"
            menu_state["open"] = True
            ok, err = self._wait_menu_state(hwnd, True, TELEPORT_OPEN_WAIT)
            if not ok:
                return False, err
            self._set_status("自动传送中：正在重置传送列表焦点…")
            self._telemetry.set_phase("resetting_menu", "close initially opened menu with ESC")
            posted = self._tap(hwnd, VK_ESCAPE)
            self._telemetry.record_action("close_teleport_menu", posted,
                                          key="ESC", detail="reset_focus")
            if not posted:
                return False, "自动传送失败：向小号发送 ESC 关闭传送界面失败"
            ok, err = self._wait_menu_state(hwnd, False, TELEPORT_CLOSE_WAIT)
            if not ok:
                return False, err
            menu_state["open"] = False
            self._telemetry.set_phase("opening_menu", "reopen teleport menu to reset list focus")
            posted = self.engine._post_key_combo(hwnd, mods, vk, slow=True)
            self._telemetry.record_action("open_teleport_menu", posted,
                                          key="teleport_hotkey", detail="reopen")
            if not posted:
                return False, "自动传送失败：向小号窗口发送传送菜单键失败"
            menu_state["open"] = True
            ok, err = self._wait_menu_state(hwnd, True, TELEPORT_OPEN_WAIT)
            if not ok:
                return False, err
            if not self._sleep_checked(TELEPORT_NAV_SETTLE):
                return False, "自动传送已取消"
            # 重开后先读真实选中行：初始行不是 0 时只补足差值；读不到/冲突则安全停止，不盲按。
            self._set_status("自动传送中：正在校验传送列表当前选中项…")
            self._telemetry.set_phase("navigating", "verify initial selected row before navigation")
            ok_sel, ui = self._wait_selection(hwnd, None, TELEPORT_SELECTION_TIMEOUT)
            if not ok_sel:
                if isinstance(ui, dict) and ui.get("available") and ui.get("menu_open"):
                    return False, "自动传送失败：无法校验传送列表当前选中项（安全停止）"
                if isinstance(ui, dict) and ui.get("available") and not ui.get("menu_open"):
                    return False, "自动传送失败：传送菜单已关闭（安全停止）"
                return False, "自动传送失败：无法读取传送菜单选中项（安全停止）"
            cur_idx = int(ui.get("selected_index"))
            if cur_idx > idx:
                return False, "自动传送失败：传送列表初始选中项校验异常（目标第 %d 项，当前第 %d 项），已安全停止" % (
                    idx + 1, cur_idx + 1)
            steps = idx - cur_idx
            diag_log("自动传送步骤：菜单已重开，初始选中索引=%d（目标=%d），开始下移 %d 次（hold=%.0fms gap=%.0fms）" % (
                cur_idx, idx, steps, TELEPORT_NAV_HOLD * 1000, TELEPORT_NAV_GAP * 1000))
            self._set_status("自动传送中：正在选择目的地…")
            self._telemetry.set_phase("navigating", "send verified navigation steps toward target index")
            prev = cur_idx
            for i in range(steps):
                if self._aborted():
                    return False, "自动传送已取消"
                if self._combat_aborted():
                    return False, "自动传送已取消（检测到战斗/死亡，已中止传送并释放目标窗口）"
                expected = prev + 1
                posted = self._tap(hwnd, TELEPORT_NAV_DOWN_VK)
                self._telemetry.record_action(
                    "navigate_down", posted, key="NUMPAD2",
                    detail="step %d/%d expect_index=%d" % (i + 1, steps, expected),
                    index=i, total=total)
                if not posted:
                    return False, "自动传送失败：向小号发送导航键失败"
                ok_sel, ui = self._wait_selection(hwnd, expected, TELEPORT_SELECTION_TIMEOUT)
                retries = 0
                while not ok_sel:
                    actual = ui.get("selected_index") if isinstance(ui, dict) else None
                    # 仅当确认菜单仍开且选中行确实没动（不是越过目标）时，才条件补按并复查
                    if not (isinstance(ui, dict) and ui.get("available") and ui.get("menu_open")
                            and actual == prev):
                        break
                    if retries >= TELEPORT_NAV_RETRIES:
                        break
                    retries += 1
                    diag_log("自动传送步骤：下移后选中项未变化（仍为 %d），第 %d 次补按并复查" % (prev, retries))
                    posted = self._tap(hwnd, TELEPORT_NAV_DOWN_VK)
                    self._telemetry.record_action(
                        "navigate_down", posted, key="NUMPAD2",
                        detail="retry%d step %d/%d expect_index=%d" % (retries, i + 1, steps, expected),
                        index=i, total=total)
                    if not posted:
                        return False, "自动传送失败：向小号发送导航键失败"
                    ok_sel, ui = self._wait_selection(hwnd, expected, TELEPORT_SELECTION_TIMEOUT)
                if not ok_sel:
                    actual = ui.get("selected_index") if isinstance(ui, dict) else None
                    if isinstance(ui, dict) and ui.get("available") and not ui.get("menu_open"):
                        return False, "自动传送失败：选择目的地时传送菜单被关闭（安全停止）"
                    if not (isinstance(ui, dict) and ui.get("available")):
                        return False, "自动传送失败：无法读取传送菜单选中项（安全停止）"
                    return False, (
                        "自动传送失败：传送列表选中项校验失败（期望索引 %d/第 %d 项，实际 %s），已安全停止"
                        % (expected, expected + 1,
                           ("索引 %d/第 %d 项" % (actual, actual + 1)) if isinstance(actual, int) else "未知"))
                prev = expected
                if (i + 1) % 8 == 0 or i == steps - 1:
                    self._set_status("自动传送中：正在选择目的地（%d/%d）…" % (i + 1, steps))
                if i == steps - 1:
                    diag_log("自动传送步骤：已完成 %d 次下移并校验选中索引=%d，准备确认" % (steps, prev))
            # 确认前再校验一次最终选中行，确保不是错行传送
            ok_final, ui = self._wait_selection(hwnd, idx, TELEPORT_SELECTION_TIMEOUT)
            if not ok_final:
                actual = ui.get("selected_index") if isinstance(ui, dict) else None
                if isinstance(ui, dict) and ui.get("available") and not ui.get("menu_open"):
                    return False, "自动传送失败：确认前传送菜单已关闭（安全停止）"
                if not (isinstance(ui, dict) and ui.get("available")):
                    return False, "自动传送失败：无法读取传送菜单选中项（安全停止）"
                return False, (
                    "自动传送失败：确认前选中项校验失败（期望索引 %d/第 %d 项，实际 %s），已安全停止"
                    % (idx, idx + 1,
                       ("索引 %d/第 %d 项" % (actual, actual + 1)) if isinstance(actual, int) else "未知"))
            self._set_status("自动传送中：正在确认并等待落地校验…")
            if not self._sleep_checked(TELEPORT_NAV_SETTLE):
                return False, "自动传送已取消"
            if self._aborted():
                return False, "自动传送已取消"
            self._telemetry.set_phase("confirming", "send confirm hotkey for selected target")
            posted = self._tap(hwnd, TELEPORT_NAV_OK_VK)
            self._telemetry.record_action("confirm_destination", posted,
                                          key="NUMPAD0", detail="initial_confirm")
            if not posted:
                return False, "自动传送失败：向小号发送确认键失败"
            started = False
            deadline = time.perf_counter() + TELEPORT_CONFIRM_WAIT
            while time.perf_counter() < deadline:
                # 确认已经发出：之后即使前台暂时切走也继续等待咏唱/读图，不再取消本次传送
                if self._hard_aborted():
                    return False, "自动传送已取消（同步关闭/程序退出）"
                if self._combat_aborted():
                    return False, "自动传送已取消（检测到战斗/死亡，已中止传送并释放目标窗口）"
                snap = self._snapshot(hwnd)
                if snap and snap.get("ok"):
                    map_id = int(snap.get("map_id") or 0)
                    terr = int(snap.get("territory") or 0)
                    if self._effective_teleporting(hwnd, snap) is True or (not snap.get("loaded")):
                        started = True
                        menu_state["open"] = False
                        break
                    if teleport_entry_matches_map(entry, map_id, terr):
                        # 房区同图传送时目标本来就在同地图，必须看到门牌到位/进入读图才算已开始
                        if expect_house_key is None or self._at_expected_house(hwnd, expect_house_key):
                            started = True
                            menu_state["open"] = False
                            break
                time.sleep(0.08)
            diag_log("自动传送步骤：已发送确认（started=%s），进入落地等待" % started)
            self._telemetry.set_phase("waiting_landing", "confirm posted; awaiting teleport/landing")
            # 传送有咏唱/读条时间，期间地图与 loaded 可能暂未变化（实测确认到落地约 7~8 秒）；
            # 不能过早补按 0，否则会落在咏唱期内。等待 10 秒仍无变化才补按一次确认以兼容费用/使用券弹窗。
            return self._wait_landing(hwnd, entry, target_name, allow_retry=not started,
                                      start_map=follower_snap.get("map_id") if isinstance(follower_snap, dict) else None,
                                      start_territory=follower_snap.get("territory") if isinstance(follower_snap, dict) else None,
                                      expect_house_key=expect_house_key, menu_state=menu_state)
        finally:
            if menu_state["open"]:
                self._close_teleport_menu(hwnd)
            # 成功落地后菜单由游戏自动关闭；补读一次让 ui_observation 不停留在上一步的 menu_open=true
            try:
                self._observe_ui_state(self._teleport_ui_for(hwnd))
            except Exception:
                pass

    def _close_teleport_menu(self, hwnd):
        """非成功结束时尽量向目标窗口补按 ESC 关闭残留传送界面，避免小号卡在 UI 中。"""
        try:
            if not hwnd or not user32.IsWindow(hwnd):
                return
            diag_log("自动传送步骤：结束前补按 ESC 关闭残留传送菜单（hwnd=0x%X）" % hwnd)
            posted = self._tap(hwnd, VK_ESCAPE)
            self._telemetry.record_action("close_teleport_menu", posted,
                                          key="ESC", detail="cleanup_residual_menu")
            deadline = time.perf_counter() + TELEPORT_CLOSE_WAIT
            while time.perf_counter() < deadline:
                ui = self._read_menu_ui(hwnd)
                if isinstance(ui, dict) and ui.get("available") and not ui.get("menu_open"):
                    break
                time.sleep(0.08)
        except Exception:
            pass

    def _at_expected_house(self, hwnd, expect_house_key):
        if not expect_house_key:
            return True
        hs = self._housing_state_for(hwnd)
        return bool(hs and hs.get("house_key") == expect_house_key)

    def _wait_landing(self, hwnd, entry, target_name, allow_retry=False, start_map=None, start_territory=None,
                      expect_house_key=None, menu_state=None):
        now = time.perf_counter()
        deadline = now + TELEPORT_LAND_TIMEOUT
        retries_left = TELEPORT_CONFIRM_RETRIES if allow_retry else 0
        retry_at = (now + TELEPORT_RETRY_GRACE) if allow_retry else None
        started = not allow_retry
        last_map = start_map
        while time.perf_counter() < deadline:
            if self._hard_aborted():
                return False, "自动传送已取消（同步关闭/程序退出）"
            if self._combat_aborted():
                return False, "自动传送已取消（检测到战斗/死亡，已中止传送并释放目标窗口）"
            snap = self._snapshot(hwnd)
            if snap and snap.get("ok"):
                map_id = int(snap.get("map_id") or 0)
                terr = int(snap.get("territory") or 0)
                last_map = map_id
                loaded = bool(snap.get("loaded"))
                tp_flag = snap.get("teleporting")
                if tp_flag is None:
                    # 传送状态未知（Telepo 指针缺失/读取失败）：fail-closed，不再自动补按确认
                    retry_at = None
                    retries_left = 0
                hs = None
                cur_key = None
                same_map_ok = loaded and teleport_entry_matches_map(entry, map_id, terr)
                if expect_house_key is not None and same_map_ok:
                    hs = self._housing_state_for(hwnd)
                    cur_key = hs.get("house_key") if hs else None
                if same_map_ok:
                    if expect_house_key is None:
                        if menu_state is not None:
                            menu_state["open"] = False
                        return True, "自动传送完成：传送角色已到达 %s（地图 ID %s），已恢复同步" % (
                            target_name, snap.get("map_id"))
                    if cur_key == expect_house_key:
                        if menu_state is not None:
                            menu_state["open"] = False
                        return True, "自动传送完成：传送角色已到达 %s（地图 ID %s），已恢复同步" % (
                            target_name, snap.get("map_id"))
                    if started and hs and cur_key is None and not hs.get("apartment") \
                            and hs.get("territory") == expect_house_key[0] \
                            and hs.get("ward") == expect_house_key[1]:
                        # 部队房默认传送落点位于地块外圈，HouseUnit=0xFF/plot=0（实测小号落地后距大号约 10 码）；
                        # 已经过读图且落在目标领地同区，按默认落点判定到达目标房屋，避免误报落点不符并反复传送。
                        if menu_state is not None:
                            menu_state["open"] = False
                        diag_log("自动传送步骤：落点在目标房屋同区默认位置（门牌空），判定到达 %s" % (
                            expect_house_key,))
                        return True, "自动传送完成：传送角色已到达 %s（地图 ID %s），已恢复同步" % (
                            target_name, snap.get("map_id"))
                    if started and hs and hs.get("territory") == expect_house_key[0]:
                        # 已进入过读图且落在目标地图，但门牌/区不对：立即报落点不符，避免误判成功或重复传送
                        diag_log("自动传送步骤：落点门牌不符，目标 %s，实际第%s区/%s号" % (
                            expect_house_key, hs.get("ward"), hs.get("plot")))
                        return False, "自动传送失败：落点门牌不符（目标 %s，小号当前第%s区%s号），已停止等待" % (
                            target_name, hs.get("ward") or "?",
                            ("第%d号" % hs.get("plot")) if hs.get("plot") else "未在房屋旁")
                if not loaded or tp_flag is True:
                    started = True
                    retry_at = None  # 已进入读图/传送流程，不再补确认
                    if menu_state is not None:
                        menu_state["open"] = False
                elif start_map is not None and map_id != start_map:
                    started = True
                    retry_at = None
                    if menu_state is not None:
                        menu_state["open"] = False
                if loaded and started and start_map is not None and map_id != start_map \
                        and not teleport_entry_matches_map(entry, map_id, terr):
                    # 已落地到非起点地图但不是目标地图：立即停止等待，避免再白等 30 秒
                    diag_log("自动传送步骤：落点不符，目标地图匹配失败，实际地图 ID %s" % map_id)
                    return False, "自动传送失败：落点不符（目标 %s，小号当前地图 ID %s），已停止等待" % (
                        target_name, map_id)
            now = time.perf_counter()
            if retry_at is not None and now >= retry_at and not started and retries_left > 0:
                retries_left -= 1
                diag_log("自动传送步骤：10 秒无读图/地图变化，补按确认一次")
                posted = self._tap(hwnd, TELEPORT_NAV_OK_VK)
                self._telemetry.record_action("confirm_destination", posted,
                                              key="NUMPAD0", detail="retry_confirm")
                retry_at = None
            # 确认后不再因前台切换取消等待；若补按后仍无变化，由 30 秒超时收尾
            time.sleep(0.18)
        return False, "自动传送失败：等待落地校验超时（目标 %s，小号当前地图 ID %s）" % (
            target_name, last_map if last_map is not None else "?")

    def _tap(self, hwnd, vk):
        if not user32.IsWindow(hwnd):
            return False
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        ext = vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x90, 0x2C, 0x91)
        try:
            ok = post_key_message(hwnd, vk, scan, ext, False, False)
            time.sleep(TELEPORT_NAV_HOLD)
            post_key_message(hwnd, vk, scan, ext, False, True)
            time.sleep(TELEPORT_NAV_GAP)
            return bool(ok)
        except Exception:
            return False

    def _sleep_checked(self, seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            if self._aborted():
                return False
            time.sleep(min(0.05, max(0.0, end - time.perf_counter())))
        return not self._aborted()

    def _hard_aborted(self):
        if self._stop.is_set() or self._abort.is_set():
            return True
        if not self.engine.enabled:
            return True
        return False

    def _aborted(self):
        if self._hard_aborted():
            return True
        if self._main_hwnd is not None and user32.GetForegroundWindow() != self._main_hwnd:
            return True
        return False

    def _effective_teleporting(self, hwnd, snap):
        """把 Telepo.ActiveTeleportRequest 结合地图稳定状态解释：
        实测个别传送完成后该字节可能滞留为 1（角色已在目标地图 loaded=True 且可正常操作）。
        同地图持续 loaded=True 超过 TELEPORT_FLAG_STALE 时按就绪处理并记一次诊断日志；
        其他情况仍保持严格等待（读不到返回 None，调用方 fail-closed）。"""
        raw = snap.get("teleporting") if isinstance(snap, dict) else None
        if raw is None:
            self._tp_flag_seen.pop(hwnd, None)
            return None
        try:
            map_id = int(snap.get("map_id") or 0)
        except Exception:
            map_id = 0
        loaded = bool(snap.get("loaded"))
        if not raw or not loaded or map_id == 0:
            self._tp_flag_seen.pop(hwnd, None)
            return bool(raw)
        now = time.perf_counter()
        rec = self._tp_flag_seen.get(hwnd)
        if not rec or rec[0] != map_id:
            self._tp_flag_seen[hwnd] = (map_id, now, False)
            return True
        elapsed = now - rec[1]
        if elapsed >= TELEPORT_FLAG_STALE:
            if not rec[2]:
                self._tp_flag_seen[hwnd] = (map_id, rec[1], True)
                diag_log("自动传送步骤：传送状态标志滞留（hwnd=0x%X 地图=%d 持续 %.1fs），按就绪处理" % (
                    hwnd, map_id, elapsed))
            return False
        return True

    def _combat_aborted(self):
        """传送执行期间控制角色或目标角色进入战斗/死亡时中止（主号开始战斗不再等落地）。"""
        for hwnd in (self._main_hwnd, self._active_hwnd):
            if not hwnd:
                continue
            snap = self._snapshot(hwnd)
            # 只在确证战斗中/死亡时中止；HP 读不到（unknown）不当作已脱战，也不当作中止，交给后续守卫处理
            if snap and snap.get("ok") and (snap.get("in_combat") is True or snap.get("dead") is True):
                return True
        return False

    # ---------- 只读内存快照 ----------
    def _observe_ui_state(self, ui):
        try:
            if not isinstance(ui, dict):
                self._telemetry.set_ui_observation(
                    observed=False, menu_open=None, selected_index=None,
                    selected_aetheryte_id=None, confidence="unknown",
                    source="addon_teleport", reason="无法读取传送菜单")
                return
            if not ui.get("available"):
                self._telemetry.set_ui_observation(
                    observed=False, menu_open=None, selected_index=None,
                    selected_aetheryte_id=None, confidence="unknown",
                    source="addon_teleport",
                    reason=str(ui.get("reason") or "无法读取传送菜单"))
                return
            menu_open = bool(ui.get("menu_open"))
            selected = ui.get("selected_index")
            self._telemetry.set_ui_observation(
                observed=True, menu_open=menu_open, selected_index=selected,
                selected_aetheryte_id=None,
                confidence="high" if (menu_open and selected is not None) else "medium",
                source="addon_teleport", reason=str(ui.get("reason") or ""))
        except Exception:
            pass

    def _read_menu_ui(self, hwnd):
        ui = self._teleport_ui_for(hwnd)
        self._observe_ui_state(ui)
        return ui

    def _wait_menu_state(self, hwnd, want_open, fallback_wait):
        """等待 AddonTeleport 菜单打开/关闭（只读 UI 校验，读不到时 fail-closed 返回失败）。"""
        timeout = max(float(TELEPORT_MENU_TIMEOUT), float(fallback_wait or 0.0))
        deadline = time.perf_counter() + timeout
        saw_available = False
        while True:
            if self._aborted():
                return False, "自动传送已取消"
            ui = self._read_menu_ui(hwnd)
            if isinstance(ui, dict) and ui.get("available"):
                saw_available = True
                if bool(ui.get("menu_open")) == bool(want_open):
                    return True, ""
            if time.perf_counter() >= deadline:
                break
            time.sleep(0.08)
        if not saw_available:
            return False, "自动传送失败：无法读取传送菜单状态（安全停止）"
        if want_open:
            return False, "自动传送失败：传送菜单未能打开（请检查传送快捷键或游戏焦点）"
        return False, "自动传送失败：传送菜单未能关闭"

    def _wait_selection(self, hwnd, want_index, timeout=None):
        """等待 TreeList 当前选中行可用并等于 want_index；want_index=None 时等待任意有效选中行。
        返回 (ok, ui)。若菜单关闭或选中项越过目标则立即失败，供调用方安全停止。"""
        if timeout is None:
            timeout = TELEPORT_SELECTION_TIMEOUT
        deadline = time.perf_counter() + max(0.0, float(timeout))
        last = None
        while True:
            if self._aborted():
                return False, last
            ui = self._read_menu_ui(hwnd)
            last = ui
            if isinstance(ui, dict) and ui.get("available"):
                if not ui.get("menu_open"):
                    return False, ui
                cur = ui.get("selected_index")
                if cur is not None:
                    if want_index is None or int(cur) == int(want_index):
                        return True, ui
                    if int(cur) > int(want_index):
                        return False, ui
            if time.perf_counter() >= deadline:
                return False, last
            time.sleep(0.05)

    def _agent_teleport_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.agent_teleport_state()
        except Exception:
            return None

    def _teleport_list_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.teleport_list()
        except Exception:
            return None

    def _teleport_ui_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.teleport_menu_state()
        except Exception:
            return None

    def _unlocked_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.unlocked_aetheryte_ids()
        except Exception:
            return None

    def _target_at_house(self, target_snap, target_home, controller_house_key,
                         controller_housing=None, controller_snap=None):
        """判断被传送角色是否已在控制角色的同一房屋范围内（含默认传送落点）。
        - 精确门牌匹配：小号站在房屋领地/屋内（HouseUnit=非 0xFF / 室内 HouseId）
        - 默认落点：传送后常见 HouseUnit=0xFF/plot=0（站在地块外圈，实测距大号约 10 码），
          同领地同区再按与主号的水平距离（主号在屋内时按同区）认定已在房屋附近。"""
        if not controller_house_key or not isinstance(target_home, dict):
            return False
        target_key = target_home.get("house_key")
        if target_key:
            return tuple(target_key) == tuple(controller_house_key)
        try:
            if int(target_home.get("territory") or 0) != controller_house_key[0]:
                return False
            if int(target_home.get("ward") or 0) != controller_house_key[1]:
                return False
        except Exception:
            return False
        if target_home.get("apartment"):
            return False
        if bool((controller_housing or {}).get("indoor")):
            return True
        try:
            tp = target_snap.get("pos") if isinstance(target_snap, dict) else None
            cp = controller_snap.get("pos") if isinstance(controller_snap, dict) else None
            if tp and cp and len(tp) >= 3 and len(cp) >= 3:
                dist = math.hypot(float(tp[0]) - float(cp[0]), float(tp[2]) - float(cp[2]))
                return dist <= HOUSING_SAME_HOUSE_DISTANCE
        except Exception:
            pass
        return False

    def _housing_lookup_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return "unavailable", None
        try:
            return mem.housing_lookup()
        except Exception:
            return "unavailable", None

    def _housing_state_for(self, hwnd):
        status, st = self._housing_lookup_for(hwnd)
        return st if status == "ok" else None

    def _owned_housing_for(self, hwnd):
        mem = self._memory.get(window_pid(hwnd))
        if mem is None:
            mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.owned_housing_entries()
        except Exception:
            return None

    def _snapshot(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.snapshot()
        except Exception as e:
            self._log_fail("自动传送：读取地图/坐标失败：%s" % e)
            try:
                mem.close()
            except Exception:
                pass
            pid = getattr(mem, "pid", None)
            if pid:
                self._memory.pop(pid, None)
                self._fail_until[pid] = time.perf_counter() + 3.0
            return None

    def _memory_for(self, hwnd):
        pid = window_pid(hwnd)
        if not pid:
            return None
        mem = self._memory.get(pid)
        if mem is not None:
            return mem
        now = time.perf_counter()
        until = self._fail_until.get(pid)
        if until is not None and now < until:
            return None
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            self._memory[pid] = mem
            self._fail_until.pop(pid, None)
            self.engine.log("自动传送：已连接游戏进程 PID %d（只读地图/坐标，不写游戏内存）" % pid)
            return mem
        except Exception as e:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
            self._fail_until[pid] = time.perf_counter() + 15.0
            self._log_fail("自动传送：连接 PID %d 失败：%s（15 秒后重试）" % (pid, e))
            return None

    # ---------- 输出 ----------
    def _set_status(self, text):
        try:
            if text == getattr(self.engine, "teleport_status", None):
                return
            self.engine.teleport_status = text
            self.engine.events.put(("teleport", text))
            if _should_log_status(text):
                self._log("[自动传送] " + text)
        except Exception:
            pass

    def _log(self, msg, force=False):
        self.engine.log(msg)

    def _log_fail(self, msg):
        now = time.perf_counter()
        if msg == self._last_fail_text and now - self._last_fail_log < 15.0:
            return
        self._last_fail_log = now
        self._last_fail_text = msg
        self.engine.log(msg)


class AutoInviteAccepter:
    """自动同意队伍/传送邀请：只读识别 SelectYesno 弹窗 → 规则校验 → 向弹窗所在窗口发送
    “小键盘 4（左）×2 选中‘是’ → 小键盘 0 确认” → 再读 UI 确认消失；同一弹窗无变化仍开着时重试一次。
    任何一环读不到/不确定都跳过（fail-closed）；与自动传送隔离、读图、死亡、战斗互斥。"""

    def __init__(self, engine):
        self.engine = engine
        self._thread = None
        self._stop = threading.Event()
        self._memory = {}
        self._fail_until = {}
        self._pending = {}       # hwnd -> {"key": (kind, prompt, target), "count": n}
        self._waits = {}         # hwnd -> {"key": ..., "deadline": t}：统一延迟模式下尚未到点的确认
        self._sent = {}          # hwnd -> {"key": ..., "at": t, "fail_logged": bool}
        self._logged_skip = {}   # hwnd -> key
        self._delay_epoch = -1   # 记录已应用的延迟配置版本；变化时取消未执行的等待
        self._status_hold_until = 0.0
        self._last_fail_log = 0.0
        self._last_fail_text = ""

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="keysync-autoinvite", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        th = self._thread
        if th is not None:
            th.join(2.0)
        self._thread = None
        for mem in list(self._memory.values()):
            try:
                mem.close()
            except Exception:
                pass
        self._memory.clear()
        self._fail_until.clear()
        self._pending.clear()
        self._waits.clear()
        self._sent.clear()
        self._logged_skip.clear()
        self._set_status("")

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                self._log_fail("自动同意异常：%s" % e)
            self._stop.wait(INVITE_TICK)

    def _clear_state(self):
        self._pending.clear()
        self._waits.clear()
        self._sent.clear()
        self._logged_skip.clear()
        self._status_hold_until = 0.0

    def _prune(self, targets):
        tset = set(targets)
        for d in (self._pending, self._waits, self._sent, self._logged_skip):
            for h in list(d.keys()):
                if h not in tset:
                    d.pop(h, None)

    def _drop_pending(self, hwnd):
        """弹窗消失/规则不满足/状态不安全时统一清理：稳定读数、延迟等待一起取消。"""
        self._pending.pop(hwnd, None)
        self._waits.pop(hwnd, None)

    def _sync_delay_epoch(self):
        """延迟模式/秒数变化后立即取消未执行的等待；下一次符合条件时按新设置重新计时。"""
        epoch = int(getattr(self.engine, "_auto_delay_epoch", 0))
        if self._delay_epoch != epoch:
            self._waits.clear()
            self._delay_epoch = epoch

    # ---------- 主逻辑 ----------
    def _tick(self):
        eng = self.engine
        now = time.perf_counter()
        with eng.lock:
            party_on = bool(getattr(eng, "auto_accept_party_invite", False))
            tele_on = bool(getattr(eng, "auto_accept_teleport_invite", False))
            local_only = bool(getattr(eng, "auto_accept_teleport_local_only", False))
            targets = [h for h in list(getattr(eng, "targets", ()) or ()) if user32.IsWindow(h)]
            hold = set(getattr(eng, "_teleport_hold", set()) or set())
            main_name = sanitize_character_name(getattr(eng, "teleport_main_name", ""))
            alt_name = sanitize_character_name(getattr(eng, "teleport_alt_name", ""))
        self._sync_delay_epoch()
        if not party_on and not tele_on:
            self._clear_state()
            self._set_status("")
            return
        self._prune(targets)
        if not main_name or not alt_name or main_name == alt_name:
            self._clear_state()
            self._set_idle("自动同意待命：请先在自动传送设置中绑定主号和小号角色名", now)
            return
        win = {}
        for h in targets:
            snap = self._snapshot(h)
            if not snap or not snap.get("ok"):
                continue
            nm = str(snap.get("name") or "").strip()
            if nm in (main_name, alt_name) and nm not in win:
                win[nm] = (h, snap)
        missing = [nm for nm in (main_name, alt_name) if nm not in win]
        if missing:
            self._clear_state()
            self._set_idle("自动同意待命：未找到绑定角色（%s；需两个角色窗口在线并已勾选）" % "、".join(missing), now)
            return
        if hold:
            self._pending.clear()
            self._waits.clear()
            self._sent.clear()
            self._set_idle("自动同意暂停：自动传送进行中", now)
            return
        for target_name in (main_name, alt_name):
            h, snap = win[target_name]
            other_name = alt_name if target_name == main_name else main_name
            _other_h, other_snap = win[other_name]
            self._check_window(h, snap, target_name, other_snap, other_name,
                               main_name, alt_name, party_on, tele_on, local_only)
        if time.perf_counter() >= self._status_hold_until:
            self._set_status("自动同意待命中（队伍邀请：%s · 传送邀请：%s%s）" % (
                "开" if party_on else "关", "开" if tele_on else "关",
                " · 仅本地角色" if (tele_on and local_only) else ""))

    def _check_window(self, hwnd, snap, target_name, other_snap, other_name,
                      main_name, alt_name, party_on, tele_on, local_only):
        now = time.perf_counter()
        yesno = self._yesno_for(hwnd)
        if not isinstance(yesno, dict) or not yesno.get("available"):
            self._drop_pending(hwnd)
            if isinstance(yesno, dict) and yesno.get("available") is False:
                self._set_idle("自动同意待命：无法读取弹窗状态（安全不按）", now)
            return
        if not yesno.get("open"):
            self._drop_pending(hwnd)
            self._sent.pop(hwnd, None)
            self._logged_skip.pop(hwnd, None)
            return
        prompt = str(yesno.get("prompt") or "").strip()
        if not prompt:
            self._drop_pending(hwnd)
            self._set_decision_status("自动同意待命：无法读取弹窗文本（安全不按）", now)
            return
        parsed = parse_select_yesno_prompt(prompt)
        kind = parsed.get("kind")
        if kind not in ("party", "teleport"):
            self._drop_pending(hwnd)
            return
        if kind == "party" and not party_on:
            self._drop_pending(hwnd)
            self._skip_once(hwnd, (kind, prompt), "自动同意跳过：自动同意队伍邀请已关闭", now)
            return
        if kind == "teleport" and not tele_on:
            self._drop_pending(hwnd)
            self._skip_once(hwnd, (kind, prompt), "自动同意跳过：自动同意传送邀请已关闭", now)
            return
        block = self._busy_reason(snap, "接收角色 %s" % target_name)
        if not block:
            block = self._busy_reason(other_snap, "本地另一角色 %s" % other_name)
        if block:
            self._drop_pending(hwnd)
            self._skip_once(hwnd, (kind, prompt), "自动同意跳过：" + block, now)
            return
        if kind == "party":
            allowed, reason = decide_party_invite(parsed.get("sender"), target_name, main_name, alt_name)
        else:
            party = self._party_for(hwnd)
            if not isinstance(party, dict) or not party.get("available"):
                allowed, reason = False, "无法读取队伍信息（安全不按）"
            elif not party.get("in_party"):
                allowed, reason = False, "接收角色 %s 当前不在队伍中" % target_name
            else:
                names = [m.get("name") for m in party.get("members", []) if isinstance(m, dict)]
                allowed, reason = decide_teleport_invite(target_name, main_name, alt_name, names, local_only)
        if not allowed:
            self._drop_pending(hwnd)
            self._skip_once(hwnd, (kind, prompt), "自动同意跳过：%s" % reason, now)
            return
        key = (kind, prompt, target_name)
        sent = self._sent.get(hwnd)
        if sent is not None and sent.get("key") == key:
            return
        rec = self._pending.get(hwnd)
        if not rec or rec.get("key") != key:
            rec = {"key": key, "count": 1}
            self._pending[hwnd] = rec
        else:
            rec["count"] += 1
        if rec["count"] < INVITE_STABLE_READS:
            return
        # 统一延迟：连续稳定读取通过后才开始计时；等待期间弹窗关闭/文本变化/规则失效都会取消
        delay = self.engine.auto_delay_for_action()
        if delay > 0:
            wait = self._waits.get(hwnd)
            if not wait or wait.get("key") != key:
                self._waits[hwnd] = {"key": key, "deadline": now + delay}
                self._set_decision_status("自动同意等待：约 %d 秒后确认（%s）" % (
                    int(round(delay)), prompt), now)
                return
            if now < wait.get("deadline", 0.0):
                return
            self._waits.pop(hwnd, None)
        else:
            self._waits.pop(hwnd, None)
        self._send_confirm(hwnd, key, target_name, kind, parsed, reason)

    def _send_confirm(self, hwnd, key, target_name, kind, parsed, reason):
        """发送选择/确认键的外层：从开始发送到弹窗消失/失败退出期间固定后台窗口的光标。

        前台窗口不固定（真人正在操作）；该窗口在等待期间变成前台时由鼠标同步线程立即解除。
        """
        self._pending.pop(hwnd, None)
        self._waits.pop(hwnd, None)
        self.engine.begin_cursor_guard(hwnd, "invite")
        try:
            return self._send_confirm_inner(hwnd, key, target_name, kind, parsed, reason)
        finally:
            self.engine.end_cursor_guard(hwnd, "invite")

    def _send_confirm_inner(self, hwnd, key, target_name, kind, parsed, reason):
        """发送“左方向键 ×N → 确认键”；同一弹窗仍开着且无变化时重试，弹窗变成别的确认框则立即停止。"""
        orig_prompt = str(parsed.get("prompt") or "").strip()
        for attempt in range(INVITE_CONFIRM_RETRIES + 1):
            posted = True
            for _i in range(INVITE_SELECT_PRESSES):
                if not self._tap(hwnd, INVITE_SELECT_VK):
                    posted = False
                    break
                time.sleep(INVITE_SELECT_GAP)
            if posted:
                posted = self._tap(hwnd, INVITE_CONFIRM_VK)
            if not posted:
                self._sent[hwnd] = {"key": key, "at": time.perf_counter(), "fail_logged": True}
                msg = "自动同意失败：无法向窗口发送选择/确认键（%s）" % target_name
                self._set_decision_status(msg, time.perf_counter())
                self._log(msg, force=True)
                return False
            deadline = time.perf_counter() + INVITE_CONFIRM_WAIT
            closed = False
            changed = False
            while time.perf_counter() < deadline:
                st = self._yesno_for(hwnd)
                if isinstance(st, dict) and st.get("available"):
                    if not st.get("open"):
                        closed = True
                        break
                    prompt2 = str(st.get("prompt") or "").strip()
                    if prompt2 and orig_prompt and prompt2 != orig_prompt:
                        changed = True
                        break
                time.sleep(INVITE_CONFIRM_POLL)
            if closed:
                self._sent.pop(hwnd, None)
                if kind == "party":
                    msg = "自动同意队伍邀请：已同意 %s 的入队邀请（接收角色 %s；%s）" % (
                        parsed.get("sender") or "?", target_name, reason)
                else:
                    msg = "自动同意传送邀请：已同意前往 %s 的传送邀请（接收角色 %s；%s）" % (
                        parsed.get("destination") or "?", target_name, reason)
                self._set_decision_status(msg, time.perf_counter())
                self._log(msg, force=True)
                return True
            if changed:
                break
            if attempt < INVITE_CONFIRM_RETRIES:
                time.sleep(INVITE_RETRY_GAP)
        self._sent[hwnd] = {"key": key, "at": time.perf_counter(), "fail_logged": True}
        msg = ("自动同意失败：已发送选择/确认键但弹窗未消失（%s；请检查游戏“确定操作”键位是否为小键盘 0、选择键是否为小键盘 4）"
               % target_name)
        self._set_decision_status(msg, time.perf_counter())
        self._log(msg, force=True)
        return False

    @staticmethod
    def _busy_reason(snap, label):
        return snapshot_block_reason(snap, label)

    def _tap(self, hwnd, vk):
        if not user32.IsWindow(hwnd):
            return False
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        ext = vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x90, 0x2C, 0x91)
        try:
            ok = post_key_message(hwnd, vk, scan, ext, False, False)
            time.sleep(TELEPORT_NAV_HOLD)
            post_key_message(hwnd, vk, scan, ext, False, True)
            time.sleep(TELEPORT_NAV_GAP)
            return bool(ok)
        except Exception:
            return False

    # ---------- 只读内存访问 ----------
    def _yesno_for(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.select_yesno_state()
        except Exception:
            return None

    def _party_for(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.party_state()
        except Exception:
            return None

    def _snapshot(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.snapshot()
        except Exception as e:
            self._log_fail("自动同意：读取角色/地图失败：%s" % e)
            try:
                mem.close()
            except Exception:
                pass
            pid = getattr(mem, "pid", None)
            if pid:
                self._memory.pop(pid, None)
                self._fail_until[pid] = time.perf_counter() + 3.0
            return None

    def _memory_for(self, hwnd):
        pid = window_pid(hwnd)
        if not pid:
            return None
        mem = self._memory.get(pid)
        if mem is not None:
            return mem
        now = time.perf_counter()
        until = self._fail_until.get(pid)
        if until is not None and now < until:
            return None
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            self._memory[pid] = mem
            self._fail_until.pop(pid, None)
            self.engine.log("自动同意：已连接游戏进程 PID %d（只读弹窗/队伍信息，不写游戏内存）" % pid)
            return mem
        except Exception as e:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
            self._fail_until[pid] = time.perf_counter() + 15.0
            self._log_fail("自动同意：连接 PID %d 失败：%s（15 秒后重试）" % (pid, e))
            return None

    # ---------- 输出 ----------
    def _skip_once(self, hwnd, key, msg, now):
        self._set_decision_status(msg, now)
        full_key = (key, msg)
        if self._logged_skip.get(hwnd) == full_key:
            return
        self._logged_skip[hwnd] = full_key
        self._log(msg, force=True)

    def _set_decision_status(self, text, now):
        self._status_hold_until = max(self._status_hold_until, now + INVITE_STATUS_HOLD)
        self._set_status(text)

    def _set_idle(self, text, now):
        if now < self._status_hold_until:
            return
        self._set_status(text)

    def _set_status(self, text):
        try:
            if text == getattr(self.engine, "invite_status", None):
                return
            self.engine.invite_status = text
            self.engine.events.put(("invite", text))
            if _should_log_status(text):
                self._log("[自动同意] " + text)
        except Exception:
            pass

    def _log(self, msg, force=False):
        self.engine.log(msg)

    def _log_fail(self, msg):
        now = time.perf_counter()
        if msg == self._last_fail_text and now - self._last_fail_log < 15.0:
            return
        self._last_fail_log = now
        self._last_fail_text = msg
        self.engine.log(msg)


class AutoDutyHelper:
    """自动确认进入副本 / 自动退本。

    进入副本：只读识别 ContentsFinderConfirm（界面名 + 可见性 + 副本名）→ 连续稳定读取 → 统一延迟 →
    向该角色窗口发“小键盘 0 → 4 → 0”（「参加」不是默认焦点）→ 复核确认窗消失；失败不盲目重试。
    自动退本：布防（两个绑定角色同在一处受限区域）→ 主号离开副本 → 统一延迟 →
    给小号发“U → 小键盘 0/0/4/0”（该序列已含确认框的选项与确认）→ 复核地图是否真的离开。
    发送期间固定后台窗口光标（owner=duty_confirm / leave_duty）；任何一环读不到/不确定都跳过（fail-closed）。
    """

    def __init__(self, engine):
        self.engine = engine
        self._thread = None
        self._stop = threading.Event()
        self._memory = {}
        self._fail_until = {}
        self._enter_pending = {}   # hwnd -> {"key": (角色, 副本名), "count": n}
        self._enter_waits = {}     # hwnd -> {"key": ..., "deadline": t}：统一延迟下尚未到点的确认
        self._enter_sent = {}      # hwnd -> {"key": ..., "at": t}：同一确认窗已处理过，不重复按
        self._enter_skipped = {}   # hwnd -> (key, 提示)：跳过提示只写一次
        self._leave = {}           # 退本状态机：{"alt_h","alt_name","terr","phase","deadline"}
        self._delay_epoch = -1     # 记录已应用的延迟配置版本；变化时取消未执行的等待
        self._enter_hold_until = 0.0
        self._leave_hold_until = 0.0
        self._sending = False      # 正在向某个窗口发确认/退本按键（自动传送据此让位）
        self._last_fail_log = 0.0
        self._last_fail_text = ""

    # ---------- 生命周期 ----------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="keysync-autoduty", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        th = self._thread
        if th is not None:
            th.join(2.0)
        self._thread = None
        for mem in list(self._memory.values()):
            try:
                mem.close()
            except Exception:
                pass
        self._memory.clear()
        self._fail_until.clear()
        self._clear_state()
        self._set_enter_status("")
        self._set_leave_status("")

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as e:
                self._log_fail("自动确认与退本异常：%s" % e)
            self._stop.wait(DUTY_TICK)

    def _clear_state(self):
        self._enter_pending.clear()
        self._enter_waits.clear()
        self._enter_sent.clear()
        self._enter_skipped.clear()
        self._leave = {}

    def _prune(self, targets):
        tset = set(targets)
        for d in (self._enter_pending, self._enter_waits, self._enter_sent, self._enter_skipped):
            for h in list(d.keys()):
                if h not in tset:
                    d.pop(h, None)
        alt_h = self._leave.get("alt_h")
        if alt_h is not None and alt_h not in tset:
            self._leave = {}

    def _sync_delay_epoch(self):
        """延迟模式/秒数变化后立即取消未执行的等待；下一次符合条件时按新设置重新计时。"""
        epoch = int(getattr(self.engine, "_auto_delay_epoch", 0))
        if self._delay_epoch != epoch:
            self._enter_waits.clear()
            self._delay_epoch = epoch

    # ---------- 主逻辑 ----------
    def _tick(self):
        eng = self.engine
        now = time.perf_counter()
        with eng.lock:
            enter_on = bool(getattr(eng, "auto_confirm_enter_duty", False))
            leave_on = bool(getattr(eng, "auto_leave_duty", False))
            targets = [h for h in list(getattr(eng, "targets", ()) or ()) if user32.IsWindow(h)]
            hold = set(getattr(eng, "_teleport_hold", set()) or set())
            main_name = sanitize_character_name(getattr(eng, "teleport_main_name", ""))
            alt_name = sanitize_character_name(getattr(eng, "teleport_alt_name", ""))
        self._sync_delay_epoch()
        if not enter_on:
            self._enter_pending.clear()
            self._enter_waits.clear()
            self._enter_sent.clear()
            self._enter_skipped.clear()
            self._set_enter_status("")
        if not leave_on:
            self._leave = {}
            self._set_leave_status("")
        if not enter_on and not leave_on:
            return
        self._prune(targets)
        if not main_name or not alt_name or main_name == alt_name:
            self._clear_state()
            self._set_enter_status("自动确认与退本待命：请先在自动传送设置中绑定主号和小号角色名")
            self._set_leave_status("自动确认与退本待命：请先在自动传送设置中绑定主号和小号角色名")
            return
        if hold:
            self._clear_state()
            self._set_enter_status("自动确认进入副本暂停：自动传送进行中")
            self._set_leave_status("自动退本暂停：自动传送进行中")
            return
        win = {}
        for h in targets:
            snap = self._snapshot(h)
            if not snap or not snap.get("ok"):
                continue
            nm = str(snap.get("name") or "").strip()
            if nm in (main_name, alt_name) and nm not in win:
                win[nm] = (h, snap)
        if enter_on:
            for name in (main_name, alt_name):
                item = win.get(name)
                if item is not None:
                    self._check_enter(item[0], item[1], name, now)
            missing = [nm for nm in (main_name, alt_name) if nm not in win]
            if missing:
                self._set_enter_idle("自动确认进入副本待命：未找到绑定角色（%s；需两个角色窗口在线并已勾选）"
                                     % "、".join(missing), now)
            else:
                self._set_enter_idle("自动确认进入副本待命：未检测到进入副本确认窗（延迟：%s）"
                                     % self._delay_desc(), now)
        if leave_on:
            self._check_leave(now, win, main_name, alt_name)

    # ---------- 进入副本 ----------
    def _check_enter(self, hwnd, snap, name, now):
        st = self._confirm_for(hwnd)
        if not isinstance(st, dict) or not st.get("available"):
            self._drop_enter(hwnd)
            if isinstance(st, dict):
                self._set_enter_decision("自动确认进入副本待命：无法读取确认窗状态（安全不按）", now)
            return
        if not st.get("open"):
            self._drop_enter(hwnd)
            self._enter_sent.pop(hwnd, None)
            self._enter_skipped.pop(hwnd, None)
            return
        duty_name = str(st.get("name") or "").strip()
        key = (name, duty_name)
        block = snapshot_block_reason(snap, "角色 %s" % name)
        if block:
            self._drop_enter(hwnd)
            self._skip_enter_once(hwnd, key, "自动确认进入副本跳过：" + block, now)
            return
        rec = self._enter_pending.get(hwnd)
        if not rec or rec.get("key") != key:
            rec = {"key": key, "count": 1}
            self._enter_pending[hwnd] = rec
        else:
            rec["count"] += 1
        if rec["count"] < DUTY_STABLE_READS:
            return
        sent = self._enter_sent.get(hwnd)
        if sent is not None and sent.get("key") == key:
            return
        # 统一延迟：连续稳定读取通过后才开始计时；等待期间确认窗关闭/副本名变化都会取消
        delay = self.engine.auto_delay_for_action()
        if delay > 0:
            wait = self._enter_waits.get(hwnd)
            if not wait or wait.get("key") != key:
                self._enter_waits[hwnd] = {"key": key, "deadline": now + delay}
                self._set_enter_decision("自动确认进入副本等待：约 %d 秒后确认“%s”（%s）" % (
                    int(round(delay)), duty_name or "未知副本", name), now)
                return
            if now < wait.get("deadline", 0.0):
                return
        self._enter_waits.pop(hwnd, None)
        self._drop_enter(hwnd)
        self._send_enter(hwnd, key, name, duty_name)

    def _send_enter(self, hwnd, key, name, duty_name):
        """发送确认键的外层：发送与复核期间固定后台窗口光标（前台立即解除由同步线程负责）。"""
        self._sending = True
        self.engine.begin_cursor_guard(hwnd, "duty_confirm")
        try:
            ok = self._send_enter_inner(hwnd, name, duty_name)
        finally:
            self.engine.end_cursor_guard(hwnd, "duty_confirm")
            self._sending = False
        # 成功与失败都记下本次确认窗的 key：同一个窗不重复按，窗关闭/换副本后自动失效
        self._enter_sent[hwnd] = {"key": key, "at": time.perf_counter()}
        return ok

    def _send_enter_inner(self, hwnd, name, duty_name):
        for attempt in range(DUTY_CONFIRM_RETRIES + 1):
            posted = True
            for vk in DUTY_ENTER_VKS:
                if not self._tap(hwnd, vk):
                    posted = False
                    break
            if not posted:
                msg = "自动确认进入副本失败：无法向角色 %s 的窗口发送确认键" % name
                self._set_enter_decision(msg, time.perf_counter())
                self._log(msg, force=True)
                return False
            deadline = time.perf_counter() + DUTY_CONFIRM_WAIT
            closed = False
            changed = False
            while time.perf_counter() < deadline:
                st = self._confirm_for(hwnd)
                if isinstance(st, dict) and st.get("available"):
                    if not st.get("open"):
                        closed = True
                        break
                    nm2 = str(st.get("name") or "").strip()
                    if nm2 and duty_name and nm2 != duty_name:
                        changed = True
                        break
                time.sleep(DUTY_POLL)
            if closed:
                msg = "自动确认进入副本：已确认进入“%s”（角色 %s）" % (duty_name or "未知副本", name)
                self._set_enter_decision(msg, time.perf_counter())
                self._log(msg, force=True)
                return True
            if changed:
                break
            if attempt < DUTY_CONFIRM_RETRIES:
                time.sleep(DUTY_RETRY_GAP)
        msg = ("自动确认进入副本失败：已发送确认键但确认窗未消失（角色 %s；请检查游戏“确定操作”键位是否为小键盘 0）"
               % name)
        self._set_enter_decision(msg, time.perf_counter())
        self._log(msg, force=True)
        return False

    def _drop_enter(self, hwnd):
        self._enter_pending.pop(hwnd, None)
        self._enter_waits.pop(hwnd, None)

    def _skip_enter_once(self, hwnd, key, msg, now):
        self._set_enter_decision(msg, now)
        full_key = (key, msg)
        if self._enter_skipped.get(hwnd) == full_key:
            return
        self._enter_skipped[hwnd] = full_key
        self._log(msg, force=True)

    # ---------- 自动退本 ----------
    def _check_leave(self, now, win, main_name, alt_name):
        with self.engine.lock:
            menu_vk = int(getattr(self.engine, "leave_duty_menu_vk", 0) or 0)
        if not menu_vk:
            self._leave = {}
            self._set_leave_idle("自动退本待命：未设置任务菜单键（默认 U，可在配置文件 leave_duty_menu_vk 修改）", now)
            return
        if main_name not in win or alt_name not in win:
            st = self._leave
            alt_entry = win.get(alt_name)
            if st and alt_entry is None:
                self._leave = {}
                self._log("[自动退本] 布防解除：小号窗口不可见", force=True)
                self._set_leave_idle("自动退本待命：未找到小号窗口（%s）" % alt_name, now)
                return
            if st and alt_entry is not None:
                self._keep_armed_without_main(st, now)
                return
            self._leave = {}
            missing = [nm for nm in (main_name, alt_name) if nm not in win]
            self._set_leave_idle("自动退本待命：未找到绑定角色（%s；需两个角色窗口在线并已勾选）"
                                 % "、".join(missing), now)
            return
        main_h, main_snap = win[main_name]
        alt_h, alt_snap = win[alt_name]
        st = self._leave
        if not st:
            armed, terr, reason = duty_zone_armed(main_snap, alt_snap)
            if not armed:
                self._set_leave_idle("自动退本待命：%s" % reason, now)
                return
            ok, why = self._party_pair_ok(main_h, alt_h, main_name, alt_name)
            if not ok:
                self._set_leave_idle("自动退本待命：%s" % why, now)
                return
            self._leave = {"alt_h": alt_h, "alt_name": alt_name, "terr": terr,
                           "phase": "armed", "deadline": 0.0, "armed_at": now,
                           "main_gone_since": 0.0}
            msg = "自动退本已布防：主号离开副本后自动退出小号 %s（地图 %d）" % (alt_name, terr)
            self._set_leave_decision(msg, now)
            self._log("[自动退本] " + msg, force=True)
            return
        st["main_gone_since"] = 0.0
        if st.get("phase") == "armed":
            if self._left_territory(alt_snap, st.get("terr")):
                # 小号先离开或换到别的副本：解除布防，等两人再次同处副本时重新布防
                self._leave = {}
                msg = "自动退本：小号 %s 已先离开该副本，解除布防" % alt_name
                self._set_leave_decision(msg, now)
                self._log("[自动退本] " + msg, force=True)
                return
            if not self._main_left_duty(main_snap, st, now):
                return
            delay = self.engine.auto_delay_for_action()
            st["phase"] = "wait"
            st["deadline"] = now + delay
            msg = "自动退本：主号已离开副本，准备退出小号 %s（%s）" % (
                st.get("alt_name"), "约 %d 秒后执行" % int(round(delay)) if delay > 0 else "立即执行")
            self._set_leave_decision(msg, now)
            self._log("[自动退本] " + msg, force=True)
            return
        if st.get("phase") != "wait":
            return
        if now < st.get("deadline", 0.0):
            return
        alt_h = st.get("alt_h")
        alt_name2 = str(st.get("alt_name") or "")
        terr = st.get("terr")
        if not user32.IsWindow(alt_h):
            self._leave = {}
            return
        # 复核小号仍在同一副本区域且状态可安全操作；任何不确定都取消本次退本
        snap = self._snapshot(alt_h)
        block = snapshot_block_reason(snap, "小号 %s" % alt_name2)
        if block:
            self._leave = {}
            msg = "自动退本取消：%s" % block
            self._set_leave_decision(msg, time.perf_counter())
            self._log("[自动退本] " + msg, force=True)
            return
        if self._left_territory(snap, terr):
            self._leave = {}
            msg = "自动退本：小号 %s 已不在该副本，无需操作" % alt_name2
            self._set_leave_decision(msg, time.perf_counter())
            self._log("[自动退本] " + msg, force=True)
            return
        if self._main_seen_in(main_h, terr):
            # 主号又回到同一副本（窗口重新可读）：取消本次退本，避免误退小号
            self._leave = {}
            msg = "自动退本取消：主号仍在副本内（或刚读图回来），本次不退出小号 %s" % alt_name2
            self._set_leave_decision(msg, time.perf_counter())
            self._log("[自动退本] " + msg, force=True)
            return
        if self.engine.is_teleport_held(alt_h):
            self._leave = {}
            msg = "自动退本取消：小号 %s 正在自动传送，跳过本次退本" % alt_name2
            self._set_leave_decision(msg, time.perf_counter())
            self._log("[自动退本] " + msg, force=True)
            return
        self._leave = {}
        self._send_leave(alt_h, terr, alt_name2)

    def _main_seen_in(self, main_h, terr):
        """主号此刻是否可读且仍在指定副本区域（用于发键前复核，防止误退小号）。"""
        snap = self._snapshot(main_h)
        if not isinstance(snap, dict) or not snap.get("ok") or not snap.get("loaded"):
            return False
        try:
            return int(snap.get("territory") or 0) == int(terr or 0)
        except (TypeError, ValueError):
            return False

    def _main_left_duty(self, main_snap, st, now):
        """主号是否已离开布防时所在副本：territory 变化、或布防稳定期后主号进入读图（loaded=False）都算。
        读不到主号快照时按“还没离开”处理，由 _keep_armed_without_main 的宽限兜底。"""
        if not isinstance(main_snap, dict) or not main_snap.get("ok"):
            return False
        settled = now - float(st.get("armed_at") or 0.0) >= DUTY_ARM_SETTLE
        if not main_snap.get("loaded"):
            return settled
        try:
            return int(main_snap.get("territory") or 0) != int(st.get("terr") or 0)
        except (TypeError, ValueError):
            return False

    def _keep_armed_without_main(self, st, now):
        """布防期间主号窗口暂时读不到（多半是在读图/切图）：不清布防，超宽限才放弃。
        持续不可见超过 DUTY_MAIN_GONE_LEAVE 后按“主号已离开”推进，避免布防永远等不到触发。"""
        since = float(st.get("main_gone_since") or 0.0)
        if not since:
            st["main_gone_since"] = now
            self._log("[自动退本] 主号窗口暂时不可见（可能正在读图/离开），先保留布防", force=True)
            return
        gone = now - since
        if gone >= DUTY_MAIN_GONE_GRACE:
            self._leave = {}
            msg = "自动退本取消：主号连续 %.0f 秒不可见，放弃本次布防" % DUTY_MAIN_GONE_GRACE
            self._set_leave_decision(msg, now)
            self._log("[自动退本] " + msg, force=True)
            return
        if st.get("phase") == "armed" and gone >= DUTY_MAIN_GONE_LEAVE:
            delay = self.engine.auto_delay_for_action()
            st["phase"] = "wait"
            st["deadline"] = now + delay
            msg = "自动退本：主号已连续 %.0f 秒不可见，按已离开处理，准备退出小号 %s" % (
                gone, st.get("alt_name"))
            self._set_leave_decision(msg, now)
            self._log("[自动退本] " + msg, force=True)

    def _send_leave(self, hwnd, terr, name):
        """发送退出任务按键的外层：发送与复核期间固定后台窗口光标，并对外标记“退本进行中”。"""
        self._sending = True
        self.engine.begin_cursor_guard(hwnd, "leave_duty")
        try:
            return self._send_leave_inner(hwnd, terr, name)
        finally:
            self.engine.end_cursor_guard(hwnd, "leave_duty")
            self._sending = False

    def busy(self):
        """退本是否正在布防/等待/执行（自动传送据此让位，避免抢同一个窗口的按键）。"""
        return bool(self._sending or self._leave)

    def _send_leave_inner(self, hwnd, terr, name):
        """先直接发导航 0 → 0 → 4 → 0：同步通常已经替小号把任务菜单打开，这时再按菜单键反而会关掉；
        没离开才补按一次任务菜单键（借前台）再发导航。最后只复核地图是否真的离开。"""
        with self.engine.lock:
            mods = int(getattr(self.engine, "leave_duty_menu_mods", 0) or 0)
            vk = int(getattr(self.engine, "leave_duty_menu_vk", 0) or 0)
        for step in ("nav", "menu_nav"):
            if step == "menu_nav":
                if not vk:
                    msg = "自动退本失败：未设置任务菜单键（默认 U，可在配置 leave_duty_menu_vk 修改）"
                    self._set_leave_decision(msg, time.perf_counter())
                    self._log(msg, force=True)
                    return False
                if not self._press_menu_key_with_focus(hwnd, mods, vk):
                    msg = "自动退本失败：无法向小号 %s 的窗口发送任务菜单键" % name
                    self._set_leave_decision(msg, time.perf_counter())
                    self._log(msg, force=True)
                    return False
                time.sleep(DUTY_MENU_OPEN_WAIT)
            posted = True
            for nav_vk in DUTY_LEAVE_NAV_VKS:
                if not self._tap(hwnd, nav_vk):
                    posted = False
                    break
            if not posted:
                msg = "自动退本失败：无法向小号 %s 的窗口发送退出任务按键" % name
                self._set_leave_decision(msg, time.perf_counter())
                self._log(msg, force=True)
                return False
            if self._wait_left(hwnd, terr, DUTY_LEAVE_VERIFY_WAIT):
                msg = "自动退本：已退出小号 %s（地图 %d）" % (name, terr)
                self._set_leave_decision(msg, time.perf_counter())
                self._log(msg, force=True)
                return True
        # 两次都没退出去：尽力把可能还开着的任务菜单关掉，别把窗口留在小号面前
        self._tap(hwnd, VK_ESCAPE)
        msg = ("自动退本失败：已发送退出任务按键，但小号 %s 在两次尝试后仍没有离开副本（地图 %d；%s）"
               % (name, terr, self._menu_diag(hwnd)))
        self._set_leave_decision(msg, time.perf_counter())
        self._log(msg, force=True)
        return False

    def _press_menu_key_with_focus(self, hwnd, mods, vk):
        """后台窗口的系统快捷键常被吞（真机实测 U 投递到后台不生效），
        因此临时把该窗口切到前台再按键，按完立刻把前台还给原来的窗口。返回是否成功发出。"""
        prev_fg = 0
        switched = False
        try:
            prev_fg = int(user32.GetForegroundWindow() or 0)
        except Exception:
            prev_fg = 0
        if prev_fg != hwnd:
            try:
                switched = bool(force_foreground_window(hwnd))
            except Exception:
                switched = False
            if switched:
                time.sleep(DUTY_FOREGROUND_SETTLE)
        try:
            return bool(self.engine._post_key_combo(hwnd, mods, vk, slow=True))
        finally:
            if switched and prev_fg:
                try:
                    force_foreground_window(prev_fg)
                except Exception:
                    pass

    def _duty_menu_state(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.addon_window_state(ADDON_DUTY_MENU_NAMES)
        except Exception:
            return None

    def _menu_diag(self, hwnd):
        """任务菜单没打开时给一条可诊断的说明：读不到状态，或列出当前可见界面名。"""
        st = self._duty_menu_state(hwnd)
        if not isinstance(st, dict):
            return "无法读取界面状态（安全不按）"
        if not st.get("available"):
            return str(st.get("reason") or "无法读取界面状态")
        names = [n for n in (st.get("visible") or []) if n][:8]
        return "当前可见界面：%s" % ("、".join(names) if names else
                                    "无（可能是任务菜单键没送到后台窗口或键位不是默认 U）")

    def _wait_left(self, hwnd, terr, timeout):
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            if self._left_territory(self._snapshot(hwnd), terr):
                return True
            time.sleep(DUTY_TICK)
        return False

    @staticmethod
    def _left_territory(snap, terr):
        """是否已离开指定区域：过图瞬间 loaded=False 也算离开，避免读图空档被当成“还在副本”。"""
        if not isinstance(snap, dict) or not snap.get("ok"):
            return False
        if not snap.get("loaded"):
            return True
        try:
            return int(snap.get("territory") or 0) != int(terr or 0)
        except (TypeError, ValueError):
            return False

    def _party_pair_ok(self, main_h, alt_h, main_name, alt_name):
        """布防前一次性校验两人仍互为队伍成员；读不到按不满足处理（fail-closed）。"""
        members = {}
        for h, label in ((main_h, "主号"), (alt_h, "小号")):
            party = self._party_for(h)
            if not isinstance(party, dict) or not party.get("available"):
                return False, "无法读取%s队伍信息（安全不动）" % label
            if not party.get("in_party"):
                return False, "%s当前不在队伍中" % label
            members[label] = [str(m.get("name") or "").strip()
                              for m in party.get("members", []) if isinstance(m, dict)]
        if alt_name not in members["主号"] or main_name not in members["小号"]:
            return False, "主号与小号不在同一队伍中"
        return True, ""

    def _delay_desc(self):
        with self.engine.lock:
            mode = self.engine.auto_action_delay_mode
            seconds = self.engine.auto_action_delay_seconds
        label = AUTO_DELAY_MODES_LABELS.get(mode, "立即执行")
        if mode == "fixed":
            return "%s %d 秒" % (label, seconds)
        if mode == "random":
            return "%s 1~10 秒" % label
        return label

    def _tap(self, hwnd, vk):
        if not user32.IsWindow(hwnd):
            return False
        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        ext = vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x90, 0x2C, 0x91)
        try:
            ok = post_key_message(hwnd, vk, scan, ext, False, False)
            time.sleep(TELEPORT_NAV_HOLD)
            post_key_message(hwnd, vk, scan, ext, False, True)
            time.sleep(TELEPORT_NAV_GAP)
            return bool(ok)
        except Exception:
            return False

    # ---------- 只读内存访问 ----------
    def _confirm_for(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.contents_finder_confirm_state()
        except Exception:
            return None

    def _party_for(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.party_state()
        except Exception:
            return None

    def _snapshot(self, hwnd):
        mem = self._memory_for(hwnd)
        if mem is None:
            return None
        try:
            return mem.snapshot()
        except Exception as e:
            self._log_fail("自动确认与退本：读取角色/地图失败：%s" % e)
            try:
                mem.close()
            except Exception:
                pass
            pid = getattr(mem, "pid", None)
            if pid:
                self._memory.pop(pid, None)
                self._fail_until[pid] = time.perf_counter() + 3.0
            return None

    def _memory_for(self, hwnd):
        pid = window_pid(hwnd)
        if not pid:
            return None
        mem = self._memory.get(pid)
        if mem is not None:
            return mem
        now = time.perf_counter()
        until = self._fail_until.get(pid)
        if until is not None and now < until:
            return None
        mem = None
        try:
            mem = FF14Memory(pid)
            mem.prepare()
            self._memory[pid] = mem
            self._fail_until.pop(pid, None)
            self.engine.log("自动确认与退本：已连接游戏进程 PID %d（只读确认窗/地图/队伍，不写游戏内存）" % pid)
            return mem
        except Exception as e:
            if mem is not None:
                try:
                    mem.close()
                except Exception:
                    pass
            self._fail_until[pid] = time.perf_counter() + 15.0
            self._log_fail("自动确认与退本：连接 PID %d 失败：%s（15 秒后重试）" % (pid, e))
            return None

    # ---------- 输出 ----------
    def _set_enter_decision(self, text, now):
        self._enter_hold_until = max(self._enter_hold_until, now + DUTY_STATUS_HOLD)
        self._set_enter_status(text)

    def _set_enter_idle(self, text, now):
        if now < self._enter_hold_until:
            return
        self._set_enter_status(text)

    def _set_leave_decision(self, text, now):
        self._leave_hold_until = max(self._leave_hold_until, now + DUTY_STATUS_HOLD)
        self._set_leave_status(text)

    def _set_leave_idle(self, text, now):
        if now < self._leave_hold_until:
            return
        self._set_leave_status(text)

    def _set_enter_status(self, text):
        try:
            if text == getattr(self.engine, "enter_duty_status", None):
                return
            self.engine.enter_duty_status = text
            self.engine.events.put(("enter_duty", text))
            if _should_log_status(text):
                self._log("[自动确认] " + text)
        except Exception:
            pass

    def _set_leave_status(self, text):
        try:
            if text == getattr(self.engine, "leave_duty_status", None):
                return
            self.engine.leave_duty_status = text
            self.engine.events.put(("leave_duty", text))
            if _should_log_status(text):
                self._log("[自动退本] " + text)
        except Exception:
            pass

    def _log(self, msg, force=False):
        self.engine.log(msg)

    def _log_fail(self, msg):
        now = time.perf_counter()
        if msg == self._last_fail_text and now - self._last_fail_log < 15.0:
            return
        self._last_fail_log = now
        self._last_fail_text = msg
        self.engine.log(msg)
