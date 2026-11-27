# diylm: DIY camera launch monitor

A DIY camera-based golf launch monitor. A Raspberry Pi Pico drives an IR strobe
and listens for the impact sound; a global-shutter USB camera captures the
triggered frame. The whole thing docks on a ROG Ally X, which runs the backend
and the UI.

The software is built on [OpenFlight](https://github.com/open-flight/openflight)
and is licensed under AGPL-3.0-or-later. See `LICENSE` and `NOTICE`.

More setup documentation (mock mode, hardware, firmware) arrives in later
tasks. For the design, see
[docs/superpowers/specs/2026-11-27-camera-launch-monitor-design.md](docs/superpowers/specs/2026-11-27-camera-launch-monitor-design.md).
