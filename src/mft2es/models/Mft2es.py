# coding: utf-8
import ntpath
import csv
import io
import logging
import os
from functools import partial
from pathlib import Path
from typing import Generator, Iterable, List, Optional, Sequence, Union
from itertools import islice, zip_longest

import msgspec
from mft import PyMftParser

from .ExtractionUtils import PartialExtractionError  # noqa: F401 - public re-export
from .ExtractionUtils import (
    build_tags as _build_tags,
    display_filesystem_path as _display_filesystem_path,
    parse_tags,
    validate_chunk_size,
)
from .MultiprocessingUtils import SafeMultiprocessingMixin
from .MftRecordReader import MftRecordReader, NativeRecord, native_records

# Constants for timeline analysis
MACB_MAPPING = {"M": "modified", "A": "accessed", "C": "mft_modified", "B": "created"}
MACB_EVENT_TYPE_MAPPING = {
    "M": "modify",
    "A": "access",
    "C": "change",
    "B": "creation",
}

# Target attributes for timeline analysis
TIMELINE_ATTRIBUTES = ["StandardInformation", "FileName"]
TagsInput = Optional[Union[str, Sequence[str]]]
logger = logging.getLogger(__name__)


def _csv_columns(rows):
    """Read the schema from the first successful output, even after errors."""
    for row in rows:
        if isinstance(row, NativeRecord):
            row = row.value
        if isinstance(row, Exception):
            continue
        if row.startswith(b"Signature,"):
            header = row.partition(b"\n")[0].decode("utf-8").strip().split(",")
            return header.index("EntryId"), header.index("FullPath")
        break
    return None


def filename_from_csv_blob(blob: bytes, record_number: int, columns=None) -> str:
    for row in csv.reader(io.StringIO(blob.decode("utf-8"), newline="")):
        if not row:
            continue
        if row[0] == "Signature":
            columns = row.index("EntryId"), row.index("FullPath")
            continue
        # Direct callers can supply standalone mft 0.11 rows (30 fields)
        # or the older short form with FullPath last.
        entry_id, path = columns or (1, 21 if len(row) == 30 else -1)
        if len(row) > max(entry_id, path) and row[entry_id].strip() == str(
            record_number
        ):
            return row[path]
    raise ValueError(f"CSV row for MFT record {record_number} was not found")


def build_tags(tags: TagsInput = None) -> List[str]:
    """Return the builtin MFT tag followed by unique user tags."""
    return _build_tags(tags, "mft")


def generate_chunks(chunk_size: int, iterable: Iterable) -> Generator:
    validate_chunk_size(chunk_size)
    i = iter(iterable)
    piece = list(islice(i, chunk_size))
    while piece:
        yield piece
        piece = list(islice(i, chunk_size))


def create_timeline_record(
    record: dict,
    attribute: dict,
    attr_type: str,
    macb_type: str,
    timestamp_field: str,
    filepath: str,
    mft_file_path: str,
    tags: Optional[List[str]] = None,
) -> dict:
    attr_data = attribute.get("data", {})
    timestamp_fields = MACB_MAPPING.values()
    return _create_timeline_record(
        record,
        attr_type,
        macb_type,
        attr_data.get(timestamp_field),
        mft_file_path,
        _timeline_record_context(record, filepath, tags),
        {k: v for k, v in attribute.get("header", {}).items() if k != "type_code"},
        {k: v for k, v in attr_data.items() if k not in timestamp_fields},
        f"mft-{attr_type.lower()}-{macb_type.lower()}",
    )


def _timeline_record_context(record, filepath, tags):
    """Prepare record fields once without sharing output containers."""
    record_header = record.get("header", {})
    return (
        {
            "number": record_header.get("record_number", 0),
            "name": ntpath.basename(filepath) if filepath else "",
            "path": filepath,
        },
        {k: v for k, v in record_header.items() if k != "record_number"},
        build_tags(tags),
    )


def _create_timeline_record(
    record,
    attr_type,
    macb_type,
    timestamp,
    mft_file_path,
    context,
    attr_header,
    attr_data,
    action,
):
    record_fields, record_header, base_tags = context

    result = {
        "@timestamp": timestamp,
        "event": {
            "action": action,
            "category": ["file"],
            "type": [MACB_EVENT_TYPE_MAPPING[macb_type]],
            "kind": "event",
            "provider": "mft",
            "module": "windows",
            "dataset": "windows.mft",
        },
        "windows": {
            "mft": {
                "record": record_fields.copy(),
                "header": record_header.copy(),
                "attribute": {
                    "type": attr_type,
                    "macb_type": macb_type,
                    "header": attr_header.copy(),
                    "data": attr_data.copy(),
                },
            },
        },
        "log": {"file": {"path": mft_file_path}},
        "tags": base_tags.copy(),
    }
    if "valid_fixup" in record:
        result["windows"]["mft"]["valid_fixup"] = record["valid_fixup"]
    return result


def create_macb_records_for_attribute(
    record: dict,
    attribute: dict,
    attr_type: str,
    filepath: str,
    mft_file_path: str,
    tags: Optional[List[str]] = None,
) -> List[dict]:
    if not attribute or "data" not in attribute:
        return []
    return _macb_records_for_attribute(
        record,
        attribute,
        attr_type,
        mft_file_path,
        _timeline_record_context(record, filepath, tags),
    )


def _macb_records_for_attribute(record, attribute, attr_type, mft_file_path, context):
    attr_data = attribute["data"]
    attr_header = {
        k: v for k, v in attribute.get("header", {}).items() if k != "type_code"
    }
    timestamp_fields = MACB_MAPPING.values()
    data = {k: v for k, v in attr_data.items() if k not in timestamp_fields}
    action_prefix = f"mft-{attr_type.lower()}-"

    records = []
    for macb_type, timestamp_field in MACB_MAPPING.items():
        timeline_record = _create_timeline_record(
            record,
            attr_type,
            macb_type,
            attr_data.get(timestamp_field),
            mft_file_path,
            context,
            attr_header,
            data,
            action_prefix + macb_type.lower(),
        )
        records.append(timeline_record)

    return records


def format_timeline_records(
    record: dict, filepath: str, mft_file_path: str, tags: Optional[List[str]] = None
) -> List[dict]:
    timeline_records = []
    context = None

    for attribute in record.get("attributes", []):
        attr_type = attribute.get("header", {}).get("type_code")
        if attr_type not in TIMELINE_ATTRIBUTES:
            continue
        if "data" not in attribute:
            continue
        if context is None:
            context = _timeline_record_context(record, filepath, tags)
        macb_records = _macb_records_for_attribute(
            record, attribute, attr_type, mft_file_path, context
        )
        timeline_records.extend(macb_records)

    return timeline_records


def format_standard_record(
    record: dict, filepath: str, tags: Optional[List[str]] = None
) -> dict:
    base_tags = build_tags(tags)

    attributes = {}
    for attribute in record.get("attributes"):
        attr_type = attribute.get("header").get("type_code")
        attributes.setdefault(attr_type, []).append(attribute)
    record["attributes"] = attributes

    record["path"] = filepath

    for attr_type in ("DATA", "BITMAP"):
        for attribute in attributes.get(attr_type, []):
            header = attribute.get("header", {}).get("residential_header", {})
            for field in ("vnc_first", "vnc_last"):
                vnc = header.get(field)
                if vnc:
                    header[field] = hex(vnc)

    record["tags"] = base_tags

    return record


def process_standard_by_chunk(
    records: List[Union[str, Exception]],
    rows: List[Union[bytes, Exception]],
    tags: TagsInput = None,
    diagnostics: Optional[List[dict]] = None,
    record_offset: int = 0,
    *,
    mft_file_path: str = "",
) -> List[dict]:
    return list(
        _iter_chunk(
            records,
            rows,
            mft_file_path,
            False,
            tags,
            record_offset,
            diagnostics=diagnostics,
        )
    )


def process_timeline_by_chunk(
    records: List[Union[str, Exception]],
    rows: List[Union[bytes, Exception]],
    mft_file_path: str,
    tags: TagsInput = None,
    diagnostics: Optional[List[dict]] = None,
    record_offset: int = 0,
) -> List[dict]:
    return list(
        _iter_chunk(
            records,
            rows,
            mft_file_path,
            True,
            tags,
            record_offset,
            diagnostics=diagnostics,
        )
    )


def _iter_chunk(
    records,
    rows,
    mft_file_path,
    timeline_mode,
    tags,
    record_offset,
    csv_columns=None,
    *,
    diagnostics,
):
    if len(records) != len(rows):
        raise RuntimeError("MFT JSON and CSV chunk lengths do not match")
    parsed_tags = parse_tags(tags)
    display_path, path_bytes_hex = _display_filesystem_path(mft_file_path)
    # The reader preserves failed slots as exceptions. Never filter either stream
    # independently: the paired item must be discarded from both streams.
    for index, (raw_record, row) in enumerate(zip(records, rows), record_offset):
        record_number = None
        native_diagnostics = []
        if isinstance(raw_record, NativeRecord):
            native_diagnostics.extend(raw_record.diagnostics)
            raw_record = raw_record.value
        if isinstance(row, NativeRecord):
            native_diagnostics.extend(row.diagnostics)
            row = row.value
        if isinstance(raw_record, Exception):
            _record_pair_error(diagnostics, index, record_number, "parse", raw_record)
            continue
        try:
            record = msgspec.json.decode(raw_record)
            record_number = record.get("header", {}).get("record_number")
        except Exception as error:
            if isinstance(row, Exception):
                _record_pair_error(diagnostics, index, record_number, "parse", row)
            else:
                _record_pair_error(diagnostics, index, record_number, "json", error)
            continue
        for stage, error in native_diagnostics:
            _record_pair_error(diagnostics, index, record_number, stage, error)
        # Decode JSON first so a CSV failure retains the known record number.
        # Raising a native error here would retain this chunk in its traceback.
        if isinstance(row, Exception):
            _record_pair_error(diagnostics, index, record_number, "parse", row)
            continue
        try:
            stage = "csv"
            filename = filename_from_csv_blob(row, record_number, csv_columns)
            stage = "normalize"
            if timeline_mode:
                # Build all MACB records before publishing any from this record.
                converted = format_timeline_records(
                    record, filename, display_path, parsed_tags
                )
                if path_bytes_hex is not None:
                    for timeline_record in converted:
                        timeline_record["windows"]["mft"]["source"] = {
                            "file_path_bytes_hex": path_bytes_hex
                        }
            else:
                standard = format_standard_record(record, filename, parsed_tags)
                # The resolved evidence file distinguishes identical entries
                # in different snapshots. "path" belongs to the NTFS entry.
                if display_path:
                    source = {"path": display_path}
                    if path_bytes_hex is not None:
                        source["path_bytes_hex"] = path_bytes_hex
                    standard["log"] = {"file": source}
                converted = [standard]
        except Exception as error:
            _record_pair_error(diagnostics, index, record_number, stage, error)
            continue
        yield from converted


def _record_pair_error(diagnostics, index, record_number, stage, error):
    if isinstance(error, msgspec.DecodeError):
        error = f"JSONDecodeError: {error}"
    diagnostic = {
        "record_index": index,
        "record_number": record_number,
        "stage": stage,
        "error": (
            error if isinstance(error, str) else f"{type(error).__name__}: {error}"
        ),
    }
    if diagnostics is not None:
        diagnostics.append(diagnostic)
    else:
        logger.warning(
            "Could not fully extract MFT record at iterator index %d (%s): %s",
            index,
            stage,
            diagnostic["error"],
        )


def _mp_worker(args, *, collect=None):
    diagnostics = []
    records = _iter_chunk(*args, diagnostics=diagnostics)
    return (list(records) if collect is None else collect(records)), diagnostics


class Mft2es(SafeMultiprocessingMixin):
    def __init__(self, input_path: Path) -> None:
        self.path = Path(input_path).resolve()
        self._display_path, _ = _display_filesystem_path(str(self.path))
        self.diagnostics = []
        self._file_handle_json = None
        self._file_handle_csv = None
        self.parser = None
        self.csvparser = None
        self._json_reader = None
        self._csv_reader = None
        try:
            self._file_handle_json = self.path.open(mode="rb")
            self._file_handle_csv = self.path.open(mode="rb")
            self._json_reader = MftRecordReader(
                self._file_handle_json, inspect_attributes=True
            )
            self._csv_reader = MftRecordReader(
                self._file_handle_csv, detect_path_cycles=True
            )
            self.parser = PyMftParser(self._json_reader)
            self.csvparser = PyMftParser(self._csv_reader)
        except BaseException:
            # Release the first parser even if the exception retains this frame.
            self.parser = None
            self.csvparser = None
            self.close()
            raise

    def close(self):
        if self._file_handle_json is not None:
            self._file_handle_json.close()
        if self._file_handle_csv is not None:
            self._file_handle_csv.close()

    def _collect_diagnostics(self, diagnostics):
        for diagnostic in diagnostics:
            diagnostic = {"source_file": self._display_path, **diagnostic}
            self.diagnostics.append(diagnostic)
            logger.warning(
                "Could not fully extract MFT record from %s at iterator index %d (%s): %s",
                self._display_path,
                diagnostic["record_index"],
                diagnostic["stage"],
                diagnostic["error"],
            )

    def _stream_chunk(self, task):
        diagnostics = []
        try:
            yield from _iter_chunk(*task, diagnostics=diagnostics)
        finally:
            self._collect_diagnostics(diagnostics)

    def _record_tasks(self, chunk_size, timeline_mode, tags):
        # mft emits the CSV header once. Carry its column positions to every
        # chunk so a worker can interpret headerless rows independently.
        columns = None
        pairs = zip_longest(
            generate_chunks(
                chunk_size,
                native_records(
                    self.parser.entries_json(), getattr(self, "_json_reader", None)
                ),
            ),
            generate_chunks(
                chunk_size,
                native_records(
                    self.csvparser.entries_csv(), getattr(self, "_csv_reader", None)
                ),
            ),
        )
        for chunk_index, (json_chunk, csv_chunk) in enumerate(pairs):
            if json_chunk is None or csv_chunk is None:
                raise RuntimeError("MFT JSON and CSV record counts do not match")
            if columns is None:
                columns = _csv_columns(csv_chunk)
            yield (
                json_chunk,
                csv_chunk,
                str(self.path),
                timeline_mode,
                tags,
                chunk_index * chunk_size,
                columns,
            )

    def gen_timeline_records(
        self,
        multiprocess: bool,
        chunk_size: int,
        timeline_mode: bool = True,
        tags: TagsInput = None,
        *,
        stream: bool = False,
        worker_collect=None,
    ) -> Generator:
        """Yield lists unless a local writer requests lazy chunks.

        Consume each lazy chunk before advancing to keep expanded timeline events
        bounded to a single FILE record. Workers can collect directly into bytes.
        """
        validate_chunk_size(chunk_size)
        self.diagnostics = []
        tasks = self._record_tasks(chunk_size, timeline_mode, tags)
        if multiprocess:
            worker = _mp_worker
            if worker_collect is not None:
                worker = partial(_mp_worker, collect=worker_collect)
            with self.process_results(worker, tasks) as results:
                for records, diagnostics in results:
                    self._collect_diagnostics(diagnostics)
                    yield records
        else:
            for task in tasks:
                records = self._stream_chunk(task)
                yield records if stream else list(records)
        self._add_truncated_tail_diagnostic()

    def _add_truncated_tail_diagnostic(self):
        reader = getattr(self, "_json_reader", None)
        if reader is None or not reader._record_size:
            return
        size = os.fstat(reader._stream.fileno()).st_size
        remainder = size % reader._record_size
        if not remainder:
            return
        offset = size - remainder
        diagnostic = {
            "source_file": self._display_path,
            "record_index": offset // reader._record_size,
            "record_number": None,
            "stage": "parse",
            "error": (
                f"truncated MFT tail at byte offset {offset}: {remainder} bytes "
                f"remain; record size is {reader._record_size} bytes"
            ),
        }
        self.diagnostics.append(diagnostic)
        logger.warning(
            "Could not fully extract MFT record from %s at iterator index %d (%s): %s",
            self._display_path,
            diagnostic["record_index"],
            diagnostic["stage"],
            diagnostic["error"],
        )
