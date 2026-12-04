#!/usr/bin/env python3
"""Smoke-test an installed amiberry-mcp-server package.

Run it with the interpreter of the environment that holds the install:

    python scripts/smoke_wheel.py [--require-http] [--require-installed]

It checks, without Amiberry being installed:

1. the package imports and ``__version__`` matches the installed distribution;
2. the ``amiberry-mcp-server`` console script speaks MCP over stdio: it answers
   ``initialize`` with the package version, lists more than 100 tools, and exits
   when its stdin closes;
3. if the ``http`` extra is installed, ``GET /`` on the HTTP API reports the
   package version (skipped without ``--require-http`` when FastAPI is absent).

Every wait has a timeout. The script uses only the standard library, so it runs
the same on Linux, macOS and Windows.
"""

from __future__ import annotations

import argparse
import json
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from importlib import metadata
from pathlib import Path

PROTOCOL_VERSION = "2025-06-18"
MIN_TOOLS = 100
REPLY_TIMEOUT = 60
EXIT_TIMEOUT = 20


class SmokeError(Exception):
    """A smoke check failed."""


def find_console_script(name: str) -> str:
    """Locate a console script next to the running interpreter, else on PATH."""
    scripts_dir = Path(sys.executable).parent
    for candidate in (name, f"{name}.exe"):
        path = scripts_dir / candidate
        if path.is_file():
            return str(path)
    found = shutil.which(name)
    if found is None:
        raise SmokeError(f"console script {name!r} not found")
    return found


class StdioClient:
    """Minimal newline-delimited JSON-RPC client for an MCP stdio server."""

    def __init__(self, command: list[str]) -> None:
        self._stderr = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
        )
        self._lines: queue.Queue[bytes] = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put(b"")  # EOF marker

    def send(self, message: dict) -> None:
        assert self.proc.stdin is not None
        data = json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def request(self, request_id: int, method: str, params: dict | None = None):
        """Send a request and return its ``result``, skipping notifications."""
        message: dict = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        while True:
            try:
                line = self._lines.get(timeout=REPLY_TIMEOUT)
            except queue.Empty:
                raise SmokeError(
                    f"no reply to {method} within {REPLY_TIMEOUT}s"
                ) from None
            if line == b"":
                raise SmokeError(f"server closed stdout before replying to {method}")
            reply = json.loads(line)
            if reply.get("id") != request_id:
                continue
            if "error" in reply:
                raise SmokeError(f"{method} returned an error: {reply['error']}")
            return reply["result"]

    def stderr_text(self) -> str:
        self._stderr.seek(0)
        return self._stderr.read().decode("utf-8", errors="replace")

    def close(self) -> int:
        """Close stdin and wait for the server to exit; kill it on timeout."""
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            code = self.proc.wait(timeout=EXIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise SmokeError(
                f"server still running {EXIT_TIMEOUT}s after stdin closed"
            ) from None
        if code != 0:
            raise SmokeError(f"server exited with code {code} after stdin closed")
        return code


def check_import(require_installed: bool) -> str:
    import amiberry_mcp

    dist_version = metadata.version("amiberry-mcp-server")
    if amiberry_mcp.__version__ != dist_version:
        raise SmokeError(
            f"__version__ {amiberry_mcp.__version__!r} != "
            f"installed distribution {dist_version!r}"
        )
    location = Path(amiberry_mcp.__file__).resolve()
    if require_installed and "site-packages" not in location.parts:
        raise SmokeError(f"amiberry_mcp was imported from {location}, not an install")
    print(f"ok  import amiberry_mcp {amiberry_mcp.__version__} from {location}")
    return dist_version


def check_mcp_server(version: str) -> None:
    command = [find_console_script("amiberry-mcp-server")]
    client = StdioClient(command)
    try:
        init = client.request(
            1,
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "smoke_wheel", "version": "0"},
            },
        )
        server_version = init.get("serverInfo", {}).get("version")
        if server_version != version:
            raise SmokeError(f"serverInfo.version {server_version!r} != {version!r}")
        print(f"ok  initialize: {init['serverInfo']}")

        client.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        tools: list[dict] = []
        cursor = None
        for page in range(1, 100):
            params = {"cursor": cursor} if cursor else None
            result = client.request(1 + page, "tools/list", params)
            tools.extend(result["tools"])
            cursor = result.get("nextCursor")
            if not cursor:
                break
        if len(tools) <= MIN_TOOLS:
            raise SmokeError(f"only {len(tools)} tools listed, expected > {MIN_TOOLS}")
        print(f"ok  tools/list: {len(tools)} tools")

        code = client.close()
        print(f"ok  server exited with code {code} after stdin closed")
    except SmokeError:
        if client.proc.poll() is None:
            client.proc.kill()
        print("--- server stderr ---", file=sys.stderr)
        print(client.stderr_text(), file=sys.stderr)
        raise
    finally:
        if client.proc.poll() is None:
            client.proc.kill()
            client.proc.wait()


def check_http(version: str, require_http: bool) -> None:
    try:
        from fastapi.testclient import TestClient

        from amiberry_mcp import http_server
    except ImportError as exc:
        if require_http:
            raise SmokeError(f"HTTP extra not usable: {exc}") from exc
        print(f"skip  HTTP API ({exc})")
        return

    with TestClient(http_server.app) as client:
        response = client.get("/")
    if response.status_code != 200:
        raise SmokeError(f"GET / returned {response.status_code}")
    body = response.json()
    if body.get("version") != version:
        raise SmokeError(f"GET / version {body.get('version')!r} != {version!r}")
    print(f"ok  GET / -> {body}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--require-http",
        action="store_true",
        help="fail instead of skipping when the http extra is not installed",
    )
    parser.add_argument(
        "--require-installed",
        action="store_true",
        help="fail if amiberry_mcp is imported from outside site-packages",
    )
    args = parser.parse_args()

    try:
        version = check_import(args.require_installed)
        check_mcp_server(version)
        check_http(version, args.require_http)
    except SmokeError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
