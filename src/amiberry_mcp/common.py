"""
Shared utility functions for Amiberry MCP and HTTP servers.
Extracts duplicated logic into reusable helpers.
"""

import asyncio
import datetime
import signal
import subprocess
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .config import (
    CD_EXTENSIONS,
    CONFIG_DIR,
    DISK_IMAGE_DIRS,
    EMULATOR_BINARY,
    FLOPPY_EXTENSIONS,
    HARDFILE_EXTENSIONS,
    IS_WINDOWS,
    LEGACY_CONFIG_DIRS,
    LEGACY_DISK_DIRS,
    LEGACY_ROM_DIRS,
    LEGACY_SAVESTATE_DIRS,
    LHA_EXTENSIONS,
    LOG_DIR,
    ROM_DIR,
    SAVESTATE_DIR,
)

# TTL-based cache for scan_disk_images results
_scan_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_SCAN_CACHE_TTL = 60.0  # seconds


def _is_path_within(path: Path, parent: Path) -> bool:
    """Check that a resolved path is within the expected parent directory."""
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def find_config_path(config_name: str) -> Path | None:
    """Find a configuration file by name in the current and legacy directories."""
    for directory in (CONFIG_DIR, *LEGACY_CONFIG_DIRS):
        config_path = (directory / config_name).resolve()
        if _is_path_within(config_path, directory) and config_path.exists():
            return config_path
    return None


def iter_config_files() -> list[tuple[str, str, Path]]:
    """Return ``(name, source, path)`` for ``.uae`` files Amiberry would see.

    ``source`` is ``user`` for ``Configurations`` and ``legacy`` for the
    pre-8.4 ``conf`` directory that Amiberry still migrates on startup.
    """
    found: list[tuple[str, str, Path]] = []
    searches = [
        (CONFIG_DIR, "user"),
        *((path, "legacy") for path in LEGACY_CONFIG_DIRS),
    ]
    for directory, source in searches:
        if not directory.exists():
            continue
        found.extend((path.name, source, path) for path in directory.glob("*.uae"))
    return found


def unique_existing_dirs(directories: Iterable[Path]) -> list[Path]:
    """Return existing directories, collapsing spellings that are one directory.

    On a case-insensitive filesystem, ``Floppies`` and ``floppies`` stat as the
    same inode. Searching both would list each file twice.
    """
    seen: set[tuple[int, int]] = set()
    found: list[Path] = []
    for directory in directories:
        try:
            if not directory.is_dir():
                continue
            stat = directory.stat()
        except OSError:
            continue
        key = (stat.st_dev, stat.st_ino)
        if key in seen:
            continue
        seen.add(key)
        found.append(directory)
    return found


def rom_search_dirs() -> list[Path]:
    """Canonical ROM directory plus pre-8.4 kickstart and rom spellings."""
    return unique_existing_dirs([ROM_DIR, *LEGACY_ROM_DIRS])


def savestate_search_dirs() -> list[Path]:
    """Canonical savestate directory plus pre-8.4 spellings."""
    return unique_existing_dirs([SAVESTATE_DIR, *LEGACY_SAVESTATE_DIRS])


def disk_search_dirs(*extra: Path) -> list[Path]:
    """Canonical media directories plus pre-8.4 spellings and any extras."""
    return unique_existing_dirs([*DISK_IMAGE_DIRS, *LEGACY_DISK_DIRS, *extra])


def iter_files_by_suffix(
    directories: Iterable[Path], suffixes: Iterable[str]
) -> list[Path]:
    """List files under directories, once per inode, matching suffixes."""
    suffix_set = {suffix.lower() for suffix in suffixes}
    seen: set[tuple[int, int]] = set()
    found: list[Path] = []
    for directory in unique_existing_dirs(directories):
        for path in directory.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in suffix_set:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            key = (stat.st_dev, stat.st_ino)
            if key in seen:
                continue
            seen.add(key)
            found.append(path)
    return found


def classify_image_type(suffix: str) -> str:
    """Classify a disk image by its file extension."""
    suffix_lower = suffix.lower()
    if suffix_lower in FLOPPY_EXTENSIONS:
        return "floppy"
    elif suffix_lower in HARDFILE_EXTENSIONS:
        return "hardfile"
    elif suffix_lower in LHA_EXTENSIONS:
        return "lha"
    elif suffix_lower in CD_EXTENSIONS:
        return "cd"
    else:
        return "unknown"


def get_extensions_for_type(image_type: str) -> list[str]:
    """Get file extensions for a given image type."""
    if image_type == "floppy":
        return FLOPPY_EXTENSIONS
    elif image_type == "hardfile":
        return HARDFILE_EXTENSIONS
    elif image_type == "lha":
        return LHA_EXTENSIONS
    elif image_type == "cd":
        return CD_EXTENSIONS
    else:  # all
        return FLOPPY_EXTENSIONS + HARDFILE_EXTENSIONS + LHA_EXTENSIONS + CD_EXTENSIONS


GDB_PORT_MIN = 1
GDB_PORT_MAX = 65535


def validate_gdb_port(port: Any, name: str = "gdb_port") -> int:
    """Return ``port`` if it is an integer from 1 to 65535.

    Raises:
        ValueError: If the value is not a TCP port number. Booleans are
            rejected so that ``True`` is not read as port 1.
    """
    if (
        isinstance(port, bool)
        or not isinstance(port, int)
        or not GDB_PORT_MIN <= port <= GDB_PORT_MAX
    ):
        raise ValueError(
            f"{name} must be an integer from {GDB_PORT_MIN} to {GDB_PORT_MAX}"
        )
    return port


def build_launch_command(
    *,
    model: str | None = None,
    config_path: Path | None = None,
    disk_image: str | None = None,
    lha_file: str | None = None,
    cd_image: str | None = None,
    disk_swapper: list[str] | None = None,
    autostart: bool = True,
    with_logging: bool = False,
    gdb_port: int | None = None,
) -> list[str]:
    """Build the Amiberry launch command from components.

    Returns the command list. Callers are responsible for validating
    that paths exist before calling this function.

    ``gdb_port`` starts the GDB server on that port (Amiberry 8.4.1 or later).
    The ``-s`` options come last because Amiberry applies command-line
    arguments in order and a configuration or model loaded after them would
    replace the setting. They set ``debugging_features`` to ``gdbserver``, so
    any other debugging features the configuration lists are dropped for that
    run.

    Raises:
        ValueError: If ``gdb_port`` is not a valid TCP port.
    """
    cmd = [EMULATOR_BINARY]

    if with_logging:
        cmd.append("--log")

    if model:
        cmd.extend(["--model", model])
    elif config_path:
        cmd.extend(["-f", str(config_path)])

    if cd_image:
        cmd.extend(["--cdimage", str(cd_image)])

    if disk_image:
        cmd.extend(["-0", str(disk_image)])

    if lha_file:
        cmd.append(str(lha_file))

    if disk_swapper:
        if not disk_image:
            cmd.extend(["-0", disk_swapper[0]])
        cmd.append(f"-diskswapper={','.join(disk_swapper)}")

    if autostart:
        cmd.append("-G")

    if gdb_port is not None:
        cmd.extend(
            [
                "-s",
                "debugging_features=gdbserver",
                "-s",
                f"gdb_port={validate_gdb_port(gdb_port)}",
            ]
        )

    return cmd


def _popen_session_kwargs() -> dict[str, Any]:
    """Return the platform-supported process-detachment options.

    ``start_new_session`` detaches the child from our session on POSIX
    platforms; ``subprocess.Popen`` rejects it outright on Windows.
    """
    if IS_WINDOWS:
        return {}
    return {"start_new_session": True}


def launch_process(
    cmd: list[str],
    log_path: Path | None = None,
) -> tuple[subprocess.Popen, Any]:
    """Launch Amiberry as a background process.

    Args:
        cmd: Command to execute.
        log_path: If provided, stdout is redirected to this log file.

    Returns:
        (process, log_file_or_None) — caller owns the log file handle if not None.
    """
    if log_path:
        log_file = open(log_path, "w")  # noqa: SIM115
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                **_popen_session_kwargs(),
            )
        except Exception:
            log_file.close()
            raise
        return proc, log_file
    else:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **_popen_session_kwargs(),
        )
        return proc, None


def terminate_process(proc: subprocess.Popen, timeout: float = 5.0) -> None:
    """Gracefully terminate a subprocess, falling back to kill.

    Sends SIGTERM, waits up to `timeout` seconds, then sends SIGKILL
    if the process is still alive.
    """
    try:
        proc.terminate()
    except ProcessLookupError:
        return  # Process already exited
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except ProcessLookupError:
            return  # Process exited between terminate and kill
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            pass


def _get_cache_key(search_dirs: list[Path], image_type: str, search_term: str) -> str:
    """Generate a cache key from scan parameters."""
    dirs_str = ",".join(str(d) for d in search_dirs)
    return f"{dirs_str}|{image_type}|{search_term}"


def clear_scan_cache() -> None:
    """Clear the scan cache. Useful for testing and manual invalidation."""
    _scan_cache.clear()


def scan_disk_images(
    search_dirs: list[Path],
    image_type: str = "all",
    search_term: str = "",
) -> list[dict[str, Any]]:
    """Scan directories for disk images, with optional type filtering and search.

    Returns a deduplicated list of image info dicts sorted by name.
    Uses targeted extension globs for performance and caches results with 60s TTL.
    """
    cache_key = _get_cache_key(search_dirs, image_type, search_term)
    now = time.time()

    if cache_key in _scan_cache:
        timestamp, cached_result = _scan_cache[cache_key]
        if now - timestamp < _SCAN_CACHE_TTL:
            return cached_result

    extensions = get_extensions_for_type(image_type)
    ext_set = {e.lower() for e in extensions}
    search_lower = search_term.lower() if search_term else ""

    seen: set[tuple[int, int]] = set()
    images: list[dict[str, Any]] = []

    for search_dir in unique_existing_dirs(search_dirs):
        for ext in ext_set:
            for img_path in search_dir.rglob(f"*{ext}"):
                if not img_path.is_file():
                    continue
                if search_lower and search_lower not in img_path.name.lower():
                    continue
                try:
                    file_stat = img_path.stat()
                except OSError:
                    continue
                key = (file_stat.st_dev, file_stat.st_ino)
                if key in seen:
                    continue
                seen.add(key)
                images.append(
                    {
                        "name": img_path.name,
                        "path": str(img_path),
                        "type": classify_image_type(img_path.suffix),
                        "size": file_stat.st_size,
                    }
                )

    images.sort(key=lambda x: x["name"].lower())
    _scan_cache[cache_key] = (now, images)
    return images


def format_log_timestamp(mtime: float) -> str:
    """Format a file modification time as a human-readable timestamp."""
    return (
        datetime.datetime.fromtimestamp(mtime, tz=datetime.timezone.utc)
        .astimezone()
        .strftime("%Y-%m-%d %H:%M:%S")
    )


def normalize_log_path(log_name: str) -> Path:
    """Ensure a log name has a .log extension and return the full path.

    Raises:
        ValueError: If the resulting path is outside LOG_DIR (path traversal).
    """
    if not log_name.endswith(".log"):
        log_name += ".log"
    result = (LOG_DIR / log_name).resolve()
    if not _is_path_within(result, LOG_DIR):
        raise ValueError(f"Invalid log name: {log_name}")
    return result


def format_signal_info(returncode: int) -> str:
    """Format a negative return code as a signal name.

    Returns a string like ' (killed by signal SIGTERM)' or ' (killed by signal 9)'.
    Returns empty string for non-negative return codes.
    """
    if returncode >= 0:
        return ""
    try:
        sig = signal.Signals(-returncode)
        return f" (killed by signal {sig.name})"
    except ValueError:
        return f" (killed by signal {-returncode})"


async def detect_amiberry_version() -> dict[str, Any]:
    """Detect Amiberry version by running --help.

    Uses asyncio subprocess to avoid blocking the event loop.
    """
    version_info: dict[str, Any] = {
        "binary": str(EMULATOR_BINARY),
        "available": False,
    }

    try:
        proc = await asyncio.create_subprocess_exec(
            EMULATOR_BINARY,
            "--help",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=5)
        output = (stdout or b"").decode("utf-8", errors="replace") + (
            stderr or b""
        ).decode("utf-8", errors="replace")

        version_info["available"] = True

        # Look for version string
        for line in output.split("\n"):
            line_lower = line.lower()
            if "version" in line_lower or "amiberry" in line_lower:
                version_info["version_line"] = line.strip()
                break

        # Check for features
        features = []
        if "--log" in output:
            features.append("console_logging")
        if "--model" in output:
            features.append("model_presets")
        if "--cdimage" in output or "cdimage" in output:
            features.append("cd_image_support")
        if "--dump-paths" in output:
            features.append("dump_paths")
        if "--dump-config" in output:
            features.append("dump_config")
        if "lua" in output.lower():
            features.append("lua_scripting")

        version_info["features"] = features

    except FileNotFoundError:
        version_info["available"] = False
        version_info["error"] = f"Binary not found: {EMULATOR_BINARY}"
    except asyncio.TimeoutError:
        version_info["available"] = False
        version_info["error"] = "Timed out getting version info"
    except Exception as e:
        version_info["available"] = False
        version_info["error"] = str(e)

    return version_info
