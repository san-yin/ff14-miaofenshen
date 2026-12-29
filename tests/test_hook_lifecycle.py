# -*- coding: utf-8 -*-
"""F12 窄测试：钩子停止生命周期（线程超时未退出时保留引用，不重复安装）。"""
import queue

from keysync.engine import SyncEngine


class _AliveThread:
    def is_alive(self):
        return True

    def join(self, timeout=None):
        return None


class _DeadThread:
    def is_alive(self):
        return False

    def join(self, timeout=None):
        return None


def _bare_engine():
    eng = SyncEngine.__new__(SyncEngine)
    eng.events = queue.Queue()
    eng._hook_leak = False
    return eng


def _logs(eng):
    out = []
    while not eng.events.empty():
        ev = eng.events.get()
        if ev[0] == "log":
            out.append(ev[1])
    return out


def test_stop_mouse_hook_keeps_reference_when_thread_stuck():
    eng = _bare_engine()
    eng._mouse_thread = _AliveThread()
    eng._mouse_tid = None
    eng._stop_mouse_hook()
    assert eng._mouse_thread is not None      # 保留引用，避免重复安装钩子
    assert eng._hook_leak is True
    assert any("鼠标钩子线程" in m for m in _logs(eng))


def test_stop_mouse_hook_clears_reference_when_thread_exited():
    eng = _bare_engine()
    eng._mouse_thread = _DeadThread()
    eng._mouse_tid = None
    eng._stop_mouse_hook()
    assert eng._mouse_thread is None
    assert eng._mouse_tid is None
    assert eng._hook_leak is False
    assert _logs(eng) == []
