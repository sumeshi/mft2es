# coding: utf-8
from pathlib import Path
import sys

from mft2es.models.MultiprocessingUtils import cli_workers, multiprocessing_message
from mft2es.views.BaseView import BaseView
from mft2es.presenters.Mft2jsonPresenter import Mft2jsonPresenter


class Mft2jsonView(BaseView):

    def __init__(self):
        super().__init__()
        self.define_options()
        self.args = self._parse_worker_args()

    def define_options(self):
        self.parser.description = (
            "Automatically use up to 4 workers for timeline exports of at least 8 MiB of input"
            " at the default chunk size (500). Use -j 1 for serial output."
        )
        self._define_json_options()
        self.parser.add_argument(
            "mft_file", type=str, help="Input MFT file."
        )

    def run(self):
        mft_path = Path(self.args.mft_file)
        if not mft_path.exists():
            print(f"Error: input path does not exist: {mft_path}", file=sys.stderr)
            raise SystemExit(1)
        if not mft_path.is_file():
            print(f"Error: input path is not a regular file: {mft_path}", file=sys.stderr)
            raise SystemExit(1)

        try:
            self.log(f"Converting {self.args.mft_file}.", self.args.quiet)

            large_export = (
                self.args.workers is None
                and not self.args.multiprocess
                and self.args.timeline
                and self.args.size == self.parser.get_default("size")
                and mft_path.stat().st_size >= 8 * 1024 * 1024
            )
            workers = cli_workers(
                self.args.workers, self.args.multiprocess, auto=large_export
            )
            if workers > 1:
                self.log(multiprocessing_message(workers), self.args.quiet)

            if self.args.timeline:
                self.log("Timeline analysis mode enabled", self.args.quiet)

            Mft2jsonPresenter(
                input_path=self.args.mft_file,
                output_path=self.args.output_file,
                is_quiet=self.args.quiet,
                workers=workers,
                chunk_size=self.args.size,
                timeline_mode=self.args.timeline,
                tags=self.args.tags,
                output_format=self.args.format,
            ).export_json()
        except Exception as error:
            print(f"Error: {error}", file=sys.stderr)
            raise SystemExit(1) from None

        self.log("Conversion completed successfully.", self.args.quiet)


def entry_point():
    BaseView.run_entry_point(Mft2jsonView)


if __name__ == "__main__":
    entry_point()
