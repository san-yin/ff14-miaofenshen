# 狒狒猫分身（FF14 双开同步）项目规则

> **给 AI 维护者的第一份文件**：先按下面的任务表只读相关文件与测试，不要通读全仓、整份 `维护说明.txt` 或 `docs/版本历史.md`。

## 30 秒定位
- 项目目录：`B:\三音的奇思妙想\FF14双开同步`（Windows；Python 3.8+，运行期仅标准库：ctypes + tkinter + threading）。
- 入口：`ffxiv_keysync.py` = 启动入口 + v2.6.1 兼容层；实现全部在 `keysync/` 包。
- 稳定版在 `main`（当前已发布 **v2.8.0**，2026-12-28 发布）；`wip/v2.7.0-hardening` 冻结在 `cc508f4` 作为未单独发布的 v2.7.0 历史检查点（不再维护，内容已并入 v2.8.0）；下一轮改动从 `main` 新开分支。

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
| AI 维护接口（本机只读 API） | `docs/AI维护接口.md`、`keysync/api.py`、`keysync/telemetry.py`、`tools/ai_teleport_probe.py`、`keysync/ui/app.py`（`--api` 接入）、`tests/test_api.py`、`tests/test_telemetry.py` | `python -m pytest tests/test_api.py tests/test_telemetry.py -q` |
| 打包 / 发布 | `狒狒猫分身.spec`、`README.md`、`维护说明.txt` 六 | 见下“验证与打包” |
| 版本记录 / 设计取舍 | `docs/版本历史.md` 只查相关版本；Wiki 按需 | — |

## 硬约束（改代码前必须知道）
- **稳定版保护**：不直接改 `main`、已发布 tag、GitHub Release 和根目录正式 `狒狒猫分身.exe`；新改动在分支或隔离副本，验收并经三音明确要求后再合并、打 tag、发布。候选 exe 先输出到 `dist/`，验收后再替换根目录 exe。
- **兼容层不可删**：`ffxiv_keysync.py` 通过星号导入聚合 `keysync.*` 的公开名字；`鼠标卡死检测.py` 依赖其中 24 个属性（窗口枚举、光标判定、`parse_exe_iat`、`user32`/`psapi` 等）。移动 public 名字、改模块边界后要回归这个导入契约；不要把实现搬回单文件。
- **缩放状态唯一来源**：`_UI_SCALE`/`_DPI_SCALE` 只在 `keysync/common.py` 维护；别处一律走 `get_ui_scale()`/`get_dpi_scale()`/`set_scale_state()`。
- **配置契约**：读取用 `load_config_with_issues()` → `(cfg, issues)`（缺失文件静默；损坏/坏字段只回退自身并给中文提示）；`load_config()` 是只返回 dict 的兼容包装。保存用 `save_config(cfg)` → `(ok, err)`，同目录临时文件 + `fsync` + `os.replace` 原子写入，失败保留旧文件并清理 `.tmp`；界面只提示一次，不刷屏。
- **日志轮转**：仅在启动时检查，`keysync.log` / `keysync_diag.log` 超过 1.5MB 归档为 `.1`（覆盖旧档，只留一份）；运行中不轮转是已知取舍。改日志路径或启动顺序时别丢掉这两处调用。
- **AI 维护接口**：默认关闭，仅 `--api` 启动；**只读**、只绑定 `127.0.0.1`、随机端口 + 每次启动随机令牌 + `Host` 头校验。不得把开始同步/发送按键/改配置/传送等写能力塞进 GET，也不得未经三音明确同意新增任何控制能力（控制类需另行设计显式开关与审计）。`keysync_api.json` 含令牌，绝不提交或外传。
- **UI 规则**：改界面前必读 `docs/UI设计规范.md`；复用 token 与共用组件，不自造私有颜色/按钮风格；纯 UI 任务不改业务逻辑、内存读取、热键捕获、配置字段与回调语义；系统 DPI/环境无法实测时如实写“未实测”。
- **测试安全**：不要拿真实 `keysync_config.json` 做测试（用 `tmp_path` + monkeypatch `app_dir`）；不触发真实游戏同步、自动传送、自动同意按键、按键录制。
- **文档纪律**：只写已落地且验证过的结论；同一事实只在权威处写全，其余链接；旧版本历史不回改；v2.7.0 未单独发布、全部内容已并入 v2.8.0；v2.8.0 已于 2026-12-28 发布。未经三音明确要求不改 Wiki，不自动 commit/push。

## 验证与打包
```powershell
python -m pytest -q        # 纯逻辑测试、兼容层契约与接口测试，当前 143 项
python -m compileall -q keysync ffxiv_keysync.py tests
python -m pyflakes keysync tests
```
- 开发依赖见 `requirements-dev.txt`（pytest / pyflakes / PyInstaller；运行猫分身本身不需要）。
- 纯逻辑测试通过 ≠ 真机通过：Hook、注入、真实传送、DPI、界面截图均需人工/真机验收，交付时如实列“未实测”。
- 打包：`python -m PyInstaller --noconfirm --clean 狒狒猫分身.spec`（`upx=False`）；产物在 `dist\`，先启动验证；正式发布流程见 `维护说明.txt` 六。
- **v2.8.0 发布状态（2026-12-28）**：已发布。自动化测试 143 项、`compileall`、`pyflakes` 通过；发布 exe 于 2026-12-28 01:53 从最终源码构建（约 11.36 MB，未签名、无 UPX）。自动同意邀请（`SelectYesno` 弹窗识别 + 后台 `小键盘 4 ×2 → 小键盘 0` 确认）实机验收通过：队伍邀请 23:53:08、23:54:04，传送邀请 23:55:28（前往 利姆萨·罗敏萨下层甲板）；严格模式与非本地来源跳过仅纯逻辑测试覆盖。系统 DPI 125%/150% 与多显示器未实测；自动过图 F10 快捷键联动、跟随模式手动绑键兜底等最新 UI 改动按源码运行/布局检查记录，未逐项单独真机复测。细节见 `维护说明.txt` 三-14、七与 `docs/版本历史.md` v2.8.0 顶部条目。

## 沟通偏好
- 中文、直接简洁，先结论后依据；方案取舍给推荐项、理由、风险；发现风险或更简单做法主动提醒；不浮夸。

## 文档地图与 Wiki（按需查）
- 用户向：`README.md`；维护入口：`维护说明.txt`；UI 唯一事实来源：`docs/UI设计规范.md`；完整版本史：`docs/版本历史.md`（最新在上，发布新版本时顶部追加）。
- 发布报告：`docs/release-v2.8.0-report.md`（v2.8.0 更新报告，Release 页链接的完整版）。
- AI 维护接口（只读本机 HTTP，`--api` 开启）：`docs/AI维护接口.md`（v2.8.0 新增）。
- 项目 Wiki：`B:\sanyin·wiki\知识页\项目\FF14双开同步\`，入口 `B:\sanyin·wiki\总目录.md`。涉及项目历史、设计取舍、版本记录时先读总目录中对应段落，再只读相关页；不要一次性加载整个知识库；不混入其他项目内容；知识库没有记载就说明后补库外知识。
- 维护 Wiki 遵守 `B:\sanyin·wiki\知识库约定.md`：`原始资料\`（含 `原始资料\附件\`）只读，`我的笔记\` 永不写入/覆盖；未经明确要求不自动改 Wiki，也不自动 git commit/push。
- 事实冲突以本地源码与权威文档为准，并向三音说明。
