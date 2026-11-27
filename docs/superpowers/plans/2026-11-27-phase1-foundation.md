# Phase 1 — Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A working skeleton on Windows. When the ROG Ally X is docked, the
app starts. A Raspberry Pi Pico fires a trigger and IR flash train on the
impact sound, one global-shutter USB camera captures the triggered frame, the
capture is saved, and the OpenFlight-derived UI shows shots (fake shots in
mock mode).

**Architecture:** Python backend package `diylm` (Flask + Socket.IO, same
event names as OpenFlight so its React UI works). Pico firmware in
MicroPython shares one protocol/strobe module with the backend. Cameras sit
behind a `CameraSource` interface with a fake implementation for tests. A
separate dock-watcher agent starts and stops the backend when the Pico's USB
device appears or disappears.

**Tech Stack:** Python 3.12, uv, Flask 3, Flask-SocketIO 5, pyserial,
OpenCV (`opencv-python`), NumPy, pytest; MicroPython 1.24+ on Pico 2 (RP2350)
with PIO; React 19 + Vite + Vitest (copied from OpenFlight); Playwright for
one UI smoke test; pystray for the tray agent; GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-11-27-camera-launch-monitor-design.md`
(sections 5.3, 5.4, 5.5, 7.1, 7.2, 7.6, 9 phase 1, 10).

**Not in this plan:** case v0 CAD (its own plan, written after Task 6's
camera check passes, because the chosen camera fixes the camera plate);
measurement (phase 2).

## Global Constraints

- License: the repository is **AGPL-3.0-or-later**. Every file copied from
  OpenFlight keeps its header, and the top of each copied file gets the line
  `# Copied from open-flight/openflight @ <commit sha>, AGPL-3.0-or-later.`
- Platform: must run on **Windows 11** (primary) and Linux (CI). No
  Windows-only APIs outside `src/diylm/agent/` and
  `src/diylm/camera/opencv_source.py`.
- All timing-critical work (trigger, flashes, timestamps) happens on the Pico,
  never in Windows.
- Pico USB vendor ID **0x2E8A**. Identify our firmware by its `hello` message,
  not by VID alone.
- Strobe safety caps, enforced in firmware **and** validated on the host:
  flashes 1–8, `pulse_us` 1–50, `spacing_us` 200–5000, total on-time per
  shot ≤ 400 µs, lockout after a shot ≥ 1000 ms (default 1500 ms).
- Defaults: 4 flashes, `spacing_us` 600, `pulse_us` 5.
- The UI server listens on port **8080**; `/` and `/display` serve the UI.
- Never present a measured number that wasn't measured: in phase 1 real
  captures produce **no shot numbers**, only "capture saved" status.

## Review Focus

1. **Undock mid-session** (Pico and cameras vanish while armed or capturing):
   the backend must not hang or crash. The agent stops it within 5 s and the
   cameras are released (Tasks 5, 7, 10).
2. **Trigger fires but a camera returns no frame:** the capture is saved with
   that camera listed in `missing`, the UI gets `shot_processing: failed`,
   and the system re-arms (Task 7).
3. **Garbage or partial serial lines** (Pico boot text, a cut line on unplug):
   ignored and logged, never an exception out of the reader thread (Task 5).
4. **Double trigger** (club sound plus echo, or a ball hitting the net):
   events inside the lockout window are dropped in firmware, and the host
   also drops a second `shot` within lockout (Tasks 4, 7).
5. **Another Pico-VID device plugged in** (e.g. a different Pico project):
   it isn't treated as docked and isn't opened as ours. Only a port that
   answers `hello` with `"app": "diylm"` counts (Tasks 5, 10).

---

## File Structure

```
LICENSE                         AGPL-3.0 text (copied from OpenFlight)
NOTICE                          credits OpenFlight; lists copied paths + commit
README.md                       what this is, quick start (mock mode)
pyproject.toml                  package diylm, deps, pytest config
.github/workflows/ci.yml        pytest (ubuntu + windows), ui test/build
src/diylm/
  __init__.py                   __version__ = "0.1.0"
  openflight/                   vendored, minimal edits (Task 2)
    __init__.py  launch_monitor.py  ballistics.py  session_logger.py
    readings.py  clubs/
  shots.py                      shot_to_dict, make_mock_shot (Task 2)
  pico/
    protocol.py                 MicroPython-compatible; deployed to Pico too
    strobe.py                   MicroPython-compatible; deployed to Pico too
    link.py                     host serial link + discovery (Task 5)
  camera/
    base.py  fake.py  opencv_source.py   (Task 6)
  capture.py                    ShotCapture coordinator (Task 7)
  session.py                    SessionState + stats (Task 8)
  server/
    app.py  __main__.py         Flask/Socket.IO server (Task 8)
  agent/
    dock_watch.py  __main__.py  dock watcher + tray (Task 10)
firmware/pico/main.py           MicroPython firmware (Task 4)
scripts/pico/deploy.py          copies firmware + shared modules via mpremote
scripts/hardware/pico_selftest.py
scripts/hardware/camera_trigger_check.py
scripts/windows/install_autostart.ps1
ui/                             copied OpenFlight UI (Task 9)
docs/hardware/phase1-bringup.md owner's bring-up checklist (Task 11)
tests/...                       mirrors src layout
```

---

### Task 1: Repository foundation

**Files:**
- Create: `LICENSE`, `NOTICE`, `README.md`, `pyproject.toml`, `src/diylm/__init__.py`, `.github/workflows/ci.yml`, `.gitignore`
- Test: `tests/test_package.py`

**Interfaces:**
- Produces: importable package `diylm` with `diylm.__version__ == "0.1.0"`; `uv run pytest` works.

- [ ] **Step 1: Write the failing test**

```python
import diylm

def test_version():
    assert diylm.__version__ == "0.1.0"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_package.py -v`. Expected: FAIL (no package).
- [ ] **Step 3: Create the files.** `LICENSE` is a byte-for-byte copy of OpenFlight's `LICENSE`. `pyproject.toml` sets `requires-python = ">=3.11"`, `license = { text = "AGPL-3.0-or-later" }`, src layout, deps `flask>=3.1`, `flask-socketio>=5.6`, `pyserial>=3.5`, `numpy>=1.26`, `opencv-python>=4.10`, `scipy>=1.10`, optional group `agent = ["pystray>=0.19", "pillow>=10"]`, dev group `pytest`, `pytest-timeout` (default timeout 20 s). `NOTICE` names OpenFlight, its URL and license, and says copied paths and the commit are listed per file. `.gitignore` covers `captures/`, `.venv/`, `ui/node_modules/`, `ui/dist/`. The CI workflow runs `uv run pytest` on `ubuntu-latest` and `windows-latest`, plus `npm ci && npm test && npm run build` in `ui/` (the ui job is added in Task 9; leave a commented placeholder).
- [ ] **Step 4: Run** the test. Expected: PASS.
- [ ] **Step 5: Commit** `chore: repo foundation (AGPL, package skeleton, CI)`.

---

### Task 2: Vendor OpenFlight's shot model, carry model and session logger

**Files:**
- Create: `src/diylm/openflight/{__init__,launch_monitor,ballistics,session_logger,readings}.py`, `src/diylm/openflight/clubs/{__init__,types,physics}.py`, `src/diylm/shots.py`
- Test: `tests/openflight/` (copied upstream tests), `tests/test_shots.py`

**Interfaces:**
- Consumes: OpenFlight clone at the recorded commit.
- Produces:
  - `diylm.openflight.launch_monitor.Shot`, `ClubType`, `estimate_carry_distance`
  - `diylm.openflight.ballistics.simulate`, `resolve_launch`
  - `diylm.openflight.session_logger.SessionLogger`
  - `diylm.shots.shot_to_dict(shot: Shot) -> dict` (OpenFlight's `server.shot_to_dict`, copied verbatim)
  - `diylm.shots.make_mock_shot(rng: random.Random, club: ClubType = ClubType.DRIVER) -> Shot` with `mode="mock"`

- [ ] **Step 1: Copy** OpenFlight's `launch_monitor.py`, `ballistics.py`, `session_logger.py` and `clubs/` with the header line from Global Constraints. Upstream's `from .ops243 import SpeedReading` becomes `from .readings import SpeedReading`. `readings.py` holds verbatim copies of OpenFlight's `SpeedReading` dataclass and the `Direction` enum it uses. `openflight/__init__.py` defines `__version__` for `session_logger`. No other edits.
- [ ] **Step 2: Copy upstream tests** `tests/test_ballistics.py`, `tests/test_ballistics_trackman_regression.py`, `tests/test_launch_monitor.py` and `tests/test_session_logger.py` into `tests/openflight/`, with imports changed from `openflight.` to `diylm.openflight.`. Drop test functions that need radar/server modules, and list each one dropped in the commit message.
- [ ] **Step 3: Run** `uv run pytest tests/openflight -v`. Expected: PASS. Any failure means a copy error: fix the copy, not the test.
- [ ] **Step 4: Write the failing tests** in `tests/test_shots.py`:

```python
def test_shot_to_dict_has_ui_fields():
    d = shot_to_dict(make_mock_shot(random.Random(1)))
    for key in ("ball_speed_mph", "estimated_carry_yards", "carry_range",
                "launch_angle_vertical", "spin_rpm", "club", "timestamp"):
        assert key in d
    assert "readings" not in d and "mode" not in d

def test_mock_shot_is_plausible_and_deterministic():
    a, b = make_mock_shot(random.Random(7)), make_mock_shot(random.Random(7))
    assert a.ball_speed_mph == b.ball_speed_mph
    assert 120 <= a.ball_speed_mph <= 175       # driver
    assert a.mode == "mock"
```

- [ ] **Step 5: Run.** Expected: FAIL. Implement `shots.py`, then run again. Expected: PASS.
- [ ] **Step 6: Commit** `feat: vendor OpenFlight shot, carry and session-log modules`.

---

### Task 3: Shared Pico protocol and strobe schedule

Both files must run unchanged under CPython and MicroPython: no
`dataclasses`, `typing`, `enum` or `pathlib`; only `json` is imported.

**Files:**
- Create: `src/diylm/pico/__init__.py`, `src/diylm/pico/protocol.py`, `src/diylm/pico/strobe.py`
- Test: `tests/pico/test_protocol.py`, `tests/pico/test_strobe.py`

**Interfaces:**
- Produces (`protocol.py`):
  - `PROTOCOL_VERSION = 1`, `APP_ID = "diylm"`
  - `encode(msg: dict) -> bytes`: compact JSON + `b"\n"`
  - `decode(line: bytes) -> dict | None`: returns `None` for blank, non-JSON or non-object lines, or lines without `"t"` (events) or `"c"` (commands)
  - Events Pico→host:
    - `{"t":"hello","app":"diylm","proto":1,"fw":str}`
    - `{"t":"armed"}`, `{"t":"disarmed"}`
    - `{"t":"shot","id":int,"src":"sound"|"test","trig_us":int,"flash_us":[int,...],"exp_us":int}`
    - `{"t":"cfg","cfg":{...}}`
    - `{"t":"err","msg":str}`
  - Commands host→Pico: `{"c":"ping"}`, `{"c":"arm"}`, `{"c":"disarm"}`, `{"c":"config", ...strobe fields}`, `{"c":"test_fire"}`
- Produces (`strobe.py`):
  - `DEFAULTS = {"flashes":4,"spacing_us":600,"pulse_us":5,"lockout_ms":1500,"pre_us":20}`
  - `validate(cfg: dict) -> dict`: merges onto `DEFAULTS`, raises `ValueError` naming the field when outside the Global Constraints caps
  - `schedule(cfg: dict) -> list`: flash start offsets in µs from trigger, `[pre_us + i*spacing_us for i in range(flashes)]`
  - `exposure_us(cfg: dict) -> int`: `pre_us + (flashes-1)*spacing_us + pulse_us + 50`

- [ ] **Step 1: Write the failing tests:**

```python
def test_roundtrip():
    msg = {"t": "shot", "id": 3, "src": "sound", "trig_us": 10, "flash_us": [30, 630], "exp_us": 700}
    assert decode(encode(msg)) == msg
    assert encode(msg).endswith(b"\n")

@pytest.mark.parametrize("line", [b"", b"\r\n", b"MicroPython v1.24 on 2026", b"{bad", b"[1,2]", b'{"x":1}', b'{"t":"sh'])
def test_garbage_is_ignored(line):
    assert decode(line) is None

def test_defaults_validate():
    assert validate({}) == DEFAULTS

@pytest.mark.parametrize("bad", [{"flashes": 0}, {"flashes": 9}, {"pulse_us": 51},
    {"spacing_us": 199}, {"lockout_ms": 999}, {"flashes": 8, "pulse_us": 51}])
def test_caps(bad):
    with pytest.raises(ValueError):
        validate(bad)

def test_total_on_time_cap():
    assert validate({"flashes": 8, "pulse_us": 50})["pulse_us"] == 50   # 400 µs: allowed
    with pytest.raises(ValueError, match="on-time"):
        _check_on_time(9, 50)                                             # 450 µs: refused

def test_schedule_and_exposure():
    cfg = validate({})
    assert schedule(cfg) == [20, 620, 1220, 1820]
    assert exposure_us(cfg) == 20 + 3 * 600 + 5 + 50
```

`_check_on_time(flashes, pulse_us)` is a module-level helper that `validate`
calls; it raises `ValueError("on-time ...")` when `flashes * pulse_us > 400`.
It's a separate guard so the 400 µs cap still holds if the per-field caps are
ever loosened.

- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Check MicroPython compatibility.** `uv run python -c "import ast,sys; [ast.parse(open(p).read()) for p in sys.argv[1:]]" src/diylm/pico/protocol.py src/diylm/pico/strobe.py`, plus a test asserting their only imports are `json`:

```python
def test_micropython_safe_imports():
    for mod in (protocol, strobe):
        tree = ast.parse(inspect.getsource(mod))
        names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                 for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert names <= {"json", None}
```

- [ ] **Step 6: Commit** `feat: shared Pico protocol and strobe schedule`.

---

### Task 4: Pico firmware

**Files:**
- Create: `firmware/pico/main.py`, `scripts/pico/deploy.py`, `scripts/hardware/pico_selftest.py`
- Test: `tests/pico/test_firmware_logic.py`

**Interfaces:**
- Consumes: `protocol.py` and `strobe.py` (deployed to the Pico as top-level `protocol.py` and `strobe.py`).
- Pins (Pico 2):
  - GP15 = sound sensor GATE in (rising edge, pull-down)
  - GP16 = stereo camera trigger out (CAM1+CAM2)
  - GP17 = strobe MOSFET gate out
  - GP18 = CAM3 trigger out (unused in phase 1, held low)
  - GP19 = spare club-trigger input
  - Onboard LED = armed indicator
- Produces: the behavior of the protocol in Task 3.

Structure `main.py` as a hardware-free class plus thin hardware glue, so the
logic is testable on CPython:

- `class Controller(clock_us, fire, send)`, where:
  - `fire(cfg) -> (trig_us, flash_us_list)` drives the pins
  - `send(dict)` writes an event
  - `clock_us()` returns µs
- Methods: `handle_command(dict)`, `on_sound_edge()`, `on_test_fire()`.
- Behavior:
  - Starts disarmed and sends `hello` on boot and in reply to `ping`.
  - `config` runs `validate` (on error, sends `err` and keeps the old config) and replies `cfg`.
  - Edges while disarmed, or within `lockout_ms` of the last shot, are ignored.
  - Each shot increments `id` and sends a `shot` event with `exp_us = exposure_us(cfg)`.
- Hardware glue:
  - A PIO state machine on GP17 emits the flash train at `schedule(cfg)` with `pulse_us` width.
  - GP16 goes high at trigger time for `exposure_us(cfg)` µs.
  - A hard pin IRQ on GP15 starts the sequence; the IRQ handler only starts the PIO and stores the timestamp, and `micropython.schedule` sends the event.
  - The PIO program also enforces `pulse_us ≤ 50` with its own cycle-count limit.

- [ ] **Step 1: Write the failing tests** (`firmware/pico` on `sys.path`, hardware imports guarded by `try: import machine`):

```python
def make():
    t = [0]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: (t[0], [t[0] + o for o in schedule(cfg)]),
                   send=sent.append)
    return c, t, sent

def test_hello_on_start():
    c, t, sent = make(); c.start()
    assert sent[0]["t"] == "hello" and sent[0]["app"] == "diylm" and sent[0]["proto"] == 1

def test_ping_answers_hello():
    c, t, sent = make(); c.start(); c.handle_command({"c": "ping"})
    assert sent[-1]["t"] == "hello"

def test_ignores_edges_when_disarmed():
    c, t, sent = make(); c.start(); c.on_sound_edge()
    assert not [m for m in sent if m["t"] == "shot"]

def test_lockout_drops_double_trigger():
    c, t, sent = make(); c.start(); c.handle_command({"c": "arm"})
    c.on_sound_edge(); t[0] += 1_000_000; c.on_sound_edge()      # 1.0 s < 1.5 s lockout
    t[0] += 600_000; c.on_sound_edge()                            # 1.6 s > lockout
    shots = [m for m in sent if m["t"] == "shot"]
    assert [s["id"] for s in shots] == [1, 2]

def test_bad_config_keeps_old():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "config", "pulse_us": 500})
    assert sent[-1]["t"] == "err" and c.cfg["pulse_us"] == 5
```

- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement** `Controller` and the glue. **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Write `deploy.py`.** It runs `mpremote cp` for `firmware/pico/main.py`, `src/diylm/pico/protocol.py` and `src/diylm/pico/strobe.py` to the Pico root, then `mpremote reset`.
- [ ] **Step 6: Write `pico_selftest.py`.** It uses plain pyserial plus `protocol.encode`/`decode` (not `PicoLink`, which comes in Task 5) to:
  - check `hello`
  - send `config` with defaults, expecting `cfg`
  - `arm`, expecting `armed`
  - `test_fire` 3× at 2 s intervals, expecting 3 `shot` events with 4 `flash_us` entries spaced 600 ± 5 µs
  - `disarm`

  It prints PASS/FAIL per check.
- [ ] **Step 7: Manual hardware verification (owner, on the Ally):** flash MicroPython, run `deploy.py`, run `pico_selftest.py` → all PASS. Clap near the sound sensor while armed → one `shot` per clap, none within 1.5 s.
- [ ] **Step 8: Commit** `feat: Pico trigger/strobe firmware with lockout and safety caps`.

---

### Task 5: Host-side Pico link

**Files:**
- Create: `src/diylm/pico/link.py`
- Test: `tests/pico/test_link.py`

**Interfaces:**
- Consumes: `protocol.encode`/`decode`.
- Produces:
  - `PICO_VID = 0x2E8A`
  - `candidate_ports(ports: Iterable[ListPortInfo-like]) -> list[str]`: ports with `vid == PICO_VID`
  - `probe(port: str, open_serial=serial.Serial, timeout_s=1.0) -> bool`: sends `ping`, returns True only on a `hello` with `app == "diylm"` (Task 4's firmware answers `ping` with `hello`).
  - `find_pico(list_ports=serial.tools.list_ports.comports, open_serial=serial.Serial) -> str | None`
  - `class PicoDisconnected(Exception)`: raised by `send` after the link is lost
  - `class PicoLink(port: str, on_event: Callable[[dict], None], open_serial=serial.Serial)` with methods `start()`, `send(cmd: dict)`, `close()`, and property `connected: bool`
    - A reader thread decodes lines. It skips `None` results (logs at debug), calls `on_event` for each event, and on any `SerialException`/`OSError` sets `connected=False`, calls `on_event({"t":"disconnected"})` once, and exits.

- [ ] **Step 1: Write the failing tests** with a `FakeSerial` (a queue of lines; `readline` blocks up to `timeout`; `write` records; a `fail()` method makes the next read raise `SerialException`):

```python
def test_find_ignores_other_pico_projects():
    ports = [P("COM3", 0x2E8A), P("COM4", 0x2E8A), P("COM5", 0x1234)]
    replies = {"COM3": [b"hi from other project\n"], "COM4": [encode({"t":"hello","app":"diylm","proto":1,"fw":"0.1.0"})]}
    assert find_pico(lambda: ports, open_serial=fake_opener(replies)) == "COM4"

def test_garbage_lines_skipped_then_event_delivered():
    ...  # feed b"\x00\xffjunk\n", b'{"t":"sh', encode(shot) -> on_event called once with shot

def test_unplug_reports_disconnected_once_and_thread_exits():
    ...  # fake.fail(); join(timeout=2); events == [{"t": "disconnected"}]; link.connected is False

def test_send_after_disconnect_raises_cleanly():
    ...  # raises diylm.pico.link.PicoDisconnected, not SerialException
```

- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS (no test over 5 s).
- [ ] **Step 5: Commit** `feat: Pico serial link with discovery by hello`.

---

### Task 6: Camera interface, fake camera, OpenCV source and the trigger check (go/no-go gate)

**Files:**
- Create: `src/diylm/camera/{__init__,base,fake,opencv_source}.py`, `scripts/hardware/camera_trigger_check.py`
- Test: `tests/camera/test_fake.py`, `tests/camera/test_opencv_source.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Frame: image: np.ndarray; host_time: float; index: int`
  - `class CameraDisconnected(Exception)` and `class TriggerUnsupported(Exception)` (in `camera/base.py`)
  - `class CameraSource(Protocol)`, with members:
    - `name: str`
    - `open() -> None`
    - `close() -> None`
    - `set_triggered(enabled: bool) -> None`
    - `set_exposure_us(us: int) -> None`
    - `grab(timeout_s: float) -> Frame | None`
  - `class FakeCamera(name, shape=(800,1280))`, with:
    - `inject(frame_image)`: makes the next `grab` return it
    - `grab` returns `None` after `timeout_s` when nothing was injected
    - `fail_on_grab(exc)`: simulates an unplug
  - `class OpenCvCamera(name, device_index, backend=None)`: `cv2.CAP_DSHOW` on Windows, `cv2.CAP_V4L2` on Linux. `set_triggered` raises `TriggerUnsupported` until the check below finds a working method; then implement exactly that method.

- [ ] **Step 1: Write the failing tests** for `FakeCamera`:
  - `grab` returns the injected image with an increasing `index`
  - `grab(0.1)` with nothing injected returns `None` in ≤ 0.3 s
  - `fail_on_grab(OSError())` makes `grab` raise `CameraDisconnected`

  For `OpenCvCamera`, test that it picks `CAP_DSHOW` when `sys.platform == "win32"` (monkeypatch) and that `close()` is idempotent.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Write `camera_trigger_check.py`.** It lists cameras and opens the chosen index, then tries trigger-enable methods in order, logging each result:
  - (a) the vendor's documented UVC extension-unit control on Windows
  - (b) an OpenCV property, if the vendor documents one
  - (c) the vendor's Windows SDK, if one exists

  For each method that reports success, it:
  - arms the Pico and fires `test_fire` 20× at 1 s intervals
  - counts frames received within 200 ms of each `shot` event
  - measures `host_time − event receipt` latency
  - checks that frames show the flash (mean brightness of the frame > 2× a no-flash frame at the same exposure)

  It writes `captures/trigger_check_report.json` with
  `{method, frames_received, missed, median_latency_ms, flash_visible_ratio}`.
- [ ] **Step 6: Manual go/no-go gate (owner, on the Ally, with ONE camera):**
  - **PASS** = one method with `missed == 0` of 20 and `flash_visible_ratio ≥ 0.95`.
  - Record the method in `docs/hardware/phase1-bringup.md` and implement `set_triggered` with it.
  - **FAIL** = follow the spec's fallback order (another camera within budget, then a Linux microSD boot). **Do not buy CAM 2/3 until PASS.**
- [ ] **Step 7: Commit** `feat: camera interface, fake camera, OpenCV source, trigger check`.

---

### Task 7: Shot capture coordinator

**Files:**
- Create: `src/diylm/capture.py`
- Test: `tests/test_capture.py`

**Interfaces:**
- Consumes:
  - `PicoLink` events (`dict`)
  - `CameraSource` instances
  - `strobe.exposure_us`
- Produces:
  - `@dataclass class CaptureResult`:
    - `shot_id: int`
    - `trig_us: int`
    - `flash_us: list[int]`
    - `frames: dict[str, Frame]`
    - `missing: list[str]`
    - `saved_dir: Path`
  - `class ShotCapture(cameras: list[CameraSource], out_dir: Path, on_result: Callable[[CaptureResult], None], on_status: Callable[[str, str | None], None], lockout_s: float = 1.5, frame_timeout_s: float = 0.25)`
  - Methods:
    - `arm(cfg)`: sets `set_triggered(True)` and the exposure on all cameras
    - `handle_event(evt: dict)`
    - `disarm()`
    - `close()`
  - On a `shot` event: calls `on_status("capturing", None)`, grabs from each camera with `frame_timeout_s`, and saves each frame as `<out_dir>/<session>/<shot_id:04d>/<camera>.png` plus `meta.json` (event, cfg, missing, host times). Then it calls `on_result` and `on_status("failed", "measurement arrives in phase 2")`. In phase 1 every real capture ends this way by design (Global Constraints).
  - A `shot` within `lockout_s` of the previous one is ignored.
  - `{"t":"disconnected"}` or a `CameraDisconnected` makes it disarm, close all cameras, and call `on_status("failed", "device disconnected")`. It must never raise out of `handle_event`.

- [ ] **Step 1: Write the failing tests** using `FakeCamera` and `tmp_path`:
  - **Happy path:** two cameras injected → files `cam1.png`, `cam2.png` and `meta.json` exist; `missing == []`.
  - **Missing camera:** cam2 not injected → `missing == ["cam2"]`; `meta.json` records it; status sequence `["capturing", "failed"]`.
  - **Double trigger:** shot events 0.5 s apart (inject a clock) → one result.
  - **Unplug mid-capture:** cam1 `fail_on_grab(OSError())` → no exception; both cameras closed; last status is `("failed", "device disconnected")`.
  - **Pico disconnected event:** `handle_event({"t": "disconnected"})` → cameras closed.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: shot capture coordinator with lockout and unplug handling`.

---

### Task 8: Session state and slim Socket.IO server with mock mode

**Files:**
- Create: `src/diylm/session.py`, `src/diylm/server/{__init__,app,__main__}.py`
- Test: `tests/test_session.py`, `tests/server/test_app.py`

**Interfaces:**
- Consumes: `Shot`, `shot_to_dict`, `make_mock_shot`, `SessionLogger`, `ShotCapture`, `PicoLink`, `find_pico`.
- Produces:
  - `class SessionState` with:
    - `add_shot(shot) -> dict` (assigns `shot_number`, returns `shot_to_dict`)
    - `shots() -> list[dict]`
    - `stats() -> dict` (same keys and rules as OpenFlight's session-stats function in `launch_monitor.py`; copy it)
    - `clear()`
  - `create_app(*, mock: bool, ui_dir: Path, capture_dir: Path, pico_finder=find_pico, camera_factory=...) -> tuple[Flask, SocketIO, Runtime]`
  - Socket.IO events handled:
    - `get_session` → emit `session_state` `{stats, shots, club, mock_mode, debug_mode: false}`
    - `get_profiles` → emit `profiles` `{profiles: [{id: "default", name: "Player", created_at, settings: {}}], active_profile_id: "default"}`
    - `clear_session` → emit `session_cleared`
    - `simulate_shot` (mock only) → `add_shot(make_mock_shot(...))` and emit `shot` `{shot, stats}`
    - `get_trigger_status`, `get_radar_config`, `get_camera_capture_settings` → no reply (log debug)
  - Real mode wires `ShotCapture` statuses to `shot_processing` `{state}`.
  - HTTP: `/` and `/display` serve `ui_dir/index.html`; static assets from `ui_dir`; `/healthz` → `{"ok": true, "mode": "mock"|"hardware", "pico": bool}`.
  - CLI: `python -m diylm.server [--mock] [--port 8080] [--host 0.0.0.0] [--ui-dir ui/dist] [--capture-dir captures]`. In hardware mode with no Pico found, the server still starts, `/healthz` reports `pico: false`, and it retries `find_pico` every 2 s.
  - `Runtime.shutdown()` closes the Pico link and cameras; it is called on SIGINT/SIGTERM and from the agent.

- [ ] **Step 1: Write the failing tests:**
  - `SessionState` stats on the empty and 3-shot cases match values computed by the copied OpenFlight function for the same shots.
  - Using `socketio.test_client`:
    - mock `simulate_shot` → client receives `shot` with `shot.shot_number == 1` and `stats.shot_count == 1`
    - `get_session` reply contains that shot
  - Hardware mode with `pico_finder=lambda: None` → `/healthz` returns `{"ok": true, "mode": "hardware", "pico": false}`.
  - Calling `runtime.shutdown()` twice raises nothing.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: slim Socket.IO server with mock mode and hardware wiring`.

---

### Task 9: Copy and adapt the OpenFlight UI

**Files:**
- Create: `ui/` (copy of OpenFlight `ui/` **without** `electron/`, with `package.json` `"main"` and the `electron` script removed), `ui/tests/smoke.spec.ts`
- Modify: `.github/workflows/ci.yml` (enable the ui job)

**Interfaces:**
- Consumes: Task 8's server events.
- Produces: a `ui/dist/` build that the server serves.

- [ ] **Step 1: Copy** `ui/`, remove `electron/` and run `npm ci && npm test`. Expected: the copied Vitest suite passes unchanged. If a test imports removed Electron code, delete only that test and name it in the commit.
- [ ] **Step 2: Write the failing Playwright smoke test** `ui/tests/smoke.spec.ts`. It:
  - starts `uv run python -m diylm.server --mock --port 8099 --ui-dir ui/dist` (Playwright `webServer`)
  - opens `/`
  - emits `simulate_shot` through the page's socket (or the existing Simulate button in `SimulateBubble`)
  - expects the Live panel to show a ball-speed number between 120 and 175 within 5 s
- [ ] **Step 3: Run** `npm run build && npx playwright test tests/smoke.spec.ts`. Expected: FAIL before the build/server wiring is right, PASS after any minimal fixes. Allowed fixes: server event replies (Task 8) or UI config pointing at the same origin (`utils/serverOrigin.ts`). Do not rewrite UI components.
- [ ] **Step 4: Hide radar-only panels** that show broken or empty radar data in mock mode. Decide this by running the smoke page and looking. Gate them behind the existing debug/feature flags instead of deleting files, and list them in the commit.
- [ ] **Step 5: Commit** `feat: OpenFlight UI served by diylm server, smoke test`.

---

### Task 10: Dock watcher agent and Windows auto-start

**Files:**
- Create: `src/diylm/agent/{__init__,dock_watch,__main__}.py`, `scripts/windows/install_autostart.ps1`
- Test: `tests/agent/test_dock_watch.py`

**Interfaces:**
- Consumes: `candidate_ports`, `probe`.
- Produces:
  - `class DockWatcher(list_ports, probe, start, stop, debounce_polls: int = 2)`
  - `tick() -> str` returns the state, one of `"undocked" | "docked"`
  - `docked` means a probed diylm Pico has been present for `debounce_polls` consecutive ticks; it then calls `start()` once.
  - `undocked` means it has been absent for `debounce_polls` ticks; it then calls `stop()` once.
  - `paused: bool`: while true, transitions don't call `start`.
  - Real `start`:
    - launches `python -m diylm.server` (hardware mode) as a subprocess
    - waits for `/healthz` (10 s timeout)
    - opens `msedge --app=http://localhost:8080 --start-fullscreen` on Windows (`webbrowser.open` elsewhere)
  - Real `stop`:
    - posts SIGTERM / `CTRL_BREAK_EVENT` (the subprocess is started with `CREATE_NEW_PROCESS_GROUP` on Windows)
    - kills it after 5 s
    - closes the Edge window it opened
  - `__main__` polls every 1 s and shows a pystray tray icon with "Pause auto-start" (toggles `paused`) and "Quit" (stops if docked).
  - `install_autostart.ps1` registers a Task Scheduler task "DIY Launch Monitor Agent" at user logon running `uv run python -m diylm.agent`, plus `-Uninstall` to remove it.

- [ ] **Step 1: Write the failing tests** (fakes for ports, probe, start and stop):
  - Present for 1 tick → no start; present for 2 ticks → exactly one start; stays present → still one start.
  - Absent 2 ticks after docked → exactly one stop.
  - Flapping present/absent each tick → neither start nor stop.
  - A Pico-VID port where `probe` returns False → never docked.
  - `paused=True` → no start; after unpause with the Pico present → start.
  - `stop` raising → logged; state still becomes undocked; the next dock calls `start` again.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Manual check (owner, on the Ally):**
  - Run `install_autostart.ps1` and sign out/in → tray icon appears.
  - Dock → UI opens full screen within 10 s.
  - Undock → UI closes and Task Manager shows no `diylm.server` process within 5 s.
  - "Pause auto-start" → docking does nothing.
- [ ] **Step 6: Commit** `feat: dock watcher agent with tray and Windows auto-start`.

---

### Task 11: Phase 1 bring-up checklist and end-to-end run

**Files:**
- Create: `docs/hardware/phase1-bringup.md`
- Modify: `README.md` (quick start: mock mode, hardware mode, agent install)

**Interfaces:** none new.

- [ ] **Step 1: Write the checklist doc**, covering:
  - The phase 1 shopping list (1 camera, Pico 2, SEN-14262, one 940 nm IR LED + logic-level MOSFET + capacitor, 940 nm and 850 nm M12 filters, USB-C dock with PD pass-through, 100 W 2-port charger, 12 V PD trigger board), taken from spec §5.7 with quantities for phase 1 only.
  - A wiring table using Task 4's pins. Note the open question on the camera trigger input's voltage level: check the camera's datasheet and use a level shifter or optocoupler if it isn't 3.3 V.
  - The software install on the Ally: uv, Node 22, `uv sync`, `npm ci && npm run build`.
  - The order: Task 4 self-test → Task 6 gate → Task 10 manual check.
  - A results section where the owner records the camera trigger method and report numbers.
- [ ] **Step 2: Run the whole suite:** `uv run pytest -q` and `cd ui && npm test && npm run build`. Expected: all PASS, CI green on Ubuntu and Windows.
- [ ] **Step 3: End-to-end (owner, on the Ally):**
  - Docked, armed → clap → a `captures/<session>/0001/` folder appears with `cam1.png` showing the flash train and `meta.json` with 4 `flash_us` entries.
  - The UI shows capturing → "failed: measurement arrives in phase 2".
- [ ] **Step 4: Commit** `docs: phase 1 bring-up checklist`.
