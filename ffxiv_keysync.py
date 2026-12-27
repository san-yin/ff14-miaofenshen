# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""狒狒猫分身 v2.7.0 入口。

源码已按职责拆分到 keysync/ 包（common / config / inject / memory / engine / ui），
本文件保留为启动入口与兼容层（鼠标卡死检测.py 等外部脚本仍按此导入）。
"""

from keysync.common import *  # noqa: F401,F403
from keysync.config import *  # noqa: F401,F403
from keysync.inject import *  # noqa: F401,F403
from keysync.memory import *  # noqa: F401,F403
from keysync.engine import *  # noqa: F401,F403
from keysync.ui.theme import *  # noqa: F401,F403
from keysync.ui.widgets import *  # noqa: F401,F403
from keysync.ui.dialogs import *  # noqa: F401,F403
from keysync.ui.app import *  # noqa: F401,F403


if __name__ == "__main__":
    main()
