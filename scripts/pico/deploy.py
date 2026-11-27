"""Copy the launch-monitor firmware to a Pico and reset it.

Copies firmware/pico/main.py, src/diylm/pico/protocol.py and
src/diylm/pico/strobe.py to the Pico's filesystem root with ``mpremote``, then
resets the board so main.py starts.

    uv run python scripts/pico/deploy.py [--port COM5]

Needs the ``mpremote`` CLI on PATH (``uv tool install mpremote`` or
``pip install mpremote``) and MicroPython 1.24+ already flashed on the Pico.
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PICO_VID = 0x2E8A
FILES = [  # (source, name on the Pico); the shared modules go first, main.py last
    (ROOT / "src" / "diylm" / "pico" / "protocol.py", "protocol.py"),
    (ROOT / "src" / "diylm" / "pico" / "strobe.py", "strobe.py"),
    (ROOT / "firmware" / "pico" / "main.py", "main.py"),
]


def find_pico_port():
    """First serial port with the Raspberry Pi USB vendor ID, or None."""
    from serial.tools import list_ports

    for info in sorted(list_ports.comports(), key=lambda i: i.device):
        if info.vid == PICO_VID:
            return info.device
    return None


def commands(port, mpremote="mpremote"):
    """The mpremote invocations, in order."""
    cmds = [[mpremote, "connect", port, "cp", str(src), ":" + dest] for src, dest in FILES]
    cmds.append([mpremote, "connect", port, "reset"])
    return cmds


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", help="serial port (default: first port with USB VID 0x2E8A)")
    args = ap.parse_args(argv)

    mpremote = shutil.which("mpremote")
    if mpremote is None:
        print("mpremote not found: install it with 'uv tool install mpremote' or 'pip install mpremote'")
        return 2
    port = args.port or find_pico_port()
    if port is None:
        print("no Pico found (no serial port with USB VID 0x2E8A); pass --port")
        return 2
    for cmd in commands(port, mpremote):
        print("$", " ".join(cmd))
        result = subprocess.run(cmd)
        if result.returncode != 0:
            print("FAILED (exit %d)" % result.returncode)
            return 1
    print("deployed to %s" % port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
