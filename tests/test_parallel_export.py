"""Parallel exports must frame nonempty worker results in native record order."""

import json
import os
import subprocess
import sys

import pytest

from test_native_csv_contract import synthetic_file_record


def export(source, output_format, *options, status=0):
    output = source.with_suffix(f".{output_format}")
    output.write_bytes(b"previous output")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import multiprocessing as mp; mp.set_start_method('spawn'); "
            "from mft2es.views.Mft2jsonView import entry_point; entry_point()",
            str(source), "-q", "-s", "1", "--format", output_format,
            "-o", str(output), *options,
        ],
        env={**os.environ, "PYTHON_CPU_COUNT": "2"},
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == status, result.stderr
    if status:
        assert b"Partial extraction" in result.stderr
    assert not list(output.parent.glob(f".{output.name}.*.tmp"))
    return output.read_bytes()


@pytest.mark.parametrize(
    "output_format,mode",
    [("json", "--timeline"), ("jsonl", "--timeline"), ("ndjson", "--no-timeline")],
)
def test_parallel_export_skips_empty_chunks_without_changing_bytes(
    tmp_path, output_format, mode
):
    # The first and last FILE produce no timeline events. The middle one is bad.
    source = tmp_path / "MFT"
    damaged = b"NOPE" + synthetic_file_record(2)[4:]
    source.write_bytes(
        synthetic_file_record(0)
        + synthetic_file_record(1, 'first, "日本語".txt')
        + damaged
        + synthetic_file_record(3, "last.txt")
        + synthetic_file_record(4)
    )
    serial = export(source, output_format, mode, status=1)
    payload = export(source, output_format, mode, "-m", status=1)
    assert payload == serial
    records = (
        json.loads(payload)
        if output_format == "json"
        else [json.loads(line) for line in payload.splitlines()]
    )
    if mode == "--timeline":
        numbers = [r["windows"]["mft"]["record"]["number"] for r in records]
        assert numbers == [1] * 4 + [3] * 4
    else:
        assert [r["header"]["record_number"] for r in records] == [0, 1, 3, 4]


@pytest.mark.parametrize("output_format", ["json", "jsonl"])
def test_empty_parallel_timeline_replaces_output_only_on_success(
    tmp_path, output_format
):
    source = tmp_path / "MFT"
    source.write_bytes(synthetic_file_record(0))
    empty = export(source, output_format, "-m")
    assert empty == (b"[]" if output_format == "json" else b"")

    source.write_bytes(synthetic_file_record(0) + synthetic_file_record(1)[:512])
    assert export(source, output_format, "-m", status=1) == b"previous output"


def test_parallel_encoding_failure_preserves_previous_output(tmp_path, monkeypatch):
    from mft2es.presenters import SingleFileOutput
    from mft2es.presenters.Mft2jsonPresenter import Mft2jsonPresenter

    source = tmp_path / "MFT"
    source.write_bytes(synthetic_file_record(0, "first.txt"))
    output = tmp_path / "records.json"
    output.write_bytes(b"previous output")
    presenter = Mft2jsonPresenter(
        source, output, is_quiet=True, multiprocess=True, tags=["\ud800"]
    )

    # Spawned workers load their own encoder. The writer must receive bytes.
    def unexpected(*args, **kwargs):
        pytest.fail("writer attempted to encode worker records")

    monkeypatch.setattr(SingleFileOutput, "encode_record", unexpected)
    with pytest.raises(UnicodeEncodeError):
        presenter.export_json()
    assert output.read_bytes() == b"previous output"
    assert not list(tmp_path.glob(".records.json.*.tmp"))
