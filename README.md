# diylm: DIY camera launch monitor

A DIY camera-based golf launch monitor. A Raspberry Pi Pico drives an IR strobe
and listens for the impact sound; a global-shutter USB camera captures the
triggered frame. The whole thing docks on a ROG Ally X, which runs the backend
and the UI.

The software is built on [OpenFlight](https://github.com/open-flight/openflight)
and is licensed under AGPL-3.0-or-later. See `LICENSE` and `NOTICE`.

## Quick start

### Mock mode (no hardware)

```
uv sync
cd ui && npm ci && npm run build && cd ..
uv run python -m diylm.server --mock
```

Open http://localhost:8080.

### Hardware mode

Plug in the Pico and camera, then:

```
uv run python -m diylm.server
```

Add `--camera cam1=0` to choose the camera index. Once the camera trigger
check has passed with `--method manual`, add `--trigger-method manual`
(otherwise the cameras report `trigger-unsupported` and the Pico stays
disarmed). Check
http://localhost:8080/healthz. Wiring, firmware and the camera trigger check
are in [docs/hardware/phase1-bringup.md](docs/hardware/phase1-bringup.md).

### Dock agent (Windows)

The agent starts the backend and opens the UI when the Ally is docked.

```
uv sync --extra agent
uv run python -m diylm.agent
```

Pass server options through with `--server-arg` (repeatable, `=` form):
`uv run python -m diylm.agent --server-arg=--trigger-method --server-arg=manual`.

To start it at logon: `powershell -File scripts/windows/install_autostart.ps1`
(add `-ServerArg "--trigger-method","manual"` to pass server options, or
`-Uninstall` to remove).

## Docs

- [Phase 1 bring-up checklist](docs/hardware/phase1-bringup.md)
- [Design spec](docs/superpowers/specs/2026-11-27-camera-launch-monitor-design.md)
