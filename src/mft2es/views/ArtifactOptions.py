"""Artifact capabilities used by the common CLI."""

from argparse import BooleanOptionalAction


class ArtifactOptions:
    supports_multiprocessing = True

    def _define_artifact_options(self):
        self.parser.add_argument(
            "--timeline",
            action=BooleanOptionalAction,
            default=True,
            help="Use timeline records (default); --no-timeline selects Standard records.",
        )
