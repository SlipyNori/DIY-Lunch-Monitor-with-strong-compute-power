# Camera Launch Monitor with a Docked ROG Ally X — Design

Status: ready for owner approval
Date: 2026-11-27

## 1. Intent

Build a DIY golf launch monitor that is more capable than
[OpenFlight](https://github.com/open-flight/openflight) for about the same
money or less, by using the owner's **ROG Ally X** (AMD Z1 Extreme handheld PC)
as the computer instead of a Raspberry Pi 5.

The owner wants:

- **Plug and play.** Slide the Ally into a slot in the case; it starts charging
  and the launch monitor starts. Pull it out and it is a normal gaming handheld
  again.
- **Side-on placement.** The unit sits **across the ball, facing the golfer**
  (where a GCQuad sits), not behind the ball.
- **Cameras doing the measuring**, with more accuracy than OpenFlight's radar
  build gets today, including **spin** and **putting**.
- **Cost at or below OpenFlight's build** (~$717 with its angle radar; the Ally
  itself is already owned and is not counted).

## 2. Goals, non-goals, anti-goals

### Goals (v1)

1. Full-swing ball data: ball speed, vertical launch angle, horizontal launch
   direction, spin rate and spin axis, carry distance.
2. Putting: ball speed, start direction, roll distance estimate; putter speed
   and face angle if feasible in the putting phase.
3. Docked operation: insert the Ally, the app starts automatically and the
   shot screen faces the golfer on the Ally's display. HDMI out from the dock
   to a TV is optional.
4. Range practice on the Ally's screen: shot numbers, carry, shot list and
   session stats. **No simulator in v1** (owner's decision).
5. Indoor and covered-bay use with full accuracy; reasonable outdoor use with
   the sunlight hardware measures in section 6.
6. Built for a **right-handed** golfer (owner is right-handed). The camera
   plate and front panel are designed so a mirrored left-handed version can be
   printed later; software takes handedness as a setting.

### Non-goals (v1)

- Club data for full swings (club speed, path, face, attack angle). The case
  and trigger are designed for a club camera, but the software is phase 5.
- A radar. The case keeps a mounting point for an OPS243-A as a fallback only.
- Simulator connection (GSPro etc.). Planned for a later phase; the copied
  OpenFlight connectors make it straightforward.
- Linux / dual boot. The code stays cross-platform, but v1 is built and tested
  on Windows.
- Cloud sync, phone app/BLE, battery packs, selling the device.

### Anti-goals (failure even if it "works")

- The Ally becomes hard to remove (tools, screws, fiddly cables) or the case
  can damage it.
- Anything that harms the Windows gaming setup (repartitioning, BitLocker
  surprises, boot-menu juggling).
- Total parts cost above ~$717.
- Numbers shown to the golfer without a confidence check (silent bad data).

## 3. Constraints and facts

- **Ally X ports:** two USB-C ports on the top edge, plus microSD. No GPIO,
  UART or camera ribbon connector. Everything must attach over USB-C.
- **Cameras:** affordable global-shutter USB cameras (e.g. Arducam B0332,
  OV9281 mono, ~$50, USB 2.0, ~100–120 fps, external trigger input) are far
  too slow to track a 150 mph ball frame by frame. The ball moves ~60–70 cm
  between frames. Ball measurement must therefore use **one triggered frame
  with several short IR flashes** (multi-exposure strobe), as PiTrac does.
- **Radar from the side doesn't work well:** a Doppler radar measures motion
  toward or away from itself. From a side-on position the ball crosses its
  beam. Any radar added later must be aimed diagonally toward the target and
  corrected using the camera-measured direction.
- **License:** OpenFlight is AGPL-3.0-or-later. Any code copied from it makes
  this repository AGPL-3.0-or-later too. That's acceptable for a personal
  build; the repo must keep OpenFlight's copyright notices.

## 4. Approaches considered

| Approach | Cost (est.) | Trade-off | Decision |
|---|---|---|---|
| 1. Cameras only (2 cameras + IR strobe) | ~$250–400 | Cheapest; ball data + spin + putting; weak on club data and left/right direction | Superseded by 4 |
| 2. Cameras + OPS243-A radar aimed toward target | ~$500–650 | Independent speed check, but the radar sees the ball at an angle from the side; $249 for data the cameras already provide | Rejected; mounting point kept as a fallback |
| 3. OpenFlight's radar-first design + cameras | ~$717+ | Radar must sit behind the ball, which is the wrong position | Rejected |
| 4. **Three cameras** (stereo ball pair + club camera) + IR strobe + sunlight hardware | ~$350–500 | Stereo gives true 3D launch direction; club camera can later replace radar for club data; more calibration work | **Chosen by owner** |

A cheap DIY radar (CDM324 module, ~$10–30) was also considered as a club-speed
add-on. It's unproven on golf clubs, so it's an optional experiment only, not
part of v1.

## 5. Hardware design

### 5.1 Placement

Top view, right-handed golfer (you stand facing the unit, target on your
left):

```
                    [UNIT]  ← cameras + strobe low in the case;
                      ↓        Ally screen faces the golfer
   target ←─────────( o )
                    [YOU]   (right-handed, facing the unit)
```

The stereo cameras' view is shifted toward the target side so it covers the
ball at rest plus the first ~40–50 cm of flight. CAM 3 looks toward the
golfer's back-swing side to see the club head arrive.

The ball sits at a marked spot a fixed distance in front of the unit. The
exact distance (expected 0.6–1.0 m) is set by the camera field of view: the
stereo pair must see at least the first ~40–50 cm of ball flight and the
ball-at-rest position. **Builder decides** from lens choice and test captures,
then prints a floor marker or mat template.

### 5.2 Cameras (3× global-shutter mono, USB, external trigger)

| Camera | Role | Notes |
|---|---|---|
| CAM 1 + CAM 2 | Stereo pair for the ball | Mounted a few inches apart at ball height, both aimed at the launch zone. Both are triggered by the same pulse and see the same strobe flashes, which gives 3D ball positions. They also watch the ball at rest to confirm "ready" and the ball's position. |
| CAM 3 | Club camera | Lower and angled back toward the golfer to see the club head's last ~20 cm before impact. Mounted and wired in v1, used in phase 5. |

- Default part: Arducam B0332-class OV9281 USB camera with an external trigger
  input and an M12 lens mount. The builder may choose another model with the
  same properties (global shutter, mono, external trigger, M12, UVC).
- All cameras use **940 nm narrow bandpass filters** (section 6). Buy one
  850 nm filter for a sensitivity comparison test.

### 5.3 Trigger and timing (Raspberry Pi Pico)

**Correction to earlier discussion:** a camera watching for ball movement
can't be the trigger. At ~100 fps it reacts up to ~10 ms late, and by then the
ball is ~70 cm away. Triggering uses fast sensors wired to the Pico instead:

- **Impact sound sensor** (SparkFun SEN-14262, the part OpenFlight already
  uses) feeds a Pico GPIO interrupt. On impact the Pico immediately opens
  CAM 1 + CAM 2 (trigger pulse) and fires a short train of IR flashes (default
  4 flashes, ~0.5–0.7 ms apart, each a few microseconds long; the builder
  tunes the timing so ball images don't overlap at max speed).
- **Club trigger (phase 5, Claude's call):** no floor sensor in v1. Nothing
  may sit in the swing path or run a cable across the hitting area. The case
  front gets a **modular insert** (screwed-in panel around CAM 3) plus a spare
  Pico input and a cable port, so the club-trigger method (in-case sensor,
  CAM 3 motion, or another approach) is chosen in phase 5 by reprinting only
  that insert.
- The Pico timestamps every trigger and flash with microsecond resolution and
  reports them to the Ally over USB serial. **All timing-critical work happens
  on the Pico, never in Windows.**
- Putting mode doesn't use the sound trigger (putts are too quiet). See 7.4.

### 5.4 IR strobe

- 940 nm high-power IR LED array(s) aimed at the launch zone, switched by a
  logic-level MOSFET driven by the Pico, with a local capacitor bank so short,
  high-current pulses (heavily overdriven, microsecond-scale) don't sag the
  supply.
- An 850 nm LED board is a test option only (see 6).
- Must include current limiting / pulse-length safety in Pico firmware (max
  on-time cap) so a firmware bug can't burn out the LEDs.

### 5.5 Power and docking

- **One wall plug.** A 2-port USB-C GaN charger, 100 W or more:
  - Port 1 → USB-C dock/hub with **PD pass-through** (charges the Ally, gives
    USB-A ports for 3 cameras + Pico, HDMI out for a TV).
  - Port 2 → USB-C PD trigger board set to 12 V → strobe driver.
- **The slot:** the Ally drops into a vertical cradle, screen facing the
  golfer. The Ally's USB-C ports are on its top edge, so the cradle has a
  hinged/flip-down top bar carrying a right-angle USB-C plug on a short cable
  to the dock. Close the bar and the Ally is connected; flip it up and lift
  the Ally out. No tools.
  - Alternative the builder may prototype: a 100 W-rated magnetic USB-C
    adapter left in the Ally's port. Rejected as the default because cheap
    magnetic adapters often limit data/power and the tip stays in the gaming
    device.
- The cradle must leave the Ally's fan vents clear and keep its controls
  reachable.

### 5.6 Case

- 3D-printed (PETG or ASA for outdoor heat), designed in a parametric CAD
  tool. **Builder chooses the tool**; CAD sources are committed to `cad/`.
- Contains: Ally cradle (top), camera bay (bottom front, at ball height), strobe
  mounts beside the cameras, lens hoods printed into the front panel, Pico +
  strobe driver board inside, dock and charger bay, cable strain relief.
- Rigid camera mounting is mandatory: stereo calibration breaks if cameras
  shift. Cameras mount to one stiff internal plate, not to thin case walls.
- A mounting point and cable path for an **OPS243-A** (fallback only), aimed
  ~45° toward the target.
- Feet with adjustable leveling and a bubble level; the floor marker sets the
  ball position.

### 5.7 Parts list and budget (estimates, Nov 2026)

| Part | Qty | Est. cost |
|---|---|---|
| Global-shutter USB camera w/ external trigger (Arducam B0332 class) | 3 | $150–180 |
| 940 nm M12 bandpass filters (+1× 850 nm for testing) | 4 | $30–60 |
| 940 nm high-power IR LEDs + MOSFET driver + capacitors | 1 set | $30–50 |
| Raspberry Pi Pico 2 (or Pico) | 1 | $5–7 |
| SparkFun SEN-14262 sound detector | 1 | $18 |
| Club trigger parts (phase 5, method TBD) | — | $5–10 |
| USB-C dock with PD pass-through + ≥4 USB-A (HDMI nice to have) | 1 | $30–60 |
| 100 W+ 2-port USB-C GaN charger | 1 | $25–40 |
| USB-C PD trigger board (12 V) | 1 | $5–10 |
| Short right-angle USB-C cable (for the cradle bar) | 1 | $8–15 |
| Filament, heat-set inserts, screws, feet | — | $30–50 |
| Wire, connectors, perfboard | — | $15 |
| **Total** | | **≈ $350–515** |

Optional later: OPS243-A radar $229–249 (fallback). The total would still be
under $717 at the low end of the table.

## 6. Sunlight measures (all in v1 hardware)

1. 940 nm narrow bandpass filter on every lens (sunlight is weaker at 940 nm
   because atmospheric water vapor absorbs it).
2. 940 nm strobe LEDs, heavily overdriven in microsecond pulses so the flash
   outshines the sun.
3. Short exposure window (~2 ms, just long enough for the flash train) to
   limit collected sunlight.
4. Lens hoods printed into the case.
5. Software background subtraction: a no-flash frame is captured right before
   each shot and subtracted.

Phase 6 adds a software "sunlight mode" (cameras fired in a staggered sequence
using sunlight instead of the strobe). Open midday sun isn't guaranteed in v1.

## 7. Software design

### 7.1 Platform

- **Windows 11 on the Ally, no Linux/dual boot** (Claude's call when the
  owner asked which was easier; owner may override).
  Reasons: no OS switching when docking/undocking; better AMD GPU support
  for inference (ONNX Runtime + DirectML); GSPro (Windows-only) can be added
  on the same device later without changing platforms.
- Python 3.12 for the backend, React (from OpenFlight) for the UI, served
  locally and shown full screen on the Ally (Edge kiosk/app window).
  The UI is also reachable at `http://<ally>:8080/display` for a TV/tablet.
- Code stays cross-platform: no Windows-only APIs in the measurement core;
  platform-specific code (camera trigger configuration, auto-start) sits
  behind small adapters.

### 7.2 Auto-start on docking

A small background agent starts with Windows (Task Scheduler at logon, tray
icon). It watches for the **Pico's USB vendor/product ID**:

- Pico appears (docked) → start the backend, open the full-screen UI.
- Pico disappears (undocked) → stop the backend, close the UI, release the
  cameras.
- A tray menu option disables auto-start for gaming sessions.

### 7.3 Full-swing pipeline

1. **Ready:** CAM 1/2 run at low rate and detect the ball at rest (YOLO model
   from OpenFlight, retrained if needed). UI shows "ready". Cameras are then
   switched to external-trigger mode.
2. **Shot:** Pico gets the sound → trigger + flash train → CAM 1/2 each return
   one frame; Pico sends timestamps.
3. **Detect:** subtract the background frame and find the N ball images in each
   frame (blob detection first; YOLO as fallback), with sub-pixel centers.
4. **3D:** match ball images between CAM 1 and CAM 2 using flash order, then
   triangulate with the stereo calibration → 3D positions at known flash times.
5. **Launch:** fit position vs time → ball speed, vertical launch, horizontal
   direction.
6. **Spin:** estimate rotation between consecutive ball images from the
   ball's markings. A **marked ball** (printed line/dots pattern; template in
   the repo) is the v1 approach. Unmarked-ball spin is a stretch goal.
7. **Carry:** OpenFlight's `ballistics.py` (drag + Magnus model).
8. **Quality gate:** every metric carries a confidence. Low-confidence values
   are shown as missing or "estimated", never silently.
9. **Output:** WebSocket to the UI and a JSONL session log. (Simulator
   connector comes in a later phase.)

### 7.4 Putting pipeline

- A UI toggle (later also an auto-switch when a simulator sends "putter") puts cameras in
  continuous ~100 fps mode with the strobe as steady low-power IR
  illumination and short exposure.
- Motion detection on CAM 1/2 tracks the ball frame to frame (2–4 cm per frame
  at putting speeds is easy to track).
- Outputs: ball speed, start direction, estimated roll/total distance.
  Putter head speed and face angle at impact from CAM 3 are a phase 4 stretch
  goal.

### 7.5 Calibration tool

A guided screen in the UI:

1. Intrinsics per camera: show a printed checkerboard (PDF in the repo) at
   several angles.
2. Stereo extrinsics for CAM 1/2: checkerboard seen by both.
3. World frame: a printed alignment mat at the ball spot defines the target
   line and ground plane.
4. A check shot to validate: roll a ball across the mat at a known path.

Calibration is saved to a file, and the app warns if it detects that the
cameras have moved (ball-at-rest position drifts from the expected spot).

### 7.6 What we take from OpenFlight

Copied with history-free file copies, keeping license headers and adding a
NOTICE crediting OpenFlight; this repo becomes **AGPL-3.0-or-later**.

| Take | Why |
|---|---|
| `ballistics.py`, `clubs/`, the `Shot` data types it needs (adapted) | Proven carry model |
| `gspro/`, `sim/` | Simulator connectors (copied now, wired up in the later simulator phase) |
| `session_logger.py` | Session logs |
| `ui/` (React) | Shot screen, stats, shots, camera replay, themes, i18n; remove radar-specific panels |
| `models/*.onnx` (golf-ball YOLO) and `scripts/vision/` training notebooks | Ball detection starting point |
| Ideas from `camera/` (auto-exposure, geometry, triggered buffer) | Re-implemented for USB cameras |

Left out: `ops243.py`, `rolling_buffer/`, `iwr6843/`, `kld7/`, `power/`,
`inclinometer/`, `ble/`, `cloud/`, the Pi setup scripts, and `server.py`
(5,800 lines tied to radar). A new slim server keeps OpenFlight's WebSocket
message format so the copied UI works with minimal changes.

**PiTrac** (open-source side-on camera monitor) is studied for its
strobe-timing and spin methods. Check its license before copying any of its
code; by default, re-implement rather than copy.

## 8. Accuracy targets and validation

Validate against a **TrackMan** (owner has access), 50+ shots across wedge,
7-iron and driver, hit with both units capturing the same shots. Also capture
10+ putts if the TrackMan session supports putting:

| Metric | Target (v1) |
|---|---|
| Ball speed | ±1.5 mph |
| Vertical launch | ±1.0° |
| Horizontal direction | ±1.0° |
| Total spin | ±10% (marked ball) |
| Putt ball speed | ±0.3 mph |

Targets are the builder's starting proposal; the owner can tighten them. A
replay tool re-runs saved shot frames through the pipeline so algorithm
changes can be tested without hitting balls.

## 9. Phases

1. **Foundation:** repo setup (AGPL, OpenFlight files copied), slim server +
   UI running on Windows (range-practice screens), Pico firmware (trigger + strobe + timestamps), one
   camera in external-trigger mode, auto-start on dock. Case v0 (camera plate
   + cradle) printed.
2. **Ball launch:** stereo calibration tool, multi-flash detection, 3D
   triangulation, speed/launch/direction, carry, replay tool; first TrackMan
   comparison session.
3. **Spin:** marked-ball spin estimation.
4. **Putting mode.**
5. **Club camera:** proximity trigger, club speed, path, face.
6. **Sunlight mode** and optional radar/CDM324 experiments.
7. **Simulator connection** (GSPro and others, via OpenFlight's connectors),
   on the Ally or a separate PC, decided then.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Camera external-trigger mode isn't controllable on Windows (vendor tool/SDK limits) | Buy and verify **one** camera in phase 1 before buying three. Fallback order (Claude's call): (a) another camera with Windows trigger support that keeps the total under $717; (b) boot the launch-monitor software from a Linux **microSD card**, which leaves the Windows install untouched. The budget cap stays hard either way. |
| Three UVC cameras exceed USB 2.0 bandwidth through one dock | Triggered mode sends few frames; use MJPEG and reduced resolution in continuous modes; spread cameras across dock ports / both Ally ports |
| 940 nm is too dim for the OV9281 sensor | Test the 850 nm filter + LED early; choose per results |
| Sound trigger fires on nearby golfers or other noise | Threshold + require ball-at-rest disappearance confirmed by the cameras before showing a shot |
| Stereo calibration drifts after transport | Rigid camera plate; drift warning; 2-minute recalibration flow |
| Pulsed LED overdrive damages LEDs | Firmware on-time cap + hardware current limit |

## 11. Left to the builder

- CAD tool and exact case geometry; camera baseline and lens focal length
  (chosen from field-of-view calculations and test captures).
- Exact strobe timing, flash count and LED part numbers.
- Python libraries (OpenCV assumed), packaging, and how the UI window is
  launched.
- Ball-image matching and spin algorithm details within the approach above.
- Code structure, testing approach, and CI.
