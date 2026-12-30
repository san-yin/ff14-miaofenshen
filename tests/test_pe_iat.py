# -*- coding: utf-8 -*-
"""PE / IAT 边界校验（F16）：畸形、截断、非法 RVA 一律给明确错误，不冒裸 struct.error。"""
import struct

import pytest

from keysync import inject

PE = 0x40
OPT_SZ = 0xF0
RAW_PTR = 0x200
RAW_SIZE = 0x400
VA = 0x1000


def _build_pe(magic=0x20B, imp_rva=0x1000, name_rva=0x1030, ilt_rva=0x1040, iat_rva=0x1050,
              hint_rva=0x1080, raw_ptr=RAW_PTR, raw_size=RAW_SIZE, vsize=0x100,
              dll="user32.dll", fn="GetForegroundWindow", signature=b"PE\x00\x00",
              file_size=None):
    """拼一个最小可解析的 PE32+：1 个节、1 条导入描述符（ilt/iat/名称/hint-name 齐备）。"""
    buf = bytearray(raw_ptr + raw_size)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, PE)
    buf[PE:PE + 4] = signature
    struct.pack_into("<H", buf, PE + 4, 0x8664)
    struct.pack_into("<H", buf, PE + 6, 1)
    struct.pack_into("<H", buf, PE + 20, OPT_SZ)
    opt = PE + 24
    struct.pack_into("<H", buf, opt, magic)
    struct.pack_into("<I", buf, opt + 112 + 8, imp_rva)
    struct.pack_into("<IIII", buf, opt + OPT_SZ + 8, vsize, VA, raw_size, raw_ptr)

    struct.pack_into("<IIIII", buf, raw_ptr, ilt_rva, 0, 0, name_rva, iat_rva)
    def _put(rva, blob):
        if not rva or rva < VA:
            return
        off = raw_ptr + (rva - VA)
        buf[off:off + len(blob)] = blob
    _put(name_rva, dll.encode("ascii") + b"\x00")
    _put(ilt_rva, struct.pack("<QQ", hint_rva, 0))
    _put(iat_rva, struct.pack("<QQ", hint_rva, 0))
    _put(hint_rva, b"\x00\x00" + fn.encode("ascii") + b"\x00")
    return bytes(buf if file_size is None else buf[:file_size])


def _write(tmp_path, data, name="a.exe"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_parse_returns_iat_rva(tmp_path):
    out = inject.parse_exe_iat(_write(tmp_path, _build_pe()))
    assert out == {("user32.dll", "GetForegroundWindow"): 0x1050}


def test_result_cached_by_path(tmp_path):
    path = _write(tmp_path, _build_pe())
    assert inject.parse_exe_iat(path) is inject.parse_exe_iat(path)


def test_no_import_directory_returns_empty(tmp_path):
    assert inject.parse_exe_iat(_write(tmp_path, _build_pe(imp_rva=0))) == {}


def test_tiny_file(tmp_path):
    with pytest.raises(inject.PeFormatError, match="文件过小"):
        inject.parse_exe_iat(_write(tmp_path, b"MZ"))


def test_bad_signature(tmp_path):
    with pytest.raises(inject.PeFormatError, match="PE 签名无效"):
        inject.parse_exe_iat(_write(tmp_path, _build_pe(signature=b"PX\x00\x00")))


def test_not_pe32plus(tmp_path):
    with pytest.raises(inject.PeFormatError, match="不是 PE32"):
        inject.parse_exe_iat(_write(tmp_path, _build_pe(magic=0x10B)))


def test_truncated_header(tmp_path):
    with pytest.raises(inject.PeFormatError, match="越界"):
        inject.parse_exe_iat(_write(tmp_path, _build_pe()[:0x48]))


def test_import_rva_unmapped(tmp_path):
    with pytest.raises(inject.PeFormatError, match="无法映射到任何节"):
        inject.parse_exe_iat(_write(tmp_path, _build_pe(imp_rva=0x9000)))


def test_raw_pointer_beyond_file(tmp_path):
    data = _build_pe(raw_ptr=0x10000, file_size=0x400)
    with pytest.raises(inject.PeFormatError, match="超出文件大小"):
        inject.parse_exe_iat(_write(tmp_path, data))


def test_truncated_ilt(tmp_path):
    # 导入查找表在 raw_ptr + 0x40 = 0x240，砍到 0x245 让 QWORD 读越界
    with pytest.raises(inject.PeFormatError, match="导入查找表项"):
        inject.parse_exe_iat(_write(tmp_path, _build_pe()[:0x245]))


def test_descriptor_without_iat(tmp_path):
    with pytest.raises(inject.PeFormatError, match="缺少 IAT RVA"):
        inject.parse_exe_iat(_write(tmp_path, _build_pe(iat_rva=0)))


def test_truncation_never_leaks_raw_struct_error(tmp_path):
    """任意长度截断只允许两种结果：解析成功，或 PeFormatError；不得出现 struct.error / TypeError。"""
    data = _build_pe()
    for cut in range(len(data)):
        path = _write(tmp_path, data[:cut], name="cut_%04d.exe" % cut)
        try:
            out = inject.parse_exe_iat(path)
        except inject.PeFormatError:
            continue
        assert isinstance(out, dict)


def test_get_cursor_pos_stub_layout():
    """GetCursorPos 替换桩：带隔离标志与固定坐标，隔离关闭时跳回原函数。"""
    flag = 0x1234567890
    orig = 0x7FF8ABCD0000
    code = inject.build_get_cursor_pos_stub(flag, orig)
    assert code.startswith(b"\x48\xB8" + struct.pack("<Q", flag))
    assert b"\x83\x38\x00" in code              # cmp dword ptr [rax], 0
    assert b"\x74\x1B" in code                  # je 跳过固定坐标分支，直接回原函数
    assert b"\x48\x85\xC9" in code              # test rcx, rcx（lpPoint 为空时不写入）
    assert b"\x74\x13" in code                  # jz 返回 FALSE
    assert b"\xC7\x01\x00\x00\x00\x00" in code  # mov dword ptr [rcx], 0
    assert b"\xC7\x41\x04\x00\x00\x00\x00" in code  # mov dword ptr [rcx+4], 0
    assert code.endswith(b"\x48\xB8" + struct.pack("<Q", orig) + b"\xFF\xE0")
    assert len(code) == 54
