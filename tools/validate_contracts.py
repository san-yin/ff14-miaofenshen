#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Schema 校验门禁（v0）：用 schemas/*.json 校验核心运行期对象。

只读核心模块、使用临时目录，不读取真实的 keysync_config.json，不触碰游戏进程。
GET /api/v1/status 的契约 = 构造快照校验 + ui/app.py::_api_status 顶层键静态互核。
用法：python tools/validate_contracts.py
退出码：0 = 全部通过；1 = 有契约违例；2 = 工具/Schema 自身错误。
"""
from __future__ import annotations

import ast
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCHEMA_DIR = ROOT / "schemas"

try:
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import SchemaError
except Exception as exc:  # pragma: no cover - 依赖缺失时明确失败，不假装通过
    print("无法导入 jsonschema（请安装 requirements-dev.txt）：%s: %s" % (type(exc).__name__, exc))
    raise SystemExit(2)


class ContractViolation(AssertionError):
    """运行期对象不符合已登记的 JSON Schema。"""


def load_schema(name: str) -> Dict[str, Any]:
    path = SCHEMA_DIR / name
    with path.open("r", encoding="utf-8") as handle:
        schema: Dict[str, Any] = json.load(handle)
    Draft202012Validator.check_schema(schema)
    return schema


def validate_against_schema(name: str, instance: Any) -> None:
    """校验失败抛 ContractViolation；api_info 含令牌，不把实例值写进错误文本。"""
    schema = load_schema(name)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(instance), key=lambda item: list(item.absolute_path))
    if not errors:
        return
    first = errors[0]
    path = "/".join(str(part) for part in first.absolute_path) or "<root>"
    if name == "api_info.schema.json":
        raise ContractViolation("%s 契约违例：/%s（validator=%s）" % (name, path, first.validator))
    raise ContractViolation("%s 契约违例：/%s：%s" % (name, path, first.message))


def sample_events() -> List[Dict[str, Any]]:
    return [
        {
            "seq": 1, "t": "12:00:00", "ts": 1767182400, "level": "info",
            "text": "示例事件", "count": 1, "resolved": False,
            "ignored_extra": "filter_events 只投影固定字段",
        },
        {
            "seq": 2, "t": "12:00:01", "ts": 1767182401, "level": "warn",
            "text": "重复事件", "count": 3, "resolved": True,
        },
    ]


def check_config_default() -> int:
    from keysync import config

    cfg = config.default_config()
    validate_against_schema("config.schema.json", cfg)
    return len(cfg)


def check_config_roundtrip() -> int:
    """在临时目录里走一遍 save_config → load_config_with_issues，不能碰真实配置。"""
    from keysync import config

    original_app_dir = config.app_dir
    with tempfile.TemporaryDirectory(prefix="keysync-schema-") as tmp:
        config.app_dir = lambda: tmp  # type: ignore[assignment]
        try:
            cfg = config.default_config()
            ok, err = config.save_config(cfg)
            if not ok:
                raise ContractViolation("临时目录 save_config 失败：%s" % err)
            loaded, issues = config.load_config_with_issues()
        finally:
            config.app_dir = original_app_dir  # type: ignore[assignment]
    if issues:
        raise ContractViolation("默认配置往返出现 issues：%r" % (issues,))
    if loaded != cfg:
        raise ContractViolation("默认配置 save → load 后不一致")
    validate_against_schema("config.schema.json", loaded)
    return len(loaded)


def check_events() -> int:
    from keysync import api

    body = api.filter_events(sample_events(), last_seq=2, since=0, limit=50)
    validate_against_schema("api_events.schema.json", body)
    empty = api.filter_events([], last_seq=0, since=0, limit=50)
    validate_against_schema("api_events.schema.json", empty)
    return 2


def check_telemetry() -> int:
    from keysync import telemetry

    unavailable = telemetry.unavailable_snapshot()
    validate_against_schema("api_teleport.schema.json", unavailable)

    recorder = telemetry.TeleportTelemetry()
    validate_against_schema("api_teleport.schema.json", recorder.snapshot())

    recorder.set_phase("waiting", "schema gate sample")
    recorder.begin_attempt(
        {"name": "主号", "hwnd": 1},
        {"name": "小号", "hwnd": 2},
        {"label": "示例以太之光", "index_zero_based": 1, "visible_total": 3},
        expect_house_key=[339, 28, 1],
    )
    recorder.record_action(
        "navigate_down", True, key="num2", detail="schema gate sample", index=1, total=3
    )
    recorder.record_action(
        "confirm", None, key="num0", detail="schema gate sample"
    )
    recorder.finish_attempt("succeeded", "schema gate sample")
    validate_against_schema("api_teleport.schema.json", recorder.snapshot())
    return 3


def sample_status_body() -> Dict[str, Any]:
    """按 ui/app.py::_api_status 字段结构构造的最小完整快照（离线样本，非真机数据）。"""
    return {
        "ok": True,
        "api_version": 1,
        "read_only": True,
        "time": "2027-01-01T00:00:00+08:00",
        "pid": 4242,
        "app": {"name": "狒狒猫分身", "version": "contract-test", "admin": True},
        "sync": {
            "enabled": False, "side_sync": False, "mouse_sync": True,
            "follow_mode": False, "park_active": False, "parked_count": 0,
        },
        "hooks": {"ok": True, "keyboard": True, "mouse": True},
        "targets": {
            "selected": [{"hwnd": 111, "pid": 222, "title": "FFXIV", "foreground": True}],
            "windows": [{"hwnd": 111, "pid": 222, "title": "FFXIV"}],
            "foreground_hwnd": 111,
        },
        "calibration": {
            "enabled": True, "strategy": "hybrid", "deviation": 3.0,
            "calibrating_count": 0, "status": "待机",
        },
        "auto_teleport": {"enabled": False, "status": "未启用"},
        "input": {
            "teleport_hold": [],
            "injected_clients": [{
                "hwnd": 111, "pid": 222, "role": "main",
                "rbutton_sent": False, "iat_summary": [["dinput8", 2]],
            }],
            "raw_listener_alive": False,
            "post_fail_count": 0,
            "mouse_diag": {},
            "hook_timing": {},
            "native_mouse": {},
            "keyboard_hook": True,
            "mouse_hook": True,
            "watchdog": {},
        },
        "events": {"last_seq": 0, "retained": 0, "oldest_seq": None, "last_text": ""},
    }


def _status_provider_return_keys() -> List[str]:
    """静态提取 ui/app.py::_api_status 顶层返回字典的键，供与 Schema 互核。

    防止“样本自洽”：构造快照可能漂移，但 provider 的真实顶层键以源码为准。
    """
    source = ROOT / "keysync" / "ui" / "app.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    found: List[List[str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_api_status":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Return) and isinstance(sub.value, ast.Dict):
                    raw_keys: List[Any] = [
                        k.value for k in sub.value.keys if isinstance(k, ast.Constant)
                    ]
                    if raw_keys and all(isinstance(k, str) for k in raw_keys):
                        found.append([str(k) for k in raw_keys])
    if len(found) != 1:
        raise ContractViolation(
            "ui/app.py::_api_status 应恰好有一个字符串键的字典字面量 return，实际 %d 个" % len(found))
    return found[0]


def check_status_contract() -> int:
    """GET /api/v1/status 契约：Schema 顶层键与真实 provider 静态互核 + 构造快照校验。"""
    schema = load_schema("api_status.schema.json")
    provider_keys = set(_status_provider_return_keys())
    schema_keys = set(schema.get("properties", {}))
    missing = sorted(provider_keys - schema_keys)
    extra = sorted(schema_keys - provider_keys)
    if missing or extra:
        raise ContractViolation(
            "api_status.schema.json 与 ui/app.py::_api_status 顶层键不一致：Schema 缺 %r，多 %r"
            % (missing, extra))
    body = sample_status_body()
    validate_against_schema("api_status.schema.json", body)
    return len(body)


def run_all() -> List[str]:
    checks = [
        ("config.default_config", check_config_default),
        ("config save → load 往返", check_config_roundtrip),
        ("api.filter_events 输出", check_events),
        ("telemetry 快照（占位/初始/完整）", check_telemetry),
        ("api /status 契约（静态键核对 + 构造快照）", check_status_contract),
    ]
    passed: List[str] = []
    for label, check in checks:
        check()
        passed.append(label)
        print("[PASS] %s" % label)
    return passed


def main() -> int:
    try:
        passed = run_all()
    except ContractViolation as exc:
        print("[FAIL] %s" % exc)
        return 1
    except SchemaError as exc:
        print("[FAIL] Schema 自身不合法：%s" % exc)
        return 2
    except Exception as exc:  # 工具/导入错误必须红，不能伪装成通过
        print("[ERROR] %s: %s" % (type(exc).__name__, exc))
        return 2
    print("Schema 门禁通过：%d 组检查，全部对照 schemas/*.json。" % len(passed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
