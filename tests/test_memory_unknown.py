"""F09：HP / 战斗 / 镜头朝向读失败必须显式 unknown（None），不得用 0 伪装合法值；
下游（自动传送、自动同意邀请、战斗中止判定）遇到 unknown 时停止动作。"""
import struct

from keysync.engine import AutoInviteAccepter, AutoTeleporter
from keysync.memory import (
    FF14Memory,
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


class FakeMem(FF14Memory):
    """只提供 snapshot() 需要的读取接口，不打开真实进程。"""

    def __init__(self, hp=500, max_hp=1000, flags=0, dir_h=1.0,
                 hp_error=False, cam_error=False, cam_ptr=CAMERA):
        self._ready = True
        self.game_main = GAME_MAIN
        self.character_manager = CHAR_MGR
        self.control = CAMERA
        self._hp = hp
        self._max_hp = max_hp
        self._flags = flags
        self._dir_h = dir_h
        self._hp_error = hp_error
        self._cam_error = cam_error
        self._cam_ptr = cam_ptr

    def u32(self, addr):
        if addr == self.game_main + OFF_GAME_MAIN_LOAD_STATE:
            return 2
        if addr == self.game_main + OFF_GAME_MAIN_TERRITORY:
            return 129
        if addr == self.game_main + OFF_GAME_MAIN_MAP:
            return 129
        if addr == CHAR + OFF_CHARACTER_ENTITY:
            return 42
        if addr == CHAR + OFF_CHARACTER_HP:
            if self._hp_error:
                raise OSError("HP 读取失败")
            return self._hp
        if addr == CHAR + OFF_CHARACTER_MAX_HP:
            if self._hp_error:
                raise OSError("MaxHP 读取失败")
            return self._max_hp
        raise OSError("未知地址 0x%X" % addr)

    def ptr(self, addr):
        if addr == self.character_manager + OFF_CHAR_MGR_BATTLE_CHARAS:
            return CHAR
        if addr == self.control:
            if self._cam_error:
                raise OSError("镜头指针读取失败")
            return self._cam_ptr
        return 0

    def read(self, addr, size):
        if addr == CHAR + OFF_CHARACTER_POSITION:
            return struct.pack("<3f", 100.0, 0.0, 100.0)
        if addr == CHAR + OFF_CHARACTER_NAME:
            return b"Test\x00".ljust(size, b"\x00")
        if addr == CHAR + OFF_CHARACTER_DATA_FLAGS:
            return bytes([self._flags])
        raise OSError("未知读取 0x%X" % addr)

    def f32(self, addr):
        if addr == CHAR + OFF_CHARACTER_ROTATION:
            return 0.0
        if addr == self._cam_ptr + OFF_CAMERA_DIR_H:
            if self._cam_error:
                raise OSError("镜头朝向读取失败")
            return self._dir_h
        raise OSError("未知 float 0x%X" % addr)

    def teleport_active(self):
        return False


def _busy_reason(snap, label="小号"):
    return AutoInviteAccepter._busy_reason(snap, label)


# ---------- snapshot：读失败显式 unknown ----------

def test_hp_read_failure_is_unknown_not_zero():
    snap = FakeMem(hp_error=True).snapshot()
    assert snap["ok"] is True
    assert snap["hp"] is None
    assert snap["max_hp"] is None
    assert snap["in_combat"] is None
    assert snap["dead"] is None, "读失败不得伪装成 dead=False"


def test_hp_zero_is_dead_true():
    snap = FakeMem(hp=0, max_hp=1000).snapshot()
    assert snap["dead"] is True


def test_hp_alive_is_dead_false():
    snap = FakeMem(hp=500, max_hp=1000).snapshot()
    assert snap["dead"] is False
    assert snap["hp"] == 500 and snap["max_hp"] == 1000


def test_camera_read_failure_is_unknown_not_zero_degree():
    snap = FakeMem(cam_error=True).snapshot()
    assert snap["ok"] is True
    assert snap["dir_h"] is None, "镜头读失败不得伪装成合法朝向 0.0"
    assert snap["camera"] is False


def test_camera_ptr_missing_marks_unknown():
    snap = FakeMem(cam_ptr=0).snapshot()
    assert snap["dir_h"] is None
    assert snap["camera"] is False


def test_camera_nan_heading_marks_unknown():
    snap = FakeMem(dir_h=float("nan")).snapshot()
    assert snap["dir_h"] is None
    assert snap["camera"] is False


def test_normal_snapshot_keeps_values():
    snap = FakeMem(hp=800, max_hp=1000, dir_h=0.5).snapshot()
    assert snap["camera"] is True
    assert snap["dir_h"] == 0.5
    assert snap["dead"] is False
    assert snap["in_combat"] is False


# ---------- 下游：unknown 时停止动作 ----------

def test_busy_reason_blocks_on_unknown_hp_state():
    assert "无法读取" in _busy_reason({"ok": True, "loaded": True, "dead": None, "in_combat": None})
    assert "无法读取" in _busy_reason({"ok": True, "loaded": True, "dead": False, "in_combat": None})
    assert "无法读取" in _busy_reason({"ok": True, "loaded": True, "dead": None, "in_combat": False})


def test_busy_reason_passes_when_state_known():
    assert _busy_reason({"ok": True, "loaded": True, "dead": False, "in_combat": False}) == ""
    assert "战斗中" in _busy_reason({"ok": True, "loaded": True, "dead": False, "in_combat": True})
    assert "死亡" in _busy_reason({"ok": True, "loaded": True, "dead": True, "in_combat": False})


def _engine(snaps):
    eng = AutoTeleporter.__new__(AutoTeleporter)
    eng._main_hwnd = 1
    eng._active_hwnd = 2
    eng._snapshot = lambda hwnd: snaps.get(hwnd)
    return eng


def test_combat_aborted_ignores_unknown_state():
    eng = _engine({1: {"ok": True, "dead": None, "in_combat": None}})
    assert eng._combat_aborted() is False, "unknown 不得当作已脱战，也不得误判为中止"


def test_combat_aborted_true_on_known_combat_or_death():
    assert _engine({1: {"ok": True, "dead": False, "in_combat": True}})._combat_aborted() is True
    assert _engine({2: {"ok": True, "dead": True, "in_combat": False}})._combat_aborted() is True
    assert _engine({1: {"ok": True, "dead": False, "in_combat": False}})._combat_aborted() is False
