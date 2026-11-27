"""The Pico glue class (Hardware) against fake ``machine``/``rp2``/``micropython`` modules.

main.py runs ``run()`` at import when the hardware modules import, so it is
executed into a plain namespace here and stopped at run()'s first call
(``micropython.alloc_emergency_exception_buf``), after every class is defined.
This checks call ORDER and bookkeeping only, not real pin or PIO behaviour.
"""
import types

import pytest

from .conftest import FIRMWARE_DIR

from strobe import validate  # noqa: E402


class _StopRun(Exception):
    pass


@pytest.fixture
def fw(monkeypatch):
    log = []

    class Pin:
        OUT, IN, PULL_DOWN, IRQ_RISING = "OUT", "IN", "PULL_DOWN", "IRQ_RISING"

        def __init__(self, pin_id, mode=None, pull=None, value=None):
            self.id = pin_id
            log.append(("pin", pin_id, mode, value))

        def irq(self, handler=None, trigger=None, hard=False):
            log.append(("irq", self.id, handler is not None, hard))

        def value(self, v=None):
            log.append(("value", self.id, v))

    class StateMachine:
        def __init__(self, sm_id):
            self.id = sm_id

        def init(self, prog, freq=None, sideset_base=None):
            log.append(("sm_init", self.id))

        def put(self, word):
            log.append(("put", self.id, word))

        def active(self, v=None):
            log.append(("sm_active", self.id, v))

    machine = types.ModuleType("machine")
    machine.Pin = Pin
    machine.mem32 = {}
    machine.disable_irq = lambda: log.append(("disable_irq",)) or 7
    machine.enable_irq = lambda state: log.append(("enable_irq", state))

    rp2 = types.ModuleType("rp2")
    rp2.PIO = types.SimpleNamespace(OUT_LOW=0, SHIFT_RIGHT=1, SHIFT_LEFT=0, JOIN_TX=1)
    rp2.asm_pio = lambda **kw: (lambda f: ("prog", f.__name__))
    rp2.StateMachine = StateMachine

    def stop(_n):
        raise _StopRun

    micropython = types.ModuleType("micropython")
    micropython.alloc_emergency_exception_buf = stop
    micropython.kbd_intr = lambda c: log.append(("kbd_intr", c))

    for name, mod in (("machine", machine), ("rp2", rp2), ("micropython", micropython)):
        monkeypatch.setitem(__import__("sys").modules, name, mod)

    path = FIRMWARE_DIR / "main.py"
    ns = {"__name__": "diylm_pico_firmware_hw", "__file__": str(path)}
    with pytest.raises(_StopRun):
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), ns)
    assert ns["HARDWARE"] is True
    ns["time"] = types.SimpleNamespace(ticks_us=lambda: 1000, ticks_add=lambda a, b: a + b)
    return types.SimpleNamespace(ns=ns, log=log, machine=machine)


def index(log, entry):
    return log.index(entry)


def test_shutdown_drives_gate_and_camera_low_before_stopping_state_machines(fw):
    hw = fw.ns["Hardware"]()
    fw.log.clear()
    hw.shutdown()
    log = fw.log
    gate_low = index(log, ("pin", 17, "OUT", 0))
    cam_low = index(log, ("pin", 16, "OUT", 0))
    stops = [index(log, ("sm_active", 0, 0)), index(log, ("sm_active", 1, 0))]
    irq_off = index(log, ("irq", 15, False, False))
    assert gate_low < cam_low < irq_off < min(stops)
    assert log[0] == ("kbd_intr", -1) and log[-1] == ("kbd_intr", 3)


def test_shutdown_restores_ctrl_c_even_if_a_step_fails(fw):
    hw = fw.ns["Hardware"]()

    def boom(v=None):
        raise RuntimeError("sm gone")

    hw._sm_strobe.active = boom
    fw.log.clear()
    with pytest.raises(RuntimeError):
        hw.shutdown()
    assert ("pin", 17, "OUT", 0) in fw.log and fw.log[-1] == ("kbd_intr", 3)


def test_prime_reregisters_sound_irq_once_attached(fw):
    hw = fw.ns["Hardware"]()
    cfg = validate({})
    fw.log.clear()
    hw.prime(cfg)
    assert not [e for e in fw.log if e[0] == "irq"]          # not attached yet: leave it alone
    hw.attach(lambda: None)
    fw.log.clear()
    hw.prime(cfg)
    assert ("irq", 15, True, True) in fw.log
    assert [e for e in fw.log if e[0] == "put" and e[1] == 0] == \
        [("put", 0, w) for w in fw.ns["strobe_words"](cfg)]


def test_fire_claims_a_primed_shot_once_with_irqs_disabled(fw):
    hw = fw.ns["Hardware"]()
    cfg = validate({})
    assert hw.fire(cfg) is None                               # never primed
    hw.prime(cfg)
    fw.log.clear()
    res = hw.fire(cfg)
    assert res is not None and res[0] == 1000 + fw.ns["CAM_LEAD_US"]
    assert fw.log[:2] == [("disable_irq",), ("enable_irq", 7)]
    assert fw.machine.mem32 == {0x50202000: 0x303}
    fw.machine.mem32.clear()
    assert hw.fire(cfg) is None and fw.machine.mem32 == {}   # consumed
    hw.prime(cfg)
    assert hw.fire(validate({})) is None                      # a different config object
