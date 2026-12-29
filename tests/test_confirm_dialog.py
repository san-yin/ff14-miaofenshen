# -*- coding: utf-8 -*-
"""v2.8.2 K04 窄测试：自绘确认框 ask_confirm 的 Esc=否 / 默认焦点否 / 是否分支。

模态框行为必须真窗口验证，故本文件创建真实 Tk 窗口（其余窄测试仍全假对象）；
不触发钩子/注入/内存读取。root 模块级复用（同进程反复重建 Tk 解释器在
Windows 上有间歇性 Tcl 库加载失败），每用例结束统一取消残留定时器防串扰。
"""
import tkinter as tk

import pytest

from keysync.ui.widgets import ask_confirm


@pytest.fixture(scope="module")
def root(tk_root):
    return tk_root


@pytest.fixture
def timers(root):
    ids = []
    yield ids
    for tid in ids:
        try:
            root.after_cancel(tid)
        except Exception:
            pass


def _find_buttons(top):
    out = []

    def walk(w):
        for c in w.winfo_children():
            if isinstance(c, tk.Button):
                out.append(c)
            walk(c)
    walk(top)
    return out


def _run_confirm(root, ids, action):
    """确认框出现后执行 action(框)；4 秒看门狗兜底销毁防卡死。"""
    def poll():
        top = root.grab_current()
        if top is None:
            ids.append(root.after(20, poll))
            return
        action(top)

    def watchdog():
        top = root.grab_current()
        if top is not None:
            top.destroy()

    ids.append(root.after(60, poll))
    ids.append(root.after(4000, watchdog))
    return ask_confirm(root, "确认关闭", "确定要关闭吗？关闭后会放弃所有已变更的设置。")


def test_esc_returns_false(root, timers):
    assert _run_confirm(root, timers,
                        lambda top: top.event_generate("<Escape>")) is False


def test_default_focus_is_no_and_enter_returns_false(root, timers):
    def action(top):
        top.update()
        focused = top.focus_get()
        assert focused is not None and focused.cget("text") == "否"
        focused.event_generate("<Return>")
    assert _run_confirm(root, timers, action) is False


def test_no_button_returns_false(root, timers):
    def action(top):
        btn = [b for b in _find_buttons(top) if b.cget("text") == "否"][0]
        btn.invoke()
    assert _run_confirm(root, timers, action) is False


def test_yes_button_returns_true(root, timers):
    def action(top):
        btn = [b for b in _find_buttons(top) if b.cget("text") == "是"][0]
        btn.invoke()
    assert _run_confirm(root, timers, action) is True


def test_space_on_default_focus_returns_false(root, timers):
    def action(top):
        top.update()
        top.focus_get().event_generate("<space>")
    assert _run_confirm(root, timers, action) is False