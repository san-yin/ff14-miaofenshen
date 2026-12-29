# -*- coding: utf-8 -*-
"""F10 窄回归测试：事件 schema 完备性、钩子安装失败回滚、注入客户端移除回滚。

只做静态源码比对与假对象调用，不安装真实 Hook、不注入进程。
"""
import ast
import io
import os
import queue
import re
import threading

from keysync import engine as engine_mod
from keysync.engine import SyncEngine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE_PY = os.path.join(ROOT, "keysync", "engine.py")
APP_PY = os.path.join(ROOT, "keysync", "ui", "app.py")


def _produced_kinds(path):
    """从源码里抽取所有 ``events.put(("kind", ...))`` 的事件名（引擎与界面共用一个解析器）。"""
    tree = ast.parse(io.open(path, encoding="utf-8").read())
    kinds = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Attribute) and fn.attr == "put"):
            continue
        if not node.args:
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Tuple) and arg.elts:
            first = arg.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                kinds.add(first.value)
    return kinds


def _engine_event_kinds():
    """引擎事件生产者。"""
    return _produced_kinds(ENGINE_PY)


def _app_event_kinds():
    """界面自产事件生产者（当前仅 ``api_test``：测试控制面把动作投回界面线程）。"""
    return _produced_kinds(APP_PY)


def _app_consumed_kinds():
    """从 app.py 的 ``kind == "x"`` / ``kind in (...)`` 分支抽取已消费事件名。"""
    text = io.open(APP_PY, encoding="utf-8").read()
    kinds = set(re.findall(r'kind == "([a-z_]+)"', text))
    for group in re.findall(r"kind in \(([^)]*)\)", text):
        kinds.update(re.findall(r'"([a-z_]+)"', group))
    return kinds


def test_engine_events_can_be_parsed():
    """静态解析本身要有效，否则下面两条断言会变成空转。"""
    produced = _engine_event_kinds()
    consumed = _app_consumed_kinds()
    assert "toggle" in produced and "mouse_hook_failed" in produced
    assert "toggle" in consumed and "mouse_hook_failed" in consumed
    assert "api_test" in _app_event_kinds()


def test_every_engine_event_has_a_consumer():
    """F04 类回归守卫：引擎新发的事件必须在界面有分支接住。"""
    produced = _engine_event_kinds()
    missing = produced - _app_consumed_kinds()
    assert not missing, "以下事件有生产者但界面没有消费者：%s" % sorted(missing)


def test_no_new_orphan_consumer_branch():
    """反向守卫：界面消费的事件必须有生产者（引擎或界面自产）。F15 已删除 `hotkey_conflict` 死分支。"""
    produced = _engine_event_kinds() | _app_event_kinds()
    orphan = _app_consumed_kinds() - produced
    assert not orphan, "存在没有生产者的事件分支：%s" % sorted(orphan)


class _FakeClient:
    def __init__(self, hwnd=0x1234, pid=4321, rbutton=False, boom=False):
        self.hwnd = hwnd
        self.pid = pid
        self.rbutton_sent = rbutton
        self.boom = boom
        self.restored = 0

    def restore(self):
        self.restored += 1
        if self.boom:
            raise OSError("restore-fail")


def _bare_engine():
    eng = SyncEngine.__new__(SyncEngine)
    eng.events = queue.Queue()
    eng.lock = threading.RLock()
    eng.verbose = False
    eng._running = True
    eng._clients = {}
    eng._clients_lock = threading.RLock()
    eng.logged = []
    eng.log = lambda msg: eng.logged.append(msg)
    return eng


def _drain_kinds(eng):
    """取出队列里已投递的事件名（只读测试用）。"""
    kinds = []
    while not eng.events.empty():
        kinds.append(eng.events.get_nowait()[0])
    return kinds


def test_keyboard_hook_install_failure_emits_event(monkeypatch):
    """SetWindowsHookEx 失败时必须报告 hook_failed，且不留下半个钩子引用。"""
    eng = _bare_engine()
    monkeypatch.setattr(engine_mod.user32, "SetWindowsHookExW", lambda *a, **k: 0)
    eng._hook_thread_main()
    kinds = _drain_kinds(eng)
    assert "hook_failed" in kinds
    assert getattr(eng, "_hhook", None) is None
    assert any("键盘钩子安装失败" in m for m in eng.logged)


def test_mouse_hook_install_failure_emits_event(monkeypatch):
    """鼠标钩子安装失败同样要上抛 mouse_hook_failed，供界面聚合健康位。"""
    eng = _bare_engine()
    monkeypatch.setattr(engine_mod.user32, "SetWindowsHookExW", lambda *a, **k: 0)
    eng._mouse_hook_thread_main()
    kinds = _drain_kinds(eng)
    assert "mouse_hook_failed" in kinds
    assert getattr(eng, "_mouse_hhook", None) is None
    assert any("鼠标侧键钩子安装失败" in m for m in eng.logged)


def test_remove_client_releases_side_buttons_and_survives_restore_failure():
    """restore() 抛异常时仍要：释放侧键、把客户端移出字典、重复调用幂等。"""
    eng = _bare_engine()
    released = []
    eng._release_client_rbutton = lambda c: released.append(c.pid)
    client = _FakeClient(rbutton=True, boom=True)
    eng._clients[client.hwnd] = client

    eng._remove_client(client.hwnd)

    assert client.restored == 1
    assert released == [client.pid]
    assert eng._clients == {}

    eng._remove_client(client.hwnd)  # 已移除：不重复 restore、不重复释放
    assert client.restored == 1
    assert released == [client.pid]
