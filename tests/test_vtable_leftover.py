# -*- coding: utf-8 -*-
"""残留注入自检（F24）：注入前只读判定目标 vtable 是否被上一位死进程占用。"""
import queue

from keysync import engine as engine_mod
from keysync.engine import SyncEngine
from keysync.inject import classify_vtable_slot


def _bare_engine():
    eng = SyncEngine.__new__(SyncEngine)
    eng.events = queue.Queue()
    eng._leftover_until = {}
    eng._leftover_warned = set()
    return eng


def _drain(eng):
    msgs = []
    while not eng.events.empty():
        msgs.append(eng.events.get())
    return msgs


def test_classify_matches_expected_pointer():
    assert classify_vtable_slot(0x7FFDD5E52B00, 0x7FFDD5E52B00, 0x20000) == "ok"


def test_classify_private_memory_is_leftover():
    assert classify_vtable_slot(0x1FD36281000, 0x7FFDD5E52B00, 0x20000) == "leftover"


def test_classify_mapped_memory_is_leftover():
    assert classify_vtable_slot(0x1FD36281000, 0x7FFDD5E52B00, 0x40000) == "leftover"


def test_classify_other_image_is_foreign():
    assert classify_vtable_slot(0x12345000, 0x7FFDD5E52B00, 0x1000000) == "foreign"


def test_classify_unknown_without_region_or_pointer():
    assert classify_vtable_slot(0x1FD36281000, 0x7FFDD5E52B00, None) == "unknown"
    assert classify_vtable_slot(0, 0x7FFDD5E52B00, 0x20000) == "unknown"


def test_leftover_skips_and_warns_once(monkeypatch):
    eng = _bare_engine()
    probed = []
    monkeypatch.setattr(engine_mod, "probe_target_vtable",
                        lambda pid, vt: (probed.append(pid) or ("leftover", "slot@0x80 → 0x1FD36281000")))
    assert eng._leftover_skip(1234, {}, 100.0) is True
    msgs = _drain(eng)
    assert len(msgs) == 1 and msgs[0][0] == "log" and "1234" in msgs[0][1]
    # 冷却期内不再探测、不再提示
    assert eng._leftover_skip(1234, {}, 130.0) is True
    assert probed == [1234]
    assert _drain(eng) == []
    # 冷却到期后重新探测，仍是残留但不再重复提示
    assert eng._leftover_skip(1234, {}, 200.0) is True
    assert probed == [1234, 1234]
    assert _drain(eng) == []


def test_normal_vtable_does_not_skip(monkeypatch):
    eng = _bare_engine()
    monkeypatch.setattr(engine_mod, "probe_target_vtable", lambda pid, vt: ("ok", ""))
    assert eng._leftover_skip(1, {}, 0.0) is False
    assert _drain(eng) == []


def test_probe_failure_does_not_skip(monkeypatch):
    eng = _bare_engine()

    def boom(pid, vt):
        raise RuntimeError("OpenProcess 失败")

    monkeypatch.setattr(engine_mod, "probe_target_vtable", boom)
    assert eng._leftover_skip(2, {}, 0.0) is False
    assert _drain(eng) == []
