# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""本机 AI 维护接口（v1）：127.0.0.1 HTTP + 随机令牌。

- 启动方式：主程序带 ``--api`` 参数（默认关闭）。
- 运行时信息（端口、令牌）由主程序写入 app 目录的 ``keysync_api.json``；该文件含密钥，勿提交/分享。
- GET 端点：health / status / events / teleport；teleport 仅返回主程序已记录的遥测，不读取游戏内存或发送输入。
- 默认只读：没有控制/写入游戏、配置或进程的接口。
- ``--api-test`` 额外开启测试用控制端点（POST /api/v1/test/sync、/api/v1/test/side），仅切换同步开关与
  鼠标侧键同步开关，等价于人工点按界面开关；每次调用写一行审计日志。不含发按键、改配置、传送、关程序能力。
"""
import hmac
import json
import os
import secrets
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

API_VERSION = 1
API_HOST = "127.0.0.1"
API_INFO_FILENAME = "keysync_api.json"
API_AUDIT_FILENAME = "keysync_api_audit.log"
AUDIT_MAX_BYTES = 512 * 1024
TEST_PATH_PREFIX = "/api/v1/test/"
TEST_ACTIONS = ("sync", "side")
MAX_BODY_BYTES = 4096
DEFAULT_EVENT_LIMIT = 200
MAX_EVENT_LIMIT = 500
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def iso_now():
    """本地时区的 ISO 8601 时间文本（含时区偏移）。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def host_header_allowed(host_header, port):
    """Host 头只接受本机地址与当前端口，降低 DNS 重绑定/代理误转发的风险。"""
    if not host_header:
        return False
    host = str(host_header).strip()
    if host.startswith("["):
        end = host.find("]")
        if end < 0:
            return False
        name = host[:end + 1]
        rest = host[end + 1:]
    else:
        name, sep, port_part = host.partition(":")
        rest = (":" + port_part) if sep else ""
    if name.lower() not in _LOCAL_HOSTS:
        return False
    if rest:
        if not rest.startswith(":"):
            return False
        try:
            if int(rest[1:]) != int(port):
                return False
        except (TypeError, ValueError):
            return False
    return True


def extract_token(headers):
    """从请求头读取令牌：优先 X-Keysync-Token，其次 Authorization: Bearer。"""
    token = headers.get("X-Keysync-Token")
    if token:
        return str(token).strip()
    auth = headers.get("Authorization", "") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def filter_events(records, last_seq, since=0, limit=DEFAULT_EVENT_LIMIT):
    """按序号过滤内存日志环，返回 (since, 最新] 内的事件（旧→新），超出 limit 时只保留最新部分。"""
    since = max(0, int(since))
    limit = max(1, min(int(limit), MAX_EVENT_LIMIT))
    picked = []
    for rec in records:
        try:
            seq = int(rec.get("seq", 0))
        except (TypeError, ValueError):
            continue
        if seq > since:
            picked.append(rec)
    truncated = len(picked) > limit
    if truncated:
        picked = picked[-limit:]
    events = []
    for rec in picked:
        try:
            seq = int(rec.get("seq", 0))
        except (TypeError, ValueError):
            seq = 0
        events.append({
            "seq": seq,
            "time": rec.get("t", ""),
            "ts": rec.get("ts", 0),
            "level": rec.get("level", "info"),
            "text": rec.get("text", ""),
            "count": int(rec.get("count", 1) or 1),
            "resolved": bool(rec.get("resolved", False)),
        })
    oldest = None
    if records:
        try:
            oldest = int(records[0].get("seq", 0)) or None
        except (TypeError, ValueError):
            oldest = None
    return {
        "ok": True,
        "api_version": API_VERSION,
        "events": events,
        "last_seq": int(last_seq),
        "oldest_seq": oldest,
        "truncated": truncated,
        "evicted_before_oldest": bool(oldest is not None and since > 0 and since < oldest - 1),
    }


class _LocalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _Handler(BaseHTTPRequestHandler):
    server_version = "KeysyncLocalApi/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 不把访问日志打到无控制台窗口的 stderr
        pass

    def _send_json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _guard(self):
        port = int(self.server.server_address[1])
        if not host_header_allowed(self.headers.get("Host", ""), port):
            self._send_json(403, {"ok": False, "error": "forbidden host"})
            return False
        token = extract_token(self.headers)
        expected = getattr(self.server, "api_token", "")
        if not token or not expected or not hmac.compare_digest(token, expected):
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return False
        return True

    def do_GET(self):
        if not self._guard():
            return
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path == "/api/v1/health":
            test_actions = sorted(getattr(self.server, "test_actions", None) or {})
            self._send_json(200, {
                "ok": True, "api_version": API_VERSION, "read_only": not test_actions,
                "test_actions": test_actions,
                "pid": os.getpid(), "time": iso_now(),
            })
            return
        if path == "/api/v1/status":
            try:
                body = self.server.status_provider()
            except Exception as e:
                self._send_json(500, {"ok": False, "error": "status provider failed: %s: %s" % (type(e).__name__, e)})
                return
            self._send_json(200, body)
            return
        if path == "/api/v1/teleport":
            provider = getattr(self.server, "teleport_provider", None)
            if provider is None:
                self._send_json(503, {"ok": False, "error": "teleport telemetry unavailable"})
                return
            try:
                body = provider()
            except Exception as e:
                self._send_json(500, {"ok": False, "error": "teleport provider failed: %s: %s" % (type(e).__name__, e)})
                return
            self._send_json(200, body)
            return
        if path == "/api/v1/events":
            qs = parse_qs(parsed.query)

            def _int_param(name, default, lo, hi):
                raw = (qs.get(name) or [None])[0]
                if raw is None or raw == "":
                    return default, None
                try:
                    value = int(raw)
                except (TypeError, ValueError):
                    return None, "invalid %s" % name
                if value < lo or value > hi:
                    return None, "%s out of range" % name
                return value, None

            since, err = _int_param("since", 0, 0, 2 ** 63 - 1)
            if err:
                self._send_json(400, {"ok": False, "error": err})
                return
            limit, err = _int_param("limit", DEFAULT_EVENT_LIMIT, 1, MAX_EVENT_LIMIT)
            if err:
                self._send_json(400, {"ok": False, "error": err})
                return
            try:
                body = self.server.events_provider(since, limit)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": "events provider failed: %s: %s" % (type(e).__name__, e)})
                return
            self._send_json(200, body)
            return
        self._send_json(404, {"ok": False, "error": "not found"})

    def _method_not_allowed(self):
        self._send_json(405, {"ok": False, "error": "method not allowed (read-only API)"})

    do_PUT = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_OPTIONS = _method_not_allowed

    # ---------- 测试用控制端点（仅 --api-test 开启） ----------
    def _read_json_body(self):
        """读取并解析 JSON 请求体，返回 (payload, error)。"""
        raw_len = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(raw_len)
        except (TypeError, ValueError):
            return None, "invalid Content-Length"
        if length < 0 or length > MAX_BODY_BYTES:
            return None, "body too large"
        if length == 0:
            return None, "empty body (expect {\"enabled\": true|false})"
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, "invalid json body"
        if not isinstance(payload, dict):
            return None, "json body must be an object"
        return payload, None

    def _audit(self, action, detail):
        recorder = getattr(self.server, "audit", None)
        if recorder is None:
            return
        try:
            remote = str(self.client_address[0])
        except Exception:
            remote = "?"
        try:
            recorder(iso_now(), remote, action, detail)
        except Exception:
            pass

    def do_POST(self):
        if not self._guard():
            return
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if not path.startswith(TEST_PATH_PREFIX):
            self._method_not_allowed()
            return
        action = path[len(TEST_PATH_PREFIX):]
        actions = getattr(self.server, "test_actions", None) or {}
        if not actions:
            self._audit(action or "-", "rejected: test control disabled")
            self._send_json(403, {"ok": False,
                                  "error": "test control disabled (start with --api-test)"})
            return
        handler = actions.get(action)
        if handler is None:
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        payload, err = self._read_json_body()
        if err:
            self._audit(action, "rejected: %s" % err)
            self._send_json(400, {"ok": False, "error": err})
            return
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            self._audit(action, "rejected: enabled must be boolean")
            self._send_json(400, {"ok": False, "error": "enabled must be boolean"})
            return
        try:
            result = handler(enabled) or {}
        except Exception as e:
            self._audit(action, "error: %s: %s" % (type(e).__name__, e))
            self._send_json(500, {"ok": False, "error": "test action failed: %s: %s"
                                  % (type(e).__name__, e)})
            return
        self._audit(action, "ok enabled=%s" % ("true" if enabled else "false"))
        body = {"ok": True, "api_version": API_VERSION, "read_only": False,
                "action": action, "enabled": enabled}
        if isinstance(result, dict):
            body.update(result)
        self._send_json(200, body)


class LocalApiServer:
    """本机 HTTP 接口：绑定 127.0.0.1 随机端口，令牌鉴权；默认只读。

    ``test_actions`` 传入 ``{"sync": fn, "side": fn}`` 时才开放 POST /api/v1/test/*，
    用于测试期替代人工点按界面开关；每次调用写一行审计日志。
    """

    def __init__(self, status_provider, events_provider, info_path, app_name="", app_version="",
                 host=API_HOST, port=0, token=None, teleport_provider=None, test_actions=None):
        self._status_provider = status_provider
        self._events_provider = events_provider
        self._teleport_provider = teleport_provider
        self._token = token or secrets.token_urlsafe(32)
        self._test_actions = dict(test_actions or {})
        self.host = host
        self.info_path = info_path
        self.audit_path = os.path.join(os.path.dirname(os.path.abspath(info_path)),
                                       API_AUDIT_FILENAME)
        self.app_name = app_name
        self.app_version = app_version
        self._httpd = _LocalHTTPServer((host, int(port)), _Handler)
        self._httpd.status_provider = status_provider
        self._httpd.events_provider = events_provider
        self._httpd.teleport_provider = teleport_provider
        self._httpd.api_token = self._token
        self._httpd.test_actions = self._test_actions
        self._httpd.audit = self.audit
        self.port = int(self._httpd.server_address[1])
        self._started_at = iso_now()
        self._pid = os.getpid()
        self._thread = None
        self._stop_lock = threading.Lock()
        self._stopped = False
        self._started = False

    @property
    def base_url(self):
        return "http://%s:%d" % (self.host, self.port)

    @property
    def token(self):
        return self._token

    @property
    def test_enabled(self):
        return bool(self._test_actions)

    def audit(self, time_text, remote, action, detail):
        """追加一行审计日志（制表符分隔）；写失败只忽略，不影响接口。"""
        line = "%s\t%s\t%s\t%s\n" % (time_text, remote, action, detail)
        try:
            with open(self.audit_path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass

    def info(self):
        return {
            "api": "keysync-local",
            "api_version": API_VERSION,
            "read_only": not self.test_enabled,
            "test_actions": sorted(self._test_actions),
            "host": self.host,
            "port": self.port,
            "token": self._token,
            "pid": self._pid,
            "app": self.app_name,
            "app_version": self.app_version,
            "started_at": self._started_at,
            "url": self.base_url,
        }

    def _write_info(self):
        directory = os.path.dirname(os.path.abspath(self.info_path))
        os.makedirs(directory, exist_ok=True)
        tmp_path = self.info_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self.info(), f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(tmp_path, self.info_path)

    def _rotate_audit_if_needed(self):
        """启动时只做一次审计日志轮转，超限归档为 .1（覆盖旧档）。"""
        try:
            if os.path.isfile(self.audit_path) and os.path.getsize(self.audit_path) > AUDIT_MAX_BYTES:
                os.replace(self.audit_path, self.audit_path + ".1")
        except Exception:
            pass

    def start(self):
        if self._started:
            return self.info()
        self._rotate_audit_if_needed()
        self._write_info()
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.2},
            name="keysync-local-api", daemon=True)
        self._thread.start()
        self._started = True
        return self.info()

    def stop(self):
        with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
        try:
            self._httpd.shutdown()
        except Exception:
            pass
        try:
            self._httpd.server_close()
        except Exception:
            pass
        if self._thread is not None:
            try:
                self._thread.join(2.0)
            except Exception:
                pass
            self._thread = None
        # 只删除仍然属于本进程/本端口的运行时信息，避免误删新实例的文件
        try:
            if os.path.isfile(self.info_path):
                with open(self.info_path, "r", encoding="utf-8") as f:
                    current = json.load(f)
                if current.get("pid") == self._pid and current.get("port") == self.port:
                    os.remove(self.info_path)
        except Exception:
            pass
