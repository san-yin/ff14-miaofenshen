# -*- coding: utf-8 -*-
"""keysync.api 只读本机维护接口测试：运行时信息、令牌鉴权、Host 限制、事件过滤与错误路径。"""
import http.client
import json
import os

from keysync import api


def _serve(tmp_path, status_provider=None, events_provider=None, teleport_provider=None):
    info_path = tmp_path / "keysync_api.json"
    calls = {"status": 0, "events": []}

    def default_status():
        calls["status"] += 1
        return {"ok": True, "api_version": 1, "read_only": True, "sync": {"enabled": False}}

    def default_events(since, limit):
        calls["events"].append((since, limit))
        return {"ok": True, "api_version": 1, "events": [], "last_seq": 0}

    server = api.LocalApiServer(
        status_provider or default_status, events_provider or default_events,
        str(info_path), app_name="test", app_version="v0",
        teleport_provider=teleport_provider)
    server.start()
    return server, info_path, calls


def _request(server, path, token=None, method="GET", extra_headers=None):
    headers = dict(extra_headers or {})
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    try:
        conn.request(method, path, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, json.loads(raw.decode("utf-8")), dict(resp.getheaders())
    finally:
        conn.close()


def test_info_file_written_on_start_and_removed_on_stop(tmp_path):
    server, info_path, _ = _serve(tmp_path)
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        assert info["api"] == "keysync-local"
        assert info["api_version"] == 1
        assert info["read_only"] is True
        assert info["host"] == "127.0.0.1"
        assert info["port"] == server.port and info["port"] > 0
        assert info["token"] == server.token and len(info["token"]) >= 32
        assert info["pid"] == os.getpid()
        assert info["app"] == "test" and info["app_version"] == "v0"
        assert info["url"] == server.base_url
    finally:
        server.stop()
    assert not info_path.exists()


def test_requires_token_and_accepts_both_header_forms(tmp_path):
    server, _, _ = _serve(tmp_path)
    try:
        status, body, _ = _request(server, "/api/v1/health")
        assert status == 401 and body["ok"] is False
        status, body, _ = _request(server, "/api/v1/health", token="wrong-token")
        assert status == 401
        status, body, headers = _request(server, "/api/v1/health", token=server.token)
        assert status == 200 and body["ok"] is True and body["read_only"] is True
        assert body["pid"] == os.getpid()
        assert headers.get("Cache-Control") == "no-store"
        status, body, _ = _request(server, "/api/v1/health", extra_headers={"X-Keysync-Token": server.token})
        assert status == 200 and body["ok"] is True
    finally:
        server.stop()


def test_host_header_must_be_loopback(tmp_path):
    server, _, _ = _serve(tmp_path)
    try:
        status, body, _ = _request(server, "/api/v1/health", token=server.token,
                                   extra_headers={"Host": "evil.example"})
        assert status == 403 and body["ok"] is False
        status, _, _ = _request(server, "/api/v1/health", token=server.token,
                                extra_headers={"Host": "127.0.0.1:%d" % (server.port + 1)})
        assert status == 403
        status, _, _ = _request(server, "/api/v1/health", token=server.token,
                                extra_headers={"Host": "localhost:%d" % server.port})
        assert status == 200
    finally:
        server.stop()


def test_status_and_events_endpoints(tmp_path):
    server, _, calls = _serve(tmp_path)
    try:
        status, body, _ = _request(server, "/api/v1/status", token=server.token)
        assert status == 200 and body["ok"] is True
        assert body["sync"] == {"enabled": False}
        assert calls["status"] == 1
        status, body, _ = _request(server, "/api/v1/events?since=3&limit=10", token=server.token)
        assert status == 200 and body["ok"] is True
        assert calls["events"] == [(3, 10)]
        status, body, _ = _request(server, "/api/v1/events", token=server.token)
        assert status == 200 and calls["events"][-1] == (0, api.DEFAULT_EVENT_LIMIT)
        status, body, _ = _request(server, "/api/v1/events", token=server.token,
                                   extra_headers={"X-Keysync-Token": server.token})
        assert status == 200
    finally:
        server.stop()


def test_teleport_endpoint_is_get_only_and_returns_detailed_shape(tmp_path):
    calls = []
    payload = {
        "ok": True, "api_version": 1, "read_only": True, "telemetry_version": 1,
        "phase": "navigating", "active": True,
        "last_attempt": {"id": 7, "outcome": "running",
                         "destination": {"label": "白银乡 部队房屋", "index_one_based": 2, "visible_total": 108}},
        "ui_observation": {"menu_open": None, "selected_index": None, "confidence": "unknown"},
    }

    def teleport_provider():
        calls.append(1)
        return payload

    server, _, _ = _serve(tmp_path, teleport_provider=teleport_provider)
    try:
        status, body, headers = _request(server, "/api/v1/teleport", token=server.token)
        assert status == 200 and body == payload and calls == [1]
        assert headers.get("Cache-Control") == "no-store"
        # 鉴权仍沿用统一守卫
        status, _, _ = _request(server, "/api/v1/teleport")
        assert status == 401
        # 即使路径存在也不接受写方法
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            status, body, _ = _request(server, "/api/v1/teleport", token=server.token, method=method)
            assert status == 405 and body["ok"] is False, method
    finally:
        server.stop()


def test_teleport_endpoint_unavailable_and_provider_failure(tmp_path):
    server, _, _ = _serve(tmp_path)
    try:
        status, body, _ = _request(server, "/api/v1/teleport", token=server.token)
        assert status == 503 and body["ok"] is False
    finally:
        server.stop()

    def broken_teleport():
        raise RuntimeError("boom-teleport")

    server, _, _ = _serve(tmp_path, teleport_provider=broken_teleport)
    try:
        status, body, _ = _request(server, "/api/v1/teleport", token=server.token)
        assert status == 500 and body["ok"] is False and "boom-teleport" in body["error"]
    finally:
        server.stop()


def test_bad_query_params_return_400(tmp_path):
    server, _, _ = _serve(tmp_path)
    try:
        for query in ("since=-1", "since=abc", "limit=0", "limit=501", "limit=x"):
            status, body, _ = _request(server, "/api/v1/events?" + query, token=server.token)
            assert status == 400 and body["ok"] is False, query
    finally:
        server.stop()


def test_unknown_path_404_and_non_get_methods_405(tmp_path):
    server, _, _ = _serve(tmp_path)
    try:
        status, body, _ = _request(server, "/api/v1/nope", token=server.token)
        assert status == 404 and body["ok"] is False
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            status, body, _ = _request(server, "/api/v1/status", token=server.token, method=method)
            assert status == 405 and body["ok"] is False, method
    finally:
        server.stop()


def test_provider_failures_return_json_500(tmp_path):
    def broken_status():
        raise RuntimeError("boom-status")

    def broken_events(since, limit):
        raise RuntimeError("boom-events")

    server, _, _ = _serve(tmp_path, broken_status, broken_events)
    try:
        status, body, _ = _request(server, "/api/v1/status", token=server.token)
        assert status == 500 and body["ok"] is False and "boom-status" in body["error"]
        status, body, _ = _request(server, "/api/v1/events", token=server.token)
        assert status == 500 and body["ok"] is False and "boom-events" in body["error"]
    finally:
        server.stop()
        server.stop()  # 幂等


def test_filter_events_since_limit_and_truncation():
    records = [
        {"seq": i, "t": "00:00:0%d" % i, "ts": 1000 + i, "level": "info" if i != 4 else "warn",
         "text": "event-%d" % i, "count": 1, "resolved": False}
        for i in range(1, 6)
    ]
    result = api.filter_events(records, 5, since=2, limit=10)
    assert [e["seq"] for e in result["events"]] == [3, 4, 5]
    assert result["last_seq"] == 5 and result["oldest_seq"] == 1
    assert result["truncated"] is False and result["evicted_before_oldest"] is False
    assert result["events"][1]["level"] == "warn"

    limited = api.filter_events(records, 5, since=2, limit=2)
    assert [e["seq"] for e in limited["events"]] == [4, 5]
    assert limited["truncated"] is True

    assert api.filter_events(records, 5, since=5, limit=10)["events"] == []
    assert api.filter_events([], 0, since=0, limit=10)["oldest_seq"] is None
    # 内存日志环已淘汰的区段要能识别出来
    old_dropped = [{"seq": 10, "text": "a"}, {"seq": 11, "text": "b"}]
    assert api.filter_events(old_dropped, 11, since=5, limit=10)["evicted_before_oldest"] is True
    assert api.filter_events(old_dropped, 11, since=9, limit=10)["evicted_before_oldest"] is False
    # 超出上限的 limit 在纯函数里按上限截断；HTTP 层则返回 400
    assert len(api.filter_events([{"seq": i} for i in range(1, 20)], 19, limit=10 ** 6)["events"]) <= api.MAX_EVENT_LIMIT


def test_host_header_validation_and_token_extraction():
    assert api.host_header_allowed("127.0.0.1:1234", 1234) is True
    assert api.host_header_allowed("localhost:1234", 1234) is True
    assert api.host_header_allowed("[::1]:1234", 1234) is True
    assert api.host_header_allowed("127.0.0.1", 1234) is True
    assert api.host_header_allowed("evil.example:1234", 1234) is False
    assert api.host_header_allowed("127.0.0.1:1235", 1234) is False
    assert api.host_header_allowed("127.0.0.1.evil:1234", 1234) is False
    assert api.host_header_allowed("", 1234) is False
    assert api.extract_token({"X-Keysync-Token": "abc"}) == "abc"
    assert api.extract_token({"Authorization": "Bearer xyz"}) == "xyz"
    assert api.extract_token({"Authorization": "Basic xyz"}) == ""
    assert api.extract_token({}) == ""
