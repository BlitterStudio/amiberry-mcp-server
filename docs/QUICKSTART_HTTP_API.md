# Amiberry HTTP API - Quick Reference

## Installation

```bash
./scripts/install_http_api.sh
```

## Start the API Server

```bash
./scripts/start_http_api.sh
```

Server runs on: `http://localhost:8080`
API Docs: `http://localhost:8080/docs`

## Test the API

```bash
./scripts/test_http_api.sh
```

## Quick Examples

### Command Line (curl)

```bash
# Launch Amiga models
curl -X POST http://localhost:8080/quick-launch/A500
curl -X POST http://localhost:8080/quick-launch/A1200
curl -X POST http://localhost:8080/quick-launch/CD32

# Launch specific config
curl -X POST http://localhost:8080/quick-launch/Workbench

# Stop Amiberry
curl -X POST http://localhost:8080/stop

# Check status
curl http://localhost:8080/status

# Launch .lha file (WHDLoad)
curl -X POST "http://localhost:8080/launch-whdload?search=Turrican"

# Launch CD image
curl -X POST http://localhost:8080/launch-cd \
  -H "Content-Type: application/json" \
  -d '{"cd_path": "/path/to/game.iso"}'

# Launch with logging
curl -X POST http://localhost:8080/launch-with-logging \
  -H "Content-Type: application/json" \
  -d '{"model": "A500"}'

# Create new config
curl -X POST "http://localhost:8080/configs/create/my-config?model=A1200"

# List ROMs
curl http://localhost:8080/roms

# Inspect savestate
curl http://localhost:8080/savestates/mysave.uss/inspect
```

### Screenshot-driven GUI actions

Always capture first, inspect the returned image, then act with coordinates
from that exact image:

```bash
# 1. Returns data.base64, data.capture_id, and screenshot-pixel bounds
curl -sS -X POST http://localhost:8080/runtime/screenshot-view \
  -H "Content-Type: application/json" \
  -d '{}'

# 2. Use a pixel from that image and its exact capture_id
curl -sS -X POST http://localhost:8080/runtime/gui/click \
  -H "Content-Type: application/json" \
  -d '{
    "capture_id": "ctrl_...:cap_...",
    "request_id": "quick-click-1",
    "x": 410,
    "y": 265,
    "button": "left",
    "click_count": 1
  }'
```

The capture declares `coordinate_space="screenshot_pixels"`, image dimensions,
and a half-open `actionable_bounds`; keep every point inside those bounds. The
controller handles scaling and HiDPI conversion.

| Action | Required fields | Defaults and limits |
|--------|-----------------|---------------------|
| `POST /runtime/gui/move` | `capture_id`, `request_id`, `x`, `y` | `dwell_ms=0`, range `0..5000` |
| `POST /runtime/gui/click` | `capture_id`, `request_id`, `x`, `y` | `button=left` (`left`, `right`, `middle`); `click_count=1` (`1` or `2`) |
| `POST /runtime/gui/drag` | `capture_id`, `request_id`, `start_x`, `start_y`, `end_x`, `end_y` | `button=left` (`left`, `right`, `middle`) |

Use a 1-128 character `request_id` containing only letters, numbers, `.`, `_`,
`:`, and `-`. An identical retained retry is deduplicated; the same ID with a
changed payload is a conflict. Both request retention and capture retention are
bounded and local to this controller process.

Always obey the returned `next_action` and `recapture_required`. Recapture when
directed or when changing controller/instance; captures are safe to reuse only
while their runtime identity, monitor, and geometry revision still match. If
`code="cleanup_unconfirmed"` or `execution_state="outcome_unknown"`, inspect and
reconcile the visible state—never replay the action blindly.

Legacy runtimes return the screenshot with `actionable=false`,
`capture_id=null`, and `next_action="upgrade_runtime"`; there is no
relative-coordinate fallback. Actionable capture currently requires Amiberry's
SDL or OpenGL renderer. Vulkan still supports legacy screenshots, but returns
an actionable-capture error until it can bind pixels to exact presented-frame
geometry. This workflow supports Linux, macOS, and Windows; the Windows
named-pipe path has been validated live against an installed Amiberry build.
Run one controller process per Amiberry runtime instance; simultaneous MCP
and HTTP servers controlling the same instance are unsupported. Automated
contract coverage does not replace the pending live Linux/macOS release
check.

### Python

```python
import requests

BASE = 'http://localhost:8080'

# Launch A500
requests.post(f'{BASE}/quick-launch/A500')

# Launch WHDLoad game
requests.post(f'{BASE}/launch-whdload?search=Turrican')

# Launch CD image
requests.post(f'{BASE}/launch-cd', json={'cd_path': '/path/to/game.iso'})

# Create config
requests.post(f'{BASE}/configs/create/my-config?model=A1200')

# Inspect savestate
r = requests.get(f'{BASE}/savestates/mysave.uss/inspect')
print(r.json())

# Stop
requests.post(f'{BASE}/stop')
```

### Siri Shortcuts (macOS/iOS)

1. Create shortcut
2. Add "Get Contents of URL"
   - URL: `http://localhost:8080/quick-launch/A500`
   - Method: POST
3. Add Siri phrase: "Launch Amiga 500"

### Google Assistant (Android/Linux)

Use Tasker + AutoVoice or IFTTT Webhooks
- URL: `http://YOUR_IP:8080/quick-launch/A500`
- Method: POST

### Home Assistant

```yaml
rest_command:
  amiberry_launch_a500:
    url: http://localhost:8080/quick-launch/A500
    method: POST
  amiberry_launch_whdload:
    url: "http://localhost:8080/launch-whdload?search={{ search }}"
    method: POST
  amiberry_stop:
    url: http://localhost:8080/stop
    method: POST
```

## API Endpoints

### Core Endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/status` | GET | Check if Amiberry is running |
| `/stop` | POST | Stop Amiberry |
| `/configs` | GET | List configurations |
| `/disk-images` | GET | List disk images |
| `/savestates` | GET | List savestates |
| `/launch` | POST | Launch with options (JSON body) |
| `/quick-launch/{name}` | POST | Quick launch model or config |
| `/platform` | GET | Platform info |

### Configuration Endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/configs/{name}/parsed` | GET | Get parsed config as JSON |
| `/configs/create/{name}` | POST | Create new config |
| `/configs/{name}` | PATCH | Modify config |

### Launch Endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/launch-with-logging` | POST | Launch with log capture |
| `/launch-whdload` | POST | Launch WHDLoad game |
| `/launch-cd` | POST | Launch CD image |
| `/disk-swapper` | POST | Multi-disk setup |

### Media Endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/cd-images` | GET | List CD images |
| `/logs` | GET | List captured logs |
| `/logs/{name}` | GET | Get log content |

### Analysis Endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/savestates/{name}/inspect` | GET | Savestate metadata |
| `/roms` | GET | List identified ROMs |
| `/roms/identify` | GET | Identify ROM by `rom_path` |
| `/version` | GET | Amiberry version |

### Runtime Control Endpoints (requires IPC)
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/runtime/status` | GET | Emulation status |
| `/runtime/pause` | POST | Pause emulation |
| `/runtime/resume` | POST | Resume emulation |
| `/runtime/reset` | POST | Reset (soft/hard) |
| `/runtime/quit` | POST | Quit Amiberry |
| `/runtime/insert-floppy` | POST | Insert floppy disk |
| `/runtime/eject-floppy` | POST | Eject floppy |
| `/runtime/screenshot` | POST | Take screenshot |
| `/runtime/screenshot-view` | POST | Exact image plus actionable metadata |
| `/runtime/gui/move` | POST | Move/hover with captured pixels |
| `/runtime/gui/click` | POST | Click/double-click with captured pixels |
| `/runtime/gui/drag` | POST | Drag with captured pixels |
| `/runtime/quicksave` | POST | Quick save (slot 0-9) |
| `/runtime/quickload` | POST | Quick load (slot 0-9) |
| `/runtime/volume` | GET/POST | Get/set volume |
| `/runtime/warp` | GET/POST | Get/set warp mode |
| `/runtime/display-mode` | GET/POST | Get/set display mode |
| `/runtime/key` | POST | Send keyboard input |
| `/runtime/mouse` | POST | Send mouse input |
| `/runtime/disk-swap` | POST | Insert a swapper-list disk |
| `/runtime/disk-swap/{drive}` | GET | Query the swapper slot in a drive |
| `/runtime/ping` | GET | Test IPC connection |
| `/runtime/help` | GET | List IPC commands |
| `/runtime/active-instance` | GET/POST | Get/set active instance |

### Process Lifecycle Endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/process/alive` | GET | Check if process is running |
| `/process/info` | GET | Detailed process info |
| `/process/kill` | POST | Force kill process |
| `/process/restart` | POST | Kill and re-launch |
| `/process/crash-info` | POST | Detect crashes |
| `/health` | GET | Comprehensive health check |
| `/launch-and-wait` | POST | Launch and wait for IPC ready |

### Log & Debug Endpoints
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/logs/tail` | POST | Incremental log tailing |
| `/logs/wait-for-pattern` | POST | Wait for regex in logs |
| `/runtime/debug/activate` | POST | Activate debugger |
| `/runtime/debug/step` | POST | Step one instruction |
| `/runtime/debug/monitor` | POST | GDB monitor command (`{"text":"tasks"}`). Pause before state changes. |
| `/runtime/debug/gdb-server` | GET | GDB server state (enabled, port, listening, connected) |
| `/runtime/debug/gdb-server/enable` | POST | Turn the GDB server on (optional `{"port": 2345}`) |
| `/runtime/debug/gdb-server/disable` | POST | Turn the GDB server off |
| `/runtime/cpu/regs` | GET | CPU register values |

## Files

- `src/amiberry_mcp/http_server.py` - FastAPI HTTP server
- `scripts/install_http_api.sh` - Installation script
- `scripts/start_http_api.sh` - Launch script
- `scripts/test_http_api.sh` - API testing script
- `docs/HTTP_API_GUIDE.md` - Complete integration guide

## Auto-start (Optional)

**macOS:**
```bash
launchctl load ~/Library/LaunchAgents/com.amiberry.httpapi.plist
```

**Linux:**
```bash
systemctl --user enable amiberry-http-api.service
systemctl --user start amiberry-http-api.service
```

## Remote Access

**From another device on same network:**
1. Get your machine's IP: `ip addr` (Linux) or `ipconfig getifaddr en0` (macOS)
2. Use: `http://YOUR_IP:8080/...`

**Secure remote access:**
- Use SSH tunnel: `ssh -L 8080:localhost:8080 user@machine`
- Or VPN (Tailscale, WireGuard, etc.)

## Platform Support

- macOS (tested)
- Linux (tested)
- Works with: Siri, Google Assistant, Home Assistant, curl, Python, Node-RED, etc.

For complete documentation, see **HTTP_API_GUIDE.md**
