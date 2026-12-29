#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 半自动测试用的只读传送遥测探针。

读取程序目录中的 keysync_api.json，定时 GET /api/v1/teleport，并打印阶段、
尝试结果与按键投递记录。只读：不会开始/停止同步，也不会发送任何输入。
令牌只在内存中用于请求头，不写入输出文件或终端。
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def load_info(path):
    """读取运行时信息并校验它确实指向只读本机端口。"""
    with open(path, "r", encoding="utf-8-sig") as f:
        info = json.load(f)
    if info.get("read_only") is not True and not info.get("test_actions"):
        raise ValueError("keysync_api.json is not marked read_only")
    parsed = urlparse(str(info.get("url") or ""))
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("API url must be loopback http")
    if not info.get("token"):
        raise ValueError("API token missing")
    if int(info.get("pid") or 0) <= 0:
        raise ValueError("API pid missing")
    return info


def fetch_telemetry(info, timeout=5.0):
    """GET /api/v1/teleport；只发送 GET，不跟随重定向，不使用系统代理。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    req = urllib.request.Request(
        str(info["url"]).rstrip("/") + "/api/v1/teleport",
        headers={
            "Authorization": "Bearer " + str(info["token"]),
            "Accept": "application/json",
        },
        method="GET",
    )
    with opener.open(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError("telemetry endpoint returned HTTP %s" % resp.status)
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("ok") is not True or data.get("read_only") is not True:
        raise RuntimeError("telemetry endpoint is not read-only/ok")
    if int(data.get("pid") or 0) != int(info["pid"]):
        raise RuntimeError("API pid changed; reload keysync_api.json")
    return data


def _attempt_summary(data):
    attempt = data.get("active_attempt") or data.get("last_attempt")
    if not isinstance(attempt, dict):
        return ""
    dest = attempt.get("destination") or {}
    target = attempt.get("target") or {}
    label = dest.get("label") or "?"
    index = dest.get("index_one_based")
    total = dest.get("visible_total")
    outcome = attempt.get("outcome") or "?"
    reason = attempt.get("reason") or ""
    parts = ["outcome=%s" % outcome, "target=%s" % target.get("name", "?")]
    parts.append("dest=%s" % label)
    if index is not None and total is not None:
        parts.append("index=%s/%s" % (index, total))
    if reason:
        parts.append("reason=%s" % reason)
    return " ".join(parts)


def human_line(data):
    """把一帧遥测压成一行，保留 AI/人排错所需的关键字段。"""
    phase = data.get("phase") or "?"
    state = "active" if data.get("active") else "inactive"
    status = str(data.get("status_text") or "").strip()
    actions = data.get("actions") or []
    last_action = actions[-1] if actions else None
    action_text = ""
    if isinstance(last_action, dict):
        action_text = " last_action=%s posted=%s %s" % (
            last_action.get("kind"), last_action.get("posted"), last_action.get("detail") or "")
    summary = _attempt_summary(data)
    line = "[%s] pid=%s phase=%s (%s) %s" % (
        data.get("time", "?"), data.get("pid", "?"), phase, state, status)
    if summary:
        line += " | " + summary
    if action_text:
        line += " |" + action_text
    return line


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="只读轮询狒狒猫分身的自动传送遥测")
    parser.add_argument("--info", default="keysync_api.json",
                        help="运行时信息文件路径（默认当前目录 keysync_api.json）")
    parser.add_argument("--samples", type=int, default=1,
                        help="采样次数；0 表示持续到 Ctrl+C（默认 1）")
    parser.add_argument("--interval", type=float, default=0.5,
                        help="采样间隔秒数（默认 0.5）")
    parser.add_argument("--out", default="",
                        help="可选：把每帧完整遥测追加为 JSONL")
    parser.add_argument("--jsonl", action="store_true",
                        help="标准输出改为紧凑 JSONL（便于脚本/AI 读取）")
    parser.add_argument("--timeout", type=float, default=5.0,
                        help="单次 HTTP 超时秒数（默认 5）")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.samples < 0 or args.interval < 0 or args.timeout <= 0:
        print("samples/interval must be >= 0 and timeout must be > 0", file=sys.stderr)
        return 2
    try:
        info = load_info(args.info)
    except Exception as e:
        print("无法读取本机 API 信息：%s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 2
    out_fp = None
    if args.out:
        try:
            out_fp = open(args.out, "a", encoding="utf-8")
        except Exception as e:
            print("无法打开输出文件：%s: %s" % (type(e).__name__, e), file=sys.stderr)
            return 2
    count = 0
    phases = {}
    previous_phase = None
    transitions = 0
    try:
        while args.samples == 0 or count < args.samples:
            data = fetch_telemetry(info, args.timeout)
            count += 1
            phase = data.get("phase") or "?"
            phases[phase] = phases.get(phase, 0) + 1
            if previous_phase is not None and phase != previous_phase:
                transitions += 1
            previous_phase = phase
            if out_fp is not None:
                out_fp.write(json.dumps(data, ensure_ascii=False) + "\n")
                out_fp.flush()
            if args.jsonl:
                print(json.dumps(data, ensure_ascii=False), flush=True)
            else:
                print(human_line(data), flush=True)
            if args.samples != 0 and count >= args.samples:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print("遥测读取失败：%s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 2
    finally:
        if out_fp is not None:
            out_fp.close()
    summary = "probe done: samples=%d transitions=%d phases=%s" % (
        count, transitions, json.dumps(phases, ensure_ascii=False, sort_keys=True))
    print(summary, file=sys.stderr if args.jsonl else sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
