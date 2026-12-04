# Amiberry HTTP API Integration Guide

This guide shows you how to control Amiberry using the HTTP API from various automation platforms.

## Overview

The Amiberry HTTP API is a REST API server that works on Linux, FreeBSD, and macOS. It can be integrated with:

- **Siri Shortcuts** (macOS/iOS)
- **Google Assistant** (Android/Linux)
- **Home Assistant**
- **curl/wget** (command line)
- **Any HTTP client or automation tool**

## Prerequisites

1. The HTTP API server must be running (see installation below)
2. Your machine must be accessible (localhost for same device, or network IP for remote)
3. Automation tool of your choice

## API Server Endpoints

The API server provides these endpoints:

### Core Endpoints
- `GET /` - API name, version, platform and status
- `GET /status` - Check if Amiberry is running
- `POST /stop` - Stop Amiberry
- `GET /configs` - List all configurations
- `POST /launch` - Launch with config, model, or .lha file
- `POST /quick-launch/{name}` - Quick launch (A500, A1200, CD32, or config name)
- `POST /launch-lha` - Launch .lha archive file directly
- `GET /disk-images` - List disk images
- `GET /savestates` - List savestates
- `GET /platform` - Get platform information

### Configuration Endpoints
- `GET /configs/{name}` - Get raw config file contents
- `GET /configs/{name}/parsed` - Get parsed config as JSON
- `POST /configs/create/{name}` - Create new config from template
- `PATCH /configs/{name}` - Modify existing config

### Launch Endpoints
- `POST /launch-with-logging` - Launch with log capture
- `POST /launch-whdload` - Launch WHDLoad game by search
- `POST /launch-cd` - Launch CD image (ISO/CUE/CHD)
- `POST /disk-swapper` - Configure multi-disk games

### Media Endpoints
- `GET /cd-images` - List CD images
- `GET /logs` - List captured log files
- `GET /logs/{name}` - Get log content

### Analysis Endpoints
- `GET /savestates/{name}/inspect` - Get savestate metadata
- `GET /roms` - List identified ROMs
- `GET /roms/identify?rom_path=...` - Identify a ROM by path (must be inside the Amiberry home directory)
- `GET /version` - Get Amiberry version

### Runtime Control Endpoints
> **Note:** These endpoints require Amiberry built with `USE_IPC_SOCKET=ON`
> (the default on Linux, FreeBSD, macOS, and current Windows builds). The
> server talks to the Unix socket on POSIX/macOS and to the
> `\\.\pipe\amiberry` named pipe on Windows; multiple instances use
> `amiberry_1` through `amiberry_9` on both transports.

**Emulation Control**
- `GET /runtime/status` - Get emulation status (paused state, loaded config, floppies)
- `POST /runtime/pause` - Pause running emulation
- `POST /runtime/resume` - Resume paused emulation
- `POST /runtime/reset` - Reset emulation (soft or hard)
- `POST /runtime/quit` - Quit Amiberry
- `POST /runtime/frame-advance` - Advance N frames when paused

**Media Control**
- `POST /runtime/insert-floppy` - Insert floppy disk into drive
- `POST /runtime/eject-floppy` - Eject floppy from drive
- `GET /runtime/list-floppies` - List all floppy drives and contents
- `POST /runtime/insert-cd` - Insert CD image
- `POST /runtime/eject-cd` - Eject CD
- `POST /runtime/disk-swap` - Insert a swapper-list disk (`disk_num` 0-19, `drive` 0-3)
- `GET /runtime/disk-swap/{drive}` - Query which swapper slot is in a drive (`disk_num` -1 if none)

**State Management**
- `POST /runtime/screenshot` - Take a screenshot
- `POST /runtime/screenshot-view` - Return exact screenshot bytes and actionable metadata
- `POST /runtime/save-state` - Save state while running
- `POST /runtime/load-state` - Load a savestate
- `POST /runtime/quicksave` - Quick save to slot (0-9)
- `POST /runtime/quickload` - Quick load from slot (0-9)

**Audio Control**
- `GET /runtime/volume` - Get current volume
- `POST /runtime/volume` - Set volume (0-100)
- `POST /runtime/mute` - Mute audio
- `POST /runtime/unmute` - Unmute audio

**Display Control**
- `POST /runtime/fullscreen` - Toggle fullscreen/windowed mode
- `GET /runtime/warp` - Get warp mode status
- `POST /runtime/warp` - Enable/disable warp mode
- `GET /runtime/display-mode` - Get current display mode
- `POST /runtime/display-mode` - Set mode (0=window, 1=fullscreen, 2=fullwindow)
- `GET /runtime/ntsc` - Get video mode (PAL/NTSC)
- `POST /runtime/ntsc` - Set video mode (0=PAL, 1=NTSC)

**Sound Control**
- `GET /runtime/sound-mode` - Get current sound mode
- `POST /runtime/sound-mode` - Set mode (0=off, 1=normal, 2=stereo, 3=best)

**Joystick/Input Control**
- `GET /runtime/joyport/{port}` - Get port mode (port: 0-3)
- `POST /runtime/joyport` - Set port mode (modes: 0=default, 2=mouse, 3=joy, 7=cd32)
- `GET /runtime/autofire/{port}` - Get autofire mode for port
- `POST /runtime/autofire` - Set autofire (0=off, 1=normal, 2=toggle, 3=always, 4=toggle_noaf)

**Status**
- `GET /runtime/led-status` - Get all LED states (power, floppy, HD, CD, caps)
- `GET /runtime/harddrives` - List mounted hard drives/directories

**Configuration**
- `GET /runtime/config/{option}` - Get config option value
- `POST /runtime/config` - Set config option value
- `GET /runtime/configs` - List available config files

**Input Control**
- `POST /runtime/key` - Send keyboard input (keycode + state)
- `POST /runtime/type` - Send a string of text character by character (optional `keymap` host path; US by default)
- `POST /runtime/paste` - Paste text through the guest clipboard (Right Amiga+V)
- `POST /runtime/mouse` - Send mouse input
- `POST /runtime/gui/move` - Move or hover using pixels from a screenshot view
- `POST /runtime/gui/click` - Click or double-click using pixels from a screenshot view
- `POST /runtime/gui/drag` - Drag using pixels from a screenshot view
- `POST /runtime/mouse-speed` - Set mouse sensitivity
- `GET /runtime/mouse-speed` - Get current mouse sensitivity
- `POST /runtime/mouse-grab` - Toggle mouse capture/grab

**Floppy Control**
- `GET /runtime/floppy-speed` - Get current floppy speed
- `POST /runtime/floppy-speed` - Set speed (0=turbo, 100=1x, 200=2x, 400=4x, 800=8x)
- `GET /runtime/disk-write-protect/{drive}` - Get disk write protection status
- `POST /runtime/disk-write-protect` - Set disk write protection for drive

**Display Control (additional)**
- `POST /runtime/rtg` - Toggle between RTG and chipset display
- `POST /runtime/status-line` - Cycle status line (off/chipset/rtg/both)
- `GET /runtime/fps` - Get current frame rate and idle percentage

**Hardware/Chipset Control**
- `GET /runtime/chipset` - Get current chipset
- `POST /runtime/chipset` - Set chipset (OCS, ECS_AGNUS, ECS_DENISE, ECS, AGA)
- `GET /runtime/cpu-speed` - Get current CPU speed setting
- `POST /runtime/cpu-speed` - Set CPU speed (-1=max, 0=cycle-exact, >0=%)
- `GET /runtime/memory-config` - Get all memory sizes (chip, fast, bogo, z3, rtg)

**Memory Management**
- `POST /runtime/chip-mem` - Set chip memory size
- `POST /runtime/fast-mem` - Set fast memory size
- `POST /runtime/slow-mem` - Set slow (bogo) memory size
- `POST /runtime/z3-mem` - Set Zorro III memory size

**CPU Model**
- `GET /runtime/cpu-model` - Get current CPU model
- `POST /runtime/cpu-model` - Set CPU model (68000, 68010, 68020, 68030, 68040, 68060)

**Window & Display Settings**
- `GET /runtime/window-size` - Get current window size
- `POST /runtime/window-size` - Set window size
- `GET /runtime/scaling` - Get current scaling mode
- `POST /runtime/scaling` - Set scaling mode
- `GET /runtime/line-mode` - Get current line mode
- `POST /runtime/line-mode` - Set line mode
- `GET /runtime/resolution` - Get current resolution
- `POST /runtime/resolution` - Set resolution
- `GET /runtime/autocrop` - Get autocrop status
- `POST /runtime/autocrop` - Enable/disable autocrop

**WHDLoad Runtime Control**
- `GET /runtime/whdload` - Get current WHDLoad settings
- `POST /runtime/whdload` - Set WHDLoad custom fields
- `DELETE /runtime/whdload` - Clear WHDLoad custom fields

**Debugger**
- `POST /runtime/debug/activate` - Activate debugger
- `POST /runtime/debug/deactivate` - Deactivate debugger
- `GET /runtime/debug/status` - Get debugger status
- `POST /runtime/debug/step` - Step one instruction
- `POST /runtime/debug/step-over` - Step over subroutine calls
- `POST /runtime/debug/continue` - Continue execution
- `POST /runtime/debug/monitor` - Run one GDB monitor command. Body is `{"text":"tasks"}`. State-changing commands need the emulator paused or the debugger stopped. The reply `reason` on `GET /runtime/debug/status` is present only while `stopped=1` (watch, condition, exception, or process-entry stops).
- `GET /runtime/debug/gdb-server` - Report the GDB server state: `enabled`, `port`, `listening`, `connected`, and `error` when Amiberry could not open the port. `data.connect` holds the GDB commands for attaching while the server listens. Needs an Amiberry with the `GDB_SERVER_*` IPC commands; an older build gets a 400 that says so.
- `POST /runtime/debug/gdb-server/enable` - Turn the server on. The optional body `{"port": 2345}` (1-65535) changes the port. The call polls the status for up to 3 seconds. `success` is `true` when the server listens; `false` (still HTTP 200) means it is enabled but not listening, because the port is in use or the emulation is not running, and `data.error` carries Amiberry's text when it reports one.
- `POST /runtime/debug/gdb-server/disable` - Turn the server off. An attached client is disconnected and emulation resumes.
- The GDB server listens on 127.0.0.1 only and has no authentication. While a GDB client is connected, state-changing `POST /runtime/debug/monitor` commands are refused; a GDB connection is refused while IPC holds monitor state. PC breakpoints set over IPC are not refused, stay active during the GDB session and survive a detach. Enabling or disabling is a run-time preference like the GUI checkbox and is kept only if the configuration is saved.
- `GET /runtime/cpu/regs` - Get CPU register values
- `GET /runtime/custom/regs` - Get custom chipset register values
- `POST /runtime/disassemble` - Disassemble memory at address
- `GET /runtime/breakpoints` - List breakpoints
- `POST /runtime/breakpoints` - Set breakpoint (`address`, optional `slot` 0-19)
- `DELETE /runtime/breakpoints` - Delete breakpoint

**Hardware State**
- `GET /runtime/copper/state` - Get Copper state
- `GET /runtime/blitter/state` - Get Blitter state
- `GET /runtime/drive/state` - Get floppy drive state
- `GET /runtime/audio/state` - Get audio channel state
- `GET /runtime/dma/state` - Get DMA channel state

**Utility**
- `GET /runtime/version` - Get Amiberry version info
- `GET /runtime/ping` - Test IPC connection
- `GET /runtime/help` - List IPC commands accepted by the running emulator
- `GET /runtime/ipc-check` - Check if IPC is available
- `GET /runtime/active-instance` - Get the currently active Amiberry instance
- `POST /runtime/active-instance` - Set the active Amiberry instance (e.g. 0, 1, 2)

### Process Lifecycle & Troubleshooting Endpoints

**Process Management**
- `GET /process/alive` - Check if Amiberry process is running
- `GET /process/info` - Get detailed process info (PID, exit code, signal, crash detection)
- `POST /process/kill` - Force kill the running Amiberry process
- `POST /process/wait-for-exit` - Wait for process to exit with timeout
- `POST /process/restart` - Kill and re-launch with same command
- `POST /process/crash-info` - Detect crashes via process state and log scanning

**Memory Access**
- `POST /runtime/memory/read` - Read emulated Amiga memory (1/2/4 bytes)
- `POST /runtime/memory/write` - Write emulated Amiga memory

**Runtime Config & Debug**
- `POST /runtime/load-config` - Load .uae config into running emulation
- `POST /runtime/debug/step-over` - Step over subroutine calls (JSR/BSR)

**Screenshot Analysis**
- `POST /runtime/screenshot-view` - Take a screenshot and return exact base64-encoded image data plus actionable metadata

**Log Tailing**
- `POST /logs/tail` - Get new log lines since last read (incremental)
- `POST /logs/wait-for-pattern` - Wait for regex pattern in log output

**Workflow Automation**
- `GET /health` - Comprehensive health check (process + IPC + emulation status)
- `POST /launch-and-wait` - Launch Amiberry and wait until IPC socket is ready

Full API documentation available at: `http://localhost:8080/docs`

### Screenshot-driven GUI automation

The GUI action API is screenshot-first. A coordinate is meaningful only with
the exact screenshot that supplied it:

1. `POST /runtime/screenshot-view`.
2. Decode or display `data.base64`, then choose integer pixel coordinates
   inside `data.actionable_bounds`.
3. Send `data.capture_id` and a caller-generated `request_id` to one of the
   `/runtime/gui/*` action endpoints.
4. Read the action result and obey `next_action` and `recapture_required`.

The controller reads and registers the immutable image before it returns the
capture. Do not replace or recapture the file and assume the old coordinates
still describe it.

#### Capture

```bash
curl -sS -X POST http://localhost:8080/runtime/screenshot-view \
  -H "Content-Type: application/json" \
  -d '{}'
```

The response uses the standard `success`, `message`, and `data` envelope. Its
`data` object contains:

```json
{
  "path": "/path/to/screenshots/debug_20260803_120000.png",
  "base64": "<exact image bytes as base64>",
  "mime_type": "image/png",
  "size": 12345,
  "schema_version": 1,
  "controller_id": "ctrl_...",
  "capture_id": "ctrl_...:cap_...",
  "actionable": true,
  "coordinate_space": "screenshot_pixels",
  "image_width": 1280,
  "image_height": 720,
  "actionable_bounds": {
    "x": 80,
    "y": 45,
    "width": 1120,
    "height": 630
  },
  "next_action": "none"
}
```

`actionable_bounds` is a half-open rectangle: valid points satisfy
`x <= point_x < x + width` and `y <= point_y < y + height`. All public action
coordinates use screenshot pixels. The controller owns the window, viewport,
HiDPI, and monitor conversion; clients must not pre-scale the coordinates.

An older Amiberry runtime can still return visible image data, but its metadata
will contain `actionable=false`, `capture_id=null`,
`actionable_bounds=null`, and `next_action="upgrade_runtime"`. Do not call an
action endpoint with that image. There is no relative-coordinate fallback.

Actionable capture currently requires Amiberry's SDL or OpenGL renderer. The
Vulkan renderer still supports legacy screenshots, but screenshot-view returns
an error for actionable capture because Vulkan cannot yet bind the saved pixels
to the exact presented frame geometry.

An optional `filename` may be supplied, but it must resolve inside the configured
screenshot directory:

```json
{"filename": "/configured/screenshot/directory/menu.png"}
```

#### Actions

Move or hover, optionally waiting at the destination for `dwell_ms`:

```bash
curl -sS -X POST http://localhost:8080/runtime/gui/move \
  -H "Content-Type: application/json" \
  -d '{
    "capture_id": "ctrl_...:cap_...",
    "request_id": "menu-hover-1",
    "x": 410,
    "y": 265,
    "dwell_ms": 250
  }'
```

Click or double-click:

```bash
curl -sS -X POST http://localhost:8080/runtime/gui/click \
  -H "Content-Type: application/json" \
  -d '{
    "capture_id": "ctrl_...:cap_...",
    "request_id": "menu-open-1",
    "x": 410,
    "y": 265,
    "button": "left",
    "click_count": 2
  }'
```

Drag between two points from the same capture:

```bash
curl -sS -X POST http://localhost:8080/runtime/gui/drag \
  -H "Content-Type: application/json" \
  -d '{
    "capture_id": "ctrl_...:cap_...",
    "request_id": "icon-drag-1",
    "start_x": 250,
    "start_y": 180,
    "end_x": 650,
    "end_y": 420,
    "button": "left"
  }'
```

The request schemas are closed: unknown fields are rejected. Their exact
fields and defaults are:

| Endpoint | Required | Optional |
|----------|----------|----------|
| `/runtime/gui/move` | `capture_id`, `request_id`, `x`, `y` | `dwell_ms`: integer `0..5000`, default `0` |
| `/runtime/gui/click` | `capture_id`, `request_id`, `x`, `y` | `button`: `left`, `right`, or `middle`, default `left`; `click_count`: `1` or `2`, default `1` |
| `/runtime/gui/drag` | `capture_id`, `request_id`, `start_x`, `start_y`, `end_x`, `end_y` | `button`: `left`, `right`, or `middle`, default `left` |

Coordinates are non-negative integers and are also checked against the exact
capture's image and actionable bounds. `request_id` must be 1-128 characters
from `A-Z`, `a-z`, `0-9`, `.`, `_`, `:`, or `-`.

#### Results, retries, and recovery

Every action endpoint returns the same versioned JSON result shape, including
on a domain error:

```json
{
  "schema_version": 1,
  "ok": true,
  "code": "ok",
  "message": "GUI action completed",
  "controller_id": "ctrl_...",
  "request_id": "menu-open-1",
  "action": "click",
  "execution_state": "completed",
  "failure_phase": null,
  "next_action": "none",
  "retryable": false,
  "recapture_required": false,
  "cleanup_state": "confirmed",
  "cleanup_context": {},
  "deduplicated": false,
  "capture_id": "ctrl_...:cap_...",
  "requested_coordinates": [{"x": 410, "y": 265}],
  "applied_coordinates": [{"x": 512, "y": 333}],
  "runtime_id": "...",
  "geometry_revision": 42
}
```

`requested_coordinates` are screenshot pixels; `applied_coordinates` are the
window-logical points confirmed by Amiberry. These values are evidence, not
coordinates to feed back into another public action.

Use the response guidance rather than deriving a retry from the HTTP status:

| `code` | Normal `next_action` | Required handling |
|--------|----------------------|-------------------|
| `ok` | `none` | Action completed. |
| `unsupported_capability`, `capture_not_actionable` | `upgrade_runtime` | Upgrade Amiberry before attempting GUI actions. |
| `capture_unknown`, `capture_evicted`, `capture_stale` | `recapture` | Take a new screenshot view and choose coordinates again. |
| `capture_wrong_controller` | `recapture_here` | Capture through this controller process. |
| `capture_wrong_instance` | `select_instance` | Select the intended instance, then capture there. |
| `coordinate_out_of_bounds`, `action_rejected` | `correct_request` | Correct the request; if `execution_state` is `outcome_unknown`, follow the returned `reconcile` guidance instead. |
| `automation_busy`, `action_in_progress` | `wait_then_retry` | Retry only when `retryable=true`, with the identical payload and ID. |
| `request_id_conflict` | `new_request_id` | The ID is bound to different payload bytes; choose a new ID. |
| `input_not_ready` | `restore_focus` | Restore focus/readiness, then follow the returned retry/recapture fields. |
| `runtime_unreachable` | `retry` or `reconcile` | Retry only when the result says it is safe; reconcile an unknown outcome. |
| `cleanup_unconfirmed` | `reconcile` | Treat the outcome as unknown and inspect the visible state. Never replay blindly. |

`failure_phase`, `execution_state`, `cleanup_state`, and `cleanup_context` make
partial click/drag outcomes explicit. `cleanup_unconfirmed` means release or
temporary input-setting restoration could not be confirmed, even if an earlier
phase may have applied. A new action is not a cleanup strategy.

`request_id` provides bounded controller-local deduplication. An identical
retained retry returns the original terminal result with `deduplicated=true`;
the same ID with a changed payload returns `request_id_conflict`. The ledger is
bounded, so this is not permanent global storage.

`capture_id` is also bounded and controller-process scoped, and it is bound to
the selected Amiberry instance. Reuse it only while the controller confirms the
same runtime identity, geometry revision, and monitor; obey any recapture
response. Run one controller process per runtime instance. Running the MCP and
HTTP servers simultaneously against the same Amiberry instance is unsupported.

The action API is supported on Linux, macOS, and Windows. Automated tests
cover the schemas, MCP/HTTP parity, geometry translation, stale guards,
deduplication, and cleanup semantics. The Windows named-pipe path has been
validated live end to end against an installed Amiberry build, down to mouse
button state read back from the emulated CIA registers. Live end-to-end Linux
and macOS validation remains a separate release check; this documentation
does not claim that matrix has run.

HTTP action status mapping is `200` for `ok`, `404` for unknown/evicted
captures, `422` for coordinate bounds failures, `501` for an unsupported
runtime capability, `503` for runtime/cleanup uncertainty, and `409` for other
domain conflicts. FastAPI envelope validation also returns its standard `422`
response before an action starts.

---

## Siri Shortcuts (macOS/iOS)

### 1. Launch Amiga 500

**Voice command:** "Hey Siri, launch Amiga 500"

**Shortcut steps:**
1. Open Shortcuts app
2. Create new shortcut named "Launch Amiga 500"
3. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/quick-launch/A500`
   - Method: POST
4. Add action: "Show Result" (optional, for confirmation)
5. In shortcut settings, add Siri phrase: "Launch Amiga 500"

### 2. Launch Specific Configuration

**Voice command:** "Hey Siri, launch Workbench"

**Shortcut steps:**
1. Create new shortcut named "Launch Workbench"
2. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/quick-launch/Workbench`
   - Method: POST
3. Add action: "Show Notification"
   - Title: "Amiberry"
   - Body: "Launching Workbench configuration"
4. Add Siri phrase: "Launch Workbench"

### 3. Stop Amiberry

**Voice command:** "Hey Siri, stop Amiberry"

**Shortcut steps:**
1. Create new shortcut named "Stop Amiberry"
2. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/stop`
   - Method: POST
3. Add action: "Show Notification"
   - Title: "Amiberry"
   - Body: "Stopping emulator"
4. Add Siri phrase: "Stop Amiberry"

### 4. Launch .lha Archive

**Voice command:** "Hey Siri, play Kick Off"

**Shortcut steps:**
1. Create new shortcut named "Play Kick Off"
2. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/launch-lha?lha_path=/Users/yourname/Amiberry/Lha/KickOff.lha`
   - Method: POST
3. Add action: "Show Notification"
4. Add Siri phrase: "Play Kick Off"

### 5. Launch WHDLoad Game by Search

**Voice command:** "Hey Siri, play Turrican"

**Shortcut steps:**
1. Create new shortcut named "Play Turrican"
2. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/launch-whdload?search=Turrican`
   - Method: POST
3. Add action: "Show Notification"
4. Add Siri phrase: "Play Turrican"

### 6. Pause/Resume Emulation (Runtime Control)

**Voice command:** "Hey Siri, pause Amiberry" / "Hey Siri, resume Amiberry"

**Shortcut steps:**
1. Create new shortcut named "Pause Amiberry"
2. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/runtime/pause`
   - Method: POST
3. Add Siri phrase: "Pause Amiberry"

4. Create another shortcut named "Resume Amiberry"
5. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/runtime/resume`
   - Method: POST
6. Add Siri phrase: "Resume Amiberry"

### 7. Take Screenshot (Runtime Control)

**Voice command:** "Hey Siri, screenshot Amiberry"

**Shortcut steps:**
1. Create new shortcut named "Screenshot Amiberry"
2. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/runtime/screenshot`
   - Method: POST
   - Request Body: JSON
   - Body: `{"filename": "/Users/yourname/Pictures/amiberry_screenshot.png"}`
3. Add Siri phrase: "Screenshot Amiberry"

### 8. Quick Save/Load (Runtime Control)

**Voice command:** "Hey Siri, quick save Amiberry" / "Hey Siri, quick load Amiberry"

**Shortcut steps:**
1. Create new shortcut named "Quick Save Amiberry"
2. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/runtime/quicksave`
   - Method: POST
   - Request Body: JSON
   - Body: `{"slot": 0}`
3. Add Siri phrase: "Quick save Amiberry"

4. Create another shortcut named "Quick Load Amiberry"
5. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/runtime/quickload`
   - Method: POST
   - Request Body: JSON
   - Body: `{"slot": 0}`
6. Add Siri phrase: "Quick load Amiberry"

### 9. Toggle NTSC Mode (Runtime Control)

**Voice command:** "Hey Siri, switch Amiberry to NTSC"

**Shortcut steps:**
1. Create new shortcut named "Amiberry NTSC Mode"
2. Add action: "Get Contents of URL"
   - URL: `http://localhost:8080/runtime/ntsc`
   - Method: POST
   - Request Body: JSON
   - Body: `{"enabled": true}`
3. Add Siri phrase: "Switch Amiberry to NTSC"

### Remote Access from iOS

**Option 1: Local Network**
1. Get your Mac/Linux machine's IP: `ip addr show` or `ipconfig getifaddr en0`
2. In iOS Shortcuts, use: `http://YOUR_IP:8080/...`

**Option 2: SSH Tunnel**
1. Enable Remote Login/SSH
2. Create tunnel: `ssh -L 8080:localhost:8080 user@your-machine`
3. Use `http://localhost:8080/...` in shortcuts

---

## Google Assistant (Android/Linux)

### Using Tasker + AutoVoice

**1. Install Apps:**
- Tasker (automation app)
- AutoVoice (Google Assistant integration)

**2. Create Task:**
1. Create new Task in Tasker: "Launch Amiga 500"
2. Add action: Net → HTTP Request
   - Method: POST
   - URL: `http://localhost:8080/quick-launch/A500`
3. Save task

**3. Create AutoVoice Command:**
1. Create new Profile in Tasker
2. Event → Plugin → AutoVoice Recognized
3. Configuration: "launch amiga five hundred"
4. Link to "Launch Amiga 500" task

**4. Test:**
Say "OK Google, launch amiga five hundred"

### Using IFTTT

**1. Create Webhook:**
1. Go to IFTTT.com
2. Create new Applet
3. If: Google Assistant → Say a phrase ("Launch Amiga 500")
4. Then: Webhooks → Make a web request
   - URL: `http://YOUR_IP:8080/quick-launch/A500`
   - Method: POST
   - Content Type: application/json

**2. Test:**
Say "OK Google, launch Amiga 500"

---

## Home Assistant

### Configuration

Add to your `configuration.yaml`:

```yaml
rest_command:
  amiberry_launch_a500:
    url: http://localhost:8080/quick-launch/A500
    method: POST

  amiberry_launch_a1200:
    url: http://localhost:8080/quick-launch/A1200
    method: POST

  amiberry_launch_cd32:
    url: http://localhost:8080/quick-launch/CD32
    method: POST

  amiberry_launch_workbench:
    url: http://localhost:8080/quick-launch/Workbench
    method: POST

  amiberry_stop:
    url: http://localhost:8080/stop
    method: POST

  amiberry_launch_whdload:
    url: "http://localhost:8080/launch-whdload?search={{ search }}"
    method: POST

  # Runtime control (requires Amiberry with USE_IPC_SOCKET=ON)
  amiberry_pause:
    url: http://localhost:8080/runtime/pause
    method: POST

  amiberry_resume:
    url: http://localhost:8080/runtime/resume
    method: POST

  amiberry_reset:
    url: http://localhost:8080/runtime/reset
    method: POST

  amiberry_screenshot:
    url: http://localhost:8080/runtime/screenshot
    method: POST
    content_type: application/json
    payload: '{"filename": "{{ filename }}"}'

  amiberry_insert_floppy:
    url: http://localhost:8080/runtime/insert-floppy
    method: POST
    content_type: application/json
    payload: '{"drive": {{ drive }}, "image_path": "{{ path }}"}'

  amiberry_eject_floppy:
    url: http://localhost:8080/runtime/eject-floppy
    method: POST
    content_type: application/json
    payload: '{"drive": {{ drive }}}'

  amiberry_set_volume:
    url: http://localhost:8080/runtime/volume
    method: POST
    content_type: application/json
    payload: '{"volume": {{ volume }}}'

  amiberry_mute:
    url: http://localhost:8080/runtime/mute
    method: POST

  amiberry_unmute:
    url: http://localhost:8080/runtime/unmute
    method: POST

  amiberry_fullscreen:
    url: http://localhost:8080/runtime/fullscreen
    method: POST

  amiberry_warp:
    url: http://localhost:8080/runtime/warp
    method: POST
    content_type: application/json
    payload: '{"enabled": {{ enabled }}}'

  amiberry_quicksave:
    url: http://localhost:8080/runtime/quicksave
    method: POST
    content_type: application/json
    payload: '{"slot": {{ slot | default(0) }}}'

  amiberry_quickload:
    url: http://localhost:8080/runtime/quickload
    method: POST
    content_type: application/json
    payload: '{"slot": {{ slot | default(0) }}}'

  amiberry_display_mode:
    url: http://localhost:8080/runtime/display-mode
    method: POST
    content_type: application/json
    payload: '{"mode": {{ mode }}}'

  amiberry_ntsc:
    url: http://localhost:8080/runtime/ntsc
    method: POST
    content_type: application/json
    payload: '{"enabled": {{ enabled }}}'

  amiberry_sound_mode:
    url: http://localhost:8080/runtime/sound-mode
    method: POST
    content_type: application/json
    payload: '{"mode": {{ mode }}}'

  amiberry_joyport:
    url: http://localhost:8080/runtime/joyport
    method: POST
    content_type: application/json
    payload: '{"port": {{ port }}, "mode": {{ mode }}}'

  amiberry_autofire:
    url: http://localhost:8080/runtime/autofire
    method: POST
    content_type: application/json
    payload: '{"port": {{ port }}, "mode": {{ mode }}}'

  amiberry_floppy_speed:
    url: http://localhost:8080/runtime/floppy-speed
    method: POST
    content_type: application/json
    payload: '{"speed": {{ speed }}}'

  amiberry_disk_write_protect:
    url: http://localhost:8080/runtime/disk-write-protect
    method: POST
    content_type: application/json
    payload: '{"drive": {{ drive }}, "protected": {{ protected }}}'

  amiberry_rtg:
    url: http://localhost:8080/runtime/rtg
    method: POST

  amiberry_status_line:
    url: http://localhost:8080/runtime/status-line
    method: POST

  amiberry_mouse_grab:
    url: http://localhost:8080/runtime/mouse-grab
    method: POST

  amiberry_chipset:
    url: http://localhost:8080/runtime/chipset
    method: POST
    content_type: application/json
    payload: '{"chipset": "{{ chipset }}"}'

  amiberry_cpu_speed:
    url: http://localhost:8080/runtime/cpu-speed
    method: POST
    content_type: application/json
    payload: '{"speed": {{ speed }}}'

sensor:
  - platform: rest
    name: Amiberry Status
    resource: http://localhost:8080/status
    value_template: '{{ value_json.data.running }}'
    scan_interval: 10

  - platform: rest
    name: Amiberry Version
    resource: http://localhost:8080/version
    value_template: '{{ value_json.version }}'
    scan_interval: 3600
```

### Create Automation

```yaml
automation:
  - alias: "Launch Amiberry on button press"
    trigger:
      platform: state
      entity_id: input_button.amiga_button
    action:
      service: rest_command.amiberry_launch_a500
```

### Lovelace Card

```yaml
type: vertical-stack
cards:
  - type: entity
    entity: sensor.amiberry_status
  - type: entity
    entity: sensor.amiberry_version
  - type: button
    name: Launch A500
    tap_action:
      action: call-service
      service: rest_command.amiberry_launch_a500
  - type: button
    name: Launch A1200
    tap_action:
      action: call-service
      service: rest_command.amiberry_launch_a1200
  - type: button
    name: Launch CD32
    tap_action:
      action: call-service
      service: rest_command.amiberry_launch_cd32
  - type: button
    name: Stop Amiberry
    tap_action:
      action: call-service
      service: rest_command.amiberry_stop
  - type: button
    name: Pause
    tap_action:
      action: call-service
      service: rest_command.amiberry_pause
  - type: button
    name: Resume
    tap_action:
      action: call-service
      service: rest_command.amiberry_resume
  - type: button
    name: Screenshot
    tap_action:
      action: call-service
      service: rest_command.amiberry_screenshot
      service_data:
        filename: "/tmp/amiberry_screenshot.png"
  - type: button
    name: Quick Save
    tap_action:
      action: call-service
      service: rest_command.amiberry_quicksave
      service_data:
        slot: 0
  - type: button
    name: Quick Load
    tap_action:
      action: call-service
      service: rest_command.amiberry_quickload
      service_data:
        slot: 0
```

---

## Command Line (curl)

### Basic Operations

```bash
# Launch Amiga 500
curl -X POST http://localhost:8080/quick-launch/A500

# Launch Amiga 1200
curl -X POST http://localhost:8080/quick-launch/A1200

# Launch CD32
curl -X POST http://localhost:8080/quick-launch/CD32

# Stop Amiberry
curl -X POST http://localhost:8080/stop

# Check status
curl http://localhost:8080/status

# List configurations
curl http://localhost:8080/configs
```

### Launch with .lha file

```bash
curl -X POST "http://localhost:8080/launch-lha?lha_path=/home/user/Amiberry/lha/game.lha"
```

### Launch with JSON payload

```bash
curl -X POST http://localhost:8080/launch \
  -H "Content-Type: application/json" \
  -d '{
    "model": "A500",
    "disk_image": "/path/to/disk.adf",
    "autostart": true
  }'
```

To start the GDB remote server at launch (Amiberry 8.4.1 or later), add
`gdb_port`. `/launch`, `/launch-with-logging`, and `/launch-and-wait` accept it.
It appends `-s debugging_features=gdbserver -s gdb_port=2345` to the command
line, which replaces any other `debugging_features` values from the
configuration for that run:

```bash
curl -X POST http://localhost:8080/launch \
  -H "Content-Type: application/json" \
  -d '{"model": "A1200", "gdb_port": 2345}'
```

### Launch with Logging

```bash
# Launch with model and logging
curl -X POST http://localhost:8080/launch-with-logging \
  -H "Content-Type: application/json" \
  -d '{"model": "A500"}'

# Launch config with logging
curl -X POST http://localhost:8080/launch-with-logging \
  -H "Content-Type: application/json" \
  -d '{"config_name": "MyConfig"}'
```

### WHDLoad Games

```bash
# Search and launch WHDLoad game
curl -X POST "http://localhost:8080/launch-whdload?search=Turrican"

# Launch specific .lha file
curl -X POST "http://localhost:8080/launch-whdload?search=Turrican2.lha"
```

### CD Images

```bash
# List CD images
curl http://localhost:8080/cd-images

# Launch CD image
curl -X POST http://localhost:8080/launch-cd \
  -H "Content-Type: application/json" \
  -d '{"cd_path": "/path/to/game.iso"}'

# Launch with specific model
curl -X POST http://localhost:8080/launch-cd \
  -H "Content-Type: application/json" \
  -d '{"cd_path": "/path/to/game.cue", "model": "CDTV"}'
```

### Multi-Disk Games

```bash
# Configure disk swapper
curl -X POST http://localhost:8080/disk-swapper \
  -H "Content-Type: application/json" \
  -d '{
    "disk_paths": [
      "/path/to/disk1.adf",
      "/path/to/disk2.adf",
      "/path/to/disk3.adf"
    ]
  }'
```

### Configuration Management

```bash
# Get parsed config as JSON
curl http://localhost:8080/configs/MyConfig.uae/parsed

# Create new config from template
curl -X POST "http://localhost:8080/configs/create/my-new-config?model=A1200"

# Create config with options
curl -X POST "http://localhost:8080/configs/create/gaming-config?model=A1200" \
  -H "Content-Type: application/json" \
  -d '{"fastmem_size": "8", "cpu_speed": "max"}'

# Modify existing config
curl -X PATCH http://localhost:8080/configs/MyConfig.uae \
  -H "Content-Type: application/json" \
  -d '{"floppy_speed": "800", "gfx_width": "720"}'
```

### Logs

```bash
# List captured logs
curl http://localhost:8080/logs

# Get specific log content
curl http://localhost:8080/logs/amiberry_20240115_143022.log
```

### Savestate Analysis

```bash
# Inspect savestate metadata
curl http://localhost:8080/savestates/mysave.uss/inspect
```

### ROM Management

```bash
# List all identified ROMs
curl http://localhost:8080/roms

# Identify specific ROM (path must be inside the Amiberry home directory)
curl "http://localhost:8080/roms/identify?rom_path=$HOME/Amiberry/ROMs/kick13.rom"
```

### Version Info

```bash
# Get Amiberry version
curl http://localhost:8080/version
```

### Runtime Control

> **Note:** Runtime control requires Amiberry built with `USE_IPC_SOCKET=ON`

```bash
# Check if IPC is available
curl http://localhost:8080/runtime/ipc-check

# Get emulation status
curl http://localhost:8080/runtime/status

# Pause emulation
curl -X POST http://localhost:8080/runtime/pause

# Resume emulation
curl -X POST http://localhost:8080/runtime/resume

# Soft reset
curl -X POST http://localhost:8080/runtime/reset

# Hard reset
curl -X POST http://localhost:8080/runtime/reset \
  -H "Content-Type: application/json" \
  -d '{"hard": true}'

# Take screenshot
curl -X POST http://localhost:8080/runtime/screenshot \
  -H "Content-Type: application/json" \
  -d '{"filename": "/tmp/screenshot.png"}'

# Save state while running
curl -X POST http://localhost:8080/runtime/save-state \
  -H "Content-Type: application/json" \
  -d '{"state_file": "/path/to/save.uss", "config_file": "/path/to/save.uae"}'

# Load state while running
curl -X POST http://localhost:8080/runtime/load-state \
  -H "Content-Type: application/json" \
  -d '{"state_file": "/path/to/save.uss"}'

# Insert floppy disk into DF0
curl -X POST http://localhost:8080/runtime/insert-floppy \
  -H "Content-Type: application/json" \
  -d '{"drive": 0, "image_path": "/path/to/disk.adf"}'

# Insert CD image
curl -X POST http://localhost:8080/runtime/insert-cd \
  -H "Content-Type: application/json" \
  -d '{"image_path": "/path/to/game.iso"}'

# Get config option
curl http://localhost:8080/runtime/config/floppy_speed

# Set config option
curl -X POST http://localhost:8080/runtime/config \
  -H "Content-Type: application/json" \
  -d '{"option": "floppy_speed", "value": "800"}'

# Quit Amiberry gracefully
curl -X POST http://localhost:8080/runtime/quit

# Eject floppy from DF0
curl -X POST http://localhost:8080/runtime/eject-floppy \
  -H "Content-Type: application/json" \
  -d '{"drive": 0}'

# Eject CD
curl -X POST http://localhost:8080/runtime/eject-cd

# List floppy drives
curl http://localhost:8080/runtime/list-floppies

# List available configs
curl http://localhost:8080/runtime/configs

# Get current volume
curl http://localhost:8080/runtime/volume

# Set volume to 50%
curl -X POST http://localhost:8080/runtime/volume \
  -H "Content-Type: application/json" \
  -d '{"volume": 50}'

# Mute/Unmute audio
curl -X POST http://localhost:8080/runtime/mute
curl -X POST http://localhost:8080/runtime/unmute

# Toggle fullscreen
curl -X POST http://localhost:8080/runtime/fullscreen

# Get warp mode status
curl http://localhost:8080/runtime/warp

# Enable warp mode
curl -X POST http://localhost:8080/runtime/warp \
  -H "Content-Type: application/json" \
  -d '{"enabled": true}'

# Disable warp mode
curl -X POST http://localhost:8080/runtime/warp \
  -H "Content-Type: application/json" \
  -d '{"enabled": false}'

# Get Amiberry version
curl http://localhost:8080/runtime/version

# Ping (test connection)
curl http://localhost:8080/runtime/ping

# Check IPC availability
curl http://localhost:8080/runtime/ipc-check

# Get active Amiberry instance
curl http://localhost:8080/runtime/active-instance

# Set active Amiberry instance to control
curl -X POST http://localhost:8080/runtime/active-instance \
  -H "Content-Type: application/json" \
  -d '{"instance": 1}'

# Advance 1 frame (when paused)
curl -X POST http://localhost:8080/runtime/frame-advance \
  -H "Content-Type: application/json" \
  -d '{"count": 1}'

# Send mouse movement
curl -X POST http://localhost:8080/runtime/mouse \
  -H "Content-Type: application/json" \
  -d '{"dx": 10, "dy": 5, "buttons": 0}'

# Set mouse speed
curl -X POST http://localhost:8080/runtime/mouse-speed \
  -H "Content-Type: application/json" \
  -d '{"speed": 100}'

# Send key press (keycode 0x45 = ESC, state 1 = press)
curl -X POST http://localhost:8080/runtime/key \
  -H "Content-Type: application/json" \
  -d '{"keycode": 69, "state": 1}'

# Send text into emulation (types 'dir' then presses Return)
curl -X POST http://localhost:8080/runtime/type \
  -H "Content-Type: application/json" \
  -d '{"text": "dir\n", "delay_ms": 50}'

# Type for a guest that uses another keymap (host path to the keymap file)
curl -X POST http://localhost:8080/runtime/type \
  -H "Content-Type: application/json" \
  -d '{"text": "cd Work:\n", "keymap": "/path/to/DEVS/Keymaps/e"}'

# Paste text through the guest clipboard, then press Return
curl -X POST http://localhost:8080/runtime/paste \
  -H "Content-Type: application/json" \
  -d '{"text": "dir", "press_return": true}'

# Quick save/load (slots 0-9)
curl -X POST http://localhost:8080/runtime/quicksave \
  -H "Content-Type: application/json" \
  -d '{"slot": 0}'

curl -X POST http://localhost:8080/runtime/quickload \
  -H "Content-Type: application/json" \
  -d '{"slot": 0}'

# Display mode (0=window, 1=fullscreen, 2=fullwindow)
curl http://localhost:8080/runtime/display-mode

curl -X POST http://localhost:8080/runtime/display-mode \
  -H "Content-Type: application/json" \
  -d '{"mode": 1}'

# Video mode (PAL/NTSC)
curl http://localhost:8080/runtime/ntsc

curl -X POST http://localhost:8080/runtime/ntsc \
  -H "Content-Type: application/json" \
  -d '{"enabled": true}'

# Sound mode (0=off, 1=normal, 2=stereo, 3=best)
curl http://localhost:8080/runtime/sound-mode

curl -X POST http://localhost:8080/runtime/sound-mode \
  -H "Content-Type: application/json" \
  -d '{"mode": 2}'

# Joystick port control (port 0-3, mode: 0=default, 2=mouse, 3=joy, 7=cd32)
curl http://localhost:8080/runtime/joyport/0

curl -X POST http://localhost:8080/runtime/joyport \
  -H "Content-Type: application/json" \
  -d '{"port": 0, "mode": 3}'

# Autofire control (0=off, 1=normal, 2=toggle, 3=always)
curl http://localhost:8080/runtime/autofire/0

curl -X POST http://localhost:8080/runtime/autofire \
  -H "Content-Type: application/json" \
  -d '{"port": 0, "mode": 1}'

# Get LED status (power, floppy drives, HD, CD)
curl http://localhost:8080/runtime/led-status

# List mounted hard drives
curl http://localhost:8080/runtime/harddrives

# Floppy speed control (0=turbo, 100=1x, 200=2x, 400=4x, 800=8x)
curl http://localhost:8080/runtime/floppy-speed

curl -X POST http://localhost:8080/runtime/floppy-speed \
  -H "Content-Type: application/json" \
  -d '{"speed": 800}'

# Disk write protection
curl http://localhost:8080/runtime/disk-write-protect/0

curl -X POST http://localhost:8080/runtime/disk-write-protect \
  -H "Content-Type: application/json" \
  -d '{"drive": 0, "protected": true}'

# Toggle RTG display (switch between RTG and chipset)
curl -X POST http://localhost:8080/runtime/rtg

# Toggle RTG on specific monitor
curl -X POST http://localhost:8080/runtime/rtg \
  -H "Content-Type: application/json" \
  -d '{"monitor_id": 0}'

# Toggle status line (cycles: off -> chipset -> rtg -> both -> off)
curl -X POST http://localhost:8080/runtime/status-line

# Get current FPS and idle percentage
curl http://localhost:8080/runtime/fps

# Toggle mouse grab/capture
curl -X POST http://localhost:8080/runtime/mouse-grab

# Get current mouse speed
curl http://localhost:8080/runtime/mouse-speed

# Chipset control (OCS, ECS_AGNUS, ECS_DENISE, ECS, AGA)
curl http://localhost:8080/runtime/chipset

curl -X POST http://localhost:8080/runtime/chipset \
  -H "Content-Type: application/json" \
  -d '{"chipset": "AGA"}'

# CPU speed control (-1=max, 0=cycle-exact, >0=percentage)
curl http://localhost:8080/runtime/cpu-speed

curl -X POST http://localhost:8080/runtime/cpu-speed \
  -H "Content-Type: application/json" \
  -d '{"speed": -1}'

# Get memory configuration (chip, fast, bogo, z3, rtg sizes)
curl http://localhost:8080/runtime/memory-config
```

---

## Node-RED

### HTTP Request Node

1. Add "http request" node
2. Configure:
   - Method: POST
   - URL: `http://localhost:8080/quick-launch/A500`
3. Connect to trigger (button, time, etc.)

### Example Flow

```json
[{
    "id": "launch_a500",
    "type": "http request",
    "method": "POST",
    "url": "http://localhost:8080/quick-launch/A500",
    "name": "Launch A500"
}]
```

---

## Python Script

```python
import requests

BASE_URL = 'http://localhost:8080'

# Launch Amiga 500
response = requests.post(f'{BASE_URL}/quick-launch/A500')
print(response.json())

# Launch with options
payload = {
    "model": "A1200",
    "lha_file": "/path/to/game.lha",
    "autostart": True
}
response = requests.post(f'{BASE_URL}/launch', json=payload)
print(response.json())

# Launch with logging
payload = {"model": "A500"}
response = requests.post(f'{BASE_URL}/launch-with-logging', json=payload)
print(response.json())

# Launch WHDLoad game
response = requests.post(f'{BASE_URL}/launch-whdload?search=Turrican')
print(response.json())

# Launch CD image
payload = {"cd_path": "/path/to/game.iso"}
response = requests.post(f'{BASE_URL}/launch-cd', json=payload)
print(response.json())

# Create a new config
response = requests.post(f'{BASE_URL}/configs/create/my-config?model=A1200')
print(response.json())

# Get parsed config
response = requests.get(f'{BASE_URL}/configs/MyConfig.uae/parsed')
config = response.json()
print(f"Chip RAM: {config.get('chipmem_size', 'unknown')}")

# Modify config
changes = {"floppy_speed": "800"}
response = requests.patch(f'{BASE_URL}/configs/MyConfig.uae', json=changes)
print(response.json())

# Inspect savestate
response = requests.get(f'{BASE_URL}/savestates/mysave.uss/inspect')
metadata = response.json()
print(f"CPU: {metadata.get('cpu', {}).get('model', 'unknown')}")

# List ROMs
response = requests.get(f'{BASE_URL}/roms')
for rom in response.json().get('roms', []):
    if rom.get('identified'):
        print(f"{rom['filename']}: Kickstart {rom['version']} ({rom['model']})")

# Stop Amiberry
response = requests.post(f'{BASE_URL}/stop')
print(response.json())

# Check status
response = requests.get(f'{BASE_URL}/status')
print(response.json())

# --- Runtime Control (requires USE_IPC_SOCKET) ---

# Check IPC availability
response = requests.get(f'{BASE_URL}/runtime/ipc-check')
if response.json().get('available'):
    print("IPC is available!")

# Get runtime status
response = requests.get(f'{BASE_URL}/runtime/status')
status = response.json()
print(f"Paused: {status.get('paused')}")
print(f"Config: {status.get('config')}")

# Pause/Resume
requests.post(f'{BASE_URL}/runtime/pause')
requests.post(f'{BASE_URL}/runtime/resume')

# Take screenshot
payload = {"filename": "/tmp/screenshot.png"}
response = requests.post(f'{BASE_URL}/runtime/screenshot', json=payload)
print(response.json())

# Insert floppy disk
payload = {"drive": 0, "image_path": "/path/to/disk2.adf"}
response = requests.post(f'{BASE_URL}/runtime/insert-floppy', json=payload)
print(response.json())

# Get/Set config options
response = requests.get(f'{BASE_URL}/runtime/config/floppy_speed')
print(f"Floppy speed: {response.json().get('value')}")

payload = {"option": "floppy_speed", "value": "800"}
requests.post(f'{BASE_URL}/runtime/config', json=payload)

# Quick save/load
requests.post(f'{BASE_URL}/runtime/quicksave', json={"slot": 0})
requests.post(f'{BASE_URL}/runtime/quickload', json={"slot": 0})

# Display mode
response = requests.get(f'{BASE_URL}/runtime/display-mode')
print(f"Display mode: {response.json().get('mode')}")
requests.post(f'{BASE_URL}/runtime/display-mode', json={"mode": 1})

# Video mode
response = requests.get(f'{BASE_URL}/runtime/ntsc')
print(f"NTSC: {response.json().get('enabled')}")
requests.post(f'{BASE_URL}/runtime/ntsc', json={"enabled": True})

# Sound mode
response = requests.get(f'{BASE_URL}/runtime/sound-mode')
print(f"Sound mode: {response.json().get('mode')}")
requests.post(f'{BASE_URL}/runtime/sound-mode', json={"mode": 2})

# Joystick port control
response = requests.get(f'{BASE_URL}/runtime/joyport/0')
print(f"Port 0 mode: {response.json().get('mode')}")
requests.post(f'{BASE_URL}/runtime/joyport', json={"port": 0, "mode": 3})

# Autofire
response = requests.get(f'{BASE_URL}/runtime/autofire/0')
print(f"Autofire mode: {response.json().get('mode')}")
requests.post(f'{BASE_URL}/runtime/autofire', json={"port": 0, "mode": 1})

# LED status
response = requests.get(f'{BASE_URL}/runtime/led-status')
leds = response.json()
print(f"Power: {leds.get('power')}, HD: {leds.get('hd')}")

# Hard drives
response = requests.get(f'{BASE_URL}/runtime/harddrives')
for hd in response.json().get('harddrives', []):
    print(f"  {hd}")

# Floppy speed control
response = requests.get(f'{BASE_URL}/runtime/floppy-speed')
print(f"Floppy speed: {response.json().get('speed')}")
requests.post(f'{BASE_URL}/runtime/floppy-speed', json={"speed": 800})

# Disk write protection
response = requests.get(f'{BASE_URL}/runtime/disk-write-protect/0')
print(f"Drive 0 protected: {response.json().get('protected')}")
requests.post(f'{BASE_URL}/runtime/disk-write-protect', json={"drive": 0, "protected": True})

# RTG and status line
requests.post(f'{BASE_URL}/runtime/rtg')
requests.post(f'{BASE_URL}/runtime/status-line')

# FPS monitoring
response = requests.get(f'{BASE_URL}/runtime/fps')
fps = response.json()
print(f"FPS: {fps.get('fps')}, Idle: {fps.get('idle')}%")

# Mouse grab
requests.post(f'{BASE_URL}/runtime/mouse-grab')
response = requests.get(f'{BASE_URL}/runtime/mouse-speed')
print(f"Mouse speed: {response.json().get('speed')}")

# Chipset control
response = requests.get(f'{BASE_URL}/runtime/chipset')
print(f"Chipset: {response.json().get('chipset')}")
requests.post(f'{BASE_URL}/runtime/chipset', json={"chipset": "AGA"})

# CPU speed
response = requests.get(f'{BASE_URL}/runtime/cpu-speed')
print(f"CPU speed: {response.json().get('speed')}")
requests.post(f'{BASE_URL}/runtime/cpu-speed', json={"speed": -1})  # max speed

# Memory configuration
response = requests.get(f'{BASE_URL}/runtime/memory-config')
mem = response.json()
print(f"Chip: {mem.get('chip')}KB, Fast: {mem.get('fast')}KB")
```

---

## Bash Scripts

### Simple launcher script

```bash
#!/bin/bash
# launch_amiga.sh

BASE_URL="http://localhost:8080"

case "$1" in
  "a500")
    curl -s -X POST $BASE_URL/quick-launch/A500
    ;;
  "a1200")
    curl -s -X POST $BASE_URL/quick-launch/A1200
    ;;
  "cd32")
    curl -s -X POST $BASE_URL/quick-launch/CD32
    ;;
  "workbench")
    curl -s -X POST $BASE_URL/quick-launch/Workbench
    ;;
  "stop")
    curl -s -X POST $BASE_URL/stop
    ;;
  "status")
    curl -s $BASE_URL/status | jq .
    ;;
  "configs")
    curl -s $BASE_URL/configs | jq .
    ;;
  "roms")
    curl -s $BASE_URL/roms | jq .
    ;;
  "version")
    curl -s $BASE_URL/version | jq .
    ;;
  "whdload")
    if [ -z "$2" ]; then
      echo "Usage: $0 whdload <search-term>"
      exit 1
    fi
    curl -s -X POST "$BASE_URL/launch-whdload?search=$2"
    ;;
  "cd")
    if [ -z "$2" ]; then
      echo "Usage: $0 cd <path-to-iso>"
      exit 1
    fi
    curl -s -X POST $BASE_URL/launch-cd \
      -H "Content-Type: application/json" \
      -d "{\"cd_path\": \"$2\"}"
    ;;
  "pause")
    curl -s -X POST $BASE_URL/runtime/pause
    ;;
  "resume")
    curl -s -X POST $BASE_URL/runtime/resume
    ;;
  "reset")
    curl -s -X POST $BASE_URL/runtime/reset
    ;;
  "screenshot")
    FILENAME="${2:-/tmp/amiberry_$(date +%Y%m%d_%H%M%S).png}"
    curl -s -X POST $BASE_URL/runtime/screenshot \
      -H "Content-Type: application/json" \
      -d "{\"filename\": \"$FILENAME\"}"
    ;;
  "insert")
    if [ -z "$2" ] || [ -z "$3" ]; then
      echo "Usage: $0 insert <drive 0-3> <path-to-adf>"
      exit 1
    fi
    curl -s -X POST $BASE_URL/runtime/insert-floppy \
      -H "Content-Type: application/json" \
      -d "{\"drive\": $2, \"image_path\": \"$3\"}"
    ;;
  "eject")
    if [ -z "$2" ]; then
      echo "Usage: $0 eject <drive 0-3>"
      exit 1
    fi
    curl -s -X POST $BASE_URL/runtime/eject-floppy \
      -H "Content-Type: application/json" \
      -d "{\"drive\": $2}"
    ;;
  "floppies")
    curl -s $BASE_URL/runtime/list-floppies | jq .
    ;;
  "volume")
    if [ -z "$2" ]; then
      curl -s $BASE_URL/runtime/volume | jq .
    else
      curl -s -X POST $BASE_URL/runtime/volume \
        -H "Content-Type: application/json" \
        -d "{\"volume\": $2}"
    fi
    ;;
  "mute")
    curl -s -X POST $BASE_URL/runtime/mute
    ;;
  "unmute")
    curl -s -X POST $BASE_URL/runtime/unmute
    ;;
  "fullscreen")
    curl -s -X POST $BASE_URL/runtime/fullscreen
    ;;
  "warp")
    if [ -z "$2" ]; then
      curl -s $BASE_URL/runtime/warp | jq .
    else
      curl -s -X POST $BASE_URL/runtime/warp \
        -H "Content-Type: application/json" \
        -d "{\"enabled\": $2}"
    fi
    ;;
  "ping")
    curl -s $BASE_URL/runtime/ping | jq .
    ;;
  "amiversion")
    curl -s $BASE_URL/runtime/version | jq .
    ;;
  "quicksave")
    SLOT="${2:-0}"
    curl -s -X POST $BASE_URL/runtime/quicksave \
      -H "Content-Type: application/json" \
      -d "{\"slot\": $SLOT}"
    ;;
  "quickload")
    SLOT="${2:-0}"
    curl -s -X POST $BASE_URL/runtime/quickload \
      -H "Content-Type: application/json" \
      -d "{\"slot\": $SLOT}"
    ;;
  "displaymode")
    if [ -z "$2" ]; then
      curl -s $BASE_URL/runtime/display-mode | jq .
    else
      curl -s -X POST $BASE_URL/runtime/display-mode \
        -H "Content-Type: application/json" \
        -d "{\"mode\": $2}"
    fi
    ;;
  "ntsc")
    if [ -z "$2" ]; then
      curl -s $BASE_URL/runtime/ntsc | jq .
    else
      curl -s -X POST $BASE_URL/runtime/ntsc \
        -H "Content-Type: application/json" \
        -d "{\"enabled\": $2}"
    fi
    ;;
  "soundmode")
    if [ -z "$2" ]; then
      curl -s $BASE_URL/runtime/sound-mode | jq .
    else
      curl -s -X POST $BASE_URL/runtime/sound-mode \
        -H "Content-Type: application/json" \
        -d "{\"mode\": $2}"
    fi
    ;;
  "joyport")
    if [ -z "$3" ]; then
      curl -s $BASE_URL/runtime/joyport/${2:-0} | jq .
    else
      curl -s -X POST $BASE_URL/runtime/joyport \
        -H "Content-Type: application/json" \
        -d "{\"port\": $2, \"mode\": $3}"
    fi
    ;;
  "autofire")
    if [ -z "$3" ]; then
      curl -s $BASE_URL/runtime/autofire/${2:-0} | jq .
    else
      curl -s -X POST $BASE_URL/runtime/autofire \
        -H "Content-Type: application/json" \
        -d "{\"port\": $2, \"mode\": $3}"
    fi
    ;;
  "leds")
    curl -s $BASE_URL/runtime/led-status | jq .
    ;;
  "harddrives")
    curl -s $BASE_URL/runtime/harddrives | jq .
    ;;
  "floppyspeed")
    if [ -z "$2" ]; then
      curl -s $BASE_URL/runtime/floppy-speed | jq .
    else
      curl -s -X POST $BASE_URL/runtime/floppy-speed \
        -H "Content-Type: application/json" \
        -d "{\"speed\": $2}"
    fi
    ;;
  "diskprotect")
    if [ -z "$3" ]; then
      curl -s $BASE_URL/runtime/disk-write-protect/${2:-0} | jq .
    else
      curl -s -X POST $BASE_URL/runtime/disk-write-protect \
        -H "Content-Type: application/json" \
        -d "{\"drive\": $2, \"protected\": $3}"
    fi
    ;;
  "togglertg")
    curl -s -X POST $BASE_URL/runtime/rtg
    ;;
  "togglestatusline")
    curl -s -X POST $BASE_URL/runtime/status-line
    ;;
  "fps")
    curl -s $BASE_URL/runtime/fps | jq .
    ;;
  "mousegrab")
    curl -s -X POST $BASE_URL/runtime/mouse-grab
    ;;
  "chipset")
    if [ -z "$2" ]; then
      curl -s $BASE_URL/runtime/chipset | jq .
    else
      curl -s -X POST $BASE_URL/runtime/chipset \
        -H "Content-Type: application/json" \
        -d "{\"chipset\": \"$2\"}"
    fi
    ;;
  "cpuspeed")
    if [ -z "$2" ]; then
      curl -s $BASE_URL/runtime/cpu-speed | jq .
    else
      curl -s -X POST $BASE_URL/runtime/cpu-speed \
        -H "Content-Type: application/json" \
        -d "{\"speed\": $2}"
    fi
    ;;
  "memoryconfig")
    curl -s $BASE_URL/runtime/memory-config | jq .
    ;;
  *)
    echo "Usage: $0 {a500|a1200|cd32|workbench|stop|status|configs|roms|version|whdload <term>|cd <path>|pause|resume|reset|screenshot [path]|insert <drive> <path>|eject <drive>|floppies|volume [0-100]|mute|unmute|fullscreen|warp [true|false]|ping|amiversion|quicksave [slot]|quickload [slot]|displaymode [0-2]|ntsc [true|false]|soundmode [0-3]|joyport <port> [mode]|autofire <port> [mode]|leds|harddrives|floppyspeed [speed]|diskprotect <drive> [true|false]|togglertg|togglestatusline|fps|mousegrab|chipset [name]|cpuspeed [speed]|memoryconfig}"
    exit 1
    ;;
esac
```

Usage:
```bash
./launch_amiga.sh a500
./launch_amiga.sh whdload Turrican
./launch_amiga.sh cd /path/to/game.iso
./launch_amiga.sh status
./launch_amiga.sh stop

# Runtime control
./launch_amiga.sh pause
./launch_amiga.sh resume
./launch_amiga.sh screenshot /tmp/shot.png
./launch_amiga.sh insert 0 /path/to/disk2.adf
./launch_amiga.sh quicksave 0
./launch_amiga.sh quickload 0
./launch_amiga.sh displaymode 1     # fullscreen
./launch_amiga.sh ntsc true
./launch_amiga.sh soundmode 2       # stereo
./launch_amiga.sh joyport 0 3       # set port 0 to joystick
./launch_amiga.sh autofire 0 1      # enable autofire on port 0
./launch_amiga.sh leds
./launch_amiga.sh harddrives
./launch_amiga.sh floppyspeed 800   # set floppy speed to 8x
./launch_amiga.sh diskprotect 0 true  # write protect drive 0
./launch_amiga.sh togglertg         # toggle RTG display
./launch_amiga.sh togglestatusline  # cycle status line
./launch_amiga.sh fps               # get current FPS
./launch_amiga.sh mousegrab         # toggle mouse grab
./launch_amiga.sh chipset AGA       # set chipset to AGA
./launch_amiga.sh cpuspeed -1       # set CPU to max speed
./launch_amiga.sh memoryconfig      # show memory configuration
```

---

## Troubleshooting

### Connection Refused

1. Check if server is running:
   ```bash
   curl http://localhost:8080/status
   ```

2. Check firewall settings (allow port 8080)

3. For remote access, use machine's IP address instead of localhost

### API Returns 404

1. Verify endpoint URL is correct
2. Check config/model name spelling
3. Use `/configs` to list available options

### Authentication Issues

The API currently has no authentication. For security:
- Only bind to localhost if not needed remotely
- Use SSH tunneling for remote access
- Or add reverse proxy with authentication (nginx, Caddy)

---

## Security Considerations

### Local Use Only

By default, the server binds to `0.0.0.0` (all interfaces). To restrict to localhost only:

Edit `src/amiberry_mcp/http_server.py`:
```python
uvicorn.run(app, host="127.0.0.1", port=8080)  # localhost only
```

### Remote Access with Authentication

Use a reverse proxy like Caddy or nginx with basic auth:

**Caddy example:**
```
localhost:8081 {
    basicauth {
        user $2a$14$Zkx19XLiW6VYouLHR5NmfOFU0z2GTNmpkT/5qqR7hx7wNOjqBqHCu
    }
    reverse_proxy localhost:8080
}
```

### VPN/Tailscale

For secure remote access, use a VPN like Tailscale:
1. Install Tailscale on both devices
2. Use Tailscale IP instead of public IP
3. Traffic is encrypted automatically

---

## Advanced Integration

### systemd Timer (Linux)

Launch Amiberry at specific times:

```ini
# ~/.config/systemd/user/amiberry-morning.timer
[Unit]
Description=Launch Amiberry every morning

[Timer]
OnCalendar=*-*-* 08:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

```ini
# ~/.config/systemd/user/amiberry-morning.service
[Unit]
Description=Launch Amiberry Workbench

[Service]
Type=oneshot
ExecStart=/usr/bin/curl -X POST http://localhost:8080/quick-launch/Workbench
```

Enable:
```bash
systemctl --user enable amiberry-morning.timer
systemctl --user start amiberry-morning.timer
```

### cron Job

```bash
# Launch Amiberry every day at 8 AM
0 8 * * * curl -X POST http://localhost:8080/quick-launch/Workbench
```

---

## Example Use Cases

### Morning Routine (Linux + systemd)
- Automatically launch Workbench at 8 AM
- Stop at 6 PM to save power

### Gaming Station (Raspberry Pi)
- Physical button to launch different configs
- Home Assistant integration
- Voice control via Google Assistant

### Demo Mode (macOS + Siri)
- "Hey Siri, demo mode" launches CD32 with specific game
- Automated presentation setup

### Development Workflow
- Launch specific config for testing
- Capture logs for debugging
- Inspect savestates
- Automated via shell script
- Integrated with VS Code tasks

---

## API Reference

For complete API documentation with interactive testing, visit:
**http://localhost:8080/docs**

The API follows OpenAPI 3.0 specification and includes:
- All available endpoints
- Request/response schemas
- Try-it-now functionality
- Authentication details (when enabled)
