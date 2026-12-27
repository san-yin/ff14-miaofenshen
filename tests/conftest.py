# -*- coding: utf-8 -*-
"""pytest 公共配置：把项目根目录加入 sys.path，并在每个用例前后重置界面缩放全局状态。"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


@pytest.fixture(autouse=True)
def _reset_scale_state():
    from keysync import common

    common.set_scale_state(dpi_scale=1.0, ui_scale=1.0)
    yield
    common.set_scale_state(dpi_scale=1.0, ui_scale=1.0)
