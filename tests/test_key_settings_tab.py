# -*- coding: utf-8 -*-
"""v2.8.2 收尾回归：键位设置窗内 Tab / Shift-Tab 不移动焦点（不出现焦点预选）。

真窗口窄测试：仅创建界面与假 app，不触发钩子/注入/内存读取、不保存配置。
root 模块级复用（同进程反复重建 Tk 解释器在 Windows 上有间歇性 Tcl 加载失败），
窗口放屏幕外，避免测试期间弹窗打扰。
"""
import time
import tkinter as tk
from types import SimpleNamespace

import pytest

from keysync.ui.dialogs import KeySettingsDialog


class FakeEngine:
    enabled = False

    def begin_hotkey_capture(self, target):
        pass

    def cancel_hotkey_capture(self):
        pass


class FakeKeyApp:
    hotkey_mods, hotkey_vk = 0, 0x77
    follow_hotkey_mods, follow_hotkey_vk = 0, 0
    park_hotkey_mods, park_hotkey_vk = 0, 0x47
    follow_macro_mods, follow_macro_vk = 0, 0x7B
    teleport_toggle_hotkey_mods, teleport_toggle_hotkey_vk = 0, 0x79
    teleport_mods, teleport_vk = 2, 0x5A
    follow_whitelist = []
    move_keys = [0x57, 0x53, 0x41, 0x44]
    ground_macros = []

    def __init__(self, root):
        self.root = root
        self.engine = FakeEngine()
        self.key_dialog = None
        self.logs = []

    def _append_log(self, text):
        self.logs.append(text)

    def _close_settings(self):
        pass


@pytest.fixture(scope="module")
def root(tk_root):
    return tk_root


def test_key_settings_dialog_blocks_tab_and_shift_tab(root):
    dlg = KeySettingsDialog(FakeKeyApp(root))
    try:
        for _ in range(10):
            time.sleep(0.03)
            dlg.top.update()
            root.update()
        btn = dlg.tab_btns["basic"]
        btn.focus_force()
        dlg.top.update()
        root.update()
        assert root.focus_get() == btn
        btn.event_generate("<Tab>")
        dlg.top.update()
        root.update()
        assert root.focus_get() == btn  # Tab 不移动焦点
        btn.event_generate("<Shift-Tab>")
        dlg.top.update()
        root.update()
        assert root.focus_get() == btn  # Shift-Tab 同样不移动焦点
    finally:
        dlg._closed = True
        dlg.top.destroy()


def test_embedded_dialog_blocks_only_while_key_pane_visible(root):
    host = tk.Toplevel(root)
    host.geometry("800x700+3000+2000")
    dlg = None
    try:
        feat_a = tk.Button(host, text="功能页 A", takefocus=1)
        feat_a.pack()
        feat_b = tk.Button(host, text="功能页 B", takefocus=1)
        feat_b.pack()
        key_body = tk.Frame(host)
        key_body.pack(fill="both", expand=True)
        dlg = KeySettingsDialog(FakeKeyApp(root), container=key_body, top=host)
        host.update()
        root.update()
        btn = dlg.tab_btns["basic"]
        btn.focus_force()
        host.update()
        root.update()
        assert root.focus_get() == btn
        btn.event_generate("<Tab>")
        host.update()
        root.update()
        assert root.focus_get() == btn  # 键位页签可见时 Tab 被拦截

        key_body.pack_forget()  # 模拟切到「功能设置」页签
        host.update()
        root.update()
        feat_a.focus_force()
        host.update()
        root.update()
        assert root.focus_get() == feat_a
        feat_a.event_generate("<Tab>")
        host.update()
        root.update()
        assert root.focus_get() == feat_b  # 其他页签的 Tab 遍历不受影响
    finally:
        if dlg is not None:
            dlg._closed = True
        host.destroy()


def test_tab_block_only_when_key_pane_visible_when_embedded():
    hidden = SimpleNamespace(winfo_ismapped=lambda: False)
    shown = SimpleNamespace(winfo_ismapped=lambda: True)
    assert KeySettingsDialog._block_tab_traversal(
        SimpleNamespace(_embedded=True, _container=hidden)) is None
    assert KeySettingsDialog._block_tab_traversal(
        SimpleNamespace(_embedded=True, _container=shown)) == "break"
    assert KeySettingsDialog._block_tab_traversal(
        SimpleNamespace(_embedded=False)) == "break"
