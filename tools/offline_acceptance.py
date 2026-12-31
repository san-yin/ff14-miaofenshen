#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线核心验收脚本（v0），按 docs/真机验证模板.md 的取证等级输出。

覆盖（全部离线、不触碰真实游戏与真实配置）：
- 配置默认值、save → load 往返、原子保存失败回滚（模拟 PermissionError）
- 本机只读 API：令牌/Host 鉴权、默认只读、POST 边界、health/events/teleport/info Schema
- GET /api/v1/status：完整响应契约（对照 ui/app.py::_api_status 的静态键核对口径）
- 遥测 unknown 语义：null 不伪装成 false/0

只做离线可复现证据（单测复现 / 静态可确认）；真机项在本脚本末尾明确列为 UNEXECUTED。
用法：python tools/offline_acceptance.py
退出码：0 = 离线检查全部通过；1 = 验收失败；2 = 工具错误。
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import validate_contracts as contracts  # noqa: E402
from keysync import api, config, telemetry  # noqa: E402

UNEXECUTED: Tuple[str, ...] = (
    "真机复现：低级键鼠 Hook / DirectInput Hook / IAT 注入与还原",
    "真机复现：游戏内存特征码、坐标/镜头/传送 UI 等真实字段读取",
    "真机复现：跨图自动传送、自动同意邀请、进入副本确认、自动退本的全链路",
    "真机复现：界面缩放 100%/90%/80%、系统 DPI 125%/150%、多显示器与截图自检",
    "UNEXECUTED：GitHub Actions 远程运行结果（本地未 push，无法代表远端已通过）",
)


class AcceptanceFailure(AssertionError):
    """离线验收断言失败。"""


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AcceptanceFailure(message)


def request(
    server: api.LocalApiServer,
    path: str,
    token: str = "",
    method: str = "GET",
    extra_headers: Dict[str, str] | None = None,
) -> Tuple[int, Dict[str, Any]]:
    headers: Dict[str, str] = dict(extra_headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    try:
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        parsed: Dict[str, Any] = json.loads(raw.decode("utf-8"))
        return response.status, parsed
    finally:
        connection.close()


def check_config_atomic_roundtrip() -> None:
    """配置：临时目录往返 + 保存失败时旧文件不动、无 .tmp 残留、返回值上抛。"""
    original_app_dir = config.app_dir
    with tempfile.TemporaryDirectory(prefix="keysync-accept-config-") as tmp:
        setattr(config, "app_dir", lambda: tmp)
        try:
            cfg = config.default_config()
            contracts.validate_against_schema("config.schema.json", cfg)
            ok, err = config.save_config(cfg)
            expect(ok, "保存默认配置到临时目录失败：%s" % err)

            config_path = os.path.join(tmp, "keysync_config.json")
            before = Path(config_path).read_text(encoding="utf-8")

            changed = dict(cfg)
            changed["ui_scale"] = 0.9
            with mock.patch.object(
                config.os, "replace", side_effect=PermissionError("simulated denied")
            ):
                ok_failed, err_failed = config.save_config(changed)

            expect(ok_failed is False, "原子替换失败时 save_config 必须返回 (False, err)")
            expect(bool(err_failed) and "PermissionError" in err_failed,
                   "保存失败原因必须上抛原始异常信息")
            expect(
                Path(config_path).read_text(encoding="utf-8") == before,
                "保存失败后旧配置文件被改动",
            )
            expect(
                not os.path.exists(config_path + ".tmp"),
                "保存失败后残留 keysync_config.json.tmp",
            )

            loaded, issues = config.load_config_with_issues()
            expect(issues == [], "默认配置往返出现意外告警：%r" % (issues,))
            expect(loaded == cfg, "默认配置 save → load 后不一致")
            contracts.validate_against_schema("config.schema.json", loaded)
        finally:
            setattr(config, "app_dir", original_app_dir)


def check_telemetry_unknown_semantics() -> None:
    """遥测：未观测到就是 unknown/null，不能让 null 变成 false/0。"""
    recorder = telemetry.TeleportTelemetry()
    obs = recorder.snapshot()["ui_observation"]
    expect(obs["menu_open"] is None, "未观测时 menu_open 必须是 null")
    expect(obs["selected_index"] is None, "未观测时 selected_index 必须是 null")
    expect(obs["selected_aetheryte_id"] is None, "未观测时 selected_aetheryte_id 必须是 null")
    expect(obs["confidence"] == "unknown", "未观测时 confidence 必须是 unknown")

    recorder.record_action("confirm", None, key="num0", detail="offline acceptance")
    snapshot = recorder.snapshot()
    expect(snapshot["actions"][-1]["posted"] is None, "未知投递结果必须保持 posted=null")
    contracts.validate_against_schema("api_teleport.schema.json", snapshot)

    # phase 兜底值（telemetry._set_phase_locked 对空 phase 回落 "unknown"）必须在枚举内
    recorder.set_phase("", "phase fallback: empty phase coerces to unknown")
    contracts.validate_against_schema("api_teleport.schema.json", recorder.snapshot())

    # 反向用例：house_key 旧错误形状（2 个字符串）必须被契约拒绝，防止 Schema 退回旧错误
    stale = telemetry.TeleportTelemetry()
    stale.begin_attempt(
        {"name": "主号", "hwnd": 1},
        {"name": "小号", "hwnd": 2},
        {"label": "示例住宅", "index_zero_based": 0, "visible_total": 1},
        expect_house_key=["339", "28"],
    )
    try:
        contracts.validate_against_schema("api_teleport.schema.json", stale.snapshot())
    except contracts.ContractViolation:
        pass
    else:
        raise AcceptanceFailure("house_key 旧样本形状（2 个字符串）竟能通过契约，疑似 Schema 回退")


def check_api_readonly_surface() -> None:
    """本机只读 API：回环实发 HTTP，校验鉴权/边界与响应 Schema。"""
    with tempfile.TemporaryDirectory(prefix="keysync-accept-api-") as tmp:
        info_path = os.path.join(tmp, "keysync_api.json")

        def status_provider() -> Dict[str, Any]:
            return contracts.sample_status_body()

        sample_records = contracts.sample_events()

        def events_provider(since: int, limit: int) -> Dict[str, Any]:
            body: Dict[str, Any] = api.filter_events(sample_records, 2, since, limit)
            body["pid"] = os.getpid()
            return body

        def teleport_provider() -> Dict[str, Any]:
            body: Dict[str, Any] = {
                "ok": True,
                "api_version": api.API_VERSION,
                "read_only": True,
                "time": "offline-acceptance",
                "pid": os.getpid(),
            }
            body.update(telemetry.unavailable_snapshot())
            return body

        server = api.LocalApiServer(
            status_provider, events_provider, info_path,
            app_name="gates", app_version="v0", teleport_provider=teleport_provider,
        )
        server.start()
        try:
            info = json.loads(Path(info_path).read_text(encoding="utf-8"))
            contracts.validate_against_schema("api_info.schema.json", info)

            status, body = request(server, "/api/v1/health")
            expect(status == 401, "缺少令牌应返回 401，实际 %s" % status)
            contracts.validate_against_schema("api_error.schema.json", body)

            status, body = request(server, "/api/v1/health", token=server.token)
            expect(status == 200, "带令牌 health 应返回 200，实际 %s" % status)
            expect(body.get("read_only") is True and body.get("test_actions") == [],
                   "默认 --api 必须只读且 test_actions 为空")
            contracts.validate_against_schema("api_health.schema.json", body)

            status, body = request(
                server, "/api/v1/events?since=0&limit=10", token=server.token
            )
            expect(status == 200, "events 应返回 200，实际 %s" % status)
            contracts.validate_against_schema("api_events.schema.json", body)

            status, body = request(server, "/api/v1/teleport", token=server.token)
            expect(status == 200, "teleport 应返回 200，实际 %s" % status)
            contracts.validate_against_schema("api_teleport.schema.json", body)

            status, body = request(server, "/api/v1/status", token=server.token)
            expect(status == 200, "status 应返回 200，实际 %s" % status)
            contracts.validate_against_schema("api_status.schema.json", body)

            status, body = request(
                server, "/api/v1/health", token=server.token,
                extra_headers={"Host": "evil.example"},
            )
            expect(status == 403, "非本机 Host 应返回 403，实际 %s" % status)
            contracts.validate_against_schema("api_error.schema.json", body)

            status, body = request(
                server, "/api/v1/test/sync", token=server.token, method="POST",
                extra_headers={"Content-Type": "application/json"},
            )
            expect(status == 403, "未带 --api-test 时控制端点应返回 403，实际 %s" % status)
            contracts.validate_against_schema("api_error.schema.json", body)

            status, body = request(
                server, "/api/v1/status", token=server.token, method="POST"
            )
            expect(status == 405, "默认只读 API 的 POST 应返回 405，实际 %s" % status)
            contracts.validate_against_schema("api_error.schema.json", body)

            status, body = request(server, "/api/v1/does-not-exist", token=server.token)
            expect(status == 404, "未知路径应返回 404，实际 %s" % status)
            contracts.validate_against_schema("api_error.schema.json", body)
        finally:
            server.stop()
        expect(not os.path.exists(info_path), "正常 stop 后 keysync_api.json 应被删除")


def main() -> int:
    checks: List[Tuple[str, str, Callable[[], None]]] = [
        ("配置：默认值 + save/load 往返 + 保存失败回滚", "单测复现", check_config_atomic_roundtrip),
        ("遥测：unknown/null 语义不被伪装", "单测复现", check_telemetry_unknown_semantics),
        ("本机只读 API：鉴权 / Host / 只读边界 / 响应 Schema", "单测复现（回环 HTTP）", check_api_readonly_surface),
    ]
    try:
        for label, grade, check in checks:
            check()
            print("[PASS][%s] %s" % (grade, label))
    except contracts.ContractViolation as exc:
        print("[FAIL][契约] %s" % exc)
        return 1
    except AcceptanceFailure as exc:
        print("[FAIL][验收] %s" % exc)
        return 1
    except Exception as exc:
        print("[ERROR] %s: %s" % (type(exc).__name__, exc))
        return 2
    print("离线核心验收通过：%d 项。" % len(checks))
    print("以下项目本次未执行（不得当作通过）：")
    for item in UNEXECUTED:
        print("  - %s" % item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
