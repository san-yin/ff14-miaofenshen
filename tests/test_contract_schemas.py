# -*- coding: utf-8 -*-
"""核心契约 Schema 测试（v0）：配置 / 事件 / 遥测 / 本机 API 信封。

只读核心模块并使用临时目录；不读取真实配置、不触碰游戏进程。
"""
import http.client
import json
import os
from pathlib import Path

import pytest

from keysync import api, config, telemetry
from tools import validate_contracts as contracts

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"


def test_all_schema_files_are_valid_2020_12():
    names = sorted(path.name for path in SCHEMA_DIR.glob("*.json"))
    assert len(names) >= 6
    for name in names:
        assert contracts.load_schema(name)["$schema"].endswith("2020-12/schema")


def test_config_default_matches_schema():
    assert contracts.check_config_default() == 45


def test_config_roundtrip_matches_schema():
    assert contracts.check_config_roundtrip() == 45


def test_events_projection_matches_schema():
    assert contracts.check_events() == 2


def test_telemetry_snapshots_match_schema():
    assert contracts.check_telemetry() == 3


def test_schema_rejects_type_drift():
    bad_scale = config.default_config()
    bad_scale["ui_scale"] = 1.5
    with pytest.raises(contracts.ContractViolation):
        contracts.validate_against_schema("config.schema.json", bad_scale)

    missing_key = config.default_config()
    del missing_key["auto_action_delay_mode"]
    with pytest.raises(contracts.ContractViolation):
        contracts.validate_against_schema("config.schema.json", missing_key)

    bad_unknown = telemetry.unavailable_snapshot()
    bad_unknown["ui_observation"]["menu_open"] = "unknown"
    with pytest.raises(contracts.ContractViolation):
        contracts.validate_against_schema("api_teleport.schema.json", bad_unknown)


def _request(server, path, token=None, method="GET", extra_headers=None):
    headers = dict(extra_headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    try:
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        return response.status, json.loads(raw.decode("utf-8"))
    finally:
        connection.close()


def test_http_envelopes_match_schema(tmp_path):
    info_path = tmp_path / "keysync_api.json"

    def status_provider():
        return {"ok": True, "api_version": 1, "read_only": True}

    def events_provider(since, limit):
        body = api.filter_events(contracts.sample_events(), 2, since, limit)
        body["pid"] = os.getpid()
        return body

    def teleport_provider():
        body = {
            "ok": True, "api_version": api.API_VERSION, "read_only": True,
            "time": "contract-test", "pid": os.getpid(),
        }
        body.update(telemetry.unavailable_snapshot())
        return body

    server = api.LocalApiServer(
        status_provider, events_provider, str(info_path),
        app_name="contract-test", app_version="v0",
        teleport_provider=teleport_provider,
    )
    server.start()
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        contracts.validate_against_schema("api_info.schema.json", info)

        status, body = _request(server, "/api/v1/health")
        assert status == 401
        contracts.validate_against_schema("api_error.schema.json", body)

        status, body = _request(server, "/api/v1/health", token=server.token)
        assert status == 200
        contracts.validate_against_schema("api_health.schema.json", body)

        status, body = _request(server, "/api/v1/events", token=server.token)
        assert status == 200
        contracts.validate_against_schema("api_events.schema.json", body)

        status, body = _request(server, "/api/v1/teleport", token=server.token)
        assert status == 200
        contracts.validate_against_schema("api_teleport.schema.json", body)

        status, body = _request(
            server, "/api/v1/health", token=server.token,
            extra_headers={"Host": "evil.example"},
        )
        assert status == 403
        contracts.validate_against_schema("api_error.schema.json", body)

        status, body = _request(
            server, "/api/v1/status", token=server.token, method="POST"
        )
        assert status == 405
        contracts.validate_against_schema("api_error.schema.json", body)
    finally:
        server.stop()
    assert not info_path.exists()
