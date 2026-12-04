"""Tests that every place reporting the package version reports the same one."""

import json
import re
from pathlib import Path

from amiberry_mcp import __version__

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
SERVER_JSON = ROOT / "server.json"
README = ROOT / "README.md"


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

    def test_server_json_matches_package_version(self):
        server = json.loads(SERVER_JSON.read_text(encoding="utf-8"))

        assert server["version"] == __version__
        assert [p["version"] for p in server["packages"]] == [__version__]

    def test_readme_carries_the_registry_ownership_marker(self):
        # The MCP Registry checks the PyPI description (this README) for
        # "mcp-name: <server name>" before it accepts a publish.
        server = json.loads(SERVER_JSON.read_text(encoding="utf-8"))

        assert f"<!-- mcp-name: {server['name']} -->" in README.read_text(
            encoding="utf-8"
        )
