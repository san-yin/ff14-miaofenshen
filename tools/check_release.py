#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布前只读核对：源码版本号、版本历史顶部条目与打包产物时间是否一致。

用法：
    python tools/check_release.py

只读：不打包、不改任何文件。核对项：
  1) keysync/common.py 的 APP_VERSION；
  2) docs/版本历史.md 顶部条目的版本号；
  3) 根目录正式 exe 与发布目录里当前版本 zip 的修改时间（能报“根目录 exe 落后”）。

退出码：版本号不一致返回 1；其余情况返回 0（“根目录 exe 落后”按提示处理，
未发布阶段发布目录里是新包、根目录仍是旧正式包属于正常）。
"""
import hashlib
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 玩家包统一放仓库外的发布目录（仓库根目录不再保留 dist/）
RELEASE_DIR = ROOT.parent / "发布"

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


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _zip_exe_sha256(zip_path, member):
    """取 zip 内指定 exe 的 SHA256；找不到该成员返回 None。"""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                if info.filename.replace("/", "\\").split("\\")[-1] == member:
                    digest = hashlib.sha256()
                    with zf.open(info) as fh:
                        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                            digest.update(chunk)
                    return digest.hexdigest().upper()
    except (OSError, zipfile.BadZipFile) as e:
        print("[提示] 读不了发布包 %s：%s" % (zip_path.name, e))
    return None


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
                        ("发布包 zip", RELEASE_DIR / ("%s-%s-win64.zip" % (name, version)))):
        if path.is_file():
            mtime = path.stat().st_mtime
            exes[label] = mtime
            print("%s：%s（%s）" % (label, _stamp(path), str(path)))
        else:
            print("%s：不存在（%s）" % (label, str(path)))

    root_exe = ROOT / (name + ".exe")
    zip_path = RELEASE_DIR / ("%s-%s-win64.zip" % (name, version))
    if not root_exe.is_file():
        print("[提示] 根目录正式 exe 不存在：发布前需打包并放到根目录")
    if not zip_path.is_file():
        print("[提示] 发布包 zip 不存在：如需核对“根目录 exe 落后”，先把当前版本 zip 放进发布目录")
    if root_exe.is_file() and zip_path.is_file():
        # 按内容比对，不看修改时间：复制/压缩先后顺序会让时间戳错开几秒，不代表构建不同
        root_hash = _sha256(root_exe)
        zip_hash = _zip_exe_sha256(zip_path, name + ".exe")
        if zip_hash is None:
            print("[提示] 发布包里找不到 %s.exe，请确认 zip 内容" % name)
        elif root_hash == zip_hash:
            print("[通过] 根目录 exe 与发布包内的 exe 是同一个构建（SHA256 一致）")
        else:
            print("[提示] 根目录 exe 与发布包内的 exe 不是同一次构建："
                  "发布前请重新打包并替换根目录 exe")

    print()
    if problems:
        for item in problems:
            print("[失败] %s" % item)
        return 1
    print("[通过] 发布核对无阻塞项")
    return 0


if __name__ == "__main__":
    sys.exit(main())
