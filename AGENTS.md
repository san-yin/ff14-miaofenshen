# 狒狒猫分身（FF14 双开同步）项目规则

> **给 AI 维护者的第一份文件**：先按下面的任务表只读相关文件与测试，不要通读全仓、整份 `维护说明.txt` 或 `docs/版本历史.md`。

## 30 秒定位
- 项目目录：`B:\三音的奇思妙想\FF14双开同步`（Windows；Python 3.8+，运行期仅标准库：ctypes + tkinter + threading）。
- 入口：`ffxiv_keysync.py` = 启动入口 + v2.6.1 兼容层；实现全部在 `keysync/` 包。
- 稳定版在 `main`（当前已发布 **v2.8.2**，2026-12-29 发布；键位交互批次）；`wip/v2.8.2-key-ui` 已合入 main 可保留为历史分支；`wip/v2.7.0-hardening` 冻结在 `cc508f4` 作为未单独发布的 v2.7.0 历史检查点（不再维护，内容已并入 v2.8.0）；下一轮改动从 `main` 新开分支。

## 按任务查表（省 token：只读这一行需要的）
| 我要改什么 | 先读 | 最小验证 |
|---|---|---|
| 配置默认值 / sanitize / 迁移 / 读取 / 保存 | `keysync/config.py`、`tests/test_config.py` | `python -m pytest tests/test_config.py -q` |
| Win32 基础 / 窗口枚举 / 光标判定 / 缩放状态 / 路径 / 日志轮转 | `keysync/common.py`、`tests/test_common.py` | `python -m pytest tests/test_common.py -q` |
| 注入 / IAT / DirectInput hook | `keysync/inject.py`、`维护说明.txt` 五-2 | 无自动化测试；高风险，不顺手改 |
| 只读内存 / 偏移 | `keysync/memory.py`、`维护说明.txt` 五 | 无自动化测试；依赖真实游戏版本 |
| 同步引擎 / 跟随 / 定点留守 / 自动校准 / 自动传送 | `keysync/engine.py`、`tests/test_teleport.py`、`维护说明.txt` 三、七 | `python -m pytest tests/test_teleport.py -q` |
| 自动同意邀请（SelectYesno / GroupManager） | `keysync/memory.py`、`keysync/engine.py`、`tests/test_invite_accept.py`、`维护说明.txt` 三-14 | `python -m pytest tests/test_invite_accept.py -q` |
| 主界面 / 弹窗 / 共用组件 / 主题 token | `docs/UI设计规范.md`、`keysync/ui/{theme,widgets,dialogs,app}.py` | 无 UI 自动化测试；按规范做界面与缩放自检 |
| 独立检测脚本 | `鼠标卡死检测.py`（`import ffxiv_keysync as ks`） | 24 个属性不得缺失；见下“兼容层不可删” |
| AI 维护接口（本机 API，默认只读；`--api-test` 开测试控制） | `docs/AI维护接口.md`、`keysync/api.py`、`keysync/telemetry.py`、`tools/ai_teleport_probe.py`、`keysync/ui/app.py`（`--api` / `--api-test` 接入）、`tests/test_api.py`、`tests/test_telemetry.py` | `python -m pytest tests/test_api.py tests/test_telemetry.py -q` |
| 打包 / 发布 | `狒狒猫分身.spec`、`README.md`、`维护说明.txt` 六 | 见下“验证与打包” |
| 版本记录 / 设计取舍 | `docs/版本历史.md` 只查相关版本；Wiki 按需 | — |

## 硬约束（改代码前必须知道）
- **稳定版保护**：不直接改 `main`、已发布 tag、GitHub Release 和根目录正式 `狒狒猫分身.exe`；新改动在分支或隔离副本，验收并经三音明确要求后再合并、打 tag、发布。候选 exe 先输出到 `dist/`，验收后再替换根目录 exe。
- **兼容层不可删**：`ffxiv_keysync.py` 通过星号导入聚合 `keysync.*` 的公开名字；`鼠标卡死检测.py` 依赖其中 24 个属性（窗口枚举、光标判定、`parse_exe_iat`、`user32`/`psapi` 等）。移动 public 名字、改模块边界后要回归这个导入契约；不要把实现搬回单文件。
- **缩放状态唯一来源**：`_UI_SCALE`/`_DPI_SCALE` 只在 `keysync/common.py` 维护；别处一律走 `get_ui_scale()`/`get_dpi_scale()`/`set_scale_state()`。
- **配置契约**：读取用 `load_config_with_issues()` → `(cfg, issues)`（缺失文件静默；损坏/坏字段只回退自身并给中文提示）；`load_config()` 是只返回 dict 的兼容包装。保存用 `save_config(cfg)` → `(ok, err)`，同目录临时文件 + `fsync` + `os.replace` 原子写入，失败保留旧文件并清理 `.tmp`；界面只提示一次，不刷屏。
- **日志轮转**：仅在启动时检查，`keysync.log` / `keysync_diag.log` 超过 1.5MB 归档为 `.1`（覆盖旧档，只留一份）；运行中不轮转是已知取舍。改日志路径或启动顺序时别丢掉这两处调用。
- **AI 维护接口**：默认关闭，仅 `--api` 启动；默认**只读**、只绑定 `127.0.0.1`、随机端口 + 每次启动随机令牌 + `Host` 头校验。三音已明确同意加入测试用控制面：只有 `--api-test`（隐含 `--api`）才开放 `POST /api/v1/test/sync`、`POST /api/v1/test/side`（等价人工点按开关，投递给界面线程执行，逐次写 `keysync_api_audit.log`），未带该参数一律 403。仍**不得**把发送按键/改配置/传送/关进程等写能力塞进 GET 或新端点；扩项须三音确认并沿用「显式开关 + 审计日志」。`keysync_api.json` 含令牌，绝不提交或外传。
- **UI 规则**：改界面前必读 `docs/UI设计规范.md`；复用 token 与共用组件，不自造私有颜色/按钮风格；纯 UI 任务不改业务逻辑、内存读取、热键捕获、配置字段与回调语义；系统 DPI/环境无法实测时如实写“未实测”。
- **测试安全**：不要拿真实 `keysync_config.json` 做测试（用 `tmp_path` + monkeypatch `app_dir`）；不触发真实游戏同步、自动传送、自动同意按键、按键录制。
- **文档纪律**：只写已落地且验证过的结论；同一事实只在权威处写全，其余链接；旧版本历史不回改；v2.7.0 未单独发布、全部内容已并入 v2.8.0；v2.8.0 已于 2026-12-28 发布，v2.8.1 与 v2.8.2 已于 2026-12-29 发布。未经三音明确要求不改 Wiki，不自动 commit/push。

## 验证与打包
```powershell
python -m pytest -q        # 纯逻辑测试、兼容层契约与接口测试，当前 345 项
python -m compileall -q keysync ffxiv_keysync.py tests
python -m pyflakes keysync tests
```
- 开发依赖见 `requirements-dev.txt`（pytest / pyflakes / PyInstaller；运行猫分身本身不需要）。
- 纯逻辑测试通过 ≠ 真机通过：Hook、注入、真实传送、DPI、界面截图均需人工/真机验收，交付时如实列“未实测”。
- 打包：`python -m PyInstaller --noconfirm --clean 狒狒猫分身.spec`（`upx=False`）；产物在 `dist\`，先启动验证；正式发布流程见 `维护说明.txt` 六。
- **v2.8.2 发布状态（2026-12-29）**：键位交互批次（K01~K06）已发布。自动化测试 345 项、`compileall`、`pyflakes` 通过；候选 exe 经三音双击验收 5.2.1~5.2.9 全部通过；根目录 `狒狒猫分身.exe` 已替换为该构建（11,400,164 B，未签名、无 UPX，SHA256 `8D6C3985…8971A`），v2.8.1 旧包备份至 `B:\三音的奇思妙想\发布\狒狒猫分身_v2.8.1_备份.exe`。纯 UI 批次：配置字段、同步引擎、内存读取、注入逻辑不变，旧配置完全兼容无迁移。系统 DPI 125%/150% 与多显示器未实测。
- **v2.8.0 发布状态（2026-12-28）**：已发布。自动化测试 143 项、`compileall`、`pyflakes` 通过；发布 exe 于 2026-12-28 01:53 从最终源码构建（约 11.36 MB，未签名、无 UPX）。自动同意邀请（`SelectYesno` 弹窗识别 + 后台 `小键盘 4 ×2 → 小键盘 0` 确认）实机验收通过：队伍邀请 23:53:08、23:54:04，传送邀请 23:55:28（前往 利姆萨·罗敏萨下层甲板）；严格模式与非本地来源跳过仅纯逻辑测试覆盖。系统 DPI 125%/150% 与多显示器未实测；自动过图 F10 快捷键联动、跟随模式手动绑键兜底等最新 UI 改动按源码运行/布局检查记录，未逐项单独真机复测。细节见 `维护说明.txt` 三-14、七与 `docs/版本历史.md` v2.8.0 顶部条目。

## 沟通偏好
- 中文、直接简洁，先结论后依据；方案取舍给推荐项、理由、风险；发现风险或更简单做法主动提醒；不浮夸。

## 开发方向审计与问答规则（本项目落地）

通用规则见全局 `~/.dsh/AGENTS.md` 的「开发方向审计与问答规则」，本项目同样适用。审计时额外对照本项目这些锚点：
- 需求与时机：对照 `docs/审查待办_<版本>.md`（P0/P1 未闭环时优先收口，不建议同时开大范围重构）、`docs/需求清单.md`（以后排期的候选池）、`docs/真机验证清单.md`、`docs/版本历史.md`。
- 架构与约束：对照本文件「硬约束」「评审红线」——稳定版保护、兼容层 24 个属性、缩放状态唯一来源、配置读写契约、日志轮转、AI 维护接口只读边界、UI 规则、测试安全、文档纪律。
- 高风险区：`keysync/inject.py`、`keysync/memory.py` 及线程 / Hook / 注入 / 内存读取改动——先说明失败回滚与真机验证成本，纯逻辑测试不能替代真机验收。
- 审计结论落到“现在做 / 调整后做 / 记入候选池 / 不做”，并写明对应验证方式（单测 / 真机 / 文档）。

## 文档地图与 Wiki（按需查）
- 用户向：`README.md`；维护入口：`维护说明.txt`；UI 唯一事实来源：`docs/UI设计规范.md`；完整版本史：`docs/版本历史.md`（最新在上，发布新版本时顶部追加）。
- 发布报告：`docs/release-v2.8.0-report.md`（v2.8.0 更新报告，Release 页链接的完整版）。
- 需求清单：`docs/需求清单.md`（本地清单，不进 exe、不随发布上传；三音问“还有哪些需要更新 / 优化”时先查这里再回答）。
- AI 维护接口（本机 HTTP，默认只读；`--api` 开启，`--api-test` 额外开测试控制）：`docs/AI维护接口.md`（v2.8.0 新增）。
- 项目 Wiki：`B:\sanyin·wiki\知识页\项目\FF14双开同步\`，入口 `B:\sanyin·wiki\总目录.md`。涉及项目历史、设计取舍、版本记录时先读总目录中对应段落，再只读相关页；不要一次性加载整个知识库；不混入其他项目内容；知识库没有记载就说明后补库外知识。
- 维护 Wiki 遵守 `B:\sanyin·wiki\知识库约定.md`：`原始资料\`（含 `原始资料\附件\`）只读，`我的笔记\` 永不写入/覆盖；未经明确要求不自动改 Wiki，也不自动 git commit/push。
- 事实冲突以本地源码与权威文档为准，并向三音说明。

## 评审红线（v2.8.0 评审沉淀，改代码前速查）
1. **事件路由与录制态对称清理**：每个事件生产者都要有消费者；录制会话的进入与退出（成功 / Esc / 取消 / 关窗 / 退出程序）走同一个幂等出口，不留 `recording_target`、`_capture_target`。内嵌与独立面板只影响挂载位置，不得影响事件路由和关闭语义。
2. **Windows API / hook 成对注销与失败回滚**：`SetWindowsHookEx`↔`UnhookWindowsHookEx`、`OpenProcess`/`CreateMutexW`/日志句柄↔`CloseHandle`、`VirtualAllocEx`/`VirtualProtectEx`↔释放或复原属性；停线程 join 后复核 `is_alive()`。新增 Win32 调用必须同时写清失败分支（日志 / 状态 / 降级）。
3. **内存读取 fail-closed**：读失败、越界、未知一律 `None` / `ok:False` / unknown，绝不用 0 或默认值伪装合法数据（HP、camera/朝向、列表索引）；下游在 unknown 时停止动作，不猜。
4. **`save_config` 返回值必须处理**：`save_config(cfg) -> (ok, err)` 要沿调用链上抛，界面按结果区分“已保存”和“已应用但保存失败”，不得无条件报成功。
5. **跨线程共享容器同锁快照**：`_clients`、`_log_records`、事件队列等读写同一把锁，并在锁内生成一致性快照；禁止锁外 `list()`/迭代与并发写混用。改容器线程归属时同步修注释。
6. **键位校验单一事实源**：冲突与合法性只由一处无副作用函数判定，配置加载 / 对话框草稿 / 保存前 / 引擎 setter 共用；新增热键要同时更新该校验与 `HOTKEYS` 元数据，不能只改 UI 或只改 config。
7. **配置变化必写迁移与 changelog**：增删键、改默认值、改签名都要有迁移或兼容说明，并在 `docs/版本历史.md` 顶部条目写清旧配置的命运（静默清空 / 忽略 / 回填）。
8. **改动补窄测试**：触碰事件路由、API 字段、保存事务、快照并发时，至少补一条能抓住该 bug 的窄测试（假对象即可，单测内不触发真实 Hook / 注入 / 内存）。
9. **测试全绿 ≠ 真机通过**：Hook、注入、真实内存偏移、DPI、界面截图必须真机验收或如实写“未实测”，不得用纯逻辑测试顶上。

> 配套清单：`docs/代码审查清单.md`（提交前逐项）、`docs/真机验证清单.md`（4.1~4.14 与第五节阻塞判定）、`docs/审查待办_v2.8.2.md`（K01~K06 勾选）；v2.8 的 F01~F25 清单已闭环归档至 `docs/archive/reviews/v2.8/审查待办_v2.8.md`。

## 评审触发与提醒规则（AI 必须遵守）

每次会话开始、任务完成、提交前、版本变更时，检查以下锚点：
- `docs/审查待办_*.md`（当前版本待办，重点看未勾选的 P0/P1）
- `docs/真机验证清单.md`（阻塞发版项）
- `docs/版本历史.md` / `维护说明.txt`
- `git status` / `git diff` / 最近修改文件

触发提醒：
1. 修改核心底层文件（`engine.py` / `app.py` / `inject.py` / `memory.py`，或线程、钩子、内存读取逻辑）时：提醒做**局部健壮性审查**，重点看 Windows API 失败回滚、ctypes 边界、线程共享状态，对照 `docs/代码审查清单.md` 的 A~C 组。
2. 完成一个 P0/P1 修复后：提醒做**窄复审**（只审改动文件 + 相关测试），并更新 `docs/审查待办_*.md` 的勾选状态。
3. 版本号升级或大重构后（x.Y.0）：提醒执行**全套体检**——契约 diff → 架构审查 → 健壮性主审 → 交叉复核 → 裁决汇总。
4. 每 3~5 个小版本或重大架构变更：提醒做**技术栈匹配度与工程架构质量复审**。
5. 发版前：检查契约变化是否写入 `docs/版本历史.md` / `维护说明.txt`；`docs/真机验证清单.md` 的阻塞项是否完成；执行干净目录 PyInstaller 烟测（见代码审查清单 F 组）。
6. 发现 `docs/审查待办_*.md` 里 P0/P1 未闭环时：提醒优先收口，不建议同时开大范围重构。

提醒格式要求：
- 简短 1~3 行，说明触发原因、建议动作、涉及文件或锚点。
- 用户明确说“先不审 / 下版本再说”后记录跳过，同一会话不重复打扰。

## 文档生命周期、归档与删除确认规则（AI 必须遵守）

1. **长期规则 / 模板文件永不自动删除**：`AGENTS.md`、`docs/代码审查清单.md`、`docs/真机验证清单.md`、`docs/UI设计规范.md`、`docs/版本历史.md`、`维护说明.txt`、`README.md`。
2. **当前版本任务型文件默认活跃**：`docs/审查待办_<版本>.md`。仅在全部条目已关闭或明确豁免，且相关真机阻塞项验证完成或豁免后，才可视为“过时候选”。
3. **满足闭环条件时，AI 必须先提醒并询问，不得自行删除或移动**：
   - 列出候选过时文件；
   - 明确问：“归档、删除，还是先保留？”
   - 给出归档建议路径，例如 `docs/archive/reviews/<版本>/`。
4. **只有用户明确同意后才执行**：
   - 用户说“归档” → 移入 `docs/archive/reviews/<版本>/`，并在 `docs/版本历史.md` 留一句摘要；
   - 用户说“删除” → 仅删除用户点名同意的那几个任务型文件；
   - 用户说“保留 / 以后再说” → 不动，并在本次会话记录跳过，不反复追问。
5. **未经用户明确授权，AI 不得**：
   - 删除或覆盖任何历史审查报告、版本待办、版本历史；
   - 删除项目外部的 `review_01~06.md` 证据文件；
   - 执行批量清空文档目录。
6. **归档 / 删除后**：若 `AGENTS.md` 或其它活跃文档还引用旧路径，必须同步修正引用，避免悬空锚点。






