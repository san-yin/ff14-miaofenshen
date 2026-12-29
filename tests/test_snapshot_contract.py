# -*- coding: utf-8 -*-
"""F22：snapshot 异常契约。

契约：核心读取失败一律抛 MemoryReadError（OSError 子类，消息可读，含短读），
可选字段按 unknown 返回，ok=False 只表示“读到但语义不可用”；
三个上层包装器（自动校准 / 自动传送 / 自动同意）必须回收连接 + 退避 + 记原因。
"""
import ctypes
import struct
import time

import pytest

from keysync import memory as memory_mod
from keysync.engine import AutoCalibrator, AutoInviteAccepter, AutoTeleporter
from keysync.memory import (
    FF14Memory,
    MemoryReadError,
    OFF_CAMERA_DIR_H,
    OFF_CHARACTER_DATA_FLAGS,
    OFF_CHARACTER_ENTITY,
    OFF_CHARACTER_HP,
    OFF_CHARACTER_MAX_HP,
    OFF_CHARACTER_NAME,
    OFF_CHARACTER_POSITION,
    OFF_CHARACTER_ROTATION,
    OFF_CHAR_MGR_BATTLE_CHARAS,
    OFF_GAME_MAIN_LOAD_STATE,
    OFF_GAME_MAIN_MAP,
    OFF_GAME_MAIN_TERRITORY,
)

GAME_MAIN = 0x1000
CHAR_MGR = 0x2000
CHAR = 0x3000
CAMERA = 0x4000


class _FakeKernel:
    """模拟 ReadProcessMemory 失败 / 短读。"""

    def __init__(self, ok=False, returned=0):
        self.ok = ok
        self.returned = returned

    def ReadProcessMemory(self, handle, addr, buf, size, ref_n):
        if self.ok:
            ctypes.cast(ref_n, ctypes.POINTER(ctypes.c_size_t))[0] = self.returned
        return 1 if self.ok else 0


def _bare_memory():
    mem = FF14Memory.__new__(FF14Memory)
    mem.handle = 1
    mem._ready = True
    mem.game_main = GAME_MAIN
    mem.character_manager = CHAR_MGR
    mem.control = CAMERA
    return mem


def test_read_failure_raises_memory_read_error(monkeypatch):
    monkeypatch.setattr(memory_mod, "kernel32", _FakeKernel(ok=False))
    with pytest.raises(MemoryReadError, match="目标进程可能已退出"):
        _bare_memory().read(0x1234, 4)


def test_short_read_is_not_struct_error(monkeypatch):
    monkeypatch.setattr(memory_mod, "kernel32", _FakeKernel(ok=True, returned=2))
    with pytest.raises(MemoryReadError, match="只返回 2/12"):
        _bare_memory().read(0x1234, 12)


def test_snapshot_core_failure_raises_memory_read_error(monkeypatch):
    monkeypatch.setattr(memory_mod, "kernel32", _FakeKernel(ok=False))
    with pytest.raises(MemoryReadError):
        _bare_memory().snapshot()


class FakeMem(FF14Memory):
    """只提供 snapshot 需要的读取接口；core_error 时模拟“目标退出临界点”。"""

    def __init__(self, core_error=False, char_ptr=CHAR, pos=(100.0, 0.0, 100.0),
                 dir_h=1.0, cam_ptr=CAMERA):
        self._ready = True
        self.game_main = GAME_MAIN
        self.character_manager = CHAR_MGR
        self.control = CAMERA
        self.pid = 4242
        self.closed = False
        self._core_error = core_error
        self._char_ptr = char_ptr
        self._pos = pos
        self._dir_h = dir_h
        self._cam_ptr = cam_ptr

    def _check(self):
        if self._core_error:
            raise MemoryReadError("读取 0x%X（4 字节）失败（错误码 5），目标进程可能已退出或缺少权限"
                                  % (self.game_main + OFF_GAME_MAIN_LOAD_STATE))

    def u32(self, addr):
        self._check()
        if addr == self.game_main + OFF_GAME_MAIN_LOAD_STATE:
            return 2
        if addr == self.game_main + OFF_GAME_MAIN_TERRITORY:
            return 129
        if addr == self.game_main + OFF_GAME_MAIN_MAP:
            return 129
        if addr == CHAR + OFF_CHARACTER_ENTITY:
            return 42
        if addr in (CHAR + OFF_CHARACTER_HP, CHAR + OFF_CHARACTER_MAX_HP):
            return 500
        raise MemoryReadError("未知地址 0x%X" % addr)

    def ptr(self, addr):
        self._check()
        if addr == self.character_manager + OFF_CHAR_MGR_BATTLE_CHARAS:
            return self._char_ptr
        if addr == self.control:
            return self._cam_ptr
        return 0

    def read(self, addr, size):
        self._check()
        if addr == CHAR + OFF_CHARACTER_POSITION:
            return struct.pack("<3f", *self._pos)
        if addr == CHAR + OFF_CHARACTER_NAME:
            return b"Test\x00".ljust(size, b"\x00")
        if addr == CHAR + OFF_CHARACTER_DATA_FLAGS:
            return b"\x00"
        raise MemoryReadError("未知读取 0x%X" % addr)

    def f32(self, addr):
        self._check()
        if addr == CHAR + OFF_CHARACTER_ROTATION:
            return 0.0
        if addr == self._cam_ptr + OFF_CAMERA_DIR_H:
            return self._dir_h
        raise MemoryReadError("未知 float 0x%X" % addr)

    def teleport_active(self):
        return False

    def close(self):
        self.closed = True


def test_snapshot_propagates_core_read_error():
    with pytest.raises(MemoryReadError, match="目标进程可能已退出"):
        FakeMem(core_error=True).snapshot()


def test_ok_false_only_for_semantic_problems():
    empty = FakeMem(char_ptr=0).snapshot()
    assert empty["ok"] is False and empty["reason"] == "角色列表为空"
    bad_pos = FakeMem(pos=(float("nan"), 0.0, 0.0)).snapshot()
    assert bad_pos["ok"] is False and bad_pos["reason"] == "坐标数据异常"


def test_optional_fields_stay_unknown_not_defaults():
    snap = FakeMem(dir_h=float("nan")).snapshot()
    assert snap["ok"] is True
    assert snap["dir_h"] is None and snap["camera"] is False


def _wrapper(cls, mem):
    eng = cls.__new__(cls)
    eng._memory = {}
    eng._fail_until = {}
    eng._fail_reason = {}
    eng._memory_for = lambda hwnd: mem
    logs = []
    eng._log_fail = logs.append
    return eng, logs


@pytest.mark.parametrize("cls,label", [(AutoCalibrator, "自动校准"),
                                       (AutoTeleporter, "自动传送"),
                                       (AutoInviteAccepter, "自动同意")])
def test_callers_recycle_connection_and_back_off(cls, label):
    mem = FakeMem(core_error=True)
    eng, logs = _wrapper(cls, mem)
    assert eng._snapshot(1234) is None
    assert mem.closed is True
    assert eng._fail_until[mem.pid] > time.perf_counter()
    assert len(logs) == 1
    assert logs[0].startswith(label + "：") and "目标进程可能已退出" in logs[0]
