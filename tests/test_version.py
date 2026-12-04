"""Tests that every place reporting the package version reports the same one."""

import re
from pathlib import Path

from amiberry_mcp import __version__

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


class TestVersion:
    def test_pyproject_matches_package_version(self):
        match = re.search(
            r'^version = "([^"]+)"$',
            PYPROJECT.read_text(encoding="utf-8"),
            re.MULTILINE,
        )

        assert match is not None
        assert match.group(1) == __version__

    def test_mcp_server_reports_package_version(self):
        from amiberry_mcp.server import app

        assert app.version == __version__
