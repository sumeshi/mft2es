"""Keep native diagnostics while avoiding warning-filter changes on healthy reads."""

import importlib
import io
from pathlib import Path
import struct
import subprocess
import sys
import warnings

import orjson
import pytest
from mft import PyMftParser

from mft2es.models.MftRecordReader import MftRecordReader, native_records
from test_zero_length_recovery import _numbers, _probe, _record


def _read_json(source):
    with source.open("rb") as stream:
        reader = MftRecordReader(stream, inspect_attributes=True)
        parser = PyMftParser(reader)
        records = list(native_records(parser.entries_json(), reader))
    assert all(isinstance(record, str) for record in records)
    return [orjson.loads(record) for record in records]


@pytest.mark.parametrize("signature", [b"FILE", b"BAAD"])
def test_healthy_inspection_does_not_change_warning_filters(
    tmp_path, monkeypatch, signature
):
    data = bytearray(_record(0, "healthy.txt"))
    data[:4] = signature
    source = tmp_path / "healthy-MFT"
    source.write_bytes(data)
    module = importlib.import_module("mft2es.models.MftRecordReader")

    def unexpected_filter_change(*args, **kwargs):
        raise AssertionError("healthy inspection must not change warning filters")

    with monkeypatch.context() as patch:
        patch.setattr(module.warnings, "catch_warnings", unexpected_filter_change)
        patch.setattr(module.warnings, "filterwarnings", unexpected_filter_change)
        records = _read_json(source)

    assert len(records) == 1
    assert records[0]["valid_fixup"] is (True if signature == b"FILE" else None)
    assert records[0]["attributes"]
    assert source.read_bytes() == data


@pytest.mark.parametrize("size", [0, 512, 2048, 0xFFFFFFFF])
def test_untrusted_stride_fails_before_replacing_output(tmp_path, size):
    source = tmp_path / "bad-stride-MFT"
    data = bytearray(_record(0, "first.txt") + _record(1, "last.txt"))
    struct.pack_into("<I", data, 28, size)
    source.write_bytes(data)
    output = tmp_path / "records.json"
    output.write_bytes(b"previous output")

    result = subprocess.run(
        [
            str(Path(sys.executable).with_name("mft2json")),
            str(source),
            "--no-timeline",
            "--quiet",
            "-o",
            str(output),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 1
    assert "Invalid first MFT record size" in result.stderr
    assert "PanicException" not in result.stderr
    assert output.read_bytes() == b"previous output"
    assert source.read_bytes() == data


@pytest.mark.parametrize("size", [512, 1024, 2048, 4096, 65536])
def test_native_stride_matches_fixup_coverage(tmp_path, size):
    source = tmp_path / "valid-MFT"
    # Leave room for all 129 USA words when a record spans the whole read window.
    offset = 312 if size == 65536 else None
    source.write_bytes(
        _record(0, "first.txt", size, offset) + _record(1, "last.txt", size, offset)
    )
    result = _probe(source)
    assert not result["partial"]
    assert _numbers(result["records"]) == [0, 1]
    assert [record["path"] for record in result["records"]] == ["first.txt", "last.txt"]


@pytest.mark.parametrize("offset,count", [(1024, 3), (1020, 3), (48, 0), (48, 4)])
@pytest.mark.parametrize("multiprocess", [False, True])
def test_invalid_fixup_bounds_recover_neighbors(tmp_path, offset, count, multiprocess):
    middle = bytearray(_record(1, "unknown.txt"))
    struct.pack_into("<HH", middle, 4, offset, count)
    source = tmp_path / "invalid-USA-MFT"
    payload = _record(0, "first.txt") + middle + _record(2, "last.txt")
    source.write_bytes(payload)
    result = _probe(source, multiprocess=multiprocess, chunk_size=1)
    assert result["partial"]
    assert _numbers(result["records"]) == [0, 2]
    (diagnostic,) = result["diagnostics"]
    assert diagnostic["stage"] == "parse" and diagnostic["record_index"] == 1
    assert "MFT record 1 has invalid USA bounds" in diagnostic["error"]
    assert source.read_bytes() == payload


def test_fixup_mismatch_keeps_warning_suppression_fallback():
    data = bytearray(_record(0, "mismatch.txt"))
    data[510:512] = b"\x02\0"

    assert MftRecordReader._check_record(data, 0) is True


def test_usa_marker_changed_by_isolation_remains_suppressed(tmp_path):
    # Later headers may disagree with the stride from the first record. The
    # inspector normalizes that field, which can itself change an unusual USA.
    middle = bytearray(_record(1, "overlap.txt"))
    struct.pack_into("<H", middle, 4, 28)
    struct.pack_into("<I", middle, 28, 2048)
    marker = middle[28:30]
    middle[510:512] = marker
    middle[1022:1024] = marker
    assert MftRecordReader._check_record(middle, 1) is True
    source = tmp_path / "overlapping-USA-MFT"
    payload = _record(0, "first.txt") + middle + _record(2, "last.txt")
    source.write_bytes(payload)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        records = _read_json(source)

    assert [record["header"]["record_number"] for record in records] == [0, 1, 2]
    assert all(record["valid_fixup"] is True for record in records)
    assert not [
        warning
        for warning in caught
        if "fixup bytes are not equal" in str(warning.message)
    ]
    assert source.read_bytes() == payload


@pytest.mark.parametrize("multiprocess", [False, True])
def test_record_errors_do_not_discard_a_read_ahead_window(tmp_path, multiprocess):
    source = tmp_path / "MFT"
    broken = {0, 63, 64, 128}
    records = []
    for number in range(130):
        record = bytearray(_record(number, f"{number}.txt"))
        if number in broken:
            struct.pack_into("<H", record, 4, len(record))
        records.append(record)
    source.write_bytes(b"".join(records))
    result = _probe(source, multiprocess=multiprocess, chunk_size=7)
    assert result["partial"]
    assert [item["record_index"] for item in result["diagnostics"]] == sorted(broken)
    expected = [i for i in range(130) if i not in broken]
    assert _numbers(result["records"]) == expected
    assert [item["path"] for item in result["records"]] == [
        f"{i}.txt" for i in expected
    ]


def test_file_read_errors_are_fatal():
    class FailingStream(io.BytesIO):
        def read(self, size=-1):
            if self.tell() >= 1024:
                raise OSError("disk read failed")
            return super().read(size)

    stream = FailingStream(_record(0, "first") + _record(1, "second"))
    reader = MftRecordReader(stream)
    records = native_records(PyMftParser(reader).entries_json(), reader)
    assert orjson.loads(next(records))["header"]["record_number"] == 0
    with pytest.raises(OSError, match="disk read failed"):
        next(records)
