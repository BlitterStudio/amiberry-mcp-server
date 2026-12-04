#!/usr/bin/env python3
"""
Unit tests for the http_server module.

Covers:
- Fix #2: CORS restricted to localhost, bind to 127.0.0.1
- Fix #3: Path traversal prevention on HTTP endpoints
- Fix #10: Specific pgrep pattern, tracked process preferred
"""

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from amiberry_mcp.common import _is_path_within
from amiberry_mcp.gui_automation import (
    ActionableBounds,
    AutomationResult,
    CaptureError,
    CaptureView,
    CleanupState,
    ClickRequest,
    DragRequest,
    ExecutionState,
    GuiAction,
    MouseButton,
    MoveRequest,
    NextAction,
    Point,
    StableCode,
)
from amiberry_mcp.shared_state import (
    MutationImpact,
    mutation_impact_for,
)


def _result(action: GuiAction, request_id: str) -> AutomationResult:
    """Build one complete canonical result for HTTP adapter tests."""
    return AutomationResult(
        schema_version=1,
        ok=True,
        code=StableCode.OK,
        message="GUI action completed",
        controller_id="controller-http",
        request_id=request_id,
        action=action,
        execution_state=ExecutionState.COMPLETED,
        failure_phase=None,
        next_action=NextAction.NONE,
        retryable=False,
        recapture_required=False,
        cleanup_state=CleanupState.CONFIRMED,
        cleanup_context={"release": "confirmed"},
        deduplicated=False,
        capture_id="capture-http",
        requested_coordinates=(Point(2, 3),),
        applied_coordinates=(Point(12, 13),),
        runtime_id="runtime-http",
        geometry_revision=7,
    )


@pytest.fixture
async def api_client():
    """Drive requests through FastAPI's real validation and routing stack."""
    from amiberry_mcp.http_server import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        yield client


class TestCORSConfiguration:
    """Tests for Fix #2: CORS and bind address."""

    def test_cors_rejects_wildcard(self):
        """CORS should not allow all origins."""
        from amiberry_mcp import http_server

        # Check the middleware was configured with restrictive origins
        for mw in http_server.app.user_middleware:
            if hasattr(mw, "kwargs") and "allow_origins" in mw.kwargs:
                origins = mw.kwargs["allow_origins"]
                assert "*" not in origins, "CORS should not allow wildcard origin"

    def test_cors_allows_localhost(self):
        """CORS should allow localhost origins."""
        from amiberry_mcp import http_server

        for mw in http_server.app.user_middleware:
            if hasattr(mw, "kwargs") and "allow_origins" in mw.kwargs:
                origins = mw.kwargs["allow_origins"]
                assert any("localhost" in o for o in origins)
                assert any("127.0.0.1" in o for o in origins)

    def test_credentials_disabled(self):
        """CORS credentials should be disabled."""
        from amiberry_mcp import http_server

        for mw in http_server.app.user_middleware:
            if hasattr(mw, "kwargs") and "allow_credentials" in mw.kwargs:
                assert mw.kwargs["allow_credentials"] is False


class TestPathTraversal:
    """Tests for Fix #3: Path traversal prevention."""

    def test_is_path_within_rejects_traversal(self, tmp_path):
        """Paths outside parent should be rejected."""
        parent = tmp_path / "safe"
        parent.mkdir()

        outside = (tmp_path / "outside" / "secret.txt").resolve()
        assert not _is_path_within(outside, parent)

    def test_is_path_within_accepts_child(self, tmp_path):
        """Paths within parent should be accepted."""
        parent = tmp_path / "safe"
        parent.mkdir()
        child = parent / "file.txt"
        child.touch()

        assert _is_path_within(child, parent)

    def test_is_path_within_rejects_dotdot(self, tmp_path):
        """Path traversal with .. should be rejected."""
        parent = tmp_path / "safe"
        parent.mkdir()

        traversal = (parent / ".." / "outside").resolve()
        assert not _is_path_within(traversal, parent)

    def test_savestate_path_traversal(self):
        """Savestate endpoint should reject path traversal names."""
        from amiberry_mcp.config import SAVESTATE_DIR

        # Simulate what the endpoint does
        malicious_name = "../../../etc/passwd"
        path = (SAVESTATE_DIR / malicious_name).resolve()
        assert not _is_path_within(path, SAVESTATE_DIR)

    def test_rom_directory_traversal(self):
        """ROM endpoint should reject directories outside AMIBERRY_HOME."""
        from amiberry_mcp.config import AMIBERRY_HOME

        malicious_dir = "/etc"
        candidate = Path(malicious_dir).resolve()
        assert not _is_path_within(candidate, AMIBERRY_HOME)


class TestPgrepPattern:
    """Tests for Fix #10: Specific pgrep/pkill pattern."""

    def test_macos_uses_specific_pattern(self):
        """On macOS, pgrep pattern should be specific to the binary path."""
        from amiberry_mcp import http_server

        if not http_server.IS_MACOS:
            pytest.skip("macOS-only test")

        assert "Amiberry.app/Contents/MacOS/Amiberry" in http_server._PGREP_ARGS[-1]

    def test_stop_prefers_tracked_process(self):
        """_stop_amiberry should try tracked process first."""
        from amiberry_mcp.http_server import _state, _stop_amiberry

        mock_proc = MagicMock()
        mock_proc.poll.return_value = None  # Process is running

        original_process = _state.process
        try:
            _state.process = mock_proc

            with patch("amiberry_mcp.http_server.terminate_process") as mock_term:
                result = _stop_amiberry()

                assert result is True
                mock_term.assert_called_once_with(mock_proc)
        finally:
            _state.process = original_process


class TestWindowsProcessDetection:
    """Windows status/stop endpoints use tasklist/taskkill, not pgrep/pkill."""

    def test_running_check_parses_tasklist_output(self):
        from amiberry_mcp import http_server

        result = SimpleNamespace(returncode=0, stdout='"Amiberry.exe","1234"')
        with (
            patch.object(http_server, "IS_WINDOWS", True),
            patch("subprocess.run", return_value=result) as run,
        ):
            assert http_server._is_amiberry_running() is True

        assert run.call_args[0][0][0] == "tasklist"

    def test_running_check_reports_no_match(self):
        from amiberry_mcp import http_server

        result = SimpleNamespace(
            returncode=0, stdout="INFO: No tasks are running which match"
        )
        with (
            patch.object(http_server, "IS_WINDOWS", True),
            patch("subprocess.run", return_value=result),
        ):
            assert http_server._is_amiberry_running() is False

    def test_running_check_treats_missing_tasklist_as_not_running(self):
        from amiberry_mcp import http_server

        with (
            patch.object(http_server, "IS_WINDOWS", True),
            patch("subprocess.run", side_effect=FileNotFoundError("tasklist")),
        ):
            assert http_server._is_amiberry_running() is False

    def test_stop_falls_back_to_taskkill(self):
        from amiberry_mcp import http_server
        from amiberry_mcp.http_server import _state

        original_process = _state.process
        try:
            _state.process = None
            with (
                patch.object(http_server, "IS_WINDOWS", True),
                patch("subprocess.run") as run,
            ):
                assert http_server._stop_amiberry() is True

            assert run.call_args[0][0][:2] == ["taskkill", "/IM"]
        finally:
            _state.process = original_process


class TestGuiAutomationHTTP:
    """Tests the strict HTTP action envelopes and immutable screenshot view."""

    def test_openapi_exposes_separate_closed_action_models(self):
        from amiberry_mcp import http_server

        specification = http_server.app.openapi()
        expected = {
            "/runtime/gui/move": "RuntimeGuiMoveRequest",
            "/runtime/gui/click": "RuntimeGuiClickRequest",
            "/runtime/gui/drag": "RuntimeGuiDragRequest",
        }
        for path, model_name in expected.items():
            request_schema = specification["paths"][path]["post"]["requestBody"][
                "content"
            ]["application/json"]["schema"]
            assert request_schema == {"$ref": f"#/components/schemas/{model_name}"}
            assert (
                specification["components"]["schemas"][model_name][
                    "additionalProperties"
                ]
                is False
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("route", "payload"),
        [
            ("/runtime/gui/move", {"capture_id": "cap", "x": 1, "y": 2}),
            (
                "/runtime/gui/move",
                {
                    "capture_id": "cap",
                    "request_id": "move-1",
                    "x": True,
                    "y": 2,
                },
            ),
            (
                "/runtime/gui/move",
                {
                    "capture_id": "cap",
                    "request_id": "move-1",
                    "x": 1.0,
                    "y": 2,
                },
            ),
            (
                "/runtime/gui/move",
                {
                    "capture_id": "cap",
                    "request_id": "move-1",
                    "x": -1,
                    "y": 2,
                },
            ),
            (
                "/runtime/gui/move",
                {
                    "capture_id": "cap",
                    "request_id": "move-1",
                    "x": 1,
                    "y": 2,
                    "dwell_ms": 5001,
                },
            ),
            (
                "/runtime/gui/click",
                {
                    "capture_id": "cap",
                    "request_id": "bad request",
                    "x": 1,
                    "y": 2,
                },
            ),
            (
                "/runtime/gui/click",
                {
                    "capture_id": "cap",
                    "request_id": "click-1",
                    "x": 1,
                    "y": 2,
                    "button": "primary",
                },
            ),
            (
                "/runtime/gui/click",
                {
                    "capture_id": "cap",
                    "request_id": "click-1",
                    "x": 1,
                    "y": 2,
                    "click_count": 1.0,
                },
            ),
            (
                "/runtime/gui/drag",
                {
                    "capture_id": "cap",
                    "request_id": "drag-1",
                    "start_x": 1,
                    "start_y": 2,
                    "end_x": 3,
                    "end_y": 4,
                    "buttons": 1,
                },
            ),
        ],
    )
    async def test_action_models_return_standard_422(self, api_client, route, payload):
        from amiberry_mcp import http_server

        with (
            patch.object(http_server._gui_automation, "move", new=AsyncMock()) as move,
            patch.object(
                http_server._gui_automation, "click", new=AsyncMock()
            ) as click,
            patch.object(http_server._gui_automation, "drag", new=AsyncMock()) as drag,
        ):
            response = await api_client.post(route, json=payload)

        assert response.status_code == 422
        assert isinstance(response.json()["detail"], list)
        move.assert_not_awaited()
        click.assert_not_awaited()
        drag.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("route", "method_name", "payload", "expected_request", "action"),
        [
            (
                "/runtime/gui/move",
                "move",
                {
                    "capture_id": "capture-http",
                    "request_id": "move-1",
                    "x": 2,
                    "y": 3,
                    "dwell_ms": 25,
                },
                MoveRequest("capture-http", "move-1", 2, 3, 25),
                GuiAction.MOVE,
            ),
            (
                "/runtime/gui/click",
                "click",
                {
                    "capture_id": "capture-http",
                    "request_id": "click-1",
                    "x": 2,
                    "y": 3,
                    "button": "right",
                    "click_count": 2,
                },
                ClickRequest("capture-http", "click-1", 2, 3, MouseButton.RIGHT, 2),
                GuiAction.CLICK,
            ),
            (
                "/runtime/gui/drag",
                "drag",
                {
                    "capture_id": "capture-http",
                    "request_id": "drag-1",
                    "start_x": 2,
                    "start_y": 3,
                    "end_x": 4,
                    "end_y": 5,
                },
                DragRequest("capture-http", "drag-1", 2, 3, 4, 5),
                GuiAction.DRAG,
            ),
        ],
    )
    async def test_action_routes_delegate_once(
        self, api_client, route, method_name, payload, expected_request, action
    ):
        from amiberry_mcp import http_server

        expected = _result(action, payload["request_id"])
        with patch.object(
            http_server._gui_automation,
            method_name,
            new=AsyncMock(return_value=expected),
        ) as method:
            response = await api_client.post(route, json=payload)

        assert response.status_code == 200
        assert response.json() == expected.to_dict()
        method.assert_awaited_once_with(expected_request)

    @pytest.mark.asyncio
    async def test_screenshot_view_uses_exact_immutable_capture(
        self, api_client, tmp_path
    ):
        from amiberry_mcp import http_server

        screenshot_dir = tmp_path / "screenshots"
        filename = screenshot_dir / "capture.png"
        view = CaptureView(
            schema_version=1,
            path=filename,
            image_bytes=b"exact-image-bytes",
            mime_type="image/png",
            controller_id="controller-http",
            capture_id="capture-http",
            actionable=True,
            coordinate_space="screenshot_pixels",
            image_width=320,
            image_height=256,
            actionable_bounds=ActionableBounds(4, 5, 300, 240),
            next_action=NextAction.NONE,
        )
        with (
            patch.object(http_server, "SCREENSHOT_DIR", screenshot_dir),
            patch.object(
                http_server._gui_automation,
                "capture",
                new=AsyncMock(return_value=view),
            ) as capture,
        ):
            response = await api_client.post(
                "/runtime/screenshot-view", json={"filename": str(filename)}
            )

        assert response.status_code == 200
        payload = response.json()
        assert payload["success"] is True
        assert payload["data"] == {
            "path": str(filename),
            "base64": "ZXhhY3QtaW1hZ2UtYnl0ZXM=",
            "mime_type": "image/png",
            "size": len(view.image_bytes),
            **view.metadata_dict(),
        }
        capture.assert_awaited_once_with(str(filename))

    @pytest.mark.asyncio
    async def test_screenshot_view_keeps_containment_check(self, api_client, tmp_path):
        from amiberry_mcp import http_server

        screenshot_dir = tmp_path / "screenshots"
        with (
            patch.object(http_server, "SCREENSHOT_DIR", screenshot_dir),
            patch.object(
                http_server._gui_automation, "capture", new=AsyncMock()
            ) as capture,
        ):
            response = await api_client.post(
                "/runtime/screenshot-view",
                json={"filename": str(tmp_path / "outside.png")},
            )

        assert response.status_code == 400
        capture.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("code", "expected_status"),
        [
            (StableCode.AUTOMATION_BUSY, 409),
            (StableCode.CAPTURE_STALE, 409),
            (StableCode.RUNTIME_UNREACHABLE, 503),
            (StableCode.CAPTURE_NOT_ACTIONABLE, 500),
        ],
    )
    async def test_screenshot_capture_error_statuses(
        self, api_client, tmp_path, code, expected_status
    ):
        from amiberry_mcp import http_server

        screenshot_dir = tmp_path / "screenshots"
        filename = screenshot_dir / "capture.png"
        with (
            patch.object(http_server, "SCREENSHOT_DIR", screenshot_dir),
            patch.object(
                http_server._gui_automation,
                "capture",
                new=AsyncMock(side_effect=CaptureError(code, "capture failed")),
            ),
        ):
            response = await api_client.post(
                "/runtime/screenshot-view", json={"filename": str(filename)}
            )

        assert response.status_code == expected_status
        assert response.json() == {"detail": "capture failed"}


class TestHTTPMutationCoordination:
    """Ensure every HTTP mouse/geometry conflict uses the shared policy."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("route", "payload", "operation", "option", "method", "result"),
        [
            ("/runtime/reset", {"hard": False}, "reset_emulation", None, "reset", True),
            (
                "/runtime/screenshot",
                {"filename": "capture.png"},
                "runtime_screenshot",
                None,
                "screenshot",
                True,
            ),
            (
                "/runtime/load-state",
                {"state_file": "state.uss"},
                "runtime_load_state",
                None,
                "load_state",
                True,
            ),
            (
                "/runtime/config",
                {"option": "tablet_mode", "value": "mousehack"},
                "runtime_set_config",
                "tablet_mode",
                "set_config",
                True,
            ),
            (
                "/runtime/mouse",
                {"dx": 1, "dy": 2},
                "runtime_send_mouse",
                None,
                "send_mouse",
                True,
            ),
            (
                "/runtime/mouse-speed",
                {"speed": 100},
                "runtime_set_mouse_speed",
                None,
                "set_mouse_speed",
                True,
            ),
            (
                "/runtime/quickload",
                {"slot": 0},
                "runtime_quickload",
                None,
                "quickload",
                True,
            ),
            (
                "/runtime/fullscreen",
                None,
                "runtime_toggle_fullscreen",
                None,
                "toggle_fullscreen",
                True,
            ),
            (
                "/runtime/mouse-grab",
                None,
                "runtime_toggle_mouse_grab",
                None,
                "toggle_mouse_grab",
                True,
            ),
            (
                "/runtime/display-mode",
                {"mode": 1},
                "runtime_set_display_mode",
                None,
                "set_display_mode",
                True,
            ),
            (
                "/runtime/ntsc",
                {"enabled": True},
                "runtime_set_ntsc",
                None,
                "set_ntsc",
                True,
            ),
            (
                "/runtime/rtg",
                {"monid": 0},
                "runtime_toggle_rtg",
                None,
                "toggle_rtg",
                "native",
            ),
            (
                "/runtime/status-line",
                None,
                "runtime_toggle_status_line",
                None,
                "toggle_status_line",
                (1, "on"),
            ),
            (
                "/runtime/window-size",
                {"width": 800, "height": 600},
                "runtime_set_window_size",
                None,
                "set_window_size",
                True,
            ),
            (
                "/runtime/scaling",
                {"mode": 0},
                "runtime_set_scaling",
                None,
                "set_scaling",
                True,
            ),
            (
                "/runtime/line-mode",
                {"mode": 1},
                "runtime_set_line_mode",
                None,
                "set_line_mode",
                True,
            ),
            (
                "/runtime/resolution",
                {"mode": 1},
                "runtime_set_resolution",
                None,
                "set_resolution",
                True,
            ),
            (
                "/runtime/autocrop",
                {"enabled": True},
                "runtime_set_autocrop",
                None,
                "set_autocrop",
                True,
            ),
            (
                "/runtime/load-config",
                {"config_path": "config.uae"},
                "runtime_load_config",
                None,
                "load_config",
                True,
            ),
        ],
    )
    async def test_conflicting_routes_use_shared_coordinator(
        self, api_client, route, payload, operation, option, method, result
    ):
        from amiberry_mcp import http_server

        assert mutation_impact_for(operation, option) in {
            MutationImpact.SERIALIZE,
            MutationImpact.SERIALIZE_GEOMETRY_INVALIDATE,
        }
        calls = []
        client = SimpleNamespace()
        setattr(client, method, AsyncMock(return_value=result))

        @asynccontextmanager
        async def coordinate(selected_operation, selected_option=None, state=None):
            calls.append((selected_operation, selected_option, state))
            yield SimpleNamespace(
                client=client, endpoint="instance:default", instance=None
            )

        with (
            patch.object(http_server, "coordinated_runtime_operation", new=coordinate),
            patch.object(http_server, "get_ipc_client", return_value=client),
        ):
            response = await api_client.post(route, json=payload)

        assert response.status_code < 400, response.text
        assert calls == [(operation, option, http_server._state)]

    @pytest.mark.asyncio
    async def test_coordinator_contention_is_http_409(self, api_client):
        from amiberry_mcp import http_server
        from amiberry_mcp.shared_state import AutomationBusyError

        @asynccontextmanager
        async def coordinate(*_args, **_kwargs):
            raise AutomationBusyError("endpoint is busy")
            yield  # pragma: no cover

        with patch.object(http_server, "coordinated_runtime_operation", new=coordinate):
            response = await api_client.post("/runtime/mouse", json={"dx": 1, "dy": 2})

        assert response.status_code == 409
        assert response.json() == {"detail": "Automation busy: endpoint is busy"}


class TestHTTPLifecycleCoordination:
    """Ensure public lifecycle aliases use atomic state transitions."""

    def test_lifecycle_route_inventory_is_explicit(self):
        from amiberry_mcp import http_server

        expected_routes = {
            "/stop": "kill_amiberry",
            "/launch": "launch_amiberry",
            "/quick-launch/{model_or_config}": "launch_amiberry",
            "/launch-lha": "launch_amiberry",
            "/launch-with-logging": "launch_with_logging",
            "/launch-whdload": "launch_whdload",
            "/launch-cd": "launch_cd",
            "/disk-swapper": "set_disk_swapper",
            "/runtime/active-instance": "set_active_instance",
            "/runtime/quit": "runtime_quit",
            "/process/kill": "kill_amiberry",
            "/process/restart": "restart_amiberry",
            "/launch-and-wait": "launch_and_wait_for_ipc",
        }
        assert http_server._HTTP_LIFECYCLE_ROUTES == expected_routes

        post_paths = {
            route.path
            for route in http_server.app.routes
            if "POST" in getattr(route, "methods", set())
        }
        assert set(expected_routes) <= post_paths
        for operation in expected_routes.values():
            assert (
                mutation_impact_for(operation) is MutationImpact.ROUTE_LIFECYCLE_RESET
            )

    @pytest.mark.asyncio
    async def test_active_instance_uses_state_transition(self):
        from amiberry_mcp import http_server

        with patch.object(
            http_server._state, "select_instance", new=AsyncMock()
        ) as select_instance:
            response = await http_server.set_active_instance(
                http_server.ActiveInstanceRequest(instance=2)
            )

        select_instance.assert_awaited_once_with(2)
        assert response.data == {"instance": 2}

    @pytest.mark.asyncio
    async def test_launch_holds_transition_through_process_creation(self):
        from amiberry_mcp import http_server

        events = []

        @asynccontextmanager
        async def transition(instance):
            events.append(("enter", instance))
            yield
            events.append(("exit", instance))

        def launch(cmd):
            events.append(("launch", cmd))
            return SimpleNamespace(pid=123)

        with (
            patch.object(http_server._state, "active_instance", 2),
            patch.object(
                http_server._state,
                "reset_endpoint_transition",
                new=transition,
            ),
            patch.object(
                http_server, "build_launch_command", return_value=["amiberry"]
            ),
            patch.object(http_server, "launch_and_store", side_effect=launch),
        ):
            response = await http_server.launch_amiberry(
                http_server.LaunchRequest(model="A500")
            )

        assert response.success is True
        assert events == [
            ("enter", 2),
            ("launch", ["amiberry"]),
            ("exit", 2),
        ]

    @pytest.mark.asyncio
    async def test_restart_failure_remains_inside_failed_transition(self):
        from amiberry_mcp import http_server

        events = []
        process = MagicMock(pid=41)
        process.poll.return_value = None

        @asynccontextmanager
        async def transition(instance):
            events.append(("enter", instance))
            try:
                yield
            except OSError:
                events.append(("failed", instance))
                raise

        with (
            patch.object(http_server._state, "active_instance", 1),
            patch.object(http_server._state, "process", process),
            patch.object(http_server._state, "launch_cmd", ["amiberry"]),
            patch.object(http_server._state, "log_path", None),
            patch.object(
                http_server._state,
                "reset_endpoint_transition",
                new=transition,
            ),
            patch.object(http_server, "terminate_process"),
            patch.object(
                http_server,
                "launch_and_store",
                side_effect=OSError("launch failed"),
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await http_server.restart_amiberry_process()

        assert exc_info.value.status_code == 500
        assert events == [("enter", 1), ("failed", 1)]

    @pytest.mark.asyncio
    async def test_kill_holds_transition_through_termination(self):
        from amiberry_mcp import http_server

        events = []
        process = MagicMock(pid=77)
        process.poll.return_value = None

        @asynccontextmanager
        async def transition(instance):
            events.append(("enter", instance))
            yield
            events.append(("exit", instance))

        def terminate(target):
            events.append(("terminate", target.pid))

        with (
            patch.object(http_server._state, "active_instance", None),
            patch.object(http_server._state, "process", process),
            patch.object(
                http_server._state,
                "reset_endpoint_transition",
                new=transition,
            ),
            patch.object(http_server, "terminate_process", side_effect=terminate),
        ):
            response = await http_server.kill_amiberry_process()

        assert response.success is True
        assert events == [
            ("enter", None),
            ("terminate", 77),
            ("exit", None),
        ]

    @pytest.mark.asyncio
    async def test_stop_failure_exits_transition_exceptionally(self):
        from amiberry_mcp import http_server

        events = []

        @asynccontextmanager
        async def transition(instance):
            events.append(("enter", instance))
            try:
                yield
            except HTTPException:
                events.append(("failed", instance))
                raise

        with (
            patch.object(http_server._state, "active_instance", 3),
            patch.object(
                http_server._state,
                "reset_endpoint_transition",
                new=transition,
            ),
            patch.object(http_server, "_is_amiberry_running", return_value=True),
            patch.object(http_server, "_stop_amiberry", return_value=False),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await http_server.stop()

        assert exc_info.value.status_code == 500
        assert events == [("enter", 3), ("failed", 3)]


class TestRuntimeTextEndpoints:
    """/runtime/type keymap selection and /runtime/paste."""

    @pytest.fixture(autouse=True)
    def _no_env_keymap(self, monkeypatch):
        monkeypatch.delenv("AMIBERRY_KEYMAP", raising=False)

    @pytest.mark.asyncio
    async def test_type_reports_skipped_characters_and_keymap(self, api_client):
        from amiberry_mcp import http_server
        from amiberry_mcp.ipc_client import TypedText

        client = SimpleNamespace(
            send_text=AsyncMock(return_value=TypedText(1, 1, "\u20ac"))
        )
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post("/runtime/type", json={"text": "a\u20ac"})

        assert response.status_code == 200, response.text
        assert response.json()["data"] == {
            "typed": 1,
            "skipped": 1,
            "skipped_characters": "\u20ac",
            "keymap": "US",
        }

    @pytest.mark.asyncio
    async def test_type_with_bad_keymap_is_400_and_types_nothing(
        self, api_client, tmp_path
    ):
        from amiberry_mcp import http_server

        client = SimpleNamespace(send_text=AsyncMock())
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post(
                "/runtime/type",
                json={"text": "a", "keymap": str(tmp_path / "missing")},
            )

        assert response.status_code == 400
        assert "Cannot read keymap" in response.json()["detail"]
        client.send_text.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_paste_success(self, api_client):
        from amiberry_mcp import http_server

        client = SimpleNamespace(paste_text=AsyncMock())
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post(
                "/runtime/paste", json={"text": "dir", "press_return": True}
            )

        assert response.status_code == 200, response.text
        client.paste_text.assert_awaited_once_with("dir", press_return=True)

    @pytest.mark.asyncio
    async def test_paste_command_error_is_400_with_the_reason(self, api_client):
        from amiberry_mcp import http_server
        from amiberry_mcp.ipc_client import CommandError

        client = SimpleNamespace(
            paste_text=AsyncMock(
                side_effect=CommandError(
                    "This Amiberry does not support SET_CLIPBOARD."
                )
            )
        )
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post("/runtime/paste", json={"text": "dir"})

        assert response.status_code == 400
        assert "SET_CLIPBOARD" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_paste_rejects_empty_text(self, api_client):
        response = await api_client.post("/runtime/paste", json={"text": ""})

        assert response.status_code == 400


class TestGdbServerEndpoints:
    """/runtime/debug/gdb-server status, enable and disable."""

    @staticmethod
    def _client(**methods):
        return SimpleNamespace(**methods)

    @pytest.mark.asyncio
    async def test_status_returns_the_fields(self, api_client):
        from amiberry_mcp import http_server
        from amiberry_mcp.ipc_client import GdbServerStatus

        client = self._client(
            gdb_server_status=AsyncMock(
                return_value=GdbServerStatus(True, 2345, True, False)
            )
        )
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.get("/runtime/debug/gdb-server")

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["enabled"] is True
        assert data["port"] == 2345
        assert data["listening"] is True
        assert data["connected"] is False
        assert "target remote 127.0.0.1:2345" in data["connect"]

    @pytest.mark.asyncio
    async def test_status_on_an_old_amiberry_is_400_with_the_reason(self, api_client):
        from amiberry_mcp import http_server
        from amiberry_mcp.ipc_client import CommandError

        client = self._client(
            gdb_server_status=AsyncMock(
                side_effect=CommandError("This Amiberry does not support it")
            )
        )
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.get("/runtime/debug/gdb-server")

        assert response.status_code == 400
        assert "does not support" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_enable_with_a_port_waits_and_reports_listening(self, api_client):
        from amiberry_mcp import http_server
        from amiberry_mcp.ipc_client import GdbServerStatus

        client = self._client(
            gdb_server_enable=AsyncMock(),
            wait_for_gdb_listener=AsyncMock(
                return_value=GdbServerStatus(True, 4000, True, False)
            ),
        )
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post(
                "/runtime/debug/gdb-server/enable", json={"port": 4000}
            )

        assert response.status_code == 200, response.text
        client.gdb_server_enable.assert_awaited_once_with(4000)
        assert response.json()["success"] is True
        assert response.json()["data"]["port"] == 4000

    @pytest.mark.asyncio
    async def test_enable_without_a_body_keeps_the_port(self, api_client):
        from amiberry_mcp import http_server
        from amiberry_mcp.ipc_client import GdbServerStatus

        client = self._client(
            gdb_server_enable=AsyncMock(),
            wait_for_gdb_listener=AsyncMock(
                return_value=GdbServerStatus(True, 2345, True, False)
            ),
        )
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post("/runtime/debug/gdb-server/enable")

        assert response.status_code == 200, response.text
        client.gdb_server_enable.assert_awaited_once_with(None)

    @pytest.mark.asyncio
    async def test_enable_not_listening_reports_failure_with_the_error(
        self, api_client
    ):
        from amiberry_mcp import http_server
        from amiberry_mcp.ipc_client import GdbServerStatus

        client = self._client(
            gdb_server_enable=AsyncMock(),
            wait_for_gdb_listener=AsyncMock(
                return_value=GdbServerStatus(
                    True, 2345, False, False, "cannot listen: in use"
                )
            ),
        )
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post("/runtime/debug/gdb-server/enable")

        body = response.json()
        assert response.status_code == 200
        assert body["success"] is False
        assert body["data"]["error"] == "cannot listen: in use"
        assert "connect" not in body["data"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("port", [0, 65536, True, "2345"])
    async def test_enable_rejects_a_bad_port_before_any_ipc(self, api_client, port):
        from amiberry_mcp import http_server

        client = self._client(gdb_server_enable=AsyncMock())
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post(
                "/runtime/debug/gdb-server/enable", json={"port": port}
            )

        assert response.status_code == 422
        client.gdb_server_enable.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_disable_calls_the_client(self, api_client):
        from amiberry_mcp import http_server

        client = self._client(gdb_server_disable=AsyncMock())
        with patch.object(http_server, "get_ipc_client", return_value=client):
            response = await api_client.post("/runtime/debug/gdb-server/disable")

        assert response.status_code == 200, response.text
        client.gdb_server_disable.assert_awaited_once_with()

    @pytest.mark.asyncio
    async def test_launch_passes_gdb_port_to_the_command(self):
        from amiberry_mcp import http_server

        with (
            patch.object(
                http_server, "build_launch_command", return_value=["amiberry"]
            ) as build,
            patch.object(http_server, "launch_and_store"),
        ):
            await http_server.launch_amiberry(
                http_server.LaunchRequest(model="A500", gdb_port=2345)
            )

        assert build.call_args.kwargs["gdb_port"] == 2345

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "route", ["/launch", "/launch-with-logging", "/launch-and-wait"]
    )
    async def test_launch_routes_reject_a_bad_gdb_port(self, api_client, route):
        with patch("amiberry_mcp.http_server.launch_and_store") as launch:
            response = await api_client.post(
                route, json={"model": "A500", "gdb_port": 70000}
            )

        assert response.status_code == 422
        launch.assert_not_called()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
