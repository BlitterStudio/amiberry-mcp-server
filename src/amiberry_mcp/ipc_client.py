"""
IPC client for Amiberry runtime control.

Supports:
- Unix domain sockets (Linux, macOS, FreeBSD)
- Windows named pipes (Windows)
- D-Bus (Linux only, when available)

The client automatically chooses the best available transport. Both the Unix
socket and the Windows pipe carry the same line protocol.
"""

import asyncio
import base64
import importlib
import ntpath
import os
import sys
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .amiga_keymap import RAW_RETURN, US_KEYMAP, Keymap, Stroke
from .common import validate_gdb_port
from .monitor import apply_debug_status, parse_json_reply, validate_monitor_text

_MAX_RESPONSE_SIZE = 1024 * 1024
_PIPE_MISSING_GRACE_SECONDS = 0.25

if not hasattr(asyncio, "open_unix_connection"):

    async def _unsupported_open_unix_connection(
        *args: Any, **kwargs: Any
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        raise OSError("Unix sockets are not supported on this platform")

    asyncio.open_unix_connection = _unsupported_open_unix_connection  # type: ignore[attr-defined]

# Check for D-Bus support (Linux only)
_dbus_available, DBusAddress, new_method_call, open_dbus_connection = (
    False,
    None,
    None,
    None,
)
if sys.platform == "linux":
    try:
        jeepney_module = importlib.import_module("jeepney")
        jeepney_asyncio_module = importlib.import_module("jeepney.io.asyncio")
        DBusAddress = jeepney_module.DBusAddress
        new_method_call = jeepney_module.new_method_call
        open_dbus_connection = jeepney_asyncio_module.open_dbus_connection
        _dbus_available = True
    except ImportError:
        pass

DBUS_AVAILABLE = _dbus_available

# Endpoint selection - Windows uses named pipes, other platforms Unix sockets
IS_WINDOWS = sys.platform == "win32"
_WINDOWS_PIPE_ROOT = "\\\\.\\pipe\\"

# Socket paths - cache base directory
_SOCKET_BASE_DIR = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"


def _get_socket_path(instance: int = 0) -> str:
    """Generate the endpoint name for a given instance number.

    On Windows this is the named pipe ``\\\\.\\pipe\\amiberry`` (further
    instances ``amiberry_1`` .. ``amiberry_9``); elsewhere the Unix socket
    path inside ``$XDG_RUNTIME_DIR`` or ``/tmp``.
    """
    if IS_WINDOWS:
        suffix = "" if instance == 0 else f"_{instance}"
        return f"{_WINDOWS_PIPE_ROOT}amiberry{suffix}"
    if instance == 0:
        return os.path.join(_SOCKET_BASE_DIR, "amiberry.sock")
    else:
        return os.path.join(_SOCKET_BASE_DIR, f"amiberry_{instance}.sock")


def _windows_pipe_names() -> set[str]:
    """Return the lowercased names currently registered in the pipe namespace.

    Opening a pipe name (``CreateFile``) connects to it, and even
    ``os.path.exists()``/``os.stat()`` on a pipe name opens a client
    connection. Listing ``\\\\.\\pipe\\`` is the only probe that does not
    touch the pipe itself.
    """
    try:
        return {name.lower() for name in os.listdir(_WINDOWS_PIPE_ROOT)}
    except OSError:
        return set()


def _windows_pipe_exists(path: str) -> bool:
    """Check a pipe name against the namespace listing, retrying briefly.

    The pipe-namespace listing is best-effort and can miss live names for a
    moment, so probe a few times before reporting that a pipe is gone.
    """
    name = ntpath.basename(path).lower()
    for _attempt in range(3):
        if name in _windows_pipe_names():
            return True
        time.sleep(0.02)
    return False


def _endpoint_exists(path: str) -> bool:
    """Check whether an Amiberry endpoint exists without connecting to it."""
    if IS_WINDOWS:
        return _windows_pipe_exists(path)
    return os.path.exists(path)


def _find_socket_path() -> str:
    """Find the first available Amiberry endpoint (supports multiple instances)."""
    for instance in range(10):
        path = _get_socket_path(instance)
        if _endpoint_exists(path):
            return path

    # Fall back to default path even if it doesn't exist
    return _get_socket_path(0)


# D-Bus constants
DBUS_INTERFACE = "com.blitterstudio.amiberry"
DBUS_PATH = "/"


class IPCError(Exception):
    """Base exception for IPC errors."""

    pass


class IPCConnectionError(IPCError):
    """Failed to connect to Amiberry."""

    pass


class CommandError(IPCError):
    """Command execution failed."""

    pass


class DisplayMode(str, Enum):
    """Display source represented by an actionable screenshot."""

    NATIVE = "native"
    RTG = "rtg"


class Renderer(str, Enum):
    """Renderer that produced an actionable screenshot."""

    SDL = "sdl"
    OPENGL = "opengl"
    VULKAN = "vulkan"


class TabletMode(str, Enum):
    """Amiberry tablet-mode preference values."""

    OFF = "off"
    MOUSEHACK = "mousehack"
    REAL = "real"


class MouseUntrapMode(str, Enum):
    """Amiberry mouse-untrap preference values."""

    OFF = "off"
    MIDDLE = "middle"
    MAGIC = "magic"
    BOTH = "both"


class GuardedInputReason(str, Enum):
    """Stable guarded-input result reasons from Amiberry."""

    NONE = "none"
    GEOMETRY_INVALID = "geometry_invalid"
    RUNTIME_MISMATCH = "runtime_mismatch"
    GEOMETRY_REVISION_MISMATCH = "geometry_revision_mismatch"
    MONITOR_MISMATCH = "monitor_mismatch"
    INPUT_CONFIG_REVISION_MISMATCH = "input_config_revision_mismatch"
    FOCUS_NOT_READY = "focus_not_ready"
    SETTINGS_INCOMPATIBLE = "settings_incompatible"
    COORDINATE_OUT_OF_BOUNDS = "coordinate_out_of_bounds"
    UNSUPPORTED_BUTTON_MASK = "unsupported_button_mask"
    INPUT_REJECTED = "input_rejected"
    MALFORMED_REQUEST = "malformed_request"


class ConfigUpdateReason(str, Enum):
    """Stable compare-and-set input configuration result reasons."""

    NONE = "none"
    INPUT_CONFIG_CONFLICT = "input_config_conflict"
    MALFORMED_REQUEST = "malformed_request"


@dataclass(frozen=True)
class TypedText:
    """Outcome of typing a string: what was typed and what could not be."""

    typed: int
    skipped_count: int
    skipped_chars: str  # each skipped character once, in order of first use

    def describe_skipped(self) -> str:
        """Name the skipped characters, e.g. "'€', U+0007"."""
        names = [
            repr(c) if c.isprintable() else f"U+{ord(c):04X}"
            for c in self.skipped_chars
        ]
        return ", ".join(names)


@dataclass(frozen=True)
class ClipboardState:
    """Whether the guest clipboard is ready and has text still waiting."""

    ready: bool
    pending: bool


@dataclass(frozen=True)
class GdbServerStatus:
    """State of Amiberry's GDB remote server.

    ``enabled`` is the preference, ``listening`` says whether the listener
    socket is open, and ``connected`` whether a GDB client is attached.
    ``error`` is Amiberry's listen failure text, when it reports one.
    """

    enabled: bool
    port: int
    listening: bool
    connected: bool
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return the fields as a JSON-ready dictionary."""
        result: dict[str, Any] = {
            "enabled": self.enabled,
            "port": self.port,
            "listening": self.listening,
            "connected": self.connected,
        }
        if self.error:
            result["error"] = self.error
        return result

    def connect_hint(self) -> str:
        """Return the GDB commands that attach to the server on its port."""
        return (
            "Connect with m68k-amigaos-gdb, m68k-elf-gdb or gdb-multiarch: "
            "set endian big, set architecture m68k, "
            f"target remote 127.0.0.1:{self.port}"
        )

    def summary(self) -> str:
        """Describe the state in one sentence for a person or an assistant."""
        if not self.enabled:
            return f"GDB server is disabled (port {self.port})."
        if self.connected:
            return (
                f"GDB server is enabled on port {self.port} and a client is connected."
            )
        if self.listening:
            return f"GDB server is listening on 127.0.0.1:{self.port}."
        reason = (
            f" Amiberry reports: {self.error}."
            if self.error
            else " The port may already be in use, or the emulation is not running."
        )
        return f"GDB server is enabled on port {self.port} but not listening.{reason}"


def _gdb_error(command: str, data: list[str]) -> CommandError:
    """Turn a failed GDB server command into an error that says what to do."""
    detail = "\t".join(data) if data else "unknown error"
    if detail.lower().startswith("unknown command"):
        return CommandError(
            f"This Amiberry does not support {command}. It needs an Amiberry "
            "build with the GDB_SERVER_* IPC commands. On Amiberry 8.4.1 or "
            "later the GDB server can still be enabled at launch (the gdb_port "
            "launch argument, or -s debugging_features=gdbserver -s "
            "gdb_port=<port>) or in the GUI's Miscellaneous panel."
        )
    return CommandError(f"{command} failed: {detail}")


def _parse_gdb_flag(fields: dict[str, str], name: str) -> bool:
    """Parse a ``0``/``1`` flag from a GDB_SERVER_STATUS reply."""
    if name not in fields:
        raise CommandError(f"GDB_SERVER_STATUS reply has no {name} field")
    value = fields[name]
    if value not in ("0", "1"):
        raise CommandError(f"Invalid flag for {name}: {value!r}")
    return value == "1"


def _parse_gdb_status(data: list[str]) -> GdbServerStatus:
    """Build a ``GdbServerStatus`` from ``GDB_SERVER_STATUS`` reply fields."""
    fields = _parse_kv_response(data)
    if "port" not in fields:
        raise CommandError("GDB_SERVER_STATUS reply has no port field")
    return GdbServerStatus(
        enabled=_parse_gdb_flag(fields, "enabled"),
        port=_parse_strict_int(fields, "port", minimum=0, maximum=65535),
        listening=_parse_gdb_flag(fields, "listening"),
        connected=_parse_gdb_flag(fields, "connected"),
        error=fields.get("error") or None,
    )


_RAW_RIGHT_AMIGA = 0x67
_RAW_V = 0x34
_CLIPBOARD_POLL_INTERVAL = 0.05


def _clipboard_error(command: str, data: list[str]) -> CommandError:
    """Turn a failed clipboard command into an error that says what to do."""
    detail = "\t".join(data) if data else "unknown error"
    if detail.lower().startswith("unknown command"):
        return CommandError(
            f"This Amiberry does not support {command}. "
            "Pasting needs a newer Amiberry build."
        )
    hint = ""
    if any(word in detail.lower() for word in ("clipboard", "sharing", "ready")):
        hint = (
            " Pasting needs clipboard sharing enabled and the uae boot ROM"
            " loaded in the guest."
        )
    return CommandError(f"{command} failed: {detail}.{hint}")


@dataclass(frozen=True)
class ActionableCaptureGeometry:
    """Geometry and identity bound to one actionable screenshot image."""

    schema_version: int
    path: str
    runtime_id: str
    capture_nonce: str
    geometry_revision: int
    monitor_id: int
    display_mode: DisplayMode
    renderer: Renderer
    image_width: int
    image_height: int
    source_x: int
    source_y: int
    source_width: int
    source_height: int
    viewport_x: int
    viewport_y: int
    viewport_width: int
    viewport_height: int
    window_width: int
    window_height: int


@dataclass(frozen=True)
class ActionableScreenshotResult:
    """Screenshot result with optional actionable geometry for old Amiberry."""

    path: str
    geometry: ActionableCaptureGeometry | None

    @property
    def actionable(self) -> bool:
        """Return whether strict actionable geometry accompanied the image."""
        return self.geometry is not None


@dataclass(frozen=True)
class AutomationState:
    """Current GUI automation capability, geometry, input, and focus state."""

    schema_version: int
    runtime_id: str
    geometry_revision: int
    monitor_id: int
    geometry_valid: bool
    pending_tablet_mode: TabletMode
    effective_tablet_mode: TabletMode
    pending_mouse_untrap: MouseUntrapMode
    effective_mouse_untrap: MouseUntrapMode
    pending_effective_diverged: bool
    input_config_revision: int
    focus_ready: bool
    supported_button_mask: int
    button_mask: int


@dataclass(frozen=True)
class AutomationConfigResponse:
    """Result and observed state of a configuration compare-and-set."""

    schema_version: int
    applied: bool
    reason: ConfigUpdateReason
    pending_tablet_mode: TabletMode
    effective_tablet_mode: TabletMode
    pending_mouse_untrap: MouseUntrapMode
    effective_mouse_untrap: MouseUntrapMode
    pending_effective_diverged: bool
    input_config_revision: int


@dataclass(frozen=True)
class GuardedInputResponse:
    """Result of an identity-guarded complete mouse-state assignment."""

    schema_version: int
    applied: bool
    reason: GuardedInputReason
    runtime_id: str
    geometry_revision: int
    monitor_id: int
    input_config_revision: int
    button_mask: int
    x: int | None
    y: int | None


@dataclass(frozen=True)
class ReleaseMouseButtonsResponse:
    """Observed mouse-button mask after an unconditional release attempt."""

    schema_version: int
    confirmed: bool
    button_mask: int


_CAPTURE_FIELDS = frozenset(
    {
        "schema_version",
        "path",
        "runtime_id",
        "capture_nonce",
        "geometry_revision",
        "monitor_id",
        "display_mode",
        "renderer",
        "image_width",
        "image_height",
        "source_x",
        "source_y",
        "source_width",
        "source_height",
        "viewport_x",
        "viewport_y",
        "viewport_width",
        "viewport_height",
        "window_width",
        "window_height",
    }
)
_INPUT_CONFIG_FIELDS = frozenset(
    {
        "pending_tablet_mode",
        "effective_tablet_mode",
        "pending_mouse_untrap",
        "effective_mouse_untrap",
        "pending_effective_diverged",
        "input_config_revision",
    }
)
_AUTOMATION_STATE_FIELDS = frozenset(
    {
        "schema_version",
        "runtime_id",
        "geometry_revision",
        "monitor_id",
        "geometry_valid",
        *_INPUT_CONFIG_FIELDS,
        "focus_ready",
        "supported_button_mask",
        "button_mask",
    }
)
_GUARDED_INPUT_FIELDS = frozenset(
    {
        "schema_version",
        "applied",
        "reason",
        "runtime_id",
        "geometry_revision",
        "monitor_id",
        "input_config_revision",
        "button_mask",
    }
)


def _parse_strict_fields(
    data: list[str],
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
) -> dict[str, str]:
    """Parse a fixed key/value schema without silently accepting drift."""
    fields: dict[str, str] = {}
    allowed = required | optional
    for item in data:
        if "=" not in item:
            raise CommandError(f"Malformed IPC response field: {item!r}")
        key, value = item.split("=", 1)
        if key not in allowed:
            raise CommandError(f"Unknown IPC response field: {key!r}")
        if key in fields:
            raise CommandError(f"Duplicate IPC response field: {key!r}")
        fields[key] = value

    missing = required - fields.keys()
    if missing:
        raise CommandError(f"Missing IPC response fields: {', '.join(sorted(missing))}")
    return fields


def _parse_schema_version(fields: dict[str, str]) -> int:
    """Require the only currently supported automation schema version."""
    if fields["schema_version"] != "1":
        raise CommandError(
            f"Unsupported IPC schema version: {fields['schema_version']!r}"
        )
    return 1


def _parse_strict_int(
    fields: dict[str, str],
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """Parse an ASCII decimal integer and enforce its protocol bounds."""
    value = fields[name]
    unsigned = value
    if value.startswith("-"):
        unsigned = value[1:]
    if not unsigned or not unsigned.isascii() or not unsigned.isdecimal():
        raise CommandError(f"Invalid integer for {name}: {value!r}")
    parsed = int(value)
    if minimum is not None and parsed < minimum:
        raise CommandError(f"{name} is below its minimum of {minimum}")
    if maximum is not None and parsed > maximum:
        raise CommandError(f"{name} exceeds its maximum of {maximum}")
    return parsed


def _parse_bool(fields: dict[str, str], name: str) -> bool:
    """Parse the protocol's canonical lowercase boolean values."""
    value = fields[name]
    if value == "true":
        return True
    if value == "false":
        return False
    raise CommandError(f"Invalid boolean for {name}: {value!r}")


def _parse_enum(enum_type: type[Enum], fields: dict[str, str], name: str) -> Any:
    """Parse a fixed string enum, translating enum drift into a protocol error."""
    try:
        return enum_type(fields[name])
    except ValueError as e:
        raise CommandError(f"Invalid value for {name}: {fields[name]!r}") from e


def _require_nonempty(fields: dict[str, str], name: str) -> str:
    """Return a nonempty protocol value without ASCII control characters."""
    value = fields[name]
    if not value or any(character in value for character in "\t\r\n"):
        raise CommandError(f"Invalid empty or controlled value for {name}")
    return value


def _parse_actionable_capture(data: list[str]) -> ActionableCaptureGeometry:
    """Parse and validate a complete actionable screenshot response."""
    fields = _parse_strict_fields(data, _CAPTURE_FIELDS)
    schema_version = _parse_schema_version(fields)
    geometry_revision = _parse_strict_int(
        fields, "geometry_revision", minimum=0, maximum=2**64 - 1
    )
    int_max = 2**31 - 1
    monitor_id = _parse_strict_int(fields, "monitor_id", minimum=0, maximum=int_max)
    image_width = _parse_strict_int(fields, "image_width", minimum=1, maximum=int_max)
    image_height = _parse_strict_int(fields, "image_height", minimum=1, maximum=int_max)
    source_x = _parse_strict_int(fields, "source_x", minimum=0, maximum=int_max)
    source_y = _parse_strict_int(fields, "source_y", minimum=0, maximum=int_max)
    source_width = _parse_strict_int(fields, "source_width", minimum=1, maximum=int_max)
    source_height = _parse_strict_int(
        fields, "source_height", minimum=1, maximum=int_max
    )
    viewport_x = _parse_strict_int(fields, "viewport_x", minimum=0, maximum=int_max)
    viewport_y = _parse_strict_int(fields, "viewport_y", minimum=0, maximum=int_max)
    viewport_width = _parse_strict_int(
        fields, "viewport_width", minimum=1, maximum=int_max
    )
    viewport_height = _parse_strict_int(
        fields, "viewport_height", minimum=1, maximum=int_max
    )
    window_width = _parse_strict_int(fields, "window_width", minimum=1, maximum=int_max)
    window_height = _parse_strict_int(
        fields, "window_height", minimum=1, maximum=int_max
    )

    if source_x + source_width > image_width or source_y + source_height > image_height:
        raise CommandError("Actionable source rectangle exceeds the image bounds")
    if (
        viewport_x + viewport_width > window_width
        or viewport_y + viewport_height > window_height
    ):
        raise CommandError("Actionable viewport exceeds the window bounds")

    return ActionableCaptureGeometry(
        schema_version=schema_version,
        path=_require_nonempty(fields, "path"),
        runtime_id=_require_nonempty(fields, "runtime_id"),
        capture_nonce=_require_nonempty(fields, "capture_nonce"),
        geometry_revision=geometry_revision,
        monitor_id=monitor_id,
        display_mode=_parse_enum(DisplayMode, fields, "display_mode"),
        renderer=_parse_enum(Renderer, fields, "renderer"),
        image_width=image_width,
        image_height=image_height,
        source_x=source_x,
        source_y=source_y,
        source_width=source_width,
        source_height=source_height,
        viewport_x=viewport_x,
        viewport_y=viewport_y,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        window_width=window_width,
        window_height=window_height,
    )


def _parse_input_config_fields(
    fields: dict[str, str],
) -> tuple[TabletMode, TabletMode, MouseUntrapMode, MouseUntrapMode, bool, int]:
    """Parse the six shared input-configuration fields and invariants."""
    pending_tablet = _parse_enum(TabletMode, fields, "pending_tablet_mode")
    effective_tablet = _parse_enum(TabletMode, fields, "effective_tablet_mode")
    pending_untrap = _parse_enum(MouseUntrapMode, fields, "pending_mouse_untrap")
    effective_untrap = _parse_enum(MouseUntrapMode, fields, "effective_mouse_untrap")
    diverged = _parse_bool(fields, "pending_effective_diverged")
    expected_diverged = (
        pending_tablet != effective_tablet or pending_untrap != effective_untrap
    )
    if diverged != expected_diverged:
        raise CommandError("Contradictory pending/effective divergence flag")
    revision = _parse_strict_int(
        fields, "input_config_revision", minimum=0, maximum=2**64 - 1
    )
    return (
        pending_tablet,
        effective_tablet,
        pending_untrap,
        effective_untrap,
        diverged,
        revision,
    )


def _parse_automation_state(data: list[str]) -> AutomationState:
    """Parse a complete GUI automation state response."""
    fields = _parse_strict_fields(data, _AUTOMATION_STATE_FIELDS)
    input_fields = _parse_input_config_fields(fields)
    supported_button_mask = _parse_strict_int(
        fields, "supported_button_mask", minimum=0
    )
    if supported_button_mask != 7:
        raise CommandError(
            f"Unsupported GUI button mask capability: {supported_button_mask}"
        )
    button_mask = _parse_strict_int(fields, "button_mask", minimum=0, maximum=7)
    monitor_id = _parse_strict_int(fields, "monitor_id", minimum=-1, maximum=2**31 - 1)
    geometry_valid = _parse_bool(fields, "geometry_valid")
    if geometry_valid and monitor_id < 0:
        raise CommandError("Valid automation geometry requires an active monitor")

    return AutomationState(
        schema_version=_parse_schema_version(fields),
        runtime_id=_require_nonempty(fields, "runtime_id"),
        geometry_revision=_parse_strict_int(
            fields, "geometry_revision", minimum=0, maximum=2**64 - 1
        ),
        monitor_id=monitor_id,
        geometry_valid=geometry_valid,
        pending_tablet_mode=input_fields[0],
        effective_tablet_mode=input_fields[1],
        pending_mouse_untrap=input_fields[2],
        effective_mouse_untrap=input_fields[3],
        pending_effective_diverged=input_fields[4],
        input_config_revision=input_fields[5],
        focus_ready=_parse_bool(fields, "focus_ready"),
        supported_button_mask=supported_button_mask,
        button_mask=button_mask,
    )


def _parse_automation_config_response(
    success: bool, data: list[str]
) -> AutomationConfigResponse:
    """Parse a configuration compare-and-set response and status."""
    required = frozenset({"schema_version", "reason", *_INPUT_CONFIG_FIELDS})
    fields = _parse_strict_fields(data, required)
    input_fields = _parse_input_config_fields(fields)
    reason = _parse_enum(ConfigUpdateReason, fields, "reason")
    if success != (reason is ConfigUpdateReason.NONE):
        raise CommandError("Configuration status contradicts its result reason")
    return AutomationConfigResponse(
        schema_version=_parse_schema_version(fields),
        applied=success,
        reason=reason,
        pending_tablet_mode=input_fields[0],
        effective_tablet_mode=input_fields[1],
        pending_mouse_untrap=input_fields[2],
        effective_mouse_untrap=input_fields[3],
        pending_effective_diverged=input_fields[4],
        input_config_revision=input_fields[5],
    )


def _parse_guarded_input_response(
    success: bool, data: list[str]
) -> GuardedInputResponse:
    """Parse a guarded input response with conditional applied coordinates."""
    fields = _parse_strict_fields(data, _GUARDED_INPUT_FIELDS, frozenset({"x", "y"}))
    applied = _parse_bool(fields, "applied")
    reason = _parse_enum(GuardedInputReason, fields, "reason")
    if success != applied:
        raise CommandError("Guarded input status contradicts its applied field")
    if applied != (reason is GuardedInputReason.NONE):
        raise CommandError("Guarded input applied field contradicts its reason")
    has_x = "x" in fields
    has_y = "y" in fields
    if applied != (has_x and has_y) or has_x != has_y:
        raise CommandError("Guarded input coordinates contradict its applied status")
    x = _parse_strict_int(fields, "x", minimum=0) if has_x else None
    y = _parse_strict_int(fields, "y", minimum=0) if has_y else None
    return GuardedInputResponse(
        schema_version=_parse_schema_version(fields),
        applied=applied,
        reason=reason,
        runtime_id=_require_nonempty(fields, "runtime_id"),
        geometry_revision=_parse_strict_int(
            fields, "geometry_revision", minimum=0, maximum=2**64 - 1
        ),
        monitor_id=_parse_strict_int(
            fields, "monitor_id", minimum=0, maximum=2**31 - 1
        ),
        input_config_revision=_parse_strict_int(
            fields, "input_config_revision", minimum=0, maximum=2**64 - 1
        ),
        button_mask=_parse_strict_int(fields, "button_mask", minimum=0, maximum=7),
        x=x,
        y=y,
    )


def _parse_release_response(
    success: bool, data: list[str]
) -> ReleaseMouseButtonsResponse:
    """Parse release confirmation without treating an error as cleanup."""
    fields = _parse_strict_fields(data, frozenset({"schema_version", "button_mask"}))
    button_mask = _parse_strict_int(fields, "button_mask", minimum=0, maximum=7)
    confirmed = success and button_mask == 0
    if success != (button_mask == 0):
        raise CommandError("Release status contradicts the observed button mask")
    return ReleaseMouseButtonsResponse(
        schema_version=_parse_schema_version(fields),
        confirmed=confirmed,
        button_mask=button_mask,
    )


def _safe_int(value: str, default: int = 0) -> int:
    """Convert a string to int, returning default on failure."""
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def _parse_kv_response(data: list[str], coerce_bools: bool = False) -> dict[str, Any]:
    """Parse a list of 'key=value' strings into a dictionary.

    Args:
        data: List of tab-delimited response items from IPC.
        coerce_bools: If True, convert "true"/"false" strings to bool values.
    """
    result: dict[str, Any] = {}
    for item in data:
        if "=" in item:
            key, value = item.split("=", 1)
            if coerce_bools:
                if value.lower() == "true":
                    value = True
                elif value.lower() == "false":
                    value = False
            result[key] = value
    return result


# Mode lookup tables (avoid recreating per call)
_SCALING_MODE_MAP = {"auto": -1, "nearest": 0, "linear": 1, "integer": 2}
_LINE_MODE_MAP = {"single": 0, "none": 0, "double": 1, "doubled": 1, "scanlines": 2}
_RESOLUTION_MODE_MAP = {
    "lores": 0,
    "low": 0,
    "hires": 1,
    "high": 1,
    "superhires": 2,
    "super": 2,
}

# Amiga keyboard scancode mapping
# Maps friendly key names to Amiga hardware scancodes (0x00-0x67)
AMIGA_KEY_MAP: dict[str, int] = {
    # Row 0 - number row
    "backquote": 0x00,
    "tilde": 0x00,
    "grave": 0x00,
    "1": 0x01,
    "2": 0x02,
    "3": 0x03,
    "4": 0x04,
    "5": 0x05,
    "6": 0x06,
    "7": 0x07,
    "8": 0x08,
    "9": 0x09,
    "0": 0x0A,
    "minus": 0x0B,
    "equals": 0x0C,
    "backslash": 0x0D,
    # Row 1 - QWERTY row
    "q": 0x10,
    "w": 0x11,
    "e": 0x12,
    "r": 0x13,
    "t": 0x14,
    "y": 0x15,
    "u": 0x16,
    "i": 0x17,
    "o": 0x18,
    "p": 0x19,
    "leftbracket": 0x1A,
    "rightbracket": 0x1B,
    # Row 2 - ASDF row
    "a": 0x20,
    "s": 0x21,
    "d": 0x22,
    "f": 0x23,
    "g": 0x24,
    "h": 0x25,
    "j": 0x26,
    "k": 0x27,
    "l": 0x28,
    "semicolon": 0x29,
    "quote": 0x2A,
    "hash": 0x2B,
    # Row 3 - ZXCV row
    "lessthan": 0x30,
    "z": 0x31,
    "x": 0x32,
    "c": 0x33,
    "v": 0x34,
    "b": 0x35,
    "n": 0x36,
    "m": 0x37,
    "comma": 0x38,
    "period": 0x39,
    "slash": 0x3A,
    # Special keys
    "space": 0x40,
    "backspace": 0x41,
    "tab": 0x42,
    "numpad_enter": 0x43,
    "return": 0x44,
    "enter": 0x44,
    "escape": 0x45,
    "esc": 0x45,
    "delete": 0x46,
    "del": 0x46,
    # Numpad
    "numpad_0": 0x0F,
    "numpad_1": 0x1D,
    "numpad_2": 0x1E,
    "numpad_3": 0x1F,
    "numpad_4": 0x2D,
    "numpad_5": 0x2E,
    "numpad_6": 0x2F,
    "numpad_7": 0x3D,
    "numpad_8": 0x3E,
    "numpad_9": 0x3F,
    "numpad_period": 0x3C,
    "numpad_minus": 0x4A,
    "numpad_lparen": 0x5A,
    "numpad_rparen": 0x5B,
    "numpad_divide": 0x5C,
    "numpad_multiply": 0x5D,
    "numpad_plus": 0x5E,
    # Cursor keys
    "up": 0x4C,
    "down": 0x4D,
    "right": 0x4E,
    "left": 0x4F,
    # Function keys
    "f1": 0x50,
    "f2": 0x51,
    "f3": 0x52,
    "f4": 0x53,
    "f5": 0x54,
    "f6": 0x55,
    "f7": 0x56,
    "f8": 0x57,
    "f9": 0x58,
    "f10": 0x59,
    # Modifier keys
    "left_shift": 0x60,
    "lshift": 0x60,
    "right_shift": 0x61,
    "rshift": 0x61,
    "caps_lock": 0x62,
    "capslock": 0x62,
    "ctrl": 0x63,
    "control": 0x63,
    "left_alt": 0x64,
    "lalt": 0x64,
    "alt": 0x64,
    "right_alt": 0x65,
    "ralt": 0x65,
    "left_amiga": 0x66,
    "lamiga": 0x66,
    "right_amiga": 0x67,
    "ramiga": 0x67,
    "help": 0x5F,
}


def resolve_key_name(key: str) -> int:
    """
    Resolve a key name to its Amiga scancode.

    Accepts friendly names (e.g. 'space', 'return', 'f1', 'a') or
    numeric codes as strings (e.g. '0x44', '68').

    Args:
        key: Key name or numeric code string.

    Returns:
        Amiga scancode (0-127).

    Raises:
        ValueError: If the key name is not recognized.
    """
    normalized = key.strip().lower()

    # Try as a friendly name first
    if normalized in AMIGA_KEY_MAP:
        return AMIGA_KEY_MAP[normalized]

    # Try as a numeric value (decimal or hex)
    try:
        code = int(normalized, 0)
        if 0 <= code <= 127:
            return code
        raise ValueError(f"Keycode {code} out of range (0-127)")
    except ValueError as e:
        if "out of range" in str(e):
            raise
        pass

    raise ValueError(
        f"Unknown key: '{key}'. Use a name (e.g. 'space', 'return', 'f1') "
        f"or a numeric code (0-127). Available names: "
        f"{', '.join(sorted(set(AMIGA_KEY_MAP.keys())))}"
    )


class AmiberryIPCClient:
    """
    Async IPC client for Amiberry runtime control.

    Supports Unix sockets (Linux, macOS, FreeBSD), Windows named pipes
    (Windows), and D-Bus (Linux). Automatically selects the best available
    transport.
    """

    def __init__(
        self,
        prefer_dbus: bool = True,
        socket_path: str | None = None,
        instance: int | None = None,
    ):
        """
        Initialize the IPC client.

        Args:
            prefer_dbus: If True and on Linux with D-Bus available, prefer D-Bus
                        over Unix sockets. Set to False to always use sockets.
            socket_path: Explicit socket path. If None, auto-discovers the first
                        available Amiberry instance.
            instance: Specific instance number to connect to. Overrides auto-discovery.
        """
        self._prefer_dbus = prefer_dbus and DBUS_AVAILABLE
        self._instance = instance

        if socket_path:
            self._socket_path = socket_path
        elif instance is not None:
            self._socket_path = _get_socket_path(instance)
        else:
            self._socket_path = _find_socket_path()

        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._connection_lock = asyncio.Lock()
        # Held across a whole typing or paste sequence, so two callers on one
        # instance cannot interleave keystrokes or replace each other's
        # clipboard text before it is pasted.
        self._input_lock = asyncio.Lock()

    async def __aenter__(self) -> "AmiberryIPCClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        async with self._connection_lock:
            await self._close_socket_connection()

    async def _close_socket_connection(self) -> None:
        if self._writer is not None:
            await self._close_command_writer(self._writer)

        self._writer = None
        self._reader = None

    async def _ensure_socket_connection(self, timeout: float) -> None:
        if self._writer is not None and self._reader is not None:
            if not self._writer.is_closing():
                return

            await self._close_socket_connection()

        self._reader, self._writer = await self._open_command_stream(timeout)

    async def _open_command_stream(
        self, timeout: float
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open one command stream to the configured endpoint.

        On Windows this is the named-pipe transport (see
        ``_open_windows_pipe_stream``); elsewhere ``asyncio.open_unix_connection``.
        """
        if IS_WINDOWS:
            return await self._open_windows_pipe_stream(timeout)
        return await asyncio.wait_for(
            asyncio.open_unix_connection(self._socket_path),
            timeout=timeout,
        )

    async def _open_windows_pipe_stream(
        self, timeout: float
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open the Windows named pipe using the proactor event loop.

        ``create_pipe_connection`` retries ``ERROR_PIPE_BUSY`` for as long as
        Amiberry needs to recreate a listening pipe instance (it does so
        within a frame of each connection); ``wait_for`` bounds that retry to
        the connect timeout. ``FileNotFoundError`` is retried briefly as
        well, because the pipe-name lookup can transiently miss a live pipe
        while instances rotate.

        Raises:
            IPCConnectionError: If the running loop is not a
                ProactorEventLoop, which is the only asyncio loop that
                supports named pipes on Windows.
        """
        loop = asyncio.get_running_loop()
        if not isinstance(loop, asyncio.ProactorEventLoop):
            raise IPCConnectionError(
                "The Windows named-pipe transport requires a ProactorEventLoop "
                f"(got {type(loop).__name__}). Ensure no dependency forces "
                "WindowsSelectorEventLoopPolicy."
            )
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        missing_grace_deadline = loop.time() + _PIPE_MISSING_GRACE_SECONDS
        while True:
            try:
                transport, _ = await loop.create_pipe_connection(
                    lambda: protocol, self._socket_path
                )
                break
            except FileNotFoundError:
                if loop.time() >= missing_grace_deadline:
                    raise
                await asyncio.sleep(0.02)
        return reader, asyncio.StreamWriter(transport, protocol, reader, loop)

    @property
    def transport(self) -> str:
        """Return the transport type that will be used."""
        if self._prefer_dbus:
            return "dbus"
        return "socket"

    def is_available(self) -> bool:
        """Check if Amiberry IPC is available."""
        if self._prefer_dbus:
            # For D-Bus, we'd need to actually try connecting
            # For now, just return True if D-Bus is available
            return DBUS_AVAILABLE
        else:
            return _endpoint_exists(self._socket_path)

    async def _send_socket_command(
        self, command: str, *args: str, timeout: float = 5.0
    ) -> tuple[bool, list[str]]:
        """Send a command over the socket transport and return the response."""
        socket_path = self._socket_path

        if not IS_WINDOWS and not _endpoint_exists(socket_path):
            # On Windows the pipe-namespace listing is only advisory; the
            # connect attempt below reports a missing pipe reliably.
            raise IPCConnectionError(
                f"Socket not found at {socket_path}. Is Amiberry running with USE_IPC_SOCKET?"
            )

        # Build message: COMMAND\tARG1\tARG2...\n
        # Sanitize arguments to prevent protocol injection via tab/newline
        sanitized_args = [
            str(a).replace("\t", "").replace("\n", "").replace("\r", "") for a in args
        ]
        parts = [command.upper()] + sanitized_args
        message = "\t".join(parts) + "\n"

        reconnect_errors = (
            BrokenPipeError,
            ConnectionResetError,
            ConnectionError,
            asyncio.IncompleteReadError,
        )

        async with self._connection_lock:
            first_reconnect_error: Exception | None = None

            for _attempt in range(2):
                command_written = False
                try:
                    await self._ensure_socket_connection(timeout)

                    if self._writer is None or self._reader is None:
                        raise IPCConnectionError("Socket connection is not available")

                    # Send command
                    self._writer.write(message.encode("utf-8"))
                    command_written = True
                    await self._writer.drain()

                    # Read response (limit to 1MB to prevent memory exhaustion)
                    response = await asyncio.wait_for(
                        self._reader.readline(), timeout=timeout
                    )
                    if not response:
                        await self._close_socket_connection()
                        return False, ["Empty response"]
                    if len(response) > _MAX_RESPONSE_SIZE:
                        response = response[:_MAX_RESPONSE_SIZE]

                    # Parse response
                    response_str = response.decode("utf-8").rstrip("\n\r")
                    if not response_str:
                        return False, ["Empty response"]

                    parts = response_str.split("\t")
                    success = parts[0] == "OK"
                    data = parts[1:] if len(parts) > 1 else []

                    return success, data

                except asyncio.CancelledError:
                    if command_written:
                        await self._close_socket_connection()
                    raise
                except reconnect_errors as e:
                    await self._close_socket_connection()

                    if first_reconnect_error is None:
                        first_reconnect_error = e
                        continue

                    raise IPCConnectionError(
                        f"Socket error: {first_reconnect_error}"
                    ) from first_reconnect_error
                except asyncio.TimeoutError as e:
                    await self._close_socket_connection()
                    raise IPCConnectionError(
                        f"Connection to {socket_path} timed out"
                    ) from e
                except FileNotFoundError as e:
                    await self._close_socket_connection()
                    raise IPCConnectionError(
                        f"Socket not found at {socket_path}. "
                        "Is Amiberry running with USE_IPC_SOCKET?"
                    ) from e
                except IPCConnectionError:
                    raise
                except Exception as e:
                    await self._close_socket_connection()
                    raise IPCConnectionError(f"Socket error: {e}") from e

        raise IPCConnectionError("Socket command failed")

    @staticmethod
    def _validate_automation_arg(argument: str) -> str:
        """Reject protocol delimiters instead of changing automation identity."""
        value = str(argument)
        if any(character in value for character in "\t\r\n"):
            raise ValueError("Automation IPC arguments cannot contain tabs or newlines")
        return value

    @staticmethod
    async def _close_command_writer(writer: asyncio.StreamWriter | Any) -> None:
        """Close one command-scoped writer, tolerating disconnect races."""
        try:
            writer.close()
            await writer.wait_closed()
        except OSError:
            pass

    async def _send_scoped_socket_command(
        self,
        command: str,
        *args: str,
        timeout: float = 5.0,
        retry_after_write: bool = False,
    ) -> tuple[bool, list[str]]:
        """Run one automation exchange and close it before returning.

        Every failure before ``write`` may retry once. Callers explicitly opt
        safe queries and idempotent operations into retry after an ambiguous
        write. A guarded input mutation never opts in, so it cannot be replayed.
        """
        safe_args = [self._validate_automation_arg(argument) for argument in args]
        message = "\t".join([command.upper(), *safe_args]) + "\n"
        retryable_errors = (
            BrokenPipeError,
            ConnectionResetError,
            ConnectionError,
            asyncio.IncompleteReadError,
            asyncio.TimeoutError,
            OSError,
        )

        async with self._connection_lock:
            # An idle persistent connection keeps Amiberry's handler polling.
            # Drop it before opening a one-command exchange so the emulator can
            # return to its event loop after this response is consumed.
            await self._close_socket_connection()
            first_error: BaseException | None = None
            last_error: BaseException | None = None

            for attempt in range(2):
                reader: asyncio.StreamReader | None = None
                writer: asyncio.StreamWriter | Any | None = None
                command_written = False
                try:
                    reader, writer = await self._open_command_stream(timeout)
                    writer.write(message.encode("utf-8"))
                    command_written = True
                    await writer.drain()
                    response = await asyncio.wait_for(
                        reader.readline(), timeout=timeout
                    )
                    if not response:
                        raise asyncio.IncompleteReadError(b"", None)
                    if len(response) > _MAX_RESPONSE_SIZE:
                        raise IPCConnectionError(
                            "Automation IPC response exceeds 1 MiB"
                        )

                    try:
                        response_str = response.decode("utf-8").rstrip("\n\r")
                    except UnicodeDecodeError as e:
                        raise IPCConnectionError(
                            "Automation IPC response is not valid UTF-8"
                        ) from e
                    if not response_str:
                        raise IPCConnectionError("Empty automation IPC response")
                    response_parts = response_str.split("\t")
                    if response_parts[0] not in {"OK", "ERROR"}:
                        raise IPCConnectionError(
                            f"Invalid automation IPC status: {response_parts[0]!r}"
                        )
                    return response_parts[0] == "OK", response_parts[1:]
                except asyncio.CancelledError:
                    # The local writer is always closed. The explicit branch
                    # documents that a post-write cancellation is ambiguous and
                    # must never be replayed by this exchange.
                    if command_written and writer is not None:
                        await self._close_command_writer(writer)
                        writer = None
                    raise
                except FileNotFoundError as e:
                    last_error = e
                    break
                except retryable_errors as e:
                    if first_error is None:
                        first_error = e
                    last_error = e
                    may_retry = attempt == 0 and (
                        not command_written or retry_after_write
                    )
                    if not may_retry:
                        break
                finally:
                    if writer is not None:
                        await self._close_command_writer(writer)

            if isinstance(last_error, IPCConnectionError):
                raise last_error
            if isinstance(last_error, FileNotFoundError):
                raise IPCConnectionError(
                    f"Socket not found at {self._socket_path}. "
                    "Is Amiberry running with USE_IPC_SOCKET?"
                ) from last_error
            error_detail = str(last_error or first_error or "unknown failure")
            if first_error is not None and last_error is not first_error:
                error_detail = f"{first_error}; retry failed: {error_detail}"
            raise IPCConnectionError(
                f"Automation socket error: {error_detail}"
            ) from last_error

    async def _send_dbus_command(
        self, method: str, *args: Any, timeout: float = 5.0
    ) -> tuple[bool, list[str]]:
        """Send a command over D-Bus and return the response."""
        if (
            not DBUS_AVAILABLE
            or open_dbus_connection is None
            or DBusAddress is None
            or new_method_call is None
        ):
            raise IPCConnectionError("D-Bus support not available")

        open_dbus_connection_fn = open_dbus_connection
        dbus_address_type = DBusAddress
        method_call_builder = new_method_call

        try:
            async with open_dbus_connection_fn(bus="SESSION") as conn:
                addr = dbus_address_type(
                    DBUS_PATH, bus_name=DBUS_INTERFACE, interface=DBUS_INTERFACE
                )

                # Build the method call
                msg = method_call_builder(addr, method)
                if args:
                    msg.body = args

                # Send and wait for reply
                reply = await asyncio.wait_for(
                    conn.send_and_get_reply(msg), timeout=timeout
                )

                # Parse reply - D-Bus returns boolean success
                if reply.body and len(reply.body) > 0:
                    success = bool(reply.body[0])
                    data = list(reply.body[1:]) if len(reply.body) > 1 else []
                    return success, [str(d) for d in data]
                return True, []

        except asyncio.TimeoutError as e:
            raise IPCConnectionError("D-Bus call timed out") from e
        except Exception as e:
            raise IPCConnectionError(f"D-Bus error: {e}") from e

    async def _send_command(
        self, command: str, *args: str, timeout: float = 5.0
    ) -> tuple[bool, list[str]]:
        """Send a command using the preferred transport."""
        if self._prefer_dbus:
            return await self._send_dbus_command(command, *args, timeout=timeout)
        else:
            return await self._send_socket_command(command, *args, timeout=timeout)

    # High-level API methods

    async def pause(self) -> bool:
        """Pause emulation."""
        success, _ = await self._send_command("PAUSE")
        return success

    async def resume(self) -> bool:
        """Resume emulation."""
        success, _ = await self._send_command("RESUME")
        return success

    async def reset(self, hard: bool = False) -> bool:
        """
        Reset emulation.

        Args:
            hard: If True, perform a hard reset. Otherwise soft/keyboard reset.
        """
        reset_type = "HARD" if hard else "SOFT"
        success, _ = await self._send_command("RESET", reset_type)
        return success

    async def quit(self) -> bool:
        """Quit Amiberry."""
        success, _ = await self._send_command("QUIT")
        return success

    async def screenshot(self, filename: str) -> bool:
        """
        Take a screenshot.

        Args:
            filename: Path where the screenshot should be saved.
        """
        success, _ = await self._send_command("SCREENSHOT", filename)
        return success

    async def capture_actionable_screenshot(
        self, filename: str
    ) -> ActionableScreenshotResult:
        """Capture an image with strict geometry when Amiberry supports it.

        Older Amiberry versions return one legacy path token even though they
        ignore the optional mode. Once a recognized metadata field appears, the
        complete schema is mandatory; partial metadata is never downgraded.
        """
        requested_path = self._validate_automation_arg(filename)
        if not requested_path:
            raise ValueError("Screenshot filename cannot be empty")
        success, data = await self._send_scoped_socket_command(
            "SCREENSHOT",
            requested_path,
            "ACTIONABLE",
            retry_after_write=True,
        )
        if not success:
            detail = "\t".join(data) if data else "unknown error"
            raise CommandError(f"Actionable screenshot failed: {detail}")

        if data == [requested_path]:
            legacy_path = data[0]
            if not legacy_path or any(
                character in legacy_path for character in "\t\r\n"
            ):
                raise CommandError("Malformed legacy screenshot path")
            return ActionableScreenshotResult(path=legacy_path, geometry=None)

        geometry = _parse_actionable_capture(data)
        if geometry.path != requested_path:
            raise CommandError("Actionable screenshot path differs from the request")
        return ActionableScreenshotResult(path=geometry.path, geometry=geometry)

    @staticmethod
    def _automation_int(
        value: int,
        name: str,
        *,
        minimum: int,
        maximum: int = 2**31 - 1,
    ) -> str:
        """Validate a caller-supplied integer before serializing it."""
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be an integer")
        if not minimum <= value <= maximum:
            raise ValueError(f"{name} must be between {minimum} and {maximum}")
        return str(value)

    async def _get_gui_automation_state(self) -> AutomationState:
        """Query automation state using a safely replayable scoped exchange."""
        success, data = await self._send_scoped_socket_command(
            "GET_GUI_AUTOMATION_STATE", retry_after_write=True
        )
        if not success:
            detail = "\t".join(data) if data else "unknown error"
            raise CommandError(f"Failed to get GUI automation state: {detail}")
        return _parse_automation_state(data)

    async def _set_gui_automation_config(
        self,
        expected_tablet_mode: TabletMode,
        expected_mouse_untrap: MouseUntrapMode,
        expected_input_config_revision: int,
        desired_tablet_mode: TabletMode,
        desired_mouse_untrap: MouseUntrapMode,
    ) -> AutomationConfigResponse:
        """Compare-and-set pending automation settings.

        Replaying this command is mutation-safe: its expected values and
        revision prevent a second write from overwriting intervening state.
        The returned response remains authoritative for whether this exchange
        acquired ownership.
        """
        try:
            expected_tablet = TabletMode(expected_tablet_mode)
            expected_untrap = MouseUntrapMode(expected_mouse_untrap)
            desired_tablet = TabletMode(desired_tablet_mode)
            desired_untrap = MouseUntrapMode(desired_mouse_untrap)
        except ValueError as e:
            raise ValueError("Invalid GUI automation configuration enum") from e
        revision = self._automation_int(
            expected_input_config_revision,
            "expected_input_config_revision",
            minimum=0,
            maximum=2**64 - 1,
        )
        success, data = await self._send_scoped_socket_command(
            "SET_GUI_AUTOMATION_CONFIG",
            expected_tablet.value,
            expected_untrap.value,
            revision,
            desired_tablet.value,
            desired_untrap.value,
            retry_after_write=False,
        )
        return _parse_automation_config_response(success, data)

    async def _send_mouse_abs_guarded(
        self,
        x: int,
        y: int,
        button_mask: int,
        runtime_id: str,
        geometry_revision: int,
        monitor_id: int,
        input_config_revision: int,
    ) -> GuardedInputResponse:
        """Assign complete pointer/button state without replaying ambiguity."""
        runtime = self._validate_automation_arg(runtime_id)
        if not runtime:
            raise ValueError("runtime_id cannot be empty")
        args = (
            self._automation_int(x, "x", minimum=0),
            self._automation_int(y, "y", minimum=0),
            self._automation_int(button_mask, "button_mask", minimum=0, maximum=7),
            runtime,
            self._automation_int(
                geometry_revision,
                "geometry_revision",
                minimum=0,
                maximum=2**64 - 1,
            ),
            self._automation_int(monitor_id, "monitor_id", minimum=0),
            self._automation_int(
                input_config_revision,
                "input_config_revision",
                minimum=0,
                maximum=2**64 - 1,
            ),
        )
        success, data = await self._send_scoped_socket_command(
            "SEND_MOUSE_ABS_GUARDED", *args, retry_after_write=False
        )
        return _parse_guarded_input_response(success, data)

    async def _release_mouse_buttons(self) -> ReleaseMouseButtonsResponse:
        """Release all buttons using an idempotent, safely replayable command."""
        success, data = await self._send_scoped_socket_command(
            "RELEASE_MOUSE_BUTTONS", retry_after_write=True
        )
        return _parse_release_response(success, data)

    async def save_state(self, state_file: str, config_file: str) -> bool:
        """
        Save emulation state.

        Args:
            state_file: Path for the savestate file (.uss)
            config_file: Path for the config file (.uae)
        """
        success, _ = await self._send_command("SAVESTATE", state_file, config_file)
        return success

    async def load_state(self, state_file: str) -> bool:
        """
        Load emulation state.

        Args:
            state_file: Path to the savestate file (.uss)
        """
        success, _ = await self._send_command("LOADSTATE", state_file)
        return success

    async def insert_floppy(self, drive: int, image_path: str) -> bool:
        """
        Insert a floppy disk image.

        Args:
            drive: Drive number (0-3 for DF0-DF3)
            image_path: Path to the disk image file
        """
        if not 0 <= drive <= 3:
            raise ValueError("Drive must be 0-3")
        success, _ = await self._send_command("INSERTFLOPPY", image_path, str(drive))
        return success

    async def insert_cd(self, image_path: str) -> bool:
        """
        Insert a CD image.

        Args:
            image_path: Path to the CD image file
        """
        success, _ = await self._send_command("INSERTCD", image_path)
        return success

    async def disk_swap(self, disk_num: int, drive_num: int) -> bool:
        """Swap a disk from the disk swapper list into a drive.

        Args:
            disk_num: Index in the disk swapper list (0-19)
            drive_num: Target drive number (0-3)

        Raises:
            ValueError: If the disk or drive number is out of range.
        """
        if disk_num < 0 or disk_num >= 20:
            raise ValueError("Disk number must be 0-19")
        if drive_num < 0 or drive_num > 3:
            raise ValueError("Drive number must be 0-3")
        success, _ = await self._send_command("DISKSWAP", str(disk_num), str(drive_num))
        return success

    async def query_disk_swap(self, drive_num: int) -> int:
        """Query which disk from the swapper list is in a drive.

        Args:
            drive_num: Drive number to query (0-3)

        Returns:
            Disk index in the swapper list, or -1 if the inserted disk is
            not from the swapper.

        Raises:
            ValueError: If the drive number is out of range.
            CommandError: If Amiberry rejects the query.
        """
        if drive_num < 0 or drive_num > 3:
            raise ValueError("Drive number must be 0-3")
        success, data = await self._send_command("QUERYDISKSWAP", str(drive_num))
        if not success or not data:
            detail = data[0] if data else "QUERYDISKSWAP failed"
            raise CommandError(detail)
        try:
            return int(data[0])
        except ValueError as exc:
            raise CommandError(f"Invalid QUERYDISKSWAP reply: {data[0]!r}") from exc

    async def get_status(self) -> dict[str, Any]:
        """
        Get current emulation status.

        Returns:
            Dictionary with status information (Paused, Config, Floppy0-3)
        """
        success, data = await self._send_command("GET_STATUS")
        if not success:
            raise CommandError("Failed to get status")

        return _parse_kv_response(data, coerce_bools=True)

    async def get_config(self, option: str) -> str | None:
        """
        Get a configuration option value.

        Args:
            option: Configuration option name

        Returns:
            Option value as string, or None if not found
        """
        success, data = await self._send_command("GET_CONFIG", option)
        if success and data:
            return data[0]
        return None

    async def set_config(self, option: str, value: str) -> bool:
        """
        Set a configuration option.

        Args:
            option: Configuration option name
            value: New value

        Returns:
            True if successful
        """
        success, _ = await self._send_command("SET_CONFIG", option, value)
        return success

    async def load_config(self, config_path: str) -> bool:
        """
        Load a configuration file.

        Args:
            config_path: Path to the .uae config file

        Returns:
            True if successful
        """
        success, _ = await self._send_command("LOAD_CONFIG", config_path)
        return success

    async def send_key(self, keycode: int, pressed: bool) -> bool:
        """
        Send a key event.

        Args:
            keycode: Amiga keycode
            pressed: True for key down, False for key up

        Returns:
            True if successful
        """
        state = "1" if pressed else "0"
        success, _ = await self._send_command("SEND_KEY", str(keycode), state)
        return success

    async def send_text(
        self, text: str, delay: float = 0.05, keymap: Keymap | None = None
    ) -> TypedText:
        """
        Type a string of text by sending raw key press/release events.

        The guest's own keymap turns raw keys into characters, so ``keymap``
        must describe the keymap active in the guest. Each character is sent as
        the keystrokes the keymap lists for it: qualifiers down, key down and
        up, qualifiers up in reverse. Characters the keymap cannot produce are
        skipped and reported in the result.

        Args:
            text: The text to type.
            delay: Delay in seconds between key events (default: 0.05).
            keymap: Keymap to type with (default: US).

        Returns:
            Counts of typed and skipped characters, and which were skipped.
        """
        table = keymap or US_KEYMAP
        typed = 0
        skipped_count = 0
        skipped: dict[str, None] = {}

        async with self._input_lock:
            for char in text:
                strokes = table.strokes_for(char)
                if strokes is None:
                    skipped_count += 1
                    skipped[char] = None
                    continue
                await self._press_strokes(strokes, delay)
                typed += 1

        return TypedText(typed, skipped_count, "".join(skipped))

    async def _press_strokes(self, strokes: tuple[Stroke, ...], delay: float) -> None:
        """Press each stroke: qualifiers down, key down and up, qualifiers up.

        Keys still down when this is cancelled or a command fails are released,
        so the guest is never left with a held key. A key counts as released
        only once Amiberry has confirmed it.

        Raises:
            CommandError: If Amiberry refuses a key press or release.
        """
        held: list[int] = []
        try:
            for raw, qualifiers in strokes:
                for key in (*qualifiers, raw):
                    held.append(key)
                    if not await self.send_key(key, True):
                        raise CommandError(f"SEND_KEY failed to press key 0x{key:02X}")
                    await asyncio.sleep(delay)
                for key in (raw, *reversed(qualifiers)):
                    if not await self.send_key(key, False):
                        raise CommandError(
                            f"SEND_KEY failed to release key 0x{key:02X}"
                        )
                    held.remove(key)
                    await asyncio.sleep(delay)
        finally:
            for key in reversed(held):
                try:
                    await self.send_key(key, False)
                except (IPCError, OSError):
                    pass  # The original failure is the one to report.

    async def set_clipboard(self, text: str) -> None:
        """Hand text to the guest clipboard (SET_CLIPBOARD, UTF-8 over base64).

        This does not touch the host clipboard. Like ``monitor()``, it uses the
        socket transport only.

        Raises:
            ValueError: If the text is empty.
            CommandError: If Amiberry refuses the text or does not know the
                command.
        """
        if not text:
            raise ValueError("Clipboard text must not be empty")
        encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
        success, data = await self._send_socket_command("SET_CLIPBOARD", encoded)
        if not success:
            raise _clipboard_error("SET_CLIPBOARD", data)

    async def get_clipboard_state(self) -> ClipboardState:
        """Ask whether the guest clipboard is ready and has text waiting.

        Raises:
            CommandError: If the command fails or the reply has no ready and
                pending fields.
        """
        success, data = await self._send_socket_command("GET_CLIPBOARD_STATE")
        if not success:
            raise _clipboard_error("GET_CLIPBOARD_STATE", data)
        fields = _parse_kv_response(data)
        if fields.get("ready") not in ("0", "1") or fields.get("pending") not in (
            "0",
            "1",
        ):
            raise CommandError(f"Unexpected GET_CLIPBOARD_STATE reply: {data}")
        return ClipboardState(fields["ready"] == "1", fields["pending"] == "1")

    async def paste_text(
        self,
        text: str,
        press_return: bool = False,
        timeout: float = 5.0,
        delay: float = 0.05,
    ) -> None:
        """Paste text into the guest: set its clipboard, then press Right Amiga+V.

        Waits until the guest clipboard.device holds the text before pasting.
        The focused guest application must support pasting.

        Args:
            text: Text to paste.
            press_return: Press Return after the paste.
            timeout: Seconds to wait for the text to reach the guest clipboard.
            delay: Delay in seconds between key events.

        Raises:
            ValueError: If the text is empty.
            CommandError: If the clipboard is unavailable or never takes the text.
        """
        async with self._input_lock:
            await self.set_clipboard(text)

            deadline = time.monotonic() + timeout
            while True:
                state = await self.get_clipboard_state()
                if not state.ready:
                    raise CommandError(
                        "The guest clipboard is not ready. Pasting needs clipboard "
                        "sharing enabled and the uae boot ROM loaded in the guest."
                    )
                if not state.pending:
                    break
                if time.monotonic() >= deadline:
                    raise CommandError(
                        f"The text did not reach the guest clipboard within "
                        f"{timeout:g} seconds. Is the guest running and not paused?"
                    )
                await asyncio.sleep(_CLIPBOARD_POLL_INTERVAL)

            await self._press_strokes(((_RAW_V, (_RAW_RIGHT_AMIGA,)),), delay)

            if press_return:
                # Give the application time to take the pasted text first.
                await asyncio.sleep(max(delay, 0.2))
                await self._press_strokes(((RAW_RETURN, ()),), delay)

    async def read_memory(self, address: int, width: int = 1) -> int | None:
        """
        Read memory from the emulated Amiga.

        Args:
            address: Memory address to read
            width: Number of bytes (1, 2, or 4)

        Returns:
            Value at address, or None on error
        """
        if width not in (1, 2, 4):
            raise ValueError("Width must be 1, 2, or 4")

        # Support hex addresses
        addr_str = f"0x{address:x}" if isinstance(address, int) else str(address)
        success, data = await self._send_command("READ_MEM", addr_str, str(width))
        if success and data:
            try:
                return int(data[0], 0)  # support hex "0x..." responses
            except (ValueError, TypeError):
                return None
        return None

    async def write_memory(self, address: int, width: int, value: int) -> bool:
        """
        Write memory to the emulated Amiga.

        Args:
            address: Memory address to write
            width: Number of bytes (1, 2, or 4)
            value: Value to write

        Returns:
            True if successful
        """
        if width not in (1, 2, 4):
            raise ValueError("Width must be 1, 2, or 4")

        addr_str = f"0x{address:x}" if isinstance(address, int) else str(address)
        success, _ = await self._send_command(
            "WRITE_MEM", addr_str, str(width), str(value)
        )
        return success

    # === NEW COMMANDS ===

    async def eject_floppy(self, drive: int) -> bool:
        """
        Eject a floppy disk from a drive.

        Args:
            drive: Drive number (0-3 for DF0-DF3)

        Returns:
            True if successful
        """
        if not 0 <= drive <= 3:
            raise ValueError("Drive must be 0-3")
        success, _ = await self._send_command("EJECT_FLOPPY", str(drive))
        return success

    async def eject_cd(self) -> bool:
        """
        Eject the CD.

        Returns:
            True if successful
        """
        success, _ = await self._send_command("EJECT_CD")
        return success

    async def set_volume(self, volume: int) -> bool:
        """
        Set the master volume.

        Args:
            volume: Volume level (0-100)

        Returns:
            True if successful
        """
        if not 0 <= volume <= 100:
            raise ValueError("Volume must be 0-100")
        success, _ = await self._send_command("SET_VOLUME", str(volume))
        return success

    async def get_volume(self) -> int | None:
        """
        Get the current volume.

        Returns:
            Current volume (0-100), or None on error
        """
        success, data = await self._send_command("GET_VOLUME")
        if success and data:
            return _safe_int(data[0])
        return None

    async def mute(self) -> bool:
        """
        Mute audio.

        Returns:
            True if successful
        """
        success, _ = await self._send_command("MUTE")
        return success

    async def unmute(self) -> bool:
        """
        Unmute audio.

        Returns:
            True if successful
        """
        success, _ = await self._send_command("UNMUTE")
        return success

    async def toggle_fullscreen(self) -> bool:
        """
        Toggle fullscreen mode.

        Returns:
            True if successful
        """
        success, _ = await self._send_command("TOGGLE_FULLSCREEN")
        return success

    async def set_warp(self, enabled: bool) -> bool:
        """
        Enable or disable warp mode.

        Args:
            enabled: True to enable warp mode

        Returns:
            True if successful
        """
        success, _ = await self._send_command("SET_WARP", "1" if enabled else "0")
        return success

    async def get_warp(self) -> bool | None:
        """
        Get warp mode status.

        Returns:
            True if warp mode is enabled, None on error
        """
        success, data = await self._send_command("GET_WARP")
        if success and data:
            return data[0] == "1"
        return None

    async def get_version(self) -> dict[str, str]:
        """
        Get Amiberry version info.

        Returns:
            Dictionary with version info (version, sdl)
        """
        success, data = await self._send_command("GET_VERSION")
        if not success:
            raise CommandError("Failed to get version")

        return _parse_kv_response(data)

    async def list_floppies(self) -> dict[str, str]:
        """
        List all floppy drives and their contents.

        Returns:
            Dictionary with drive names and paths (DF0-DF3)
        """
        success, data = await self._send_command("LIST_FLOPPIES")
        if not success:
            raise CommandError("Failed to list floppies")

        return _parse_kv_response(data)

    async def list_configs(self) -> list[str]:
        """
        List available configuration files.

        Returns:
            List of config file names
        """
        success, data = await self._send_command("LIST_CONFIGS")
        if not success:
            return []
        # Filter out the "no configs found" placeholder
        return [c for c in data if c != "<no configs found>"]

    async def frame_advance(self, frames: int = 1) -> bool:
        """
        Advance emulation by a number of frames (when paused).

        Args:
            frames: Number of frames to advance (1-100)

        Returns:
            True if successful
        """
        if not 1 <= frames <= 100:
            raise ValueError("Frames must be 1-100")
        success, _ = await self._send_command("FRAME_ADVANCE", str(frames))
        return success

    async def set_mouse_speed(self, speed: int) -> bool:
        """
        Set mouse sensitivity.

        Args:
            speed: Mouse speed (10-200)

        Returns:
            True if successful
        """
        if not 10 <= speed <= 200:
            raise ValueError("Speed must be 10-200")
        success, _ = await self._send_command("SET_MOUSE_SPEED", str(speed))
        return success

    async def send_mouse(self, dx: int, dy: int, buttons: int = 0) -> bool:
        """
        Send mouse input.

        Args:
            dx: X movement delta
            dy: Y movement delta
            buttons: Button mask (bit 0=left, bit 1=right, bit 2=middle)

        Returns:
            True if successful
        """
        success, _ = await self._send_command(
            "SEND_MOUSE", str(dx), str(dy), str(buttons)
        )
        return success

    async def ping(self) -> bool:
        """
        Test the IPC connection.

        Returns:
            True if connection is working
        """
        success, data = await self._send_command("PING")
        return bool(success and data and data[0] == "PONG")

    async def monitor(self, text: str) -> list[str]:
        """Run one GDB monitor command and return the raw result lines.

        The text is one IPC argument. D-Bus has no MONITOR command, so this
        always uses the socket transport (Unix socket or Windows pipe). JSON
        replies are one line. ``disasm`` is one line per instruction.
        """
        command = validate_monitor_text(text)
        success, data = await self._send_socket_command("MONITOR", command)
        if not success:
            detail = data[0] if data else "MONITOR failed"
            raise CommandError(detail)
        return data

    async def monitor_json(self, text: str) -> Any:
        """Run a monitor command whose reply is one JSON line."""
        return parse_json_reply(await self.monitor(text))

    async def gdb_server_status(self) -> GdbServerStatus:
        """Read the GDB server state with ``GDB_SERVER_STATUS``.

        Like ``monitor()``, this is socket/pipe only: the D-Bus interface has no
        GDB server methods.

        Raises:
            CommandError: If Amiberry rejects the command (an unknown command
                means a build without the GDB_SERVER_* commands) or the reply
                lacks a field.
        """
        success, data = await self._send_socket_command("GDB_SERVER_STATUS")
        if not success:
            raise _gdb_error("GDB_SERVER_STATUS", data)
        return _parse_gdb_status(data)

    async def gdb_server_enable(self, port: int | None = None) -> None:
        """Turn the GDB server on, optionally on another port.

        The listener opens on Amiberry's next server poll, so this returns
        before it listens. Use ``wait_for_gdb_listener()`` to find out.

        Raises:
            ValueError: If ``port`` is not 1-65535.
            CommandError: If Amiberry rejects the command.
        """
        args = () if port is None else (str(validate_gdb_port(port, "port")),)
        success, data = await self._send_socket_command("GDB_SERVER_ENABLE", *args)
        if not success:
            raise _gdb_error("GDB_SERVER_ENABLE", data)

    async def gdb_server_disable(self) -> None:
        """Turn the GDB server off, disconnecting any client.

        Raises:
            CommandError: If Amiberry rejects the command.
        """
        success, data = await self._send_socket_command("GDB_SERVER_DISABLE")
        if not success:
            raise _gdb_error("GDB_SERVER_DISABLE", data)

    async def wait_for_gdb_listener(
        self, timeout: float = 3.0, interval: float = 0.1
    ) -> GdbServerStatus:
        """Poll ``GDB_SERVER_STATUS`` until the server listens or time runs out.

        Returns:
            The last status read. ``listening`` is false if the port could not
            be opened or the emulation is not running yet.
        """
        polls = max(1, round(timeout / interval))
        for attempt in range(polls):
            status = await self.gdb_server_status()
            if status.listening:
                break
            if attempt < polls - 1:
                await asyncio.sleep(interval)
        return status

    async def help(self) -> list[str]:
        """Get the list of IPC commands Amiberry accepts.

        Returns:
            Help lines from the running emulator.

        Raises:
            CommandError: If the command fails.
        """
        success, data = await self._send_command("HELP")
        if not success:
            detail = data[0] if data else "HELP failed"
            raise CommandError(detail)
        return data

    # === ROUND 2 COMMANDS ===

    async def quicksave(self, slot: int = 0) -> bool:
        """
        Quick save to a slot.

        Args:
            slot: Slot number (0-9)

        Returns:
            True if successful
        """
        if not 0 <= slot <= 9:
            raise ValueError("Slot must be 0-9")
        success, _ = await self._send_command("QUICKSAVE", str(slot))
        return success

    async def quickload(self, slot: int = 0) -> bool:
        """
        Quick load from a slot.

        Args:
            slot: Slot number (0-9)

        Returns:
            True if successful
        """
        if not 0 <= slot <= 9:
            raise ValueError("Slot must be 0-9")
        success, _ = await self._send_command("QUICKLOAD", str(slot))
        return success

    async def get_joyport_mode(self, port: int) -> tuple[int, str] | None:
        """
        Get joystick port mode.

        Args:
            port: Port number (0-3)

        Returns:
            Tuple of (mode_number, mode_name), or None on error
        """
        if not 0 <= port <= 3:
            raise ValueError("Port must be 0-3")
        success, data = await self._send_command("GET_JOYPORT_MODE", str(port))
        if success and len(data) >= 2:
            return _safe_int(data[0]), data[1]
        return None

    async def set_joyport_mode(self, port: int, mode: int) -> bool:
        """
        Set joystick port mode.

        Args:
            port: Port number (0-3)
            mode: Mode (0=default, 2=mouse, 3=joystick, 4=gamepad, 7=cd32)

        Returns:
            True if successful
        """
        if not 0 <= port <= 3:
            raise ValueError("Port must be 0-3")
        if not 0 <= mode <= 8:
            raise ValueError("Mode must be 0-8")
        success, _ = await self._send_command("SET_JOYPORT_MODE", str(port), str(mode))
        return success

    async def get_autofire(self, port: int) -> int | None:
        """
        Get autofire mode for a port.

        Args:
            port: Port number (0-3)

        Returns:
            Autofire mode, or None on error
        """
        if not 0 <= port <= 3:
            raise ValueError("Port must be 0-3")
        success, data = await self._send_command("GET_AUTOFIRE", str(port))
        if success and data:
            return _safe_int(data[0])
        return None

    async def set_autofire(self, port: int, mode: int) -> bool:
        """
        Set autofire mode for a port.

        Args:
            port: Port number (0-3)
            mode: Autofire mode (0=off, 1=normal, 2=toggle, 3=always)

        Returns:
            True if successful
        """
        if not 0 <= port <= 3:
            raise ValueError("Port must be 0-3")
        if not 0 <= mode <= 4:
            raise ValueError("Mode must be 0-4")
        success, _ = await self._send_command("SET_AUTOFIRE", str(port), str(mode))
        return success

    async def get_led_status(self) -> dict[str, str]:
        """
        Get all LED states.

        Returns:
            Dictionary with LED states (power, df0-df3, hd, cd, caps)
        """
        success, data = await self._send_command("GET_LED_STATUS")
        if not success:
            raise CommandError("Failed to get LED status")

        return _parse_kv_response(data)

    async def list_harddrives(self) -> dict[str, str]:
        """
        List all mounted hard drives.

        Returns:
            Dictionary with unit names and paths
        """
        success, data = await self._send_command("LIST_HARDDRIVES")
        if not success:
            raise CommandError("Failed to list hard drives")

        return _parse_kv_response(data)

    async def set_display_mode(self, mode: int) -> bool:
        """
        Set display mode.

        Args:
            mode: Display mode (0=window, 1=fullscreen, 2=fullwindow)

        Returns:
            True if successful
        """
        if not 0 <= mode <= 2:
            raise ValueError("Mode must be 0-2")
        success, _ = await self._send_command("SET_DISPLAY_MODE", str(mode))
        return success

    async def get_display_mode(self) -> tuple[int, str] | None:
        """
        Get current display mode.

        Returns:
            Tuple of (mode_number, mode_name), or None on error
        """
        success, data = await self._send_command("GET_DISPLAY_MODE")
        if success and len(data) >= 2:
            return _safe_int(data[0]), data[1]
        return None

    async def set_ntsc(self, enabled: bool) -> bool:
        """
        Set NTSC mode.

        Args:
            enabled: True for NTSC, False for PAL

        Returns:
            True if successful
        """
        success, _ = await self._send_command("SET_NTSC", "1" if enabled else "0")
        return success

    async def get_ntsc(self) -> tuple[bool, str] | None:
        """
        Get current video mode (PAL/NTSC).

        Returns:
            Tuple of (is_ntsc, mode_name), or None on error
        """
        success, data = await self._send_command("GET_NTSC")
        if success and len(data) >= 2:
            return data[0] == "1", data[1]
        return None

    async def set_sound_mode(self, mode: int) -> bool:
        """
        Set sound mode.

        Args:
            mode: Sound mode (0=off, 1=normal, 2=stereo, 3=best)

        Returns:
            True if successful
        """
        if not 0 <= mode <= 3:
            raise ValueError("Mode must be 0-3")
        success, _ = await self._send_command("SET_SOUND_MODE", str(mode))
        return success

    async def get_sound_mode(self) -> tuple[int, str] | None:
        """
        Get current sound mode.

        Returns:
            Tuple of (mode_number, mode_name), or None on error
        """
        success, data = await self._send_command("GET_SOUND_MODE")
        if success and len(data) >= 2:
            return _safe_int(data[0]), data[1]
        return None

    # === ROUND 3 COMMANDS ===

    async def toggle_mouse_grab(self) -> bool:
        """
        Toggle mouse capture.

        Returns:
            True if successful
        """
        success, _ = await self._send_command("TOGGLE_MOUSE_GRAB")
        return success

    async def get_mouse_speed(self) -> int | None:
        """
        Get current mouse speed.

        Returns:
            Mouse speed (10-200), or None on error
        """
        success, data = await self._send_command("GET_MOUSE_SPEED")
        if success and data:
            return _safe_int(data[0])
        return None

    async def set_cpu_speed(self, speed: int) -> bool:
        """
        Set CPU speed.

        Args:
            speed: CPU speed (-1=max, 0=cycle-exact, >0=percentage)

        Returns:
            True if successful
        """
        success, _ = await self._send_command("SET_CPU_SPEED", str(speed))
        return success

    async def get_cpu_speed(self) -> tuple[int, str] | None:
        """
        Get current CPU speed.

        Returns:
            Tuple of (speed_value, description), or None on error
        """
        success, data = await self._send_command("GET_CPU_SPEED")
        if success and len(data) >= 2:
            return _safe_int(data[0]), data[1]
        return None

    async def toggle_rtg(self, monid: int = 0) -> str | None:
        """
        Toggle RTG display.

        Args:
            monid: Monitor ID (default 0)

        Returns:
            "RTG" or "Chipset" to indicate current mode, or None on error
        """
        success, data = await self._send_command("TOGGLE_RTG", str(monid))
        if success and data:
            return data[0]
        return None

    async def set_floppy_speed(self, speed: int) -> bool:
        """
        Set floppy drive speed.

        Args:
            speed: Floppy speed (0=turbo, 100=1x, 200=2x, 400=4x, 800=8x)

        Returns:
            True if successful
        """
        if speed not in (0, 100, 200, 400, 800):
            raise ValueError("Speed must be 0, 100, 200, 400, or 800")
        success, _ = await self._send_command("SET_FLOPPY_SPEED", str(speed))
        return success

    async def get_floppy_speed(self) -> tuple[int, str] | None:
        """
        Get current floppy speed.

        Returns:
            Tuple of (speed_value, description), or None on error
        """
        success, data = await self._send_command("GET_FLOPPY_SPEED")
        if success and len(data) >= 2:
            return _safe_int(data[0]), data[1]
        return None

    async def disk_write_protect(self, drive: int, protect: bool) -> bool:
        """
        Set write protection on a floppy disk.

        Args:
            drive: Drive number (0-3)
            protect: True to protect, False to allow writes

        Returns:
            True if successful
        """
        if not 0 <= drive <= 3:
            raise ValueError("Drive must be 0-3")
        success, _ = await self._send_command(
            "DISK_WRITE_PROTECT", str(drive), "1" if protect else "0"
        )
        return success

    async def get_disk_write_protect(self, drive: int) -> tuple[bool, str] | None:
        """
        Get write protection status for a floppy disk.

        Args:
            drive: Drive number (0-3)

        Returns:
            Tuple of (is_protected, status_string), or None on error
        """
        if not 0 <= drive <= 3:
            raise ValueError("Drive must be 0-3")
        success, data = await self._send_command("GET_DISK_WRITE_PROTECT", str(drive))
        if success and len(data) >= 2:
            return data[0] == "1", data[1]
        return None

    async def toggle_status_line(self) -> tuple[int, str] | None:
        """
        Toggle status line display.

        Returns:
            Tuple of (mode, mode_name), or None on error
        """
        success, data = await self._send_command("TOGGLE_STATUS_LINE")
        if success and len(data) >= 2:
            return _safe_int(data[0]), data[1]
        return None

    async def set_chipset(self, chipset: str) -> bool:
        """
        Set chipset.

        Args:
            chipset: Chipset name (OCS, ECS_AGNUS, ECS_DENISE, ECS, AGA)

        Returns:
            True if successful
        """
        valid = (
            "OCS",
            "ECS_AGNUS",
            "ECS_DENISE",
            "ECS",
            "AGA",
            "0",
            "1",
            "2",
            "3",
            "4",
        )
        if chipset.upper() not in valid:
            raise ValueError(f"Chipset must be one of: {valid}")
        success, _ = await self._send_command("SET_CHIPSET", chipset.upper())
        return success

    async def get_chipset(self) -> tuple[int, str] | None:
        """
        Get current chipset.

        Returns:
            Tuple of (mask_value, chipset_name), or None on error
        """
        success, data = await self._send_command("GET_CHIPSET")
        if success and len(data) >= 2:
            return _safe_int(data[0]), data[1]
        return None

    async def get_memory_config(self) -> dict[str, str]:
        """
        Get memory configuration.

        Returns:
            Dictionary with memory sizes (chip, fast, bogo, z3, rtg)
        """
        success, data = await self._send_command("GET_MEMORY_CONFIG")
        if not success:
            raise CommandError("Failed to get memory config")

        return _parse_kv_response(data)

    async def get_fps(self) -> dict[str, str]:
        """
        Get current frame rate and performance info.

        Returns:
            Dictionary with fps, idle, lines, lace
        """
        success, data = await self._send_command("GET_FPS")
        if not success:
            raise CommandError("Failed to get FPS")

        return _parse_kv_response(data)

    # === ROUND 4 COMMANDS - Memory and Window Control ===

    async def set_chip_mem(self, size_kb: int) -> bool:
        """
        Set Chip RAM size.

        Args:
            size_kb: Size in KB (256, 512, 1024, 2048, 4096, 8192)

        Returns:
            True if successful
        """
        valid_sizes = (256, 512, 1024, 2048, 4096, 8192)
        if size_kb not in valid_sizes:
            raise ValueError(f"Size must be one of: {valid_sizes}")
        success, _ = await self._send_command("SET_CHIP_MEM", str(size_kb))
        return success

    async def set_fast_mem(self, size_kb: int) -> bool:
        """
        Set Fast RAM size.

        Args:
            size_kb: Size in KB (0, 64, 128, 256, 512, 1024, 2048, 4096, 8192)

        Returns:
            True if successful
        """
        valid_sizes = (0, 64, 128, 256, 512, 1024, 2048, 4096, 8192)
        if size_kb not in valid_sizes:
            raise ValueError(f"Size must be one of: {valid_sizes}")
        success, _ = await self._send_command("SET_FAST_MEM", str(size_kb))
        return success

    async def set_slow_mem(self, size_kb: int) -> bool:
        """
        Set Slow RAM (Bogo) size.

        Args:
            size_kb: Size in KB (0, 256, 512, 1024, 1536, 1792)

        Returns:
            True if successful
        """
        valid_sizes = (0, 256, 512, 1024, 1536, 1792)
        if size_kb not in valid_sizes:
            raise ValueError(f"Size must be one of: {valid_sizes}")
        success, _ = await self._send_command("SET_SLOW_MEM", str(size_kb))
        return success

    async def set_z3_mem(self, size_mb: int) -> bool:
        """
        Set Zorro III Fast RAM size.

        Args:
            size_mb: Size in MB (0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)

        Returns:
            True if successful
        """
        valid_sizes = (0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)
        if size_mb not in valid_sizes:
            raise ValueError(f"Size must be one of: {valid_sizes}")
        success, _ = await self._send_command("SET_Z3_MEM", str(size_mb))
        return success

    async def get_cpu_model(self) -> dict[str, str]:
        """
        Get CPU model information.

        Returns:
            Dictionary with model, name, fpu, 24bit, compatible, cycle_exact
        """
        success, data = await self._send_command("GET_CPU_MODEL")
        if not success:
            raise CommandError("Failed to get CPU model")

        return _parse_kv_response(data)

    async def set_cpu_model(self, model: str | int) -> bool:
        """
        Set CPU model.

        Args:
            model: CPU model (68000, 68010, 68020, 68030, 68040, 68060)

        Returns:
            True if successful
        """
        model_str = str(model)
        valid_models = (
            "68000",
            "68010",
            "68020",
            "68030",
            "68040",
            "68060",
            "0",
            "10",
            "20",
            "30",
            "40",
            "60",
        )
        if model_str not in valid_models:
            raise ValueError(
                "Model must be one of: 68000, 68010, 68020, 68030, 68040, 68060"
            )
        success, _ = await self._send_command("SET_CPU_MODEL", model_str)
        return success

    async def set_window_size(self, width: int, height: int) -> bool:
        """
        Set window size.

        Args:
            width: Window width (320-3840)
            height: Window height (200-2160)

        Returns:
            True if successful
        """
        if not 320 <= width <= 3840 or not 200 <= height <= 2160:
            raise ValueError("Size must be between 320x200 and 3840x2160")
        success, _ = await self._send_command(
            "SET_WINDOW_SIZE", str(width), str(height)
        )
        return success

    async def get_window_size(self) -> dict[str, int]:
        """
        Get current window size.

        Returns:
            Dictionary with width and height
        """
        success, data = await self._send_command("GET_WINDOW_SIZE")
        if not success:
            raise CommandError("Failed to get window size")

        raw = _parse_kv_response(data)
        return {k: _safe_int(v) for k, v in raw.items()}

    async def set_scaling(self, mode: int | str) -> bool:
        """
        Set scaling mode.

        Args:
            mode: Scaling mode (-1=auto, 0=nearest, 1=linear, 2=integer) or string name

        Returns:
            True if successful
        """
        if isinstance(mode, str):
            resolved = _SCALING_MODE_MAP.get(mode.lower())
            if resolved is None:
                raise ValueError(
                    f"Unknown scaling mode: '{mode}'. "
                    f"Valid: {list(_SCALING_MODE_MAP.keys())}"
                )
            mode = resolved
        if not -1 <= mode <= 2:
            raise ValueError("Mode must be -1..2 (auto, nearest, linear, integer)")
        success, _ = await self._send_command("SET_SCALING", str(mode))
        return success

    async def get_scaling(self) -> dict[str, str]:
        """
        Get current scaling mode.

        Returns:
            Dictionary with method, method_name
        """
        success, data = await self._send_command("GET_SCALING")
        if not success:
            raise CommandError("Failed to get scaling")

        return _parse_kv_response(data)

    async def set_line_mode(self, mode: int | str) -> bool:
        """
        Set line mode (doubling/scanlines).

        Args:
            mode: Line mode (0=single, 1=double, 2=scanlines) or string name

        Returns:
            True if successful
        """
        if isinstance(mode, str):
            resolved = _LINE_MODE_MAP.get(mode.lower())
            if resolved is None:
                raise ValueError(
                    f"Unknown line mode: '{mode}'. Valid: {list(_LINE_MODE_MAP.keys())}"
                )
            mode = resolved
        if not 0 <= mode <= 2:
            raise ValueError("Mode must be 0-2 (single, double, scanlines)")
        success, _ = await self._send_command("SET_LINE_MODE", str(mode))
        return success

    async def get_line_mode(self) -> dict[str, str]:
        """
        Get current line mode.

        Returns:
            Dictionary with mode, name, vresolution, pscanlines, iscanlines
        """
        success, data = await self._send_command("GET_LINE_MODE")
        if not success:
            raise CommandError("Failed to get line mode")

        return _parse_kv_response(data)

    async def set_resolution(self, mode: int | str) -> bool:
        """
        Set display resolution.

        Args:
            mode: Resolution (0=lores, 1=hires, 2=superhires) or string name

        Returns:
            True if successful
        """
        if isinstance(mode, str):
            resolved = _RESOLUTION_MODE_MAP.get(mode.lower())
            if resolved is None:
                raise ValueError(
                    f"Unknown resolution mode: '{mode}'. "
                    f"Valid: {list(_RESOLUTION_MODE_MAP.keys())}"
                )
            mode = resolved
        if not 0 <= mode <= 2:
            raise ValueError("Mode must be 0-2 (lores, hires, superhires)")
        success, _ = await self._send_command("SET_RESOLUTION", str(mode))
        return success

    async def get_resolution(self) -> tuple[int, str] | None:
        """
        Get current resolution.

        Returns:
            Tuple of (mode_number, mode_name), or None on error
        """
        success, data = await self._send_command("GET_RESOLUTION")
        if success and len(data) >= 2:
            return _safe_int(data[0]), data[1]
        return None

    # === ROUND 5 COMMANDS - Autocrop and WHDLoad ===

    async def set_autocrop(self, enabled: bool) -> bool:
        """
        Enable or disable automatic display cropping.

        Args:
            enabled: True to enable autocrop, False to disable

        Returns:
            True if successful
        """
        success, _ = await self._send_command("SET_AUTOCROP", "1" if enabled else "0")
        return success

    async def get_autocrop(self) -> bool | None:
        """
        Get current autocrop status.

        Returns:
            True if enabled, False if disabled, None on error
        """
        success, data = await self._send_command("GET_AUTOCROP")
        if success and len(data) >= 1:
            return data[0] == "1"
        return None

    async def insert_whdload(self, path: str) -> bool:
        """
        Load a WHDLoad game from an LHA archive or directory.

        Args:
            path: Path to the LHA archive or WHDLoad game directory

        Returns:
            True if successful
        """
        success, _ = await self._send_command("INSERT_WHDLOAD", path)
        return success

    async def eject_whdload(self) -> bool:
        """
        Eject the currently loaded WHDLoad game.

        Returns:
            True if successful
        """
        success, _ = await self._send_command("EJECT_WHDLOAD")
        return success

    async def get_whdload(self) -> dict[str, str] | None:
        """
        Get information about the currently loaded WHDLoad game.

        Returns:
            Dictionary with loaded, filename, game_name, sub_path, slave, slave_count
            or None on error
        """
        success, data = await self._send_command("GET_WHDLOAD")
        if not success:
            return None

        return _parse_kv_response(data)

    # === ROUND 6 COMMANDS - Debugging and Diagnostics ===

    async def debug_activate(self) -> bool:
        """Activate the built-in debugger."""
        success, _ = await self._send_command("DEBUG_ACTIVATE")
        return success

    async def debug_deactivate(self) -> bool:
        """
        Deactivate the debugger and resume emulation.

        Returns:
            True if successful
        """
        success, _ = await self._send_command("DEBUG_DEACTIVATE")
        return success

    async def debug_status(self) -> dict[str, str] | None:
        """Get debugger status.

        ``reason`` is included only when ``stopped`` is 1. It is the GDB stop
        text for a monitor stop, or empty for another native stop.
        """
        success, data = await self._send_command("DEBUG_STATUS")
        if not success:
            return None

        return apply_debug_status(_parse_kv_response(data))

    async def debug_step(self, count: int = 1) -> bool:
        """
        Single-step CPU instructions.

        Args:
            count: Number of instructions to step (default: 1)

        Returns:
            True if successful
        """
        success, _ = await self._send_command("DEBUG_STEP", str(count))
        return success

    async def debug_step_over(self) -> bool:
        """
        Step over subroutine calls (execute JSR/BSR as a single step).

        Returns:
            True if successful
        """
        success, _ = await self._send_command("DEBUG_STEP_OVER")
        return success

    async def debug_continue(self) -> bool:
        """
        Continue execution until next breakpoint.

        Returns:
            True if successful
        """
        success, _ = await self._send_command("DEBUG_CONTINUE")
        return success

    async def get_cpu_regs(self) -> dict[str, str] | None:
        """
        Get all CPU registers.

        Returns:
            Dictionary with D0-D7, A0-A7, PC, SR, flags, USP, ISP
            or None on error
        """
        success, data = await self._send_command("GET_CPU_REGS")
        if not success:
            return None

        return _parse_kv_response(data)

    async def get_custom_regs(self) -> dict[str, str] | None:
        """
        Get key custom chip registers.

        Returns:
            Dictionary with DMACON, INTENA, INTREQ, etc.
            or None on error
        """
        success, data = await self._send_command("GET_CUSTOM_REGS")
        if not success:
            return None

        return _parse_kv_response(data)

    async def disassemble(self, address: int | str, count: int = 10) -> list[str]:
        """
        Disassemble instructions at an address.

        Args:
            address: Memory address (hex string or integer)
            count: Number of instructions to disassemble (default: 10)

        Returns:
            List of disassembly lines
        """
        if isinstance(address, int):
            addr_str = f"0x{address:x}"
        else:
            addr_str = str(address)

        success, data = await self._send_command("DISASSEMBLE", addr_str, str(count))
        if success:
            return data
        return []

    async def set_breakpoint(self, address: int | str, slot: int | None = None) -> int:
        """Set a breakpoint at an address.

        Args:
            address: Memory address (hex string or integer)
            slot: Optional breakpoint slot (0-19). Omit to use the first free slot.

        Returns:
            The slot Amiberry used.

        Raises:
            ValueError: If the slot is out of range.
            CommandError: If the breakpoint could not be set.
        """
        if isinstance(address, int):
            addr_str = f"0x{address:x}"
        else:
            addr_str = str(address)
        args = [addr_str]
        if slot is not None:
            if slot < 0 or slot >= 20:
                raise ValueError("Breakpoint slot must be 0-19")
            args.append(str(slot))

        success, data = await self._send_command("SET_BREAKPOINT", *args)
        if not success:
            detail = data[0] if data else "SET_BREAKPOINT failed"
            raise CommandError(detail)
        if not data:
            raise CommandError("SET_BREAKPOINT returned no slot")
        marker = "slot "
        text = data[0]
        index = text.rfind(marker)
        if index < 0:
            raise CommandError(f"SET_BREAKPOINT reply missing slot: {text}")
        try:
            return int(text[index + len(marker) :].strip())
        except ValueError as exc:
            raise CommandError(f"SET_BREAKPOINT reply missing slot: {text}") from exc

    async def clear_breakpoint(self, address: int | str | None = None) -> bool:
        """
        Clear a breakpoint at an address or all breakpoints.

        Args:
            address: Memory address (hex string or integer), or None/ALL to clear all

        Returns:
            True if successful
        """
        if address is None or str(address).upper() == "ALL":
            addr_str = "ALL"
        elif isinstance(address, int):
            addr_str = f"0x{address:x}"
        else:
            addr_str = str(address)

        success, _ = await self._send_command("CLEAR_BREAKPOINT", addr_str)
        return success

    async def list_breakpoints(self) -> list[str]:
        """
        List all active breakpoints.

        Returns:
            List of breakpoint addresses
        """
        success, data = await self._send_command("LIST_BREAKPOINTS")
        if success:
            return data
        return []

    async def get_copper_state(self) -> dict[str, str] | None:
        """
        Get Copper coprocessor state.

        Returns:
            Dictionary with Copper addresses and status, or None on error
        """
        success, data = await self._send_command("GET_COPPER_STATE")
        if not success:
            return None

        return _parse_kv_response(data)

    async def get_blitter_state(self) -> dict[str, str] | None:
        """
        Get Blitter state.

        Returns:
            Dictionary with Blitter status, channels, dimensions, addresses
            or None on error
        """
        success, data = await self._send_command("GET_BLITTER_STATE")
        if not success:
            return None

        return _parse_kv_response(data)

    async def get_drive_state(self, drive: int | None = None) -> dict[str, str] | None:
        """
        Get floppy drive state.

        Args:
            drive: Drive number (0-3), or None for all drives

        Returns:
            Dictionary with drive state (track, side, motor, disk inserted)
            or None on error
        """
        if drive is not None:
            if not 0 <= drive <= 3:
                raise ValueError("Drive must be 0-3")
            success, data = await self._send_command("GET_DRIVE_STATE", str(drive))
        else:
            success, data = await self._send_command("GET_DRIVE_STATE")

        if not success:
            return None

        return _parse_kv_response(data)

    async def get_audio_state(self) -> dict[str, str] | None:
        """
        Get audio channel states.

        Returns:
            Dictionary with audio channel status (volume, period, enabled)
            or None on error
        """
        success, data = await self._send_command("GET_AUDIO_STATE")
        if not success:
            return None

        return _parse_kv_response(data)

    async def get_dma_state(self) -> dict[str, str] | None:
        """
        Get DMA channel states.

        Returns:
            Dictionary with DMA channel status (bitplane, sprite, audio, disk, copper, blitter)
            or None on error
        """
        success, data = await self._send_command("GET_DMA_STATE")
        if not success:
            return None

        return _parse_kv_response(data)


# Convenience function for quick commands
async def send_ipc_command(
    command: str,
    *args: str,
    client: AmiberryIPCClient | None = None,
) -> tuple[bool, list[str]]:
    """
    Send a single IPC command to Amiberry.

    Args:
        command: Command name
        *args: Command arguments
        client: Optional existing client to reuse (avoids reconnecting)

    Returns:
        Tuple of (success, response_data)
    """
    if client is None:
        client = AmiberryIPCClient(prefer_dbus=False)
    return await client._send_command(command, *args)
