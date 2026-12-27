# UI 设计与样式规范（Design System）

> 适用版本：狒狒猫分身 **v2.8.0**（v2.6.1 设计系统统一；v2.7.0 源码拆分为 `keysync/` 包并并入 v2.8.0）。2026-12-27 自 `维护说明.txt` 第九节正文独立成文；与当前 `keysync/ui/` 落地实现一致。

> **改任何界面前先读本文件。** 新界面必须复用这里的 token 与共用组件；缺组件先补到 `keysync/ui/widgets.py`（token 在 `keysync/ui/theme.py`）并回归其他界面，不得在单个界面另写一套颜色、按钮或输入框风格。

## 9.1 设计原则
- 浅色简洁：页面底 UI_BG #eef2f7 + 圆角白卡 UI_CARD #ffffff（圆角 14，无重阴影），边框 UI_BORDER #dfe6ee；
  轻提示块用 UI_TIP_BG #eef4ff + UI_TIP_BORDER #c7d7fe。
- 每个视图只能有一个实心主按钮：主窗口是“开始同步/停止同步”，保存型弹窗是“保存并应用”，使用说明是“关闭”；
  选中页签、跟随模式激活态不使用实心主色。
- 蓝色只用于主操作、选中/焦点与真正可点击项；绿色只表达成功/已就绪；琥珀只给真实警告/未设置；
  红色只给危险/失败；紫色只留给“跟随中/跟随模式/定点留守”状态本身，绝不作为分组标题色。
- 不可点文字不得伪装成蓝色链接；重要信息常显，不依赖 hover-only tooltip；空状态/禁用态也要能读清。
- 原生控件优先：按钮/输入框保持扁平、统一高度/内边距/边框/留白；Tk 原生 Button/Checkbutton/Combobox/Spinbox
  不做大规模 Canvas 自绘或改原生行为。原生无法实现的圆角/自定义箭头采用视觉等效的浅底+描边+留白，并在
  9.8 列出限制。

## 9.2 实际 token 与对比度（`keysync/ui/theme.py`）
- 基础色：UI_BG #eef2f7；UI_CARD #ffffff；UI_BORDER #dfe6ee；UI_BORDER_STRONG #cbd5e1；
  UI_SURFACE_ALT #f8fafc；UI_SURFACE_HOVER #eef2f7；UI_SURFACE_PRESSED #e2e8f0；UI_INPUT_BG #ffffff。
- 文字色：UI_TEXT #14213d；UI_MUTED #64748b（仅白底/极浅白底可读小字）；
  UI_MUTED_STRONG #475569（UI_BG/UI_TIP_BG/浅灰蓝底上的说明与页脚）；UI_ON_PRIMARY #ffffff（深色/主色上的白字）。
- 语义色：UI_PRIMARY #1d4ed8 / UI_PRIMARY_DARK #1e40af / UI_PRIMARY_SOFT #e8efff /
  UI_PRIMARY_SOFT_HOVER #dbe7ff；UI_SUCCESS_TEXT #0b6e4f（文字/小对勾）/ UI_SUCCESS_PILL #0e7a53（实心白字胶囊）/
  UI_SUCCESS_SOFT #e3f6ee；UI_WARN #b45309 / UI_WARN_DARK #92400e / UI_WARN_SOFT #fef3c7；
  UI_DANGER #c0392b；UI_FOLLOW #6d28d9 / UI_FOLLOW_DARK #5b21b6 / UI_FOLLOW_SOFT #f1ecff /
  UI_FOLLOW_SOFT_HOVER #e4d8ff / UI_FOLLOW_BORDER #c4b5fd。
- 禁用/交互：UI_DISABLED_BG #f1f5f9 / UI_DISABLED_FG #475569；UI_TOGGLE_ON #4472d8。
- 日志：UI_LOG_BG #0f172a；UI_LOG_TEXT #e2e8f0；UI_LOG_TS #94a3b8；UI_LOG_OK #86efac；
  UI_LOG_WARN #fbbf24；UI_LOG_COUNT #fb923c。
- UI_FAINT #94a3b8 仅装饰用途（分隔点、非关键边框等），不得用于需要阅读的小字（“未设置”、提示语、时间戳等）。
- 对比度核算（WCAG 相对亮度，最终按实际背景/字号复算；全部 ≥4.50 才算达标）：
  · UI_TEXT on UI_CARD 15.97 / on UI_BG 14.21 / on UI_TIP_BG 14.47 / on UI_SURFACE_ALT 15.27 / on UI_DISABLED_BG 14.58；
  · UI_MUTED on UI_CARD 4.76（边沿达标）；on UI_BG 4.23、on UI_TIP_BG 4.31、on UI_SURFACE_ALT 4.55（边沿）——
    因此 UI_BG/UI_TIP_BG 上统一使用 UI_MUTED_STRONG（on UI_BG 6.74 / on UI_SURFACE_ALT 7.24 / on UI_TIP_BG 6.86）；
  · UI_SUCCESS_TEXT on UI_CARD 6.25 / on UI_TIP_BG 5.66 / on UI_SUCCESS_SOFT 5.56；
  · 白字 on UI_SUCCESS_PILL 5.35 / on UI_PRIMARY 6.70 / on UI_PRIMARY_DARK 8.72 / on UI_FOLLOW 7.10 /
    on UI_WARN 5.02 / on UI_DANGER 5.44；
  · UI_PRIMARY on UI_CARD 6.70 / on UI_BG 5.96；UI_PRIMARY_DARK on UI_PRIMARY_SOFT 7.57；
    UI_FOLLOW_DARK on UI_FOLLOW_SOFT 7.78；UI_WARN_DARK on UI_WARN_SOFT 6.37 / on UI_TIP_BG 6.42；
  · UI_WARN on UI_CARD 5.02（UI_BG 上为 4.47 不达标，故界面状态文字改用 UI_WARN_DARK）；
  · UI_DISABLED_FG on UI_DISABLED_BG 6.92；日志区 UI_LOG_TEXT 14.48 / TS 6.96 / OK 12.71 / WARN 10.69 / COUNT 7.89。
  · 若新背景/字号导致不足 4.5:1：加深文字、换浅底深字或只让图标上色，不得凭感觉保留。

## 9.3 字号、间距与尺寸 token（尺寸统一经 scale_px）
- 字体：UI_FONT "Microsoft YaHei UI"；UI_MONO "Consolas"；UI_FONT_TITLE (15, bold) 页面/弹窗主标题；
  UI_FONT_SECTION_TITLE (12, bold) 主窗口分区/卡片小标题（与正文拉开层级）；UI_FONT_CARD_TITLE (10, bold) 弹窗内次级卡片标题；
  UI_FONT_BODY (10) 行标题正文；UI_FONT_SMALL (9) 辅助说明/标签；UI_FONT_MONO_SMALL (9) 日志/句柄等宽；按钮 primary 用 10 bold，
  secondary/ghost 按层级 10 或 9；禁止全屏 8/9pt 与满屏粗体。
- 间距档位：UI_SPACE_XS=4、SM=6、MD=8、LG=12、XL=16、XXL=20、XXXL=24；卡片内边距常用 16×10
  （UI_CARD_PADX=16/UI_CARD_PADY=10）或紧凑弹窗 16×7/8；卡片间距 4~10，区块间距按 UI_SPACE_*。
- 圆角/按钮/输入：UI_CARD_RADIUS=14；按钮/输入控件高度随 pady 保持统一（弹窗按钮约 30~38px 高，可点击文字链
  hover 浅底、热区高度约 28~32px）；禁用按钮用 UI_DISABLED_BG/UI_DISABLED_FG + cursor="arrow" + state="disabled"，
  字符仍 ≥4.5:1，不走 hover 高亮。

## 9.4 共用组件与源码位置（`keysync/ui/` 包）
- 按钮：make_flat_button（kinds: primary / secondary / ghost / link / quiet / recording）、
  set_button_kind（临时切换展示风格，如录制中）、set_button_enabled（统一禁用/恢复外观与 cursor，不改 command）、
  make_focusable（Tab 焦点圈、Enter/空格触发）、set_activation_guard（录制等场景临时拦截普通按钮键盘激活）。
  实际使用：主窗口 primary“开始/停止同步”、secondary 自动跨图/设置/缩放；quiet“恢复默认键位”；
  弹窗保存 primary、取消 secondary、复制宏/设置链接 ghost。
- 状态胶囊：Pill + PILL_STYLES + set_pill（neutral/success/warning/danger/follow/quiet_success/quiet_warn）。
  主窗口同步状态与管理员徽章、键位设置“固定放行”均复用；管理员“🛡 已获取”用 quiet_success 小号安静样式，
  未获取用 quiet_warn。
- 键帽：make_keycap（中性描边 Label；主界面按钮文本内的快捷键后缀保持原文字绑定不变）；Teleport 传送菜单键
  用分键键帽，KeySettings 基础快捷键值用键帽样式。
- 提示块/表单行：make_info_block（浅底细边框 9pt 可读说明块，自动换行）；make_form_row（左标题/说明 + 右固定动作列）。
- 输入控件主题：setup_ttk_styles(root) 统一配置 Shared.TCombobox/Shared.TSpinbox，并保留
  Main.TCombobox/Main.TSpinbox/Teleport.TCombobox 兼容映射；热区/禁用/焦点色统一。
- 页签：style_tab_button（未选中浅中性底+深灰字；选中 UI_PRIMARY_SOFT 底+UI_PRIMARY_DARK 字+底部蓝色指示条，
  不采用实心深蓝白字）；Teleport 角色页签与 KeySettings 四页签共用。
- 手风琴头：bind_accordion_header（整行点击、hover 浅底、Tab 焦点、Enter/Space 切换，展开内容保留原控件/变量/回调）；
  主窗口现仅“运行日志”可折叠，统一右侧“收起/展开”文字按钮，不再使用左侧箭头；Teleport 高级/回退设置仍用单箭头手风琴。
- 弹窗骨架：make_dialog_header（15bold 主标题 + 10 normal 副标题）、make_dialog_footer（固定底部容器，
  右侧取消/保存、左侧可选恢复默认）、ScrollFrame（可选 autohide_vbar）；KeySettings 与 Teleport 的标题/footer
  固定、正文 ScrollFrame，底部按钮不随内容滚走；使用说明 Toplevel 复用标题/卡片/固定关闭按钮。
- 文本与辅助：bind_wraplength（动态换行）、populate_guide_text（使用说明弹窗正文填充与分节标题加粗）、
  Card（圆角白卡）、Toggle（默认柔和蓝 UI_TOGGLE_ON、Tab 焦点环、Enter/Space）、ScrollFrame。
- 新界面必须复用上述 token/组件；缺组件先加共用区并回归其他弹窗/主窗口，不得在单个界面新建私有颜色/按钮风格。
- 源码位置（v2.7.0 拆分后）：token 在 `keysync/ui/theme.py`；共用组件、指南文案与 `copy_follow_macro` 在 `keysync/ui/widgets.py`；键位设置与自动传送设置弹窗在 `keysync/ui/dialogs.py`；主窗口 App 与 `main()` 在 `keysync/ui/app.py`；路径、日志与缩放辅助在 `keysync/common.py`。新增组件放 `widgets.py` 并从 `theme.py` 取色，不要放回 `ffxiv_keysync.py`（它只是入口与兼容层）。

## 9.5 版面与高度规则
- 主窗口：顶部状态栏 + 主操作区固定在 _fixed_top，仅窗口选择/运行日志滚动；
  主窗口只保留「窗口选择」「运行日志」两块，功能开关不再堆在主界面（跟随模式引导条已不再显示）；
  运行日志为唯一可折叠小节，默认收起为单行“最近：…”摘要，展开保留 5 行（紧凑 3 行）及清空/复制/详细日志。
  顶部「⚙ 设置」打开设置窗口，内分「功能设置 / 键位设置」两个页签：
  功能设置收纳同步（侧键/视角滚轮/启动自动同步）、跟随模式、场地技能宏、自动校准（坐标纠偏）、自动传送（跨图）、
  自动同意邀请等全部开关（复用 App 变量与回调，状态行/摘要随变量实时更新）；键位设置页签内嵌 `KeySettingsDialog`
  （基础快捷键/跟随放行单键/移动键/场地技能宏四个子页签 + 保存并应用/恢复默认，复用独立弹窗时同一套逻辑）。
  主窗口与设置窗口均为单列纵向排布（不并排），收起/展开或切换页签后按内容自动调整窗口高度。
  高度自适应保留 _fit_window_height / _fit_window_to_content / compact / _rebuild_ui 入口与所有 trace/快捷键语义。
- 历史实测/模拟证据（v2.6.1 旧版多卡片主窗口；v2.8.0 主窗口已精简为「窗口选择」「运行日志」两块，尺寸以实际运行与 9.8 说明为准；窗口外框尺寸；命令行可用 winfo/geometry 复测）：
  · 默认 100% 740px 宽：实测主窗口 740×1175（fixed 226，正文无需横向溢出）；模拟 1920×1040 工作区进入紧凑模式
    740×889，正文全部可见；模拟 1366×728 工作区限高 740×688，固定主控区可见，仅下方正文滚动；
  · 界面缩放 80%/90%：实例化/截图证据 592×1021（fixed 187）/ 666×1083（fixed 199），无纵向/横向溢出；
  · 窄窗口 640×720：顶部按钮换到标题下方（fixed 270），正文滚动，无重叠；主窗口内容默认不出现横向滚动条。
- 滚动条与重排：`ScrollFrame` 自动隐藏滚动条时预留固定宽度占位槽，滚动条显隐不改变正文宽度，避免内容重排/闪烁；
  弹窗内耗时数据读取（如自动传送角色/传送列表）走后台线程并先展示缓存，不在主线程阻塞界面。
- 弹窗：标题/footer 固定，正文 ScrollFrame；KeySettings 宽度上限 780、工作区留边 24，**统一高度**：
  按基础快捷键/跟随放行/移动键页签中最高内容一次测量（实测 780×802），切换页签只切换内容、不重新测量也不改变窗口大小与位置；
  场地技能宏页签内容较高，在统一高度内滚动（小工作区按工作区限高，如 1366×728 工作区限高 704，footer 始终可见）；Teleport 成功态外框 780×680，未设传送键 705、未绑定 707、
  读取失败 731（在 1366×728 工作区成功态完整显示 680；长状态限高 688 由正文滚动、footer 固定可见）；
  使用说明 640×640（按工作区收缩）。
- 验收方法：默认 100% 与 80/90%（界面缩放按钮/Ctrl+滚轮）、1366×768 与 1920×1080 工作区（get_work_area 模拟 + 截图）、
  最窄窗口检查无截断/重叠/横向滚动条；DPI 125%/150% 若无法自动切换须如实标注“未实测”，不可写成通过。

## 9.6 控件状态规范
- 可用：明确按钮/描边或主作用蓝色；hover 浅底；焦点 2px 焦点圈（UI_PRIMARY，主按钮用 UI_PRIMARY_DARK）；
  Enter/Space 触发保持原 command/invoke。
- 禁用：UI_DISABLED_BG #f1f5f9 + UI_DISABLED_FG #475569（6.92:1），cursor="arrow"，不响应 hover/键盘触发；
  例：键位设置未绑定槽位的“清除”。
- 选中：页签浅蓝底深蓝字+底部蓝线；分段选择用 ●/○ 文字标记+颜色，不只靠颜色；手风琴用 ▸/▾ + 展开内容。
- 特殊状态：同步中=深绿胶囊白字；未开启=浅灰蓝底深字；跟随中/定点留守=紫色胶囊/按钮柔和紫；异常/权限不足=
  琥珀或红色语义胶囊；最近同步“暂无”=中性灰，真实成功才用 UI_SUCCESS_TEXT；键位录制中=值键帽/录制按钮浅蓝底
  深蓝字（“请按快捷键…”/“按下按键…”），录制期间普通按钮键盘激活由 activation_guard 拦截，不改热键钩子捕获；
  Teleport 重新读取忙碌时按钮禁用并显示“↻ 正在读取…”（仅展示状态），失败/未设置提示可操作下一步。
- 空状态：键位显示中性“未设置”（UI_MUTED_STRONG 等可读灰）；住宅空位显示可读“—”（UI_MUTED），不使用 UI_FAINT；
  日志/窗口无数据时给明确短句与下一步。

## 9.7 文案规则
- 面向玩家说人话，技术原理收进使用说明；不出现截断半句、病句或含糊指代。
- 术语统一：“以太之光”（不用“水晶”）；住宅用“处”；自动传送角色入口为“传送角色与目标设置”；主界面摘要
  类似“三音 ⇄ 希伊·珂琳娜（双向）· 角色名：已解锁 N 个以太之光 · M 处住宅 · Alt + Z”（数字仅来自小号时写清角色名）；
  跟随放行摘要为“单独设置 N/5 · 空格固定放行”；场地技能宏保留“未配置/最多 8 个槽位/默认占位符 <t>”信息；
  自动同意保留“自动同意队伍邀请 / 自动同意传送邀请 / 传送邀请仅限本地另一角色（严格）”名称与默认值说明
  （主开关默认开、严格模式默认关即宽松）；前两项传送相关开关位于“自动传送（跨图）”小节，队伍邀请与状态行位于
  “自动同意邀请”小节，状态行记录同意或跳过原因（如“自动同意跳过：本地另一绑定角色 … 不在队伍内”）。
- 状态文案明确动作与条件，如“当前未开启同步：先点「开始同步」”；自动跨图开启前未绑定“传送菜单键”或未开启同步
  会弹对应提示并引导到对应位置；
  开始前确认两条常显；所有说明自动换行，不裁切。

## 9.8 实现取舍与未落地项
- 原生 Button/Checkbutton/Combobox/Spinbox 未重绘圆角或自定义箭头：通过统一字体、内边距、浅底、描边、
  ttk.Style 与扁平样式达到视觉等效；Card/Pill/Toggle/Teleport 键帽等既有 Canvas 组件复用现有能力。
- 工具提示仅在 Teleport ⇄ 互换按钮保留（可键盘聚焦、失焦/离开/点击/Esc 关闭、不阻挡操作），仅作补充，
  关键说明均在界面常显；其余说明直接显示或收入高级/指南。
- 实际未新增图片或第三方 UI 库，未改业务逻辑/配置字段/回调/快捷键语义。
- 9.5 的尺寸/截图证据来自 v2.6.1 设计系统统一轮次；v2.8.0 的主窗口精简 + 设置窗口（功能设置/键位设置两页签、
  键位设置内嵌、单列纵向排布、运行日志折叠自动调整高度、自动同意传送开关位置）已用源码运行截图与布局检查验证，
  系统 DPI 125%/150% 与多显示器切换仍未实测，验证时须按 9.5/9.9 复测并如实标注。
- 自动化/环境限制：可实际运行并截图主窗口、键位设置四页签、自动传送成功态、使用说明弹窗，验证 80/90/100% 界面缩放
  与模拟 1366×768/1920×1080 工作区；系统 DPI 125%/150% 与真机多显示器切换未实测，须在目标环境复核。

## 9.9 新界面/改界面自查清单
1) 对照 9.2/9.3 使用 token 与 UI_FONT_*，无新增散落硬编码颜色/字号/间距；2) 语义色正确（蓝=可操作/选中，
绿=成功，琥珀=真实警告/未设置，紫=跟随状态，不可点不装链接）；3) 对比度 ≥4.5:1（含胶囊、成功小字、禁用态、
时间戳、浅底按钮）；4) 每屏只有一个实心主按钮，页签为次级选中态；5) 固定主控/footer 不滚走，内容仅必要时滚动，
默认无无意义空白；6) 窄窗口/界面缩放 80%/90%/100%、目标工作区、系统 DPI 100%/125%/150%（无法自动测如实标注）
无截断/重叠/横向滚动条；7) 键盘 Tab 顺序合理、焦点可见、Enter/Space 可操作、录制期间不触发普通按钮；
8) 禁用/可用/选中/录制/加载/成功/失败/空状态走查；9) 关键信息不靠 hover-only tooltip；10) 纯 UI 改动不改业务逻辑/
配置字段/读取/保存/回调；11) 改完同步维护说明、`docs/版本历史.md`（如发版）与 `tests/`（纯逻辑可测时），无法实测项如实写入交付说明；12) 新增功能/设置项先过 9.10「功能落位」四档：能无界面则不增控件，其次进「功能设置」现有分组的一行「开关 + 状态」，再次进设置窗口的独立分组/小节，实在放不下才考虑独立弹窗；AI 审查必须给出具体替代方案，不能只说“可以接受”。

## 9.10 功能落位与 AI 审查（新增功能/设置时）

功能增多是必然的，但不等于界面层级必须变深。新增功能、设置项或改版时，先按顺序问「它该落在哪一档」，不默认需要一个新页面：

1. **不需要界面**：能用合理默认值或自动行为解决，就不要新增控件，用户不需要知道它存在（如自动同意邀请的默认开启路径）。
2. **现有分组里加一行**：必须有开关或选项的，落进最贴近的现有分组——一行开关 + 一行状态；功能设置页保持单列滚动，变长没关系，不因功能增加就新增一级页签。
3. **设置窗口独立分组 / 小节**：低频、进阶或需要解释的细节，收进设置窗口「功能设置」里最贴近的现有分组，或在设置窗口里新增一个分组小节，不占主界面主视线。
4. **独立弹窗**：上面都放不下、且确实值得打断用户时，才考虑独立弹窗；新增页签或嵌套层级前，必须先说明为什么降不了档。

AI 审查/改版 UI 时必须：
- 先判断每个新增项应落在哪一档并给出理由，不能只评价“好不好看”；
- 看到新页签、新嵌套、新弹窗时，先提出“能否降一档”的具体替代方案（合理默认值、合并进设置窗口现有分组、收进设置窗口新分组），不能只说“可以接受”；
- 对“差点意思”这类视觉问题，只给可执行的小改动建议（间距、密度、视觉重心等），不动已经理顺的结构；
- 发现某个功能已被其它能力覆盖、只是徒增入口和维护面时，提出删除该功能及其全部 UI 入口（快捷键、页签、状态、引导文案等）的建议——减少界面优先于重新摆放控件。

## 相关文档

- [维护说明.txt](../维护说明.txt) — 维护入口与文档约定
- [版本历史](版本历史.md) — v1.0.0 → v2.8.0 逐版本记录
- [AGENTS.md](../AGENTS.md) — AI 协作规则（UI 规则索引）
- [README](../README.md) — 用户向说明
