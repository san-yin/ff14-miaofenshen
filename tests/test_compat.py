# -*- coding: utf-8 -*-
"""入口兼容层契约测试：ffxiv_keysync.py 必须继续向 鼠标卡死检测.py 暴露它依赖的属性。"""
import os
import re

import ffxiv_keysync as ks
from keysync import common
from keysync import inject
from keysync.ui import app as ui_app
from keysync.ui import widgets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_mouse_checker_referenced_attrs_all_available():
    src = open(os.path.join(ROOT, "鼠标卡死检测.py"), encoding="utf-8").read()
    attrs = sorted(set(re.findall(r"\bks\.([A-Za-z_][A-Za-z0-9_]*)", src)))
    assert len(attrs) >= 24
    assert [a for a in attrs if not hasattr(ks, a)] == []


def test_wrapper_re_exports_public_helpers_from_package():
    assert ks.APP_VERSION == common.APP_VERSION
    assert ks.analyze_cursor_samples is common.analyze_cursor_samples
    assert ks.user32 is common.user32
    assert ks.cursor_showing is common.cursor_showing
    assert ks.enumerate_ffxiv_windows is common.enumerate_ffxiv_windows
    assert ks.parse_exe_iat is inject.parse_exe_iat
    # 随 UI 组件一起搬到 widgets 的公开 helper 也必须仍能从老入口拿到
    assert ks.copy_follow_macro is widgets.copy_follow_macro
    assert ks.guide_text is widgets.guide_text


def test_wrapper_exposes_entrypoint():
    assert callable(ks.main)
    assert ks.main is ui_app.main
    assert ks.App is ui_app.App
