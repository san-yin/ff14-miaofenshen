# AI 维护接口（本机只读，v1 基础版）

> 状态：**v2.8.0 候选新增**（分支 `wip/v2.8.0-ai-api`；与未单独发布的 v2.7.0 加固/UI/传送修复合并为同一候选线，`APP_VERSION` 已升为 `v2.8.0`）。尚未发布。
> 这一版只给 AI 维护者一双“只读的眼睛”：查询运行状态与事件流。**不提供**开始/停止同步、发按键、改配置、关程序等任何写操作。

## 它是什么

猫分身带 `--api` 启动时，会在本机 `127.0.0.1` 的**随机端口**开启只读 HTTP 接口，供 AI / 维护脚本查询运行状态与事件流；不带 `--api` 时完全不启动，也不监听端口。接口不改变原有同步、界面与配置行为。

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
- 只支持 `GET`；`POST` / `PUT` / `PATCH` / `DELETE` / `OPTIONS` 一律返回 `405`（只读）。未知路径 `404`；查询参数非法 `400`；令牌错误 `401`；`Host` 不合法 `403`；内部快照异常 `500`（均返回 JSON `{ "ok": false, "error": "..." }`）。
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

## 安全与运维备注

- 令牌是每次启动随机生成的（`secrets.token_urlsafe(32)`），不使用固定口令。
- 快照读取由接口线程执行：只读普通字段与引擎锁保护的字段，不直接调用 Tk 控件；日志快照为尽力而为（日志环本身在界面线程更新）。
- 不要把令牌写进日志或文档；程序运行日志只记录端口和信息文件路径。
- 测试/排查时建议像发布候选一样：把 exe 与一份**临时配置**放在单独临时目录运行，避免真实配置改动或单实例冲突。

## 后续（尚未实现，需另行确认）

- 语义化控制（开始/停止同步、定点留守、跟随开关）——必须另行设计鉴权/开关/审计，且需要三音同意后才做。
- “测试隔离模式”（临时目录、禁用真实注入/不触发真实游戏操作）。
- 更细的只读遥测（例如角色坐标/地图）。
- 轻量命令行客户端或 MCP 包装。

## 相关文件与测试

- 实现：`keysync/api.py`；主程序接入：`keysync/ui/app.py`（`--api`）。
- 测试：`tests/test_api.py`（运行时信息、鉴权、Host 限制、状态/事件、错误路径、纯函数过滤）。
- 运行：`python -m pytest tests/test_api.py -q`
