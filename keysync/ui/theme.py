# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""界面主题 token 与字体/间距常量（唯一事实来源见 docs/UI设计规范.md）。"""




# -------------------- 界面主题、通用组件与使用说明 --------------------
# UI 规范见 docs/UI设计规范.md；新增/修改界面必须复用本区 token 与组件。
UI_BG = "#eef2f7"
UI_CARD = "#ffffff"
UI_BORDER = "#dfe6ee"
UI_TEXT = "#14213d"
UI_MUTED = "#64748b"
UI_FAINT = "#94a3b8"              # 仅装饰用途；需要阅读的小字不得使用
UI_MUTED_STRONG = "#475569"       # 浅灰蓝底/白底上的可读次要文字
UI_PRIMARY = "#1d4ed8"
UI_PRIMARY_DARK = "#1e40af"
UI_PRIMARY_SOFT = "#e8efff"
UI_PRIMARY_SOFT_HOVER = "#dbe7ff"
UI_FOLLOW = "#6d28d9"          # 跟随模式独立状态色（紫）
UI_FOLLOW_DARK = "#5b21b6"
UI_FOLLOW_SOFT = "#f1ecff"
UI_FOLLOW_SOFT_HOVER = "#e4d8ff"
UI_FOLLOW_BORDER = "#c4b5fd"
UI_TIP_BG = "#eef4ff"
UI_TIP_BORDER = "#c7d7fe"
UI_SUCCESS = "#0f8a5f"
UI_SUCCESS_TEXT = "#0b6e4f"       # 白底小字/文字链成功色
UI_SUCCESS_PILL = "#0e7a53"       # 实心成功胶囊底色（白字可读）
UI_SUCCESS_SOFT = "#e3f6ee"
UI_WARN = "#b45309"
UI_WARN_DARK = "#92400e"
UI_WARN_SOFT = "#fef3c7"
UI_DANGER = "#c0392b"
UI_SURFACE_ALT = "#f8fafc"
UI_SURFACE_HOVER = "#eef2f7"
UI_SURFACE_PRESSED = "#e2e8f0"
UI_BORDER_STRONG = "#cbd5e1"
UI_INPUT_BG = "#ffffff"
UI_ON_PRIMARY = "#ffffff"
UI_DISABLED_BG = "#f1f5f9"
UI_DISABLED_FG = "#475569"
UI_TOGGLE_ON = "#4472d8"
UI_LOG_BG = "#0f172a"
UI_LOG_TEXT = "#e2e8f0"
UI_LOG_TS = "#94a3b8"
UI_LOG_OK = "#86efac"
UI_LOG_WARN = "#fbbf24"
UI_LOG_COUNT = "#fb923c"
UI_FONT = "Microsoft YaHei UI"
UI_MONO = "Consolas"
UI_FONT_TITLE = (UI_FONT, 15, "bold")
UI_FONT_SECTION_TITLE = (UI_FONT, 12, "bold")   # 主窗口分区/卡片小标题（比正文 10 大一档）
UI_FONT_CARD_TITLE = (UI_FONT, 10, "bold")
UI_FONT_BODY = (UI_FONT, 10)
UI_FONT_SMALL = (UI_FONT, 9)
UI_FONT_MONO_SMALL = (UI_MONO, 9)
UI_FONT_BUTTON = (UI_FONT, 10, "bold")
UI_SPACE_XS = 4
UI_SPACE_SM = 6
UI_SPACE_MD = 8
UI_SPACE_LG = 12
UI_SPACE_XL = 16
UI_SPACE_XXL = 20
UI_SPACE_XXXL = 24
UI_CARD_PADX = 16
UI_CARD_PADY = 10
UI_CARD_RADIUS = 14
