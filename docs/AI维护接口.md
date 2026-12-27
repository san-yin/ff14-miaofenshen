# AI 维护接口（本机只读，v1）

> 状态：**v2.8.0 候选新增**（分支 `wip/v2.8.0-ai-api`；与未单独发布的 v2.7.0 加固/UI/传送修复合并为同一候选线，`APP_VERSION` 已升为 `v2.8.0`）。尚未发布。
> 这一版只给 AI 维护者一双“只读的眼睛”：查询运行状态、事件流与自动传送遥测。**不提供**开始/停止同步、发按键、改配置、关程序等任何写操作。

## 它是什么

猫分身带 `--api` 启动时，会在本机 `127.0.0.1` 的**随机端口**开启只读 HTTP 接口，供 AI / 维护脚本查询运行状态、事件流与自动传送遥测；不带 `--api` 时完全不启动，也不监听端口。接口不改变原有同步、界面与配置行为。

## 启动与运行时文件

```powershell
# 源码运行
python ffxiv_keysync.py --api
# 打包后的 exe
.\狒狒猫分身.exe --api
```

- 默认关闭。启动后先播放约 3 秒开场动画，随后引擎与接口一起就绪。
- 就绪后在**程序目录**生成 `keysync_api.json`（启动参数 `--api` 时该文件必然出现；源码运行在项目根目录，冻结 exe 在其所在目录）。
- 文件内容：`host`、`port`、`token`、`pid`、`app`、`app_version`、`started_at`、`url`、`api_version`、`read_only`。
- **`keysync_api.json` 含本机令牌，属于密钥文件**：已加入 `.gitignore`，不要提交、截图、上传或发给别人。正常退出时自动删除；异常退出可能残留旧文件，下次启动会覆盖；客户端可对比文件里的 `pid` 与 `/status` 返回的 `pid` 判断是否同一实例。
- 接口启动失败（例如端口或信息文件写入失败）只在运行日志写入“AI 维护接口启动失败…”，不影响主程序使用。

## 鉴权与边界

- 只绑定 `127.0.0.1`（回环地址），随机端口；默认端口不固定。
- 每个请求都要带令牌，二者任选其一：
  - `Authorization: Bearer <token>`
  - `X-Keysync-Token: <token>`
- `Host` 头必须为本机地址（`127.0.0.1` / `localhost` / `[::1]`）且端口匹配，用于降低 DNS 重绑定/代理误转发风险。
- 只支持 `GET`；`POST` / `PUT` / `PATCH` / `DELETE` / `OPTIONS` 一律返回 `405`（只读）。未知路径 `404`；查询参数非法 `400`；令牌错误 `401`；`Host` 不合法 `403`；内部快照异常 `500`；遥测提供者未就绪 `503`（均返回 JSON `{ "ok": false, "error": "..." }`）。
- **不要把端口或令牌转发到公网、反向代理、内网穿透或共享给不可信脚本**。这是给本机维护脚本/AI 用的，不是远程控制接口。
- 当前没有写/控制接口：不能开始或停止同步、不能发送按键或鼠标、不能改配置、不能触发传送、不能关闭程序。

## 接口

### GET /api/v1/health

```json
{ "ok": true, "api_version": 1, "read_only": true, "pid": 12345, "time": "2026-12-27T16:39:56+08:00" }
```

### GET /api/v1/status

只读状态快照。字段说明：

| 字段 | 含义 |
|---|---|
| `ok` / `api_version` / `read_only` / `time` / `pid` | 接口版本与进程信息；`pid` 可用于判断程序重启 |
| `app` | `name`、`version`、`admin`（当前是否管理员） |
| `sync` | `enabled`（同步开关）、`side_sync`、`mouse_sync`、`follow_mode`、`park_active`、`parked_count`（定点留守中冻结的窗口数） |
| `hooks` | `ok`：主界面尚未记录到“钩子安装失败”事件（`false` 表示失败）。是粗粒度信号，注入/看门狗细节仍需看事件流与诊断日志 |
| `targets.selected` | 引擎当前选中的窗口：`hwnd`、`pid`、`title`、`foreground`（是否当前前台） |
| `targets.windows` | 当前枚举到的可见 FF14 窗口：`hwnd`、`pid`、`title` |
| `targets.foreground_hwnd` | 当前前台窗口句柄（可能是非 FF14 窗口） |
| `calibration` | `enabled`、`strategy`、`deviation`、`calibrating_count`、`status`（自动校准状态文本） |
| `auto_teleport` | `enabled`、`status`（自动传送状态文本） |
| `input` | 只读输入/光标诊断：`teleport_hold`（隔离目标 hwnd）、`injected_clients`（hwnd/pid/role/rbutton_sent/iat_summary）、`raw_listener_alive`、`keyboard_hook`、`mouse_hook`、`watchdog`（最近检测类型/时间、最近恢复时间、自动停止同步次数与文案） |
| `events` | `last_seq`、`retained`（内存环中保留条数）、`oldest_seq`、`last_text`（最新一条日志文本） |

示例：

```powershell
$info = Get-Content .\keysync_api.json -Raw -Encoding UTF8 | ConvertFrom-Json
$h = @{ Authorization = "Bearer $($info.token)" }
Invoke-RestMethod "$($info.url)/api/v1/status" -Headers $h | ConvertTo-Json -Depth 6
```

### GET /api/v1/events?since=&lt;seq&gt;&amp;limit=&lt;n&gt;

返回内存日志环中序号大于 `since` 的事件（旧 → 新），用于 AI 增量读取，不用每次通读整份日志。

- 参数：`since` 默认 `0`（整数，≥0）；`limit` 默认 `200`（1–500，超出返回 `400`）。
- 每条事件：`seq`、`time`（`HH:MM:SS`）、`ts`（Unix 秒）、`level`（`info`/`warn` 等）、`text`、`count`（重复合并次数）、`resolved`（是否已被后续日志自动解除）。
- 响应还含：`last_seq`、`oldest_seq`、`truncated`（本次因 `limit` 只返回了最新一部分）、`evicted_before_oldest`（请求的 `since` 早于内存环最早保留序号，中间有已被淘汰的事件）、`pid`。
- 序号规则：每个进程从 1 单调递增；**日志“清空”不重置序号**；重复合并的事件保留原 `seq` 并累加 `count`；内存环最多保留最近 300 条；**程序重启后序号会从 1 重新开始**，客户端应结合 `pid` 判断。
- 示例：

```powershell
Invoke-RestMethod "$($info.url)/api/v1/events?since=0&limit=20" -Headers $h | ConvertTo-Json -Depth 6
# 下一次只取新事件
Invoke-RestMethod "$($info.url)/api/v1/events?since=$($last.last_seq)&limit=50" -Headers $h
```

Python 标准库示例：

```python
import json, urllib.request
info = json.load(open("keysync_api.json", encoding="utf-8-sig"))
req = urllib.request.Request(info["url"] + "/api/v1/status",
                             headers={"Authorization": "Bearer " + info["token"]})
with urllib.request.urlopen(req, timeout=5) as r:
    print(json.load(r))
```

### GET /api/v1/teleport

自动传送的只读、结构化遥测，供 AI / 维护脚本轮询；不读游戏内存、不发送输入、不改变自动传送状态。
响应中的 `ok`、`api_version`、`read_only`、`time`、`pid` 与其它接口一致，另含 `telemetry_version`（当前 1）。

| 字段 | 含义 |
|---|---|
| `available` / `worker_running` | 自动传送器是否已创建、工作线程是否存活；未就绪时也可返回明确的 `available: false` 占位 |
| `phase` / `phase_reason` / `phase_since` | 当前阶段、稳定原因码与进入时间；阶段变化会追加到有界的 `phase_history` |
| `sync_enabled` / `auto_enabled` / `active` / `bidirectional` | 同步开关、自动传送开关、是否有进行中的尝试、是否双向模式 |
| `paused.follow_mode` / `paused.park_active` | 是否因跟随模式或定点留守而暂停 |
| `configured` | 主/小号是否已绑定、传送菜单键是否已设置（不返回实际键值） |
| `targets_count` / `hold_targets` | 已勾选目标窗口数、当前被隔离输入的目标窗口句柄列表 |
| `status_text` | 与主界面相同的状态文案，供人阅读；不要代替 `phase` 做程序判断 |
| `cooldown` | `active` 与 `seconds_remaining`（最近一次失败冷却的剩余秒数） |
| `active_attempt` / `last_attempt` | 进行中尝试与最近一次已结束尝试；含 `id`、`started_at`、`finished_at`、`outcome`、`stage`、`reason`、`controller`、`target`、`destination`、`housing_mode`、`action_count` |
| `destination` | `label`、`map_id`、`territory`、`index_zero_based`、`index_one_based`、`visible_total` 等；索引为被传送角色实时传送列表中的位置 |
| `actions` / `last_action_seq` | 最近最多 128 条语义动作（环形缓存）：`seq`、`at`、`kind`、`posted`、`key`、`detail`；`navigate_down` 还会带本步索引与列表总数 |
| `ui_observation` | 只读传送窗口校验（`source: "addon_teleport"`）：`observed`、`menu_open`、`selected_index`（与 `TeleportList` 一致的 0 基目的地索引，已跳过 TreeList 分组标题）、`confidence`（`high`/`medium`/`unknown`）与 `reason`；读不到或选中行字段冲突时为 `observed: false` / `null` / `confidence: "unknown"` |

**语义边界：**

- `phase` 取值为 `disabled`、`paused`、`waiting`、`debouncing`、`cooling_down`、`preparing`、`opening_menu`、`resetting_menu`、`navigating`、`confirming`、`waiting_landing`、`succeeded`、`failed`、`cancelled`、`unavailable`。
- `actions[].posted: true` **只表示 PostMessage 调用成功，不表示游戏 UI 已处理该按键**；`posted: false` 表示投递失败；`null` 表示未知。
- `ui_observation.menu_open` / `selected_index` 的 `null` 是 `unknown`，**不是 `false` 或 0**；`source: "addon_teleport"` 且 `observed: true` 时来自 `AddonTeleport/AtkComponentTreeList` 只读字段，`selected_index` 是 0 基目的地索引。自动传送要求菜单打开/关闭与每步选中行校验通过；UI 状态读不到或字段冲突时会安全停止、不盲按确认。`ui_observation` 仍只是只读观察，不代表游戏已处理按键。
- `outcome` 为 `running` / `succeeded` / `failed` / `cancelled`；成功后仍只是当前实现定义的落地校验结果，不代表目标以太之光已获独立校验。
- 动作记录与尝试记录只保存在内存且有界（最近 128 个动作、最近 48 个阶段、当前与最近一次尝试）；重启后清空。

示例（省略部分字段）：

```json
{
  "ok": true, "api_version": 1, "read_only": true, "telemetry_version": 1,
  "phase": "navigating", "phase_reason": "send navigation steps toward target index",
  "active": true, "auto_enabled": true, "sync_enabled": true,
  "active_attempt": {
    "id": 3, "outcome": "running", "stage": "navigating",
    "destination": {"label": "白银乡 部队房屋（第28区31号）", "index_zero_based": 1, "index_one_based": 2, "visible_total": 108}
  },
  "last_attempt": null,
  "cooldown": {"active": false, "seconds_remaining": 0.0},
  "ui_observation": {"observed": true, "menu_open": true, "selected_index": 1, "confidence": "high", "source": "addon_teleport", "reason": ""}
}
```

### 只读轮询脚本

仓库带一个只用标准库的只读探针（默认读取当前目录的 `keysync_api.json`，不会输出令牌）：

```powershell
python tools\ai_teleport_probe.py --samples 20 --interval 0.5 --out telemetry.jsonl
# AI 需要结构化输出时：
python tools\ai_teleport_probe.py --samples 1 --jsonl
```

脚本只对 `/api/v1/teleport` 发 GET，校验 `read_only` 与 `pid` 一致，不跟随重定向、不走系统代理；每帧打印阶段、状态文案、最近目标和最近动作，可在阶段变化时留下测试轨迹。它没有开始测试、自动重试或注入按键的能力。

## 安全与运维备注

- 令牌是每次启动随机生成的（`secrets.token_urlsafe(32)`），不使用固定口令。
- 快照读取由接口线程执行：只读普通字段与引擎锁保护的字段，不直接调用 Tk 控件；日志快照为尽力而为（日志环本身在界面线程更新）。
- 不要把令牌写进日志或文档；程序运行日志只记录端口和信息文件路径。
- 测试/排查时建议像发布候选一样：把 exe 与一份**临时配置**放在单独临时目录运行，避免真实配置改动或单实例冲突。

## 后续（尚未实现，需另行确认）

- 语义化控制（开始/停止同步、定点留守、跟随开关）——必须另行设计鉴权/开关/审计，且需要三音同意后才做。
- “测试隔离模式”（临时目录、禁用真实注入/不触发真实游戏操作）。
- 传送确认框/费用弹窗类型等更深 UI 状态（菜单是否打开与当前选中行已由 B 阶段 `AddonTeleport` 只读校验接入；弹窗类型等未识别时保持 `unknown`）。
- 轻量命令行客户端或 MCP 包装。

## 相关文件与测试

- 实现：`keysync/api.py`、`keysync/telemetry.py`；主程序接入：`keysync/ui/app.py`（`--api`）；轮询脚本：`tools/ai_teleport_probe.py`。
- 测试：`tests/test_api.py`（运行时信息、鉴权、Host 限制、状态/事件/传送遥测、错误路径、纯函数过滤）、`tests/test_telemetry.py`（未知 UI、阶段/尝试/动作记录与深拷贝）。
- 运行：`python -m pytest tests/test_api.py tests/test_telemetry.py -q`
