# coding: utf-8
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import List, Optional, Union

from .JsonOutput import check_output_path, output_suffix
from .SingleFileOutput import export_records

from mft2es.models.Mft2es import Mft2es, PartialExtractionError, validate_chunk_size


class Mft2jsonPresenter(object):

    def __init__(
        self,
        input_path: str,
        output_path: str,
        is_quiet: bool = False,
        multiprocess: bool = False,
        chunk_size: int = 500,
        timeline_mode: bool = True,
        tags: Optional[Union[str, List[str]]] = None,
        output_format: str = "json",
    ):
        validate_chunk_size(chunk_size)
        suffix = output_suffix(output_format)
        self.output_format = output_format
        self.input_path = Path(input_path).resolve()
        self.output_path: Path = (
            Path(output_path) if output_path else self.input_path.with_suffix(suffix)
        )
        self.is_quiet = is_quiet
        self.multiprocess = multiprocess
        self.chunk_size = chunk_size
        self.timeline_mode = timeline_mode
        self.tags = tags

    def export_json(self) -> None:
        export_records(
            self.output_path,
            self.output_format,
            self._chunks(),
            partial(check_output_path, self.output_path, [self.input_path]),
            self.is_quiet,
        )

    def _chunks(self):
        with closing(Mft2es(self.input_path)) as parser:
            yield from parser.gen_timeline_records(
                multiprocess=self.multiprocess,
                chunk_size=self.chunk_size,
                timeline_mode=self.timeline_mode,
                tags=self.tags,
                stream=not self.multiprocess,
            )
            if parser.diagnostics:
                raise PartialExtractionError(parser.diagnostics)
