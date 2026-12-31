#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mypy 类型检查门禁（v0）：只允许已登记的历史基线错误，任何新增错误都退出 1。

基线文件：tools/typecheck_baseline.json（5 条历史注解债，不改业务源码换取绿灯）。
基线变更规则：只允许缩小（删除已消失的指纹）；新增指纹或提高计数即“注水”，
默认拿工作区基线与 git HEAD 比较并拒绝，CI 在 PR 上拿目标分支基线比较并拒绝。
确需新增/提高基线必须由三音明确批准；CI 仅在 PR 带 typecheck-baseline-approved
标签时放行（本地人工使用 --allow-baseline-growth，AI 不得自行使用）。
用法：python tools/typecheck_gate.py [--base REF] [--allow-baseline-growth]
配置：pyproject.toml 的 [tool.mypy]（检查 keysync/、tools/、ffxiv_keysync.py）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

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


def parse_baseline_data(data: object) -> Dict[str, int]:
    if not isinstance(data, dict):
        raise ValueError("类型基线格式错误：应为 {fingerprint: count} 对象")
    out: Dict[str, int] = {}
    for key, value in data.items():
        if (not isinstance(key, str) or type(value) is not int or value < 1):
            raise ValueError("类型基线条目非法：%r" % (key,))
        out[key] = value
    return out


def load_baseline() -> Dict[str, int]:
    try:
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        return parse_baseline_data(data)
    except Exception as exc:  # 基线损坏必须红，不能静默当成空基线
        raise SystemExit("类型基线无法读取：%s: %s" % (type(exc).__name__, exc))


def load_baseline_from_git(ref: str) -> Dict[str, int]:
    rel = BASELINE_PATH.relative_to(ROOT).as_posix()
    proc = subprocess.run(
        ["git", "show", "%s:%s" % (ref, rel)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise ValueError("无法从 git ref %r 读取 %s：%s"
                         % (ref, rel, proc.stderr.strip() or "git show 失败"))
    try:
        return parse_baseline_data(json.loads(proc.stdout))
    except ValueError as exc:
        raise ValueError("git ref %r 中的基线不合法：%s" % (ref, exc))


def compare_baselines(old: Dict[str, int], new: Dict[str, int]) -> Tuple[List[str], List[str]]:
    """返回 (新增指纹, 计数被提高的指纹)；删除/降低属于允许的“缩小”。"""
    added = sorted(set(new) - set(old))
    increased = sorted(key for key in new if key in old and new[key] > old[key])
    return added, increased


def check_baseline_growth(
    baseline: Dict[str, int], base_ref: Optional[str], allow_growth: bool
) -> int:
    """基线只许缩小：对比 base_ref（默认 HEAD）与当前工作区基线。"""
    if base_ref is None:
        if not (ROOT / ".git").exists():
            print("提示：未检测到 git 仓库，跳过类型基线变更校验。")
            return 0
        base_ref = "HEAD"
    try:
        old = load_baseline_from_git(base_ref)
    except ValueError as exc:
        print("类型基线变更校验失败：%s" % exc)
        return 2
    added, increased = compare_baselines(old, baseline)
    if not added and not increased:
        return 0
    print("检测到类型基线增长（新增 %d 条，提高计数 %d 条）：" % (len(added), len(increased)))
    for key in added:
        print("  ADD %s = %d" % (key, baseline[key]))
    for key in increased:
        print("  UP  %s: %d -> %d" % (key, old[key], baseline[key]))
    if not allow_growth:
        print("类型基线注水被拒绝：基线只允许缩小；新增/提高基线须由三音明确批准，"
              "PR 需带 typecheck-baseline-approved 标签（本地人工可用 --allow-baseline-growth）。")
        return 1
    print("警告：已按人工批准放行基线增长，请在评审记录中说明原因。")
    return 0


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="mypy 类型检查门禁（含基线防注水校验）")
    parser.add_argument("--base", default=None,
                        help="用于对比基线的 git ref（默认 HEAD；CI PR 传目标分支 commit）")
    parser.add_argument("--allow-baseline-growth", action="store_true",
                        help="人工批准时放行基线增长（仅三音明确批准后使用）")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    baseline = load_baseline()
    guard_code = check_baseline_growth(baseline, args.base, args.allow_baseline_growth)
    if guard_code != 0:
        return guard_code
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
