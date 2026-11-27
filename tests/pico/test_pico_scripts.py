"""deploy.py and pico_selftest.py, run against the firmware Controller instead of a Pico."""
import importlib.util

from diylm.pico import protocol

from .conftest import ROOT, load_firmware

firmware = load_firmware()

from strobe import schedule  # noqa: E402


def load_script(rel):
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location("script_" + path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


deploy = load_script("scripts/pico/deploy.py")
selftest = load_script("scripts/hardware/pico_selftest.py")


def test_deploy_copies_three_files_to_root_then_resets():
    cmds = deploy.commands("COM7", "mpremote")
    assert [c[-1] for c in cmds[:-1]] == [":protocol.py", ":strobe.py", ":main.py"]
    assert all(c[:4] == ["mpremote", "connect", "COM7", "cp"] for c in cmds[:-1])
    assert all((deploy.ROOT / p).exists() for p in [c[4] for c in cmds[:-1]])
    assert cmds[-1] == ["mpremote", "connect", "COM7", "reset"]


class FakeSerial:
    """A serial port backed by the firmware Controller; each write advances 2 s."""

    def __init__(self, fire=None):
        self.t = [0]
        self.rx = []
        fire = fire or (lambda cfg: (self.t[0], [self.t[0] + o for o in schedule(cfg)]))
        self.ctl = firmware.Controller(clock_us=lambda: self.t[0], fire=fire,
                                       send=lambda m: self.rx.append(protocol.encode(m)))
        self.ctl.start()
        self.rx.insert(0, b"MicroPython v1.24.1 boot noise\r\n")

    def write(self, data):
        self.t[0] += 2_000_000
        self.ctl.handle_command(protocol.decode(data))

    def flush(self):
        pass

    def reset_input_buffer(self):
        self.rx.clear()

    def readline(self):
        return self.rx.pop(0) if self.rx else b""


def test_selftest_passes_against_firmware_logic(capsys):
    assert selftest.run(selftest.Link(FakeSerial()), interval_s=0) is True
    out = capsys.readouterr().out
    assert out.count("PASS") == 7 and "FAIL" not in out


def test_selftest_flags_bad_spacing(capsys):
    def bad_fire(cfg):
        return 0, [0, 600, 1300, 1900]
    assert selftest.run(selftest.Link(FakeSerial(bad_fire)), interval_s=0) is False
    assert "flash spacing 700" in capsys.readouterr().out


def test_check_shot_missing():
    assert selftest.check_shot(None, dict(firmware.strobe.DEFAULTS)) == ["no shot event"]


# --- best-effort disarm on exit (final review F1) ---------------------------

def test_selftest_safe_disarm_disarms_and_swallows_errors():
    ser = FakeSerial()
    link = selftest.Link(ser)
    ser.ctl.handle_command({"c": "arm"})
    selftest.safe_disarm(link)
    assert ser.ctl.armed is False

    class Dead:
        def send(self, msg):
            raise OSError("port gone")
    selftest.safe_disarm(Dead())  # no exception


def test_selftest_main_disarms_even_when_run_raises(monkeypatch):
    import serial

    ser = FakeSerial()
    ser.ctl.handle_command({"c": "arm"})

    class Port:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return ser

        def __exit__(self, *a):
            return False

    def boom(link):
        raise KeyboardInterrupt

    monkeypatch.setattr(serial, "Serial", Port)
    monkeypatch.setattr(selftest, "run", boom)
    import pytest
    with pytest.raises(KeyboardInterrupt):
        selftest.main(["--port", "COM7"])
    assert ser.ctl.armed is False
