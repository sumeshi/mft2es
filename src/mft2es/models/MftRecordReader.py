"""Guard native reads and retain errors hidden by native serialization."""

from dataclasses import dataclass
from contextlib import ExitStack, nullcontext
import io
import re
import struct
import warnings

from mft import PyMftParser

# Attribute types recognized by mft-rs 0.11.0. Unknown headers remain native errors.
_ATTRIBUTE_TYPES = frozenset(range(0x10, 0x110, 0x10))
_MAX_RECORD_SIZE = 64 * 1024
_NATIVE_READ_WINDOW = 64 * 1024
_EXTENSION_WARNING = "WARN  [mft::mft] Failed to read extension record "


class _InvalidRecord(OSError):
    """A rejected physical record, distinct from a failed file read."""


@dataclass(frozen=True)
class NativeRecord:
    """A serialized native result with diagnostics safe for worker transfer."""

    value: object
    diagnostics: tuple


class MftRecordReader:
    """Read the original bytes, checking only complete, aligned native reads."""

    def __init__(self, stream, *, inspect_attributes=False, detect_path_cycles=False):
        self._stream = stream
        self._inspect_attributes = inspect_attributes
        self._detect_path_cycles = detect_path_cycles
        self._seen_records = None
        self._warning_stack = ExitStack()
        self._captured = None
        self.diagnostics = []
        position = stream.tell()
        try:
            stream.seek(0)
            self._record_size = self._read_stride(stream)
        finally:
            stream.seek(position)

    @staticmethod
    def _read_stride(stream):
        # Both native iterators derive their stride from this header. An
        # incorrect stride can skip the same records in both streams, so their
        # counts would still match. A short header fails in the native opener.
        header = stream.read(32)
        if len(header) < 32:
            return 0
        used, size = struct.unpack_from("<II", header, 24)
        usa_count = struct.unpack_from("<H", header, 6)[0]
        if (
            not 512 <= size <= _MAX_RECORD_SIZE
            or size & (size - 1)
            or size != (usa_count - 1) * 512
        ):
            raise ValueError(
                f"Invalid first MFT record size {size} bytes for USA count {usa_count}"
            )

        # A damaged size and USA count can agree with one another. Look for a
        # complete second record on a smaller power-of-two boundary, excluding
        # resident data in the first record. Never infer a stride from a magic
        # string or a partial record at the end of a file.
        candidate = size // 2
        if candidate < max(used, 512):
            return size
        first = header + stream.read(size - len(header))
        while candidate >= max(used, 512):
            nested = first[candidate : 2 * candidate]
            if MftRecordReader._is_file_record(nested, candidate):
                # Slack may contain an older record. Prefer the declared
                # stride if another complete record confirms it.
                if MftRecordReader._is_file_record(stream.read(size), size):
                    return size
                raise ValueError(
                    f"Invalid first MFT record size {size} bytes: "
                    f"conflicting FILE record at byte offset {candidate}"
                )
            candidate //= 2
        return size

    @staticmethod
    def _is_file_record(data, size):
        if len(data) != size or data[:4] != b"FILE":
            return False
        offset, count = struct.unpack_from("<HH", data, 4)
        attributes, _, used, allocated = struct.unpack_from("<HHII", data, 20)
        if (
            allocated != size
            or count != size // 512 + 1
            or offset < 42
            or offset + count * 2 > attributes
            or not attributes + 4 <= used <= size
        ):
            return False
        marker = data[offset : offset + 2]
        return all(data[end - 2 : end] == marker for end in range(512, size + 1, 512))

    @property
    def name(self):
        return self._stream.name

    def next_record(self, entries):
        """Own warning filters only for the native call that reads extensions."""
        self.diagnostics = []
        self._seen_records = set() if self._detect_path_cycles else None
        self._captured = None
        try:
            with self._warning_stack:
                return next(entries)
        finally:
            self._seen_records = None
            for item in self._captured or ():
                text = str(item.message)
                if text.startswith(_EXTENSION_WARNING):
                    diagnostic = ("attributes", text)
                    if diagnostic not in self.diagnostics:
                        self.diagnostics.append(diagnostic)
                else:
                    warnings.showwarning(
                        item.message, item.category, item.filename, item.lineno
                    )

    def read(self, size=-1):
        position = self._stream.tell()
        stride = self._record_size
        if not stride or size <= 0:
            return self._stream.read(size)

        # mft 0.11 fetches up to 64 KiB, even when opening just the header.
        # Never let the binding cache a later record before its checks run.
        # Leave the rest of entry 0 for the first next(), so even a damaged
        # first attribute can be reported without losing subsequent entries.
        if position == 0 and size == _NATIVE_READ_WINDOW:
            return self._stream.read(48)
        record_number, offset = divmod(position, stride)
        if size < stride - offset:
            return self._stream.read(size)
        if offset:
            self._stream.seek(position - offset)
        data = self._stream.read(stride)
        if len(data) == stride:
            try:
                filter_inspector_warnings = self._check_record(data, record_number)
                if data[:4] in (b"FILE", b"BAAD"):
                    if self._inspect_attributes:
                        self.diagnostics.extend(
                            self._attribute_errors(data, filter_inspector_warnings)
                        )
                    if self._seen_records is not None:
                        # Only CSV follows extension references. Start recording
                        # inside the read callback before native resolution.
                        if filter_inspector_warnings and self._captured is None:
                            self._captured = self._warning_stack.enter_context(
                                warnings.catch_warnings(record=True)
                            )
                            warnings.filterwarnings(
                                "always", re.escape(_EXTENSION_WARNING), UserWarning
                            )
                        self._check_path(data, record_number)
            except OSError:
                self._stream.seek(position)
                raise
        return data[offset:]

    def seek(self, offset, whence=io.SEEK_SET):
        return self._stream.seek(offset, whence)

    def tell(self):
        return self._stream.tell()

    def _check_path(self, data, record_number):
        # The native resolver now cuts cycles itself. Signal partial results
        # without replacing its path. Extension lookups can legitimately
        # reread a record, so verify that the parent links really loop.
        base = int.from_bytes(data[32:38], "little")
        if record_number in self._seen_records or (base and base == record_number):
            cycle = self._find_parent_cycle(data, record_number)
            if cycle is not None:
                self.diagnostics.append(
                    ("path", f"MFT parent reference cycle at record {cycle}")
                )
                self._seen_records = None
                return
        self._seen_records.add(record_number)

    def _find_parent_cycle(self, data, record_number):
        position = self._stream.tell()
        try:
            self._stream.seek(0, io.SEEK_END)
            entry_count = self._stream.tell() // self._record_size
            seen = set()
            while 0 <= record_number < entry_count:
                seen.add(record_number)
                if len(data) != self._record_size or data[:4] not in (b"FILE", b"BAAD"):
                    return None
                try:
                    filter_inspector_warnings = self._check_record(data, record_number)
                    entry = self._isolated_entry(data, filter_inspector_warnings)
                    names = [
                        attribute.attribute_content
                        for attribute in entry.attributes()
                        if attribute.type_code == 0x30
                    ]
                except (OSError, RuntimeError):
                    # The JSON inspector reports unreadable records/attributes.
                    return None
                best_name = next(
                    (
                        name
                        for name in names
                        if name.namespace in ("Win32", "Win32AndDos")
                    ),
                    names[0] if names else None,
                )
                if best_name is not None:
                    parent = best_name.parent_entry_id
                    # The native resolver treats these as root/orphan termini.
                    if parent in (0, 5, record_number):
                        return None
                else:
                    parent = entry.base_entry_id
                    if parent == 0:
                        return None
                record_number = parent
                if record_number in seen:
                    return record_number
                if not 0 <= record_number < entry_count:
                    return None
                self._stream.seek(record_number * self._record_size)
                data = self._stream.read(self._record_size)
        finally:
            self._stream.seek(position)
        return None

    @staticmethod
    def _check_record(data, record_number):
        """Validate lengths and flag records needing isolated warning filters."""
        if data[:4] not in (b"FILE", b"BAAD") or len(data) < 24:
            return True
        filter_inspector_warnings = False
        fixed = data
        if data[:4] == b"FILE":
            usa_offset, usa_size = struct.unpack_from("<HH", data, 4)
            # Reject unsafe slices before either the isolated parser or the
            # main stream reads them. A mismatched marker is still readable.
            if (
                usa_size < 2
                or usa_offset + usa_size * 2 > len(data)
                or (usa_size - 1) * 512 != len(data)
            ):
                raise _InvalidRecord(
                    f"MFT record {record_number} has invalid USA bounds "
                    f"(offset {usa_offset}, count {usa_size}, size {len(data)})"
                )
            fixed = bytearray(data)
            update_sequence = data[usa_offset : usa_offset + 2]
            # The isolated parser normalizes bytes 28:32. An unusual USA marker
            # overlapping that field can change even if the original fixups match.
            filter_inspector_warnings = usa_offset < 32 and usa_offset + 2 > 28
            replacements = data[usa_offset + 2 : usa_offset + usa_size * 2]
            for sector in range(usa_size - 1):
                end = (sector + 1) * 512
                if data[end - 2 : end] != update_sequence:
                    filter_inspector_warnings = True
                fixed[end - 2 : end] = replacements[sector * 2 : sector * 2 + 2]

        offset = struct.unpack_from("<H", fixed, 20)[0]
        while offset + 8 <= len(fixed):
            attribute_type, length = struct.unpack_from("<II", fixed, offset)
            if attribute_type not in _ATTRIBUTE_TYPES:
                # This includes the normal 0xFFFFFFFF end marker.
                return filter_inspector_warnings
            if length == 0:
                raise _InvalidRecord(
                    f"MFT record {record_number} has zero attribute RecordLength "
                    f"at record offset {offset}"
                )
            if attribute_type == 0x20:
                # The isolated record has no extension records of its own.
                filter_inspector_warnings = True
            if (
                attribute_type == 0x20
                and offset + 24 <= len(fixed)
                and fixed[offset + 8] == 0
            ):
                # mft 0.11 reads the resident value at its declared offset,
                # including padding between the optional name and the data.
                content_size, content_offset = struct.unpack_from(
                    "<IH", fixed, offset + 16
                )
                entry = offset + content_offset
                content_end = entry + content_size
                if content_end > min(offset + length, len(fixed)):
                    raise _InvalidRecord(
                        f"MFT record {record_number} has truncated AttributeList "
                        f"content at record offset {offset}"
                    )
                while entry + 26 <= content_end:
                    entry_length = struct.unpack_from("<H", fixed, entry + 4)[0]
                    if entry_length == 0:
                        raise _InvalidRecord(
                            f"MFT record {record_number} has zero AttributeList "
                            f"entry RecordLength at record offset {entry}"
                        )
                    entry += entry_length
            offset += length
        return filter_inspector_warnings

    @staticmethod
    def _isolated_entry(data, filter_inspector_warnings=True):
        # The public object API exposes errors that entries_json() discards.
        # Give it just one record: parent references cannot recurse into other
        # records. Its stride is taken from this copy's header, so normalize it
        # when a later record's own size field is damaged. Source bytes and the
        # original JSON serialization stay unchanged.
        isolated = bytearray(data)
        struct.pack_into("<I", isolated, 28, len(isolated))
        with warnings.catch_warnings() if filter_inspector_warnings else nullcontext():
            # The original native stream emits this warning with the actual
            # physical entry ID. Avoid a duplicate naming the isolated entry 0.
            if filter_inspector_warnings:
                warnings.filterwarnings(
                    "ignore",
                    message=r"WARN  \[mft::entry\].*fixup bytes are not equal",
                    category=UserWarning,
                )
                warnings.filterwarnings(
                    "ignore",
                    message=r"WARN  \[mft::mft\] Failed to read extension record .* of entry 0:",
                    category=UserWarning,
                )
            parser = PyMftParser(io.BytesIO(isolated))
            entries = parser.entries()
            entry = next(entries)
        return entry

    @staticmethod
    def _attribute_errors(data, filter_inspector_warnings=True):
        entry = MftRecordReader._isolated_entry(data, filter_inspector_warnings)
        errors = []
        attributes = entry.attributes()
        while True:
            try:
                attribute = next(attributes)
                # Since 0.8, headers and their contents are parsed separately.
                # JSON serialization omits attributes with unreadable content.
                _ = attribute.attribute_content
            except StopIteration:
                return errors
            except (OSError, RuntimeError) as error:
                errors.append(("attributes", f"{type(error).__name__}: {error}"))


def native_records(entries, reader=None):
    """Remove callback frames on the owning thread before worker submission."""
    entries = iter(entries)
    while True:
        try:
            record = next(entries) if reader is None else reader.next_record(entries)
        except StopIteration:
            return
        except (_InvalidRecord, RuntimeError) as error:
            # The native iterator advances past the failing slot before
            # raising. Keep that slot so JSON and CSV cannot drift apart.
            record = OSError(str(error)) if isinstance(error, _InvalidRecord) else error
        if isinstance(record, Exception):
            # Do not retain callback frames or pass them to worker processes.
            record.__traceback__ = None
            record.__context__ = None
            record.__cause__ = None
        if reader is not None and reader.diagnostics:
            yield NativeRecord(record, tuple(reader.diagnostics))
        else:
            yield record
