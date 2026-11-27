"""Bench self-test of the Pico firmware over USB serial.

    uv run python scripts/hardware/pico_selftest.py [--port COM5]

Uses plain pyserial plus diylm.pico.protocol (not PicoLink). Checks, printing
PASS/FAIL for each: hello, config with defaults -> cfg, arm -> armed,
3 x test_fire at 2 s intervals -> 3 shot events with 4 flash_us entries spaced
600 +- 5 us, disarm -> disarmed. Exit status 0 only when every check passes.

Note: flash_us are the firmware's scheduled PIO times, so this proves the
firmware path end to end, not the LED timing; check that with a scope or a
photodiode on GP17.
"""
import argparse
import sys
import time

from diylm.pico import protocol, strobe

PICO_VID = 0x2E8A
SPACING_TOL_US = 5


def find_pico_port():
    """First serial port with the Raspberry Pi USB vendor ID, or None."""
    from serial.tools import list_ports

    for info in sorted(list_ports.comports(), key=lambda i: i.device):
        if info.vid == PICO_VID:
            return info.device
    return None


def check_shot(msg, cfg):
    """Problems with a shot event for ``cfg`` (empty list = good)."""
    problems = []
    if msg is None:
        return ["no shot event"]
    if msg.get("src") != "test":
        problems.append("src %r, want 'test'" % (msg.get("src"),))
    flash = msg.get("flash_us")
    if not isinstance(flash, list) or len(flash) != cfg["flashes"]:
        problems.append("flash_us %r, want %d entries" % (flash, cfg["flashes"]))
    else:
        for a, b in zip(flash, flash[1:]):
            if abs((b - a) - cfg["spacing_us"]) > SPACING_TOL_US:
                problems.append("flash spacing %d us, want %d +- %d"
                                % (b - a, cfg["spacing_us"], SPACING_TOL_US))
    if msg.get("exp_us") != strobe.exposure_us(cfg):
        problems.append("exp_us %r, want %d" % (msg.get("exp_us"), strobe.exposure_us(cfg)))
    return problems


class Link:
    def __init__(self, ser):
        self.ser = ser

    def send(self, msg):
        self.ser.write(protocol.encode(msg))
        self.ser.flush()

    def wait_for(self, kind, timeout_s=1.0):
        """Next event with "t" == kind, skipping others (and garbage); None on timeout."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            msg = protocol.decode(self.ser.readline())
            if msg is None:
                continue
            if msg.get("t") == "err":
                print("  (pico err: %s)" % msg.get("msg"))
            if msg.get("t") == kind:
                return msg
        return None


def safe_disarm(link):
    """Best effort: never leave the Pico armed when the self-test ends (a
    Ctrl-C or error included). The firmware's 3 s host watchdog is the backstop."""
    try:
        link.send({"c": "disarm"})
    except Exception:  # noqa: BLE001 - the port may already be gone
        pass


def report(name, ok, detail=""):
    print("%s  %s%s" % ("PASS" if ok else "FAIL", name, ("  - " + detail) if detail else ""))
    return ok


def run(link, interval_s=2.0, shots=3):
    cfg = dict(strobe.DEFAULTS)
    results = []

    link.ser.reset_input_buffer()
    link.send({"c": "ping"})
    hello = link.wait_for("hello")
    results.append(report("hello", bool(hello) and hello.get("app") == protocol.APP_ID
                          and hello.get("proto") == protocol.PROTOCOL_VERSION, repr(hello)))

    link.send(dict(cfg, c="config"))
    reply = link.wait_for("cfg")
    results.append(report("config defaults -> cfg", bool(reply) and reply.get("cfg") == cfg,
                          repr(reply)))

    link.send({"c": "arm"})
    results.append(report("arm -> armed", link.wait_for("armed") is not None))

    for i in range(shots):
        started = time.monotonic()
        link.send({"c": "test_fire"})
        shot = link.wait_for("shot")
        problems = check_shot(shot, cfg)
        results.append(report("test_fire %d -> shot" % (i + 1), not problems, "; ".join(problems)))
        if i < shots - 1:
            time.sleep(max(0.0, interval_s - (time.monotonic() - started)))

    link.send({"c": "disarm"})
    results.append(report("disarm -> disarmed", link.wait_for("disarmed") is not None))
    return all(results)


def main(argv=None):
    import serial

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", help="serial port (default: first port with USB VID 0x2E8A)")
    args = ap.parse_args(argv)
    port = args.port or find_pico_port()
    if port is None:
        print("FAIL  no Pico found (no serial port with USB VID 0x2E8A); pass --port")
        return 1
    print("Pico self-test on %s" % port)
    with serial.Serial(port, 115200, timeout=0.1) as ser:
        link = Link(ser)
        try:
            ok = run(link)
        finally:
            safe_disarm(link)
    print("ALL PASS" if ok else "SOME CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
