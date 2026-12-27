"""MFT-specific Elasticsearch source conversions; input and IDs stay intact."""

from copy import deepcopy
from itertools import chain


def _attributes(record):
    if "windows" in record:
        return (record["windows"]["mft"]["attribute"],)
    return chain.from_iterable(record.get("attributes", {}).values())


def _needs_conversion(record):
    for attribute in record.get("attributes", {}).get("DATA", ()):
        if isinstance(attribute.get("data"), str):
            return True
    for attribute in _attributes(record):
        header = attribute.get("header", {}).get("residential_header", {})
        if isinstance(header.get("vnc_first"), int) or isinstance(
            header.get("vnc_last"), int
        ):
            return True
    return False


class ElasticsearchAdapter:
    def __init__(self, client):
        self.es = client

    def prepare_records(self, records, index_name):
        return records

    def prepare_source(self, record):
        if not _needs_conversion(record):
            # Bulk serialization does not mutate its source. Most Timeline
            # events need no conversion, so avoid copying their whole tree.
            return record

        source = deepcopy(record)
        for attribute in source.get("attributes", {}).get("DATA", []):
            if isinstance(attribute.get("data"), str):
                # Resident and non-resident DATA must share one object mapping.
                attribute["data"] = {"resident_data": attribute["data"]}
        # Unsigned VCNs, including sentinels, can exceed signed long range.
        for attribute in _attributes(source):
            header = attribute.get("header", {}).get("residential_header", {})
            for field in ("vnc_first", "vnc_last"):
                if isinstance(header.get(field), int):
                    header[field] = hex(header[field])
        return source
