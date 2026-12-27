"""Check package exports in a fresh process, before pytest imports the ES client."""

from pathlib import Path
import runpy
import subprocess
import sys


def test_json_api_and_cli_defer_elasticsearch_until_presenter_access(tmp_path):
    fixture = Path(__file__).resolve().parents[1] / ".github/artifact_fixture.py"
    source = runpy.run_path(str(fixture))["create_artifact"](tmp_path)
    output = tmp_path / "records.json"
    probe = """
import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import mft2es as api
from mft2es.views.Mft2jsonView import entry_point

assert "Mft2esPresenter" in dir(api)
assert not hasattr(api, "MissingPresenter")
records = api.mft2json(sys.argv[1])
entry_point()
assert records and json.loads(Path(sys.argv[3]).read_bytes()) == records
assert "elasticsearch" not in sys.modules and "elastic_transport" not in sys.modules

# Block the real client even if the package-level override stops working.
with patch.dict(sys.modules, elasticsearch=None):
    api.Mft2esPresenter = Mock()
    api.mft2es(sys.argv[1])
    api.Mft2esPresenter.return_value.bulk_import.assert_called_once_with()
    del api.Mft2esPresenter
assert "elasticsearch" not in sys.modules

from mft2es import *
assert "Mft2esPresenter" not in globals()
from mft2es import Mft2esPresenter
from mft2es.presenters.Mft2esPresenter import Mft2esPresenter as original
assert api.Mft2esPresenter is Mft2esPresenter is original
assert "elasticsearch" in sys.modules
"""
    subprocess.run(
        [sys.executable, "-c", probe, str(source), "-o", str(output), "-q"],
        check=True,
        timeout=30,
    )
