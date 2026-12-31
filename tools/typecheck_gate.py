#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mypy 类型检查门禁（v0）：只允许已登记的历史基线错误，任何新增错误都退出 1。

基线文件：tools/typecheck_baseline.json（5 条历史注解债，不改业务源码换取绿灯）。
用法：python tools/typecheck_gate.py
配置：pyproject.toml 的 [tool.mypy]（检查 keysync/、tools/、ffxiv_keysync.py）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = Path(__file__).resolve().with_name("typecheck_baseline.json")
_ERROR_RE = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+): error: (?P<msg>.*?)(?:\s+\[(?P<code>[a-z0-9-]+)\])?$"
)


def fingerprint(path: str, message: str, code: str) -> str:
    """错误指纹不含行号，避免无关编辑移动行号后基线失效。"""
    return "%s::%s::%s" % (path.replace("\\", "/"), code or "unknown", message.strip())


def run_mypy() -> Tuple[int, str]:
    cmd: List[str] = [
        sys.executable, "-m", "mypy",
        "--no-error-summary", "--show-error-codes", "--no-color-output", "--no-pretty",
    ]
    proc = subprocess.run(
        cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode, proc.stdout


def load_baseline() -> Dict[str, int]:
    try:
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # 基线损坏必须红，不能静默当成空基线
        raise SystemExit("类型基线无法读取：%s: %s" % (type(exc).__name__, exc))
    if not isinstance(data, dict):
        raise SystemExit("类型基线格式错误：应为 {fingerprint: count} 对象")
    out: Dict[str, int] = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, int) or value < 1:
            raise SystemExit("类型基线条目非法：%r" % (key,))
        out[key] = value
    return out


def main() -> int:
    baseline = load_baseline()
    code, output = run_mypy()
    if code not in (0, 1):
        print("mypy 运行失败（退出码 %s），输出如下：" % code)
        print(output)
        return 2
    actual: Counter[str] = Counter()
    display: Dict[str, str] = {}
    for raw in output.splitlines():
        match = _ERROR_RE.match(raw.strip())
        if not match:
            continue
        fp = fingerprint(match.group("path"), match.group("msg"), match.group("code") or "")
        actual[fp] += 1
        display.setdefault(fp, raw.strip())

    if code == 1 and not actual:
        print("类型检查失败：mypy 以退出码 1 结束，但没有输出任何可解析的错误行。")
        print("这通常表示 mypy 未安装（pip install -r requirements-dev.txt）或运行异常，不得当作检查通过。")
        print("原始输出：")
        print(output.strip() or "(空)")
        return 2

    expected = Counter(baseline)
    unexpected = actual - expected
    resolved = expected - actual
    if unexpected:
        print("类型检查失败：发现 %d 条不在基线内的新错误。" % sum(unexpected.values()))
        for fp in sorted(unexpected):
            for _ in range(unexpected[fp]):
                print("  NEW %s" % display.get(fp, fp))
        return 1

    print(
        "类型检查通过：mypy 报告 %d 条历史基线错误，新增 0 条。"
        % sum(actual.values())
    )
    if resolved:
        print(
            "提示：基线中有 %d 条错误已不再出现，可在确认后从 %s 删除。"
            % (sum(resolved.values()), BASELINE_PATH.name)
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
