# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""自动传送的只读遥测记录器。

这里只保存程序已经观察到的事实：阶段、目标、尝试结果，以及向后台窗口
投递了哪些语义按键。它不读取游戏内存，也不发送任何输入。

特别注意：``posted`` 只表示 PostMessage 调用成功，不代表游戏已处理该按键；
菜单是否打开、当前选中哪一项在单独校验接入前始终保持 ``unknown``。
"""
import threading
from collections import deque
from copy import deepcopy
from datetime import datetime


TELEMETRY_VERSION = 1
DEFAULT_MAX_ACTIONS = 128
DEFAULT_MAX_PHASES = 48
TERMINAL_OUTCOMES = ("succeeded", "failed", "cancelled")


def iso_now():
    """本地时区的 ISO 8601 时间（毫秒精度）。"""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def unknown_ui_observation():
    """尚未读取 UI 状态时的明确“未知”，不能当成未打开或未选中。"""
    return {
        "observed": False,
        "menu_open": None,
        "selected_index": None,
        "selected_aetheryte_id": None,
        "confidence": "unknown",
        "source": "addon_teleport",
        "reason": "尚未读取传送窗口状态",
    }


def unavailable_snapshot():
    """自动传送工作线程尚未创建或已停止时的只读占位快照。"""
    return {
        "telemetry_version": TELEMETRY_VERSION,
        "available": False,
        "reason": "auto teleporter is not running",
        "phase": "unavailable",
        "phase_reason": "auto teleporter is not running",
        "phase_since": "",
        "phase_history": [],
        "active_attempt": None,
        "last_attempt": None,
        "actions": [],
        "last_action_seq": 0,
        "ui_observation": unknown_ui_observation(),
        "active": False,
    }


class TeleportTelemetry:
    """线程安全、内存有界的自动传送遥测。

    写方是自动传送工作线程；读方是本机只读 API 线程。所有快照均返回副本，
    调用方修改返回值不会影响内部状态。
    """

    def __init__(self, clock=None, max_actions=DEFAULT_MAX_ACTIONS,
                 max_phases=DEFAULT_MAX_PHASES):
        self._clock = clock or iso_now
        self._lock = threading.RLock()
        self._actions = deque(maxlen=max(1, int(max_actions)))
        self._phase_history = deque(maxlen=max(1, int(max_phases)))
        self._phase = ""
        self._phase_reason = ""
        self._phase_since = ""
        self._action_seq = 0
        self._attempt_seq = 0
        self._active_attempt = None
        self._last_attempt = None
        self._ui = unknown_ui_observation()
        self._set_phase_locked("idle", "initialized")

    def _set_phase_locked(self, phase, reason, at=None):
        phase = str(phase or "unknown")
        reason = str(reason or "")
        if phase == self._phase and reason == self._phase_reason:
            return False
        at = at or self._clock()
        self._phase = phase
        self._phase_reason = reason
        self._phase_since = at
        self._phase_history.append({"at": at, "phase": phase, "reason": reason})
        if self._active_attempt is not None:
            self._active_attempt["stage"] = phase
            self._active_attempt["stage_reason"] = reason
            self._active_attempt["stage_changed_at"] = at
        return True

    def set_phase(self, phase, reason=""):
        """记录程序当前阶段；阶段和原因都未变化时不重复写历史。"""
        with self._lock:
            return self._set_phase_locked(phase, reason)

    def begin_attempt(self, controller, target, destination, list_source="telepo_live",
                      housing_mode=False, expect_house_key=None):
        """开始一次传送尝试，返回递增的尝试编号。"""
        at = self._clock()
        with self._lock:
            self._attempt_seq += 1
            attempt = {
                "id": self._attempt_seq,
                "started_at": at,
                "finished_at": None,
                "outcome": "running",
                "stage": self._phase or "preparing",
                "stage_reason": self._phase_reason,
                "stage_changed_at": at,
                "reason": "",
                "controller": deepcopy(controller or {}),
                "target": deepcopy(target or {}),
                "destination": deepcopy(destination or {}),
                "list_source": str(list_source or ""),
                "housing_mode": bool(housing_mode),
                "expect_house_key": list(expect_house_key) if expect_house_key else None,
                "action_count": 0,
                "last_action": None,
            }
            self._active_attempt = attempt
            self._set_phase_locked("preparing", "target resolved; preparing hold", at)
            return self._attempt_seq

    def finish_attempt(self, outcome, reason=""):
        """结束进行中的尝试并把阶段停在终态；无进行中尝试时返回 None。"""
        outcome = str(outcome or "")
        if outcome not in TERMINAL_OUTCOMES:
            raise ValueError("invalid teleport outcome: %s" % outcome)
        at = self._clock()
        with self._lock:
            attempt = self._active_attempt
            if attempt is None:
                return None
            done = deepcopy(attempt)
            done.update({"finished_at": at, "outcome": outcome, "reason": str(reason or "")})
            self._last_attempt = done
            self._active_attempt = None
            self._set_phase_locked(outcome, str(reason or ""), at)
            return deepcopy(done)

    def record_action(self, kind, posted, key="", detail="", index=None, total=None):
        """记录一次已尝试的语义动作。

        posted 仅表示后台按键投递成功，不等于游戏 UI 已处理；未知结果的投递
        用 None 表示。返回动作序号。
        """
        at = self._clock()
        with self._lock:
            self._action_seq += 1
            action = {
                "seq": self._action_seq,
                "at": at,
                "kind": str(kind or ""),
                "posted": None if posted is None else bool(posted),
                "key": str(key or ""),
                "detail": str(detail or ""),
            }
            if index is not None:
                action["index_zero_based"] = int(index)
            if total is not None:
                action["total"] = int(total)
            self._actions.append(action)
            if self._active_attempt is not None:
                self._active_attempt["action_count"] += 1
                self._active_attempt["last_action"] = deepcopy(action)
            return self._action_seq

    def set_ui_observation(self, **observation):
        """预留给后续只读校验接入；未给出的字段保持 unknown/原值。"""
        with self._lock:
            for key in ("observed", "menu_open", "selected_index",
                        "selected_aetheryte_id", "confidence", "source", "reason"):
                if key in observation:
                    self._ui[key] = deepcopy(observation[key])

    def snapshot(self):
        """返回可 JSON 序列化的深拷贝快照。"""
        with self._lock:
            return {
                "telemetry_version": TELEMETRY_VERSION,
                "phase": self._phase,
                "phase_reason": self._phase_reason,
                "phase_since": self._phase_since,
                "phase_history": [deepcopy(item) for item in self._phase_history],
                "active_attempt": deepcopy(self._active_attempt),
                "last_attempt": deepcopy(self._last_attempt),
                "actions": [deepcopy(item) for item in self._actions],
                "last_action_seq": self._action_seq,
                "ui_observation": deepcopy(self._ui),
            }
