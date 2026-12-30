# 狒狒猫分身（FF14 双开同步）项目规则

> 给 AI 维护者的第一份文件：先按任务表只读需要的文件与测试，不通读全仓、整份 `维护说明.txt` 或 `docs/版本历史.md`。

## 30 秒定位
- 项目目录：`B:\三音的奇思妙想\FF14双开同步`（Windows；Python 3.8+，运行期仅标准库：ctypes + tkinter + threading）。
- 入口：`ffxiv_keysync.py`（启动入口 + 兼容层）；实现全部在 `keysync/` 包。
- 当前版本以源码 `keysync/common.py` 的 `APP_VERSION` 与 git tag 为准；分支 / 工作区看 git；测试数以实际运行 `pytest` 的结果或发布记录为准（发布细节查 `docs/版本历史.md` 顶部相关条目）。稳定版在 `main`，新改动从 `main` 开分支，不直接改已发布 tag、Release 和根目录正式 exe。

## 按任务查表（只读这一行需要的）
| 我要改什么 | 先读 | 最小验证 |
|---|---|---|
| 配置默认值 / sanitize / 迁移 / 读写 | `keysync/config.py`、`tests/test_config.py` | `python -m pytest tests/test_config.py -q` |
| Win32 基础 / 窗口枚举 / 光标 / 缩放 / 路径 / 日志轮转 | `keysync/common.py`、`tests/test_common.py` | `python -m pytest tests/test_common.py -q` |
| 注入 / IAT / DirectInput hook | `keysync/inject.py`、`维护说明.txt` 五-2 | 无自动化测试；高风险，不顺手改 |
| 只读内存 / 偏移 | `keysync/memory.py`、`维护说明.txt` 五 | 无自动化测试；依赖真实游戏版本 |
| 同步引擎 / 跟随 / 定点留守 / 校准 / 传送 | `keysync/engine.py`、`tests/test_teleport.py`、`维护说明.txt` 三、七 | `python -m pytest tests/test_teleport.py -q` |
| 自动同意邀请 | `keysync/memory.py`、`keysync/engine.py`、`tests/test_invite_accept.py`、`维护说明.txt` 三-14 | `python -m pytest tests/test_invite_accept.py -q` |
| 主界面 / 弹窗 / 共用组件 / 主题 | `docs/UI设计规范.md`、`keysync/ui/{theme,widgets,dialogs,app}.py` | 无 UI 自动化测试；按规范做界面与缩放自检 |
| 兼容层 / 独立检测脚本 | `鼠标卡死检测.py`（`import ffxiv_keysync as ks`） | 24 个属性不得缺失 |
| AI 维护接口（默认只读；`--api-test` 开测试控制） | `docs/AI维护接口.md`、`keysync/api.py`、`keysync/telemetry.py`、`tests/test_api.py`、`tests/test_telemetry.py` | `python -m pytest tests/test_api.py tests/test_telemetry.py -q` |
| 打包 / 发布 | `狒狒猫分身.spec`、`README.md`、`维护说明.txt` 六 | 见下“验证与打包” |
| 版本记录 / 设计取舍 | `docs/版本历史.md` 只查相关版本；Wiki 按需 | — |

## 硬约束（改代码前必读）
- **稳定版保护**：不直接改 `main`、已发布 tag、GitHub Release 和根目录正式 `狒狒猫分身.exe`；新改动在分支或隔离副本验收，经三音明确要求后再合并、打 tag、发布。候选 exe 先放 `dist/`。
- **兼容层不可删**：`ffxiv_keysync.py` 星号聚合导出 `keysync.*` 公开名字；`鼠标卡死检测.py` 依赖其中 24 个属性。移动 public 名字或改模块边界要回归导入契约，不要把实现搬回单文件。
- **缩放状态唯一来源**：`_UI_SCALE`/`_DPI_SCALE` 只在 `keysync/common.py` 维护，别处走 `get_ui_scale()`/`get_dpi_scale()`/`set_scale_state()`。
- **配置契约**：读取用 `load_config_with_issues()` → `(cfg, issues)`（缺文件静默；损坏/坏字段只回退自身并给中文提示）；`load_config()` 仅兼容包装。保存用 `save_config(cfg)` → `(ok, err)`，临时文件 + `fsync` + `os.replace` 原子写入，失败保留旧文件并清理 `.tmp`；界面只提示一次。
- **日志轮转**：仅启动时检查，`keysync.log`/`keysync_diag.log` 超过 1.5MB 归档 `.1`（只留一份）；运行中不轮转是已知取舍。
- **AI 维护接口**：默认关闭，仅 `--api` 启用；只绑定 `127.0.0.1`、随机端口 + 每次启动随机令牌 + `Host` 校验。只有 `--api-test` 才开放 `POST /api/v1/test/sync`、`POST /api/v1/test/side`，逐次写审计日志。不得把发送按键/改配置/传送/关进程等写能力塞进 GET 或新端点；扩项须三音确认。`keysync_api.json` 含令牌，绝不提交或外传。
- **UI 规则**：改界面前必读 `docs/UI设计规范.md`；复用 token 与共用组件；纯 UI 任务不改业务逻辑、内存读取、热键捕获、配置字段与回调语义；无法实测 DPI 时如实写“未实测”。
- **测试安全**：不要拿真实 `keysync_config.json` 做测试（用 `tmp_path` + monkeypatch `app_dir`）；不触发真实同步、自动传送、自动同意按键、按键录制。
- **文档纪律**：只写已落地且验证过的结论；同一事实只在权威处写全，其余链接；旧版本历史不回改；未经三音明确要求不改 Wiki，不自动 commit/push。

## 验证与打包
```powershell
python -m pytest -q
python -m compileall -q keysync ffxiv_keysync.py tests
python -m pyflakes keysync tests
```
- 开发依赖见 `requirements-dev.txt`（pytest / pyflakes / PyInstaller；运行猫分身不需要）。
- 纯逻辑测试通过 ≠ 真机通过：Hook、注入、真实传送、DPI、界面截图需人工/真机验收，交付时如实列“未实测”。
- 打包：`python -m PyInstaller --noconfirm --clean 狒狒猫分身.spec`（`upx=False`）；产物在 `dist\`，先启动验证；正式流程见 `维护说明.txt` 六。当前发布状态与测试数不在本文件维护，查 `docs/版本历史.md` 顶部。

## 沟通偏好
- 中文、直接简洁，先结论后依据；方案取舍给推荐项、理由、风险；发现风险或更简单做法主动提醒；不浮夸。

## 需求清单开发模式（默认；三音说“按需求清单做某条”时生效）
只做被点到的那一条，除非三音明确要求扩大范围：
- 只读该条需求本身和实现必需的少量源码；不读历史审计资料（已移出仓库，不要寻找或读取）、版本历史、维护说明、真机记录；忽略 AGENTS 中与本次无关的内容。例外：若该条任务必须参考某个维护说明小节或三音明确指定，可只读指定小节。
- 不动无关文件，不顺手重构，不改任何文档，不更新需求清单（删/改哪条由三音决定）。
- 不跑全量测试、不截图、不跑与改动无关的检查；只做最小必要的针对性验证，或按三音指定方式验证。
- 动手前先用 3~5 行说明打算改哪些文件、怎么改、怎么验证，等三音确认后再动手。
- 完成后只汇报：改了什么、没做什么、需要三音手动确认什么。范围外明显问题只提醒，不自行修。

## 评审与提醒（简短）
- 改核心底层（`engine.py`/`app.py`/`inject.py`/`memory.py` 或线程、Hook、内存逻辑）时：提醒局部健壮性审查，对照 `docs/代码审查清单.md`。底线：Win32 资源成对释放、内存读取 fail-closed、共享容器同锁快照、`save_config` 返回值上抛、事件路由/录制态对称清理、键位校验单一事实源、改 bug 补窄测试、纯逻辑测试≠真机。
- 修完 P0/P1 后：提醒窄复审，并按 `docs/真机验证模板.md` 记录/更新当前批次验收。
- 发版或大重构前：查 `docs/版本历史.md` 顶部、当前批次真机记录和干净目录打包烟测；流程见 `维护说明.txt` 六。
- 大重构 / 主版本升级（x.Y.0）或重大架构变更后：提醒三音**是否**做一次全套体检（契约 diff → 架构审查 → 健壮性主审 → 交叉复核 → 裁决汇总）。只是建议，由三音决定做不做，不自动启动、不阻塞开发。
- 每 3~5 个小版本：提醒三音**是否**做一次技术栈匹配度与工程架构质量复审。同样只是建议，一次说清即可；三音说不需要后就跳过。
- 提醒格式 1~3 行：触发原因、建议动作、涉及文件。三音说“先不审/下版本再说”后本次会话跳过，不重复打扰。

## 文档地图与 Wiki（按需查）
- 用户向：`README.md`；维护入口：`维护说明.txt`；UI 唯一事实源：`docs/UI设计规范.md`；版本史：`docs/版本历史.md`（档案，仅查相关版本顶部，不默认通读）。
- 需求清单：`docs/需求清单.md`（候选池；只在三音点名条目或问“还有哪些需要优化”时读，AI 不自行修改）。
- 其他：`docs/AI维护接口.md`、`docs/代码审查清单.md`、`docs/真机验证模板.md` 按需读。
- 项目 Wiki：`B:\sanyin·wiki\知识页\项目\FF14双开同步\`，入口 `B:\sanyin·wiki\总目录.md`。涉及项目历史、设计取舍、版本记录时先读总目录中对应段落，再只读相关页；不一次加载整个知识库；不混入其他项目；知识库没记载就说明后补库外知识。
- 维护 Wiki 遵守 `B:\sanyin·wiki\知识库约定.md`：`原始资料\`（含 `附件\`）只读，`我的笔记\` 永不写入/覆盖；未经明确要求不改 Wiki，不自动 git commit/push。
- 事实冲突以本地源码与权威文档为准，并向三音说明。

## 文档生命周期与清理
- 长期规则/模板永不自动删除：`AGENTS.md`、`docs/代码审查清单.md`、`docs/真机验证模板.md`、`docs/UI设计规范.md`、`docs/版本历史.md`、`维护说明.txt`、`README.md`。
- 版本任务型文件（具体版本待办、真机验收记录）仅在条目全部关闭且真机阻塞项完成/豁免后才是“过时候选”；此时先列出候选并问“归档、删除还是保留？”，三音明确同意后才执行；归档后可在 `docs/版本历史.md` 留摘要并修正旧引用。
- 未经明确授权不得删除/覆盖历史审查报告、版本待办、版本历史，不得删项目外 `review_*.md` 证据或批量清空 `docs/`；不要寻找/读取已移出仓库的历史审计资料。
