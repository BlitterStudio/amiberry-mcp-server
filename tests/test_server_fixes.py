#!/usr/bin/env python3
"""
Unit tests for server.py fixes.

Covers:
- Fix #4: _launch_and_store helper centralizes launch pattern
- Fix #16: Warp mode uses explicit enable/disable strings
"""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestLaunchAndStore:
    """Tests for Fix #4: launch_and_store helper (now in shared_state)."""

    def test_stores_process_and_state(self):
        """launch_and_store should store process, cmd, and log_path in _state."""
        from amiberry_mcp.shared_state import get_state, launch_and_store

        _state = get_state()
        mock_proc = MagicMock()
        mock_log = MagicMock()
        cmd = ["/usr/bin/amiberry", "-G"]

        with patch(
            "amiberry_mcp.shared_state.launch_process",
            return_value=(mock_proc, mock_log),
        ):
            with patch.object(_state, "close_log_handle"):
                result = launch_and_store(cmd, log_path=Path("/tmp/test.log"))

        assert result is mock_proc
        assert _state.process is mock_proc
        assert _state.launch_cmd == cmd
        assert _state.log_path == Path("/tmp/test.log")
        assert _state.log_file_handle is mock_log

    def test_closes_previous_log_handle(self):
        """launch_and_store should close the previous log handle first."""
        from amiberry_mcp.shared_state import get_state, launch_and_store

        _state = get_state()
        mock_proc = MagicMock()

        with (
            patch(
                "amiberry_mcp.shared_state.launch_process",
                return_value=(mock_proc, None),
            ),
            patch.object(_state, "close_log_handle") as mock_close,
        ):
            launch_and_store(["/usr/bin/amiberry"])

        mock_close.assert_called_once()


class TestWarpModeStrings:
    """Tests for Fix #16: Warp mode status/action strings."""

    @pytest.mark.asyncio
    async def test_warp_enable_success_message(self):
        """Enabling warp should say 'enabled', not use string slicing."""
        from amiberry_mcp.server import _handle_runtime_set_warp

        mock_client = MagicMock()
        mock_client.set_warp = MagicMock(return_value=True)

        # Make set_warp async

        async def mock_set_warp(enabled):
            return True

        mock_client.set_warp = mock_set_warp

        with patch("amiberry_mcp.server._ipc_call") as mock_ipc:
            # Capture the callback to test it
            async def capture_cb(cb):
                result = await cb(mock_client)
                return [MagicMock(type="text", text=result)]

            mock_ipc.side_effect = capture_cb

            result = await _handle_runtime_set_warp({"enabled": True})

            assert any("enabled" in str(r.text) for r in result)

    @pytest.mark.asyncio
    async def test_warp_disable_success_message(self):
        """Disabling warp should say 'disabled', not use string slicing."""
        from amiberry_mcp.server import _handle_runtime_set_warp

        mock_client = MagicMock()

        async def mock_set_warp(enabled):
            return True

        mock_client.set_warp = mock_set_warp

        with patch("amiberry_mcp.server._ipc_call") as mock_ipc:

            async def capture_cb(cb):
                result = await cb(mock_client)
                return [MagicMock(type="text", text=result)]

            mock_ipc.side_effect = capture_cb

            result = await _handle_runtime_set_warp({"enabled": False})

            assert any("disabled" in str(r.text) for r in result)

    @pytest.mark.asyncio
    async def test_warp_enable_failure_message(self):
        """Failed enable should say 'enable', not use string slicing."""
        from amiberry_mcp.server import _handle_runtime_set_warp

        mock_client = MagicMock()

        async def mock_set_warp(enabled):
            return False

        mock_client.set_warp = mock_set_warp

        with patch("amiberry_mcp.server._ipc_call") as mock_ipc:

            async def capture_cb(cb):
                result = await cb(mock_client)
                return [MagicMock(type="text", text=result)]

            mock_ipc.side_effect = capture_cb

            result = await _handle_runtime_set_warp({"enabled": True})

            assert any("enable" in str(r.text) for r in result)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestRuntimeTextTools:
    """runtime_send_text keymap selection and runtime_paste_text."""

    @pytest.fixture(autouse=True)
    def _no_env_keymap(self, monkeypatch):
        monkeypatch.delenv("AMIBERRY_KEYMAP", raising=False)

    @staticmethod
    def _text(result) -> str:
        return " ".join(r.text for r in result)

    @staticmethod
    def _keymap_file(tmp_path):
        from tests.test_amiga_keymap import KeymapBuilder

        builder = KeymapBuilder()
        builder.key(0x29, 0, 0xF1)
        path = tmp_path / "es"
        path.write_bytes(builder.build())
        return path

    @pytest.mark.asyncio
    async def test_send_text_defaults_to_us_and_names_skipped_characters(self):
        from amiberry_mcp.amiga_keymap import US_KEYMAP
        from amiberry_mcp.ipc_client import TypedText
        from amiberry_mcp.server import _handle_runtime_send_text

        client = MagicMock()
        client.send_text = AsyncMock(return_value=TypedText(2, 2, "\u20ac"))

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_send_text({"text": "a\u20acb\u20ac"})

        assert client.send_text.await_args.kwargs["keymap"] is US_KEYMAP
        text = self._text(result)
        assert "Typed 2 character(s)" in text
        assert "Skipped 2 character(s)" in text
        assert "'\u20ac'" in text

    @pytest.mark.asyncio
    async def test_send_text_uses_the_keymap_argument(self, tmp_path):
        from amiberry_mcp.ipc_client import TypedText
        from amiberry_mcp.server import _handle_runtime_send_text

        client = MagicMock()
        client.send_text = AsyncMock(return_value=TypedText(1, 0, ""))

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            await _handle_runtime_send_text(
                {"text": "\u00f1", "keymap": str(self._keymap_file(tmp_path))}
            )

        keymap = client.send_text.await_args.kwargs["keymap"]
        assert keymap.strokes_for("\u00f1") == ((0x29, ()),)

    @pytest.mark.asyncio
    async def test_send_text_uses_the_environment_default(self, tmp_path, monkeypatch):
        from amiberry_mcp.ipc_client import TypedText
        from amiberry_mcp.server import _handle_runtime_send_text

        monkeypatch.setenv("AMIBERRY_KEYMAP", str(self._keymap_file(tmp_path)))
        client = MagicMock()
        client.send_text = AsyncMock(return_value=TypedText(1, 0, ""))

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            await _handle_runtime_send_text({"text": "\u00f1"})

        assert client.send_text.await_args.kwargs["keymap"].name == "es"

    @pytest.mark.asyncio
    async def test_bad_keymap_is_an_error_and_nothing_is_typed(self, tmp_path):
        from amiberry_mcp.server import _handle_runtime_send_text

        client = MagicMock()
        client.send_text = AsyncMock()

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_send_text(
                {"text": "a", "keymap": str(tmp_path / "missing")}
            )

        assert "Keymap error" in self._text(result)
        client.send_text.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_paste_text_reports_success(self):
        from amiberry_mcp.server import _handle_runtime_paste_text

        client = MagicMock()
        client.paste_text = AsyncMock()

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_paste_text(
                {"text": "dir", "press_return": True}
            )

        client.paste_text.assert_awaited_once_with("dir", press_return=True)
        assert "Pasted 3 character(s)" in self._text(result)

    @pytest.mark.asyncio
    async def test_paste_text_error_reaches_the_caller(self):
        from amiberry_mcp.ipc_client import CommandError
        from amiberry_mcp.server import _handle_runtime_paste_text

        client = MagicMock()
        client.paste_text = AsyncMock(
            side_effect=CommandError("This Amiberry does not support SET_CLIPBOARD.")
        )

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_paste_text({"text": "dir"})

        assert "does not support SET_CLIPBOARD" in self._text(result)

    @pytest.mark.asyncio
    async def test_tools_are_listed_and_dispatched(self):
        from amiberry_mcp import server

        tools = {tool.name: tool for tool in await server.list_tools()}

        assert "keymap" in tools["runtime_send_text"].inputSchema["properties"]
        assert "runtime_paste_text" in tools["runtime_send_text"].description
        assert tools["runtime_paste_text"].inputSchema["required"] == ["text"]
        assert "runtime_paste_text" in server._TOOL_DISPATCH


class TestGdbServerTools:
    """runtime_debug_gdb_server_* tools and the gdb_port launch argument."""

    @staticmethod
    def _text(result) -> str:
        return " ".join(r.text for r in result)

    @pytest.mark.asyncio
    async def test_tools_are_listed_and_dispatched(self):
        from amiberry_mcp import server

        tools = {tool.name: tool for tool in await server.list_tools()}

        for name in (
            "runtime_debug_gdb_server_status",
            "runtime_debug_gdb_server_enable",
            "runtime_debug_gdb_server_disable",
        ):
            assert name in tools
            assert name in server._TOOL_DISPATCH
        port = tools["runtime_debug_gdb_server_enable"].inputSchema["properties"]
        assert port["port"]["maximum"] == 65535
        for name in (
            "launch_amiberry",
            "launch_with_logging",
            "launch_and_wait_for_ipc",
        ):
            assert "gdb_port" in tools[name].inputSchema["properties"]

    @pytest.mark.asyncio
    async def test_status_reports_fields_and_connect_steps(self):
        from amiberry_mcp.ipc_client import GdbServerStatus
        from amiberry_mcp.server import _handle_runtime_debug_gdb_server_status

        client = MagicMock()
        client.gdb_server_status = AsyncMock(
            return_value=GdbServerStatus(True, 2345, True, False)
        )

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_debug_gdb_server_status({})

        text = self._text(result)
        assert "listening on 127.0.0.1:2345" in text
        assert "target remote 127.0.0.1:2345" in text

    @pytest.mark.asyncio
    async def test_enable_reports_not_listening_with_amiberrys_error(self):
        from amiberry_mcp.ipc_client import GdbServerStatus
        from amiberry_mcp.server import _handle_runtime_debug_gdb_server_enable

        client = MagicMock()
        client.gdb_server_enable = AsyncMock()
        client.wait_for_gdb_listener = AsyncMock(
            return_value=GdbServerStatus(True, 2345, False, False, "cannot listen")
        )

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_debug_gdb_server_enable({"port": 2345})

        client.gdb_server_enable.assert_awaited_once_with(2345)
        text = self._text(result)
        assert "not listening" in text
        assert "cannot listen" in text
        assert "target remote" not in text

    @pytest.mark.asyncio
    async def test_enable_with_a_bad_port_is_an_invalid_argument(self):
        from amiberry_mcp.ipc_client import AmiberryIPCClient
        from amiberry_mcp.server import _handle_runtime_debug_gdb_server_enable

        client = AmiberryIPCClient(prefer_dbus=False, instance=0)
        client._send_socket_command = AsyncMock()

        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_debug_gdb_server_enable({"port": 70000})

        assert "Invalid argument" in self._text(result)
        client._send_socket_command.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_disable_reports_success_and_unknown_command(self):
        from amiberry_mcp.ipc_client import CommandError
        from amiberry_mcp.server import _handle_runtime_debug_gdb_server_disable

        client = MagicMock()
        client.gdb_server_disable = AsyncMock()
        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_debug_gdb_server_disable({})
        assert "disabled" in self._text(result)

        client.gdb_server_disable = AsyncMock(
            side_effect=CommandError("This Amiberry does not support it")
        )
        with patch("amiberry_mcp.server.get_ipc_client", return_value=client):
            result = await _handle_runtime_debug_gdb_server_disable({})
        assert "does not support" in self._text(result)

    @pytest.mark.asyncio
    async def test_launch_amiberry_adds_the_gdb_options(self):
        from amiberry_mcp import server

        with patch.object(
            server, "launch_and_store", return_value=MagicMock(pid=7)
        ) as launch:
            result = await server._handle_launch_amiberry(
                {"model": "A500", "gdb_port": 2345}
            )

        cmd = launch.call_args.args[0]
        assert cmd[-4:] == [
            "-s",
            "debugging_features=gdbserver",
            "-s",
            "gdb_port=2345",
        ]
        assert "GDB server: port 2345" in self._text(result)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "handler",
        [
            "_handle_launch_amiberry",
            "_handle_launch_with_logging",
            "_handle_launch_and_wait_for_ipc",
        ],
    )
    async def test_launch_with_a_bad_gdb_port_does_not_launch(self, handler):
        from amiberry_mcp import server

        with patch.object(server, "launch_and_store") as launch:
            result = await getattr(server, handler)(
                {"model": "A500", "gdb_port": 70000}
            )

        assert "gdb_port must be an integer from 1 to 65535" in self._text(result)
        launch.assert_not_called()
