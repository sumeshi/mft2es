# coding: utf-8
from typing import List, Optional
from itertools import chain
from pathlib import Path

from mft2es.__about__ import __version__
from mft2es.models.Mft2es import Mft2es, PartialExtractionError, validate_chunk_size
from . import presenters as presenters

__all__ = ["__version__", "mft2es", "mft2json", "PartialExtractionError"]


def __getattr__(name: str):
    """Load the Elasticsearch client only for indexing or explicit access."""
    if name == "Mft2esPresenter":
        from .presenters.Mft2esPresenter import Mft2esPresenter

        globals()[name] = Mft2esPresenter
        return Mft2esPresenter
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | {"Mft2esPresenter"})


def mft2es(
    input_path: str,
    host: str = "localhost",
    port: int = 9200,
    index: str = "mft2es",
    scheme: str = "http",
    pipeline: str = "",
    login: str = "",
    pwd: str = "",
    multiprocess: bool = False,
    chunk_size: int = 500,
    timeline_mode: bool = True,
    additional_tags: Optional[List[str]] = None,
    verify_certs: bool = True,
    ca_certs: str | None = None,
) -> None:
    """Import Windows MFT records into Elasticsearch.
    Args:
        input_path (str):
            Windows MFT files to import into Elasticsearch.

        host (str, optional):
            Elasticsearch host address. Defaults to "localhost".

        port (int, optional):
            Elasticsearch port. Defaults to 9200.

        index (str, optional):
            Name of the index to create. Defaults to "mft2es".

        scheme (str, optional):
            Connection scheme. Defaults to "http".

        pipeline (str, optional):
            Elasticsearch ingest pipeline. Defaults to "".

        login (str, optional):
            Elasticsearch username.

        pwd (str, optional):
            Password for Elasticsearch authentication.

        multiprocess (bool, optional):
            Enable multiprocessing.

        chunk_size (int, optional):
            Number of records to process in each chunk.

        timeline_mode (bool, optional):
            Enable timeline analysis mode (default: True). This creates specialized records
            for Standard Information and FileName attributes.

        additional_tags (Optional[List[str]], optional):
            Tags to add to each record.

        verify_certs (bool, optional):
            Verify TLS certificates when connecting to Elasticsearch.

        ca_certs (str, optional):
            Path to a CA certificate bundle for TLS verification.
    """

    from . import Mft2esPresenter

    Mft2esPresenter(
        input_path=Path(input_path),
        host=host,
        port=int(port),
        index=index,
        scheme=scheme,
        pipeline=pipeline,
        login=login,
        pwd=pwd,
        is_quiet=True,
        multiprocess=multiprocess,
        chunk_size=chunk_size,
        timeline_mode=timeline_mode,
        tags=additional_tags,
        verify_certs=verify_certs,
        ca_certs=ca_certs,
    ).bulk_import()


def mft2json(
    filepath: str,
    multiprocess: bool = False,
    chunk_size: int = 500,
    timeline_mode: bool = True,
    additional_tags: Optional[List[str]] = None,
) -> List[dict]:
    """Convert a Windows MFT file to a list of dictionaries.

    Args:
        filepath (str): Input MFT file.
        multiprocess (bool): Flag to run multiprocessing.
        chunk_size (int): Number of records to process in each chunk.
        timeline_mode (bool): Enable timeline analysis mode (default: True).
        additional_tags (Optional[List[str]], optional):
            Tags to add to each record.

    Note:
        Since the content of the file is loaded into memory at once,
        it requires the same amount of memory as the file to be loaded.
    """
    validate_chunk_size(chunk_size)
    mft = Mft2es(Path(filepath).resolve())
    try:
        records: List[dict] = list(
            chain.from_iterable(
                mft.gen_timeline_records(
                    multiprocess=multiprocess,
                    chunk_size=chunk_size,
                    timeline_mode=timeline_mode,
                    tags=additional_tags,
                )
            )
        )
    finally:
        mft.close()
    if mft.diagnostics:
        raise PartialExtractionError(mft.diagnostics, records)
    return records
