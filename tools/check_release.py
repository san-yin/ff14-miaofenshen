#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布前只读核对：源码版本号、版本历史顶部条目与打包产物时间是否一致。

用法：
    python tools/check_release.py

只读：不打包、不改任何文件。核对项：
  1) keysync/common.py 的 APP_VERSION；
  2) docs/版本历史.md 顶部条目的版本号；
  3) 根目录正式 exe 与 dist 候选 exe 的修改时间（能报“根目录 exe 落后”）。

退出码：版本号不一致返回 1；其余情况返回 0（“根目录 exe 落后”按提示处理，
未发布阶段 dist 里是新候选包、根目录仍是旧正式包属于正常）。
"""
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

VERSION_RE = re.compile(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', re.M)
NAME_RE = re.compile(r'^APP_NAME\s*=\s*["\']([^"\']+)["\']', re.M)
HISTORY_RE = re.compile(r'^##\s+(v\d+\.\d+\.\d+)', re.M)


def _read(path):
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as e:
        print("[错误] 读不到 %s：%s" % (_rel(path), e))
        return None


def _rel(path):
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _stamp(path):
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")


def main():
    problems = []

    common = ROOT / "keysync" / "common.py"
    text = _read(common)
    if text is None:
        return 1
    m = VERSION_RE.search(text)
    if not m:
        print("[错误] %s 里找不到 APP_VERSION" % _rel(common))
        return 1
    version = m.group(1)
    m = NAME_RE.search(text)
    name = m.group(1) if m else "狒狒猫分身"
    print("源码版本：%s（%s）" % (version, _rel(common)))

    history = ROOT / "docs" / "版本历史.md"
    text = _read(history)
    if text is None:
        return 1
    m = HISTORY_RE.search(text)
    if not m:
        print("[错误] %s 顶部没有“## vX.Y.Z”条目" % _rel(history))
        return 1
    top_version = m.group(1)
    print("版本历史顶部：%s（%s）" % (top_version, _rel(history)))
    if top_version != version:
        problems.append("版本号不一致：源码 %s，版本历史顶部 %s" % (version, top_version))

    exes = {}
    for label, path in (("根目录正式 exe", ROOT / (name + ".exe")),
                        ("dist 候选 exe", ROOT / "dist" / (name + ".exe"))):
        if path.is_file():
            mtime = path.stat().st_mtime
            exes[label] = mtime
            print("%s：%s（%s）" % (label, _stamp(path), _rel(path)))
        else:
            print("%s：不存在（%s）" % (label, _rel(path)))

    root_stamp = exes.get("根目录正式 exe")
    dist_stamp = exes.get("dist 候选 exe")
    if root_stamp is None:
        print("[提示] 根目录正式 exe 不存在：发布前需打包并放到根目录")
    if dist_stamp is None:
        print("[提示] dist 候选 exe 不存在：如需核对“根目录 exe 落后”，先打包到 dist/")
    if root_stamp is not None and dist_stamp is not None:
        if root_stamp < dist_stamp:
            print("[提示] 根目录 exe 落后于 dist 候选包：根目录仍是旧包，"
                  "发布前请重新打包并替换根目录 exe（未发布阶段属正常）")
        elif root_stamp > dist_stamp:
            print("[提示] 根目录 exe 比 dist 候选包更新，请确认 dist/ 是否为当初的打包候选")
        else:
            print("[通过] 根目录 exe 与 dist 候选包修改时间一致")

    print()
    if problems:
        for item in problems:
            print("[失败] %s" % item)
        return 1
    print("[通过] 发布核对无阻塞项")
    return 0


if __name__ == "__main__":
    sys.exit(main())
