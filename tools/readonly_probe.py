#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""猫分身 · 战斗感知层只读探针（命令行外壳）。

独立于主程序界面的只读实验脚本：只 OpenProcess(只读权限) + ReadProcessMemory，
不写游戏内存、不发送输入、不调用游戏函数、不安装 hook。
读取与解析核心在 keysync/perception.py（与主程序后台观测共用同一份），本文件只保留命令行。

用法：
    python tools/readonly_probe.py                # 自动发现 FF14 进程，读 1 次摘要
    python tools/readonly_probe.py --samples 5 --interval 2
    python tools/readonly_probe.py --json         # 输出 JSON 摘要，便于发给 AI
    python tools/readonly_probe.py --out probe.json

说明：
  - 读取失败或数值不合理时字段返回 null（unknown），不会用 0/false 冒充；
  - 默认低频：--interval 最小 0.5 秒，默认 2 秒；
  - 需要与游戏同级或管理员权限（普通权限可能 OpenProcess 失败）；
  - 偏移/特征码草案来自 FFXIVClientStructs main（MIT，2026-12-24），真机结果以本脚本输出为准。
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from keysync.perception import (  # noqa: E402
    ProcessReader, collect_snapshot, format_summary, list_ffxiv_pids, resolve_static)
import keysync.perception as _core  # noqa: E402

# 兼容旧的模块级取用方式（tests/test_readonly_probe.py 与文档按 readonly_probe.xxx 引用常量/纯函数）
for _name in dir(_core):
    if not _name.startswith("_"):
        globals().setdefault(_name, getattr(_core, _name))
_target_statuses_text = _core._target_statuses_text


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="猫分身只读感知探针（只读内存，不写不注入不按键）")
    parser.add_argument("--pid", type=int, action="append", default=None,
                        help="只读指定 PID，可重复；默认自动发现 ffxiv_dx11.exe")
    parser.add_argument("--samples", type=int, default=1,
                        help="采样次数（默认 1，只读一次摘要）")
    parser.add_argument("--interval", type=float, default=2.0,
                        help="多次采样间隔秒，最低 0.5（默认 2.0）")
    parser.add_argument("--json", action="store_true", help="输出 JSON 摘要")
    parser.add_argument("--out", default=None, help="把最近一次 JSON 摘要另存到本机文件")
    args = parser.parse_args(argv)

    samples = max(1, args.samples)
    interval = max(0.5, args.interval)
    pids = args.pid or list_ffxiv_pids()
    if not pids:
        print("未发现 ffxiv_dx11.exe 进程：请先启动游戏，或以管理员权限运行本脚本。")
        return 0

    readers = {}
    statics = {}
    last = []
    try:
        for n in range(samples):
            last = []
            for pid in pids:
                try:
                    if pid not in readers:
                        readers[pid] = ProcessReader(pid)
                        statics[pid] = resolve_static(readers[pid])
                    if not getattr(readers[pid], "pid", None):
                        readers[pid].pid = pid
                    snap = collect_snapshot(readers[pid], statics[pid])
                    snap["pid"] = pid
                    last.append(snap)
                except Exception as e:
                    last.append({"pid": pid, "error": str(e)})
            if args.json:
                print(json.dumps(last, ensure_ascii=False, indent=2))
            else:
                for snap in last:
                    print(format_summary(snap))
            if n + 1 < samples:
                time.sleep(interval)
    finally:
        for r in readers.values():
            r.close()

    if args.out:
        try:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(last, fh, ensure_ascii=False, indent=2)
            print("摘要已保存：%s" % args.out)
        except OSError as e:
            print("保存失败：%s" % e, file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
