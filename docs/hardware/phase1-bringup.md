# Phase 1 bring-up checklist

This is your step-by-step guide to getting the Phase 1 hardware working: one
camera, the Pico trigger/strobe board, and the software on your ROG Ally X.
Work in order. Each step says what success looks like. If a step fails, stop
and fix it before moving on.

## What Phase 1 does (and does not) do

- It proves the hardware chain: clap (or a real shot) -> Pico -> camera
  trigger + IR flash train -> a saved picture.
- **It does not measure anything.** Real captures show NO numbers. The UI
  shows "Capturing…" and then, for about 4 seconds,
  **"Capture failed: measurement arrives in phase 2"**. That is expected and
  means Phase 1 is working.
- The Pico only arms when the camera can be triggered. You can see this at
  `http://localhost:8080/healthz`: `"cameras"` is `ok` (armed and ready),
  `trigger-unsupported` (camera found, but trigger mode not working yet; the
  Pico stays disarmed) or `none` (no camera found).
- The Pico also disarms itself if the computer stops talking to it for 3
  seconds (server crashed, cable pulled), so the strobe never keeps flashing
  with nothing recording.

## 1. Shopping list (Phase 1 only)

Prices are the estimates from section 5.7 of the design spec.

| Part | Qty | Est. cost |
|---|---|---|
| Global-shutter USB camera with external trigger, M12 lens (Arducam B0332 class) | **1** | $50-60 (spec: $150-180 for 3) |
| 940 nm M12 bandpass filter | 1 | $30-60 is the spec's budget for 4 filters; phase 1 needs only this one and the optional 850 nm one below |
| 850 nm M12 bandpass filter (optional, for the 850 vs 940 nm comparison) | 1 | comes out of the same filter budget as the row above |
| 850 nm high-power IR LED (optional, for the same comparison: an 850 nm filter blocks the 940 nm flash, so it needs its own 850 nm LED) | 1 | about $5-15 (not in the spec budget) |
| 940 nm strobe set: high-power IR LED, logic-level MOSFET, capacitor bank, 10 kOhm gate pull-down, 47-100 Ohm gate resistor, LED current-limiting resistor, capacitor charging resistor, fuse or PTC for the 12 V feed | 1 set | $30-50 |
| Raspberry Pi Pico 2 | 1 | $5-7 |
| SparkFun SEN-14262 sound detector | 1 | $18 |
| USB-C dock with PD pass-through and at least 4 USB-A ports | 1 | $30-60 |
| 100 W+ 2-port USB-C GaN charger | 1 | $25-40 |
| USB-C PD trigger board (12 V) | 1 | $5-10 |
| Wire, connectors, perfboard | - | $15 |

**Do NOT buy cameras 2 and 3 yet.** Wait until the camera trigger check
(step 5) passes. The three-camera plan only works if the camera can really be
triggered from the Pico on Windows. If it fails, the fallback order is:
1. Try another camera model that is still within the $717 total budget.
2. Run Linux from a microSD card (boot from it when you want to use the
   launch monitor). This leaves Windows on the Ally untouched.

The club trigger parts, the right-angle cable, and printing supplies are for
later phases; skip them for now.

## 2. Electrical safety (read before wiring the strobe)

- **A 10 kOhm resistor from the MOSFET gate to GND is required.** The Pico pin
  floats while it resets or boots, and a floating gate can switch the LED on.
  Solder the resistor on before connecting the LED supply.
- **Put a 47-100 Ohm resistor in series between GP17 and the MOSFET gate**
  (the 10 kOhm pull-down goes from the gate side of it to GND). It limits the
  current spike into the gate and damps ringing.
- **Common ground.** The 12 V PD trigger board's GND must be connected to the
  Pico's GND, or the gate signal has no reference and the MOSFET may not
  switch (or may half-switch and overheat). Join all the grounds at one point,
  the MOSFET source ("star ground"): PD board GND, Pico GND, and the camera
  trigger ground.
- Use a **logic-level** MOSFET (it must switch fully on at 3.3 V gate voltage).
- Put the **capacitor close to the LEDs**, across their supply.
- **Never power the LEDs without current limiting** (a resistor or a proper
  constant-current driver sized for your LED). Check the LED datasheet for its
  pulse current limit.
- **Make it safe even if the gate gets stuck on.** The firmware limits each
  flash to microseconds, but a wiring fault, a dead MOSFET or a floating gate
  can leave the LED switched on continuously. So:
  - charge the capacitor bank through a **charging resistor** sized so the
    steady DC current (12 V through charging resistor + LED + LED resistor)
    stays at or below the LED's **continuous** current rating (not its pulse
    rating). The short flashes come from the capacitor, not straight from
    12 V;
  - put a **fuse or PTC** on the 12 V feed.
  Then a stuck-on gate cannot burn out the LED or cook a resistor inside the
  printed case.
- Power the strobe only from the 12 V PD trigger board, never from the Pico.
- **Camera trigger voltage:** the Pico outputs 3.3 V. Look up the camera's
  trigger input in its datasheet. If it is not 3.3 V compatible, put a level
  shifter or optocoupler between GP16 and the camera. This is an open question
  until you read the datasheet; do not connect GP16 until you have checked.
- **Eye safety.** 940 nm light is invisible: you get no glare warning and no
  blink reflex, but it can still hurt your eyes at close range. Never look
  into the LED during `test_fire`, the self-test, or the camera trigger check.
  Keep it pointed away from people (at a wall or the hitting area). To check
  that it fires, look at it through a phone camera (most phone cameras show
  IR as a purple/white flash), not with your eyes.

### First power-up of the strobe

Do this once, before the LED ever sees 12 V:

1. With **12 V disconnected**, measure the MOSFET gate voltage to GND with a
   multimeter in three states: Pico unplugged; Pico plugged in while holding
   BOOTSEL (bootloader); Pico running the firmware. **It must read 0 V in all
   three.** If not, fix the pull-down/wiring first.
2. For the first time with 12 V, use a current-limited bench supply (set to a
   low current) or replace the LED with a dummy load (a power resistor), not
   the LED itself. Fire a few `test_fire` shots and check nothing gets warm.
3. Only then connect the LED, with the fuse/PTC and charging resistor in place.

## 3. Wiring

Pins come from `firmware/pico/main.py`.

| Pico pin | Goes to | Notes |
|---|---|---|
| GP15 | SEN-14262 GATE output | Sound trigger input (pull-down) |
| GP16 | Camera trigger input | Check voltage level (section 2). A pull-down to GND on this line is recommended |
| GP17 | MOSFET gate | Through a **47-100 Ohm series resistor**; **10 kOhm gate to GND required** |
| GP18 | (nothing in phase 1) | CAM3 trigger, held low |
| GP19 | (nothing in phase 1) | Spare club-trigger input |
| 3V3 / GND | SEN-14262 VCC / GND | Pico GND goes to the star ground at the MOSFET source (with the PD board GND and camera trigger ground) |

Strobe circuit: 12 V from the PD trigger board -> fuse/PTC -> charging
resistor -> capacitor bank (right next to the LED, other side to GND) -> LED +
current-limiting resistor -> MOSFET drain; MOSFET source -> star ground, where
the PD board GND and the Pico GND also join. GP17 -> 47-100 Ohm -> gate;
10 kOhm gate -> GND.

Power: charger port 1 -> USB-C dock -> Ally. Charger port 2 -> PD trigger
board (set to 12 V) -> strobe.

## 4. Software on the Ally

1. Install [uv](https://docs.astral.sh/uv/) and Node 22.
2. In the repo folder:
   ```
   uv sync
   cd ui
   npm ci
   npm run build
   cd ..
   ```
3. Install `mpremote` for the Pico: `uv tool install mpremote`.

Success: `uv run pytest -q` and (in `ui`) `npm test` pass.

## 5. Order of work

**Before running `deploy.py`, the self-test or the camera trigger check, stop
the dock agent and the server:** right-click the tray icon and choose
**Quit** (and close any `python -m diylm.server` window). On Windows a serial
port and a camera can only be opened by one program at a time, so these
scripts fail while the backend holds them. "Pause auto-start" is not enough:
it only stops the agent from starting a new backend, it does not stop one
that is already running.

### 5a. Pico self-test (no camera needed)

1. Install MicroPython 1.24+ on the Pico 2 (hold BOOTSEL, plug in USB, drag
   the `.uf2` file onto the drive).
2. Copy the firmware: `uv run python scripts/pico/deploy.py` (add
   `--port COM5` if it cannot find the Pico by itself).
3. Run the test: `uv run python scripts/hardware/pico_selftest.py`
   (optionally `--port COM5`).

Success: every line prints PASS, including 3 test shots with 4 flash entries
spaced 600 us apart, and the program exits with status 0. Note this proves the
firmware path; if you have a scope or photodiode on GP17, check the real
pulses too.

### 5b. Camera trigger gate (the go / no-go for cameras 2 and 3)

1. Plug in the camera and list cameras: 
   `uv run python scripts/hardware/camera_trigger_check.py --list`
2. **Dim the room** (curtains closed, lights off or low). The check compares
   each flash frame with a no-flash frame; in a bright room the flash may not
   stand out enough and the check fails even if triggering works.
3. Run the check: 
   `uv run python scripts/hardware/camera_trigger_check.py --camera 0`
   It tries each trigger-enable method, arms the Pico, and fires 20 test shots
   one second apart.
   - The vendor UVC and vendor SDK methods are placeholders in the code
     ("not implemented"); fill them in from the camera vendor's documentation
     if needed.
   - If you switch the camera into trigger mode with the vendor's own tool
     instead, run with `--method manual`.
4. Read the report at `captures/trigger_check_report.json`. Its `result`
   field is the verdict.

**PASS means:** `result` is `PASS`: `missed` is 0 and `flash_visible_ratio`
is at least 0.95. A frame counts as "flash visible" only if its brightness is
more than twice the no-flash frame's AND at least 15 levels (of 255) higher.
The report also records `dark_mean` (the no-flash frame), `first_flash_mean`
and `exposure_accepted`.

If `result` is `INVALID: exposure rejected`, the camera refused the fixed
exposure the check asked for, so the frames prove nothing either way. This
is neither a pass nor a fail: find out how this camera sets manual exposure
(vendor tool or documentation) before trusting the gate.

If it passes, you may buy cameras 2 and 3. If it fails, use the fallback order
from section 1.

### 5c. Manual check with the full server

The server can only use a trigger method it knows. Today that is **only
`manual`** (camera put into trigger mode with the vendor's own tool):

- **The gate passed with `--method manual`:** leave the camera in trigger mode
  (as the vendor tool set it) and start the server with
  `--trigger-method manual`.
- **The gate passed with another method** (`opencv-prop`, `vendor-uvc-xu` or
  `vendor-sdk`): the server cannot use it yet. That method must first be
  implemented in `OpenCvCamera.set_triggered`
  (`src/diylm/camera/opencv_source.py`). Until then the server reports
  `"cameras": "trigger-unsupported"` and keeps the Pico disarmed.
- **Without `--trigger-method`** (the default, `none`) the server always
  reports `trigger-unsupported` and the Pico stays disarmed. That is on
  purpose: no flashes without a camera ready to catch them.

1. Start the server in hardware mode:
   `uv run python -m diylm.server --trigger-method manual`
   (add `--camera cam1=0` to pick the camera index; the default is `cam1=0`).
2. Open `http://localhost:8080/healthz` and check `"pico": true` and
   `"cameras": "ok"`.

## 6. End-to-end run on the Ally (owner)

This step is yours to do on the real hardware.

1. Dock the Ally; the dock agent (see README) or the server above starts.
   The agent must pass the same server options on, with `--server-arg`
   (one per argument, `=` form):
   `uv run python -m diylm.agent --server-arg=--trigger-method --server-arg=manual`.
   For auto-start at logon, register it the same way:
   `powershell -File scripts/windows/install_autostart.ps1 -ServerArg "--trigger-method","manual"`.
2. With the system armed, clap near the sound sensor.
3. A folder `captures/<session>/<NNNN>/` should appear containing `cam1.png`
   (showing the flash train) and `meta.json` with 4 `flash_us` entries.
   `<NNNN>` is the Pico's shot number, which restarts at 1 only when the Pico
   boots. It is `0001` only if the Pico was power-cycled (unplugged and
   plugged back in) since the self-test or trigger check; otherwise it
   continues counting from their test shots (for example `0024`).
4. The UI shows "Capturing…", then for about 4 seconds
   **"Capture failed: measurement arrives in phase 2"**. That is the expected
   end of Phase 1.

## 7. Results (fill in)

| Item | Your value |
|---|---|
| Camera model | |
| Trigger method that passed (vendor-uvc-xu / opencv-prop / vendor-sdk / manual) | |
| frames_received (of 20) | |
| missed | |
| median_latency_ms | |
| flash_visible_ratio | |
| Gate PASS / FAIL | |
| 940 nm filter notes (brightness, flash visibility) | |
| 850 nm filter notes (compare with 940 nm, indoors and outdoors) | |
| End-to-end clap test worked? | |
| Other notes | |
