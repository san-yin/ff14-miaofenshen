# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""战斗感知层 · 后台只读观测（默认关闭，只写诊断日志）。

只读：读取与解析全部走 keysync.perception（OpenProcess 只读 + ReadProcessMemory）；
不写游戏内存、不发送输入、不调用游戏函数、不参与任何同步/校准/传送判断。

开关（engine.perception_enabled）关闭时线程只睡不读，几乎零开销；打开后约每 2 秒
给每个 ff14_dx11.exe 进程读一份摘要：
  - 关键状态变化（读条开始/结束、目标切换、进/出战斗、自身死亡/复活）立刻写一行；
  - 每 60 秒写一行紧凑摘要；
  - 全部追加写入 keysync_diag.log，不往界面日志刷屏。
"""
import threading
import time

from .common import diag_log
from .memory import FF14Memory
from .perception import collect_snapshot, list_ffxiv_pids, resolve_static

PERCEPTION_IDLE_INTERVAL = 2.0    # 关闭时只检查开关的间隔（秒）
PERCEPTION_SAMPLE_INTERVAL = 2.0  # 打开后的采样间隔（秒）
PERCEPTION_HEARTBEAT_SEC = 60.0   # 兜底摘要间隔（秒）


def perception_state(snap):
    """提取用于判断“关键变化”的状态签名；读取失败时 ok=False。"""
    if not isinstance(snap, dict) or snap.get("error"):
        return {"ok": False}
    sec = snap.get("sections") or {}
    ch = sec.get("character") if isinstance(sec.get("character"), dict) else {}
    ca = sec.get("cast") if isinstance(sec.get("cast"), dict) else {}
    tg_sec = sec.get("target") if isinstance(sec.get("target"), dict) else {}
    tgt = tg_sec.get("target") if isinstance(tg_sec.get("target"), dict) else None
    return {
        "ok": True,
        "dead": ch.get("dead"),
        "in_combat": ch.get("in_combat"),
        "casting": ca.get("casting"),
        "cast_action": ca.get("action_id"),
        "target_entity": tgt.get("entity_id") if tgt else None,
    }


def describe_perception_changes(prev, cur, snap):
    """对比两次签名，返回需要立刻写入日志的短句列表；首轮或读取失败返回空。"""
    if not cur.get("ok") or not prev or not prev.get("ok"):
        return []
    sec = snap.get("sections") or {}
    out = []
    if prev.get("casting") != cur.get("casting"):
        if cur.get("casting"):
            ca = sec.get("cast") if isinstance(sec.get("cast"), dict) else {}
            out.append("读条开始 action=%s total=%s" % (ca.get("action_id"), ca.get("total")))
        else:
            out.append("读条结束")
    if prev.get("target_entity") != cur.get("target_entity"):
        tg_sec = sec.get("target") if isinstance(sec.get("target"), dict) else {}
        tgt = tg_sec.get("target") if isinstance(tg_sec.get("target"), dict) else None
        out.append("目标切换 → %s" % (tgt.get("name") if tgt else "无"))
    if prev.get("in_combat") != cur.get("in_combat"):
        out.append("进入战斗" if cur.get("in_combat") else "脱离战斗")
    if prev.get("dead") != cur.get("dead") and cur.get("dead") is not None:
        out.append("自身死亡" if cur.get("dead") else "自身复活")
    if (prev.get("cast_action") != cur.get("cast_action") and cur.get("casting")
            and prev.get("casting") and cur.get("cast_action")):
        out.append("读条技能变更 → %s" % cur.get("cast_action"))
    return out


def compact_perception_line(snap):
    """一行紧凑摘要（心跳用）；连接失败时返回失败说明。"""
    pid = snap.get("pid")
    if snap.get("error"):
        return "感知 PID %s 连接失败：%s" % (pid, snap.get("error"))
    sec = snap.get("sections") or {}
    ch = sec.get("character") if isinstance(sec.get("character"), dict) else {}
    ps = sec.get("player_state") if isinstance(sec.get("player_state"), dict) else {}
    ca = sec.get("cast") if isinstance(sec.get("cast"), dict) else {}
    st = sec.get("statuses") if isinstance(sec.get("statuses"), dict) else {}
    tg_sec = sec.get("target") if isinstance(sec.get("target"), dict) else {}
    tgt = tg_sec.get("target") if isinstance(tg_sec.get("target"), dict) else None
    jg = sec.get("job_gauge") if isinstance(sec.get("job_gauge"), dict) else {}
    g = jg.get("gauge") if isinstance(jg.get("gauge"), dict) else {}
    party = sec.get("party") if isinstance(sec.get("party"), dict) else {}

    if ca.get("casting"):
        cast_txt = "action=%s %s/%s" % (ca.get("action_id"), ca.get("elapsed"), ca.get("total"))
    elif ca.get("readable") is False:
        cast_txt = "unknown"
    else:
        cast_txt = "无"
    if not tgt:
        tgt_txt = "无（%s）" % ("读取失败" if tg_sec.get("readable") is False else "未选中")
    else:
        tgt_txt = "%s hp=%s/%s 距离=%s" % (
            tgt.get("name"), tgt.get("hp"), tgt.get("max_hp"), tgt.get("distance"))
    if st.get("readable") is False:
        buff_txt = "unknown"
    else:
        buff_txt = str(len(st.get("statuses") or []))
    if g.get("supported"):
        gauge_txt = "%s(%s)" % (g.get("job"), " ".join(
            "%s=%s" % (k, v) for k, v in sorted(g.items())
            if k not in ("supported", "job", "anomalies")
            and not k.endswith("_raw")))
    elif jg.get("readable") is False:
        gauge_txt = "unknown"
    else:
        gauge_txt = "未接入"
    return ("PID %s %s job=%s lv=%s hp=%s/%s 战斗中=%s 读条=%s 目标=%s buff=%s 量谱=%s 队伍=%s" % (
        pid, ps.get("name"), ps.get("classjob"), ps.get("level"),
        ch.get("hp"), ch.get("max_hp"), ch.get("in_combat"), cast_txt, tgt_txt,
        buff_txt, gauge_txt, party.get("count")))


class PerceptionObserver:
    """后台只读观测线程（由 SyncEngine 启动/停止；开关默认关闭）。

    可通过 sampler / logger / clock 注入替身做纯逻辑测试：
      - sampler() -> [snap, ...]（snap 结构与 keysync.perception.collect_snapshot 一致）
      - logger(msg) -> 写一行日志
      - clock() -> 单调秒数
    """

    def __init__(self, engine, sampler=None, logger=None, clock=None):
        self.engine = engine
        self._sampler = sampler or self._sample_all
        self._logger = logger or diag_log
        self._clock = clock or time.monotonic
        self._running = False
        self._thread = None
        self._stop_evt = threading.Event()
        self._clients = {}      # pid -> (FF14Memory, static)
        self._prev = {}         # pid -> 上一轮状态签名
        self._last_heartbeat = None  # None = 开启后第一轮必写摘要
        self._fail_logged = {}  # pid -> 上次失败原因（同因不重复刷）
        self._loop_error = ""

    # ---------- 线程生命周期 ----------
    def start(self):
        if self._running:
            return
        self._running = True
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._loop, name="keysync-perception", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        self._stop_evt.set()
        th = self._thread
        self._thread = None
        if th is not None:
            th.join(2.0)
            if th.is_alive():
                diag_log("感知观测线程未在超时内退出，保留句柄待进程结束回收")
                return
        self._reset()

    def _loop(self):
        while not self._stop_evt.is_set():
            try:
                interval = self.poll_once()
            except Exception as e:
                interval = PERCEPTION_IDLE_INTERVAL
                text = "%s: %s" % (type(e).__name__, e)
                if text != self._loop_error:
                    self._loop_error = text
                    try:
                        self._logger("感知观测线程异常：%s" % text)
                    except Exception:
                        pass
            self._stop_evt.wait(interval)

    # ---------- 单轮逻辑（测试直接调 poll_once） ----------
    def poll_once(self, now=None):
        """执行一轮：返回下一轮等待间隔（秒）。开关关闭时只重置状态。"""
        now = self._clock() if now is None else now
        if not bool(getattr(self.engine, "perception_enabled", False)):
            self._reset()
            return PERCEPTION_IDLE_INTERVAL
        snaps = self._sampler()
        snaps = snaps or []
        for snap in snaps:
            self._handle_snap(snap, now)
        if (self._last_heartbeat is None
                or now - self._last_heartbeat >= PERCEPTION_HEARTBEAT_SEC):
            ok_snaps = [s for s in snaps if not s.get("error")]
            if ok_snaps:
                self._last_heartbeat = now
                for snap in ok_snaps:
                    self._logger("感知摘要 " + compact_perception_line(snap))
        return PERCEPTION_SAMPLE_INTERVAL

    def _handle_snap(self, snap, now):
        pid = snap.get("pid")
        if snap.get("error"):
            reason = str(snap.get("error"))
            if self._fail_logged.get(pid) != reason:
                self._fail_logged[pid] = reason
                self._logger("感知 PID %s 读取失败：%s" % (pid, reason))
            self._prev.pop(pid, None)
            return
        self._fail_logged.pop(pid, None)
        cur = perception_state(snap)
        changes = describe_perception_changes(self._prev.get(pid), cur, snap)
        if changes:
            self._logger("感知 PID %s %s" % (pid, "；".join(changes)))
        self._prev[pid] = cur

    # ---------- 真实只读采样 ----------
    def _sample_all(self):
        snaps = []
        try:
            pids = list_ffxiv_pids()
        except Exception:
            pids = []
        alive = set(pids)
        for pid in list(self._clients):
            if pid not in alive:
                self._drop(pid)
        for pid in pids:
            try:
                client = self._clients.get(pid)
                if client is None:
                    client = self._connect(pid)
                mem, static = client
                snap = collect_snapshot(mem, static)
                snap["pid"] = pid
                snaps.append(snap)
            except Exception as e:
                self._drop(pid)
                snaps.append({"pid": pid, "error": str(e)})
        return snaps

    def _connect(self, pid):
        mem = FF14Memory(pid)
        try:
            static = resolve_static(mem)
        except Exception:
            mem.close()
            raise
        self._clients[pid] = (mem, static)
        return mem, static

    def _drop(self, pid):
        client = self._clients.pop(pid, None)
        self._prev.pop(pid, None)
        self._fail_logged.pop(pid, None)
        if client is not None:
            try:
                client[0].close()
            except Exception:
                pass

    def _reset(self):
        for pid in list(self._clients):
            self._drop(pid)
        self._prev.clear()
        self._fail_logged.clear()
        self._last_heartbeat = None
