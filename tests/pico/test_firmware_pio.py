"""Cycle-level check of the firmware's two PIO programs, without a Pico.

The programs in firmware/pico/main.py are written in MicroPython's ``rp2.asm_pio``
DSL. Here they are "assembled" by running them against a recorder that mimics
that DSL, then stepped by a tiny simulator of just the instructions they use.
This verifies the cycle arithmetic (flash times, pulse widths, the 50 us cap,
camera exposure); it cannot prove that real PIO hardware behaves like the
simulator, which encodes the RP2350 datasheet semantics as understood here.
"""
import types
from collections import deque

import pytest

from .conftest import load_firmware

firmware = load_firmware()

from strobe import DEFAULTS, exposure_us, schedule, validate  # noqa: E402

MASK32 = 0xFFFFFFFF


class Instr:
    def __init__(self, op, *args):
        self.op, self.args, self.side_v, self.delay = op, args, None, 0

    def side(self, v):
        self.side_v = v
        return self

    def __getitem__(self, delay):
        self.delay = delay
        return self


def assemble(fn):
    prog, labels, marks = [], {}, {}

    def emit(op):
        def f(*args):
            ins = Instr(op, *args)
            prog.append(ins)
            return ins
        return f

    dsl = {name: name for name in ("x", "y", "isr", "osr", "null", "block", "x_dec", "y_dec")}
    for op in ("set", "mov", "in_", "out", "pull", "jmp", "nop"):
        dsl[op] = emit(op)
    dsl["label"] = lambda name: labels.__setitem__(name, len(prog))
    dsl["wrap_target"] = lambda: marks.__setitem__("wrap_target", len(prog))
    dsl["wrap"] = lambda: marks.__setitem__("wrap", len(prog) - 1)
    types.FunctionType(fn.__code__, dsl)()
    return prog, labels, marks.get("wrap_target", 0), marks.get("wrap", len(prog) - 1)


class SM:
    """Steps one state machine; in_ shifts left, out shifts right, as configured in main.py."""

    def __init__(self, fn, words):
        self.prog, self.labels, self.wrap_target, self.wrap = assemble(fn)
        self.fifo = deque(words)
        self.pc = self.x = self.y = self.isr = self.osr = 0
        self.pin = 0
        self.busy_until = 0          # first cycle at which the next instruction may issue
        self.stalled = False
        self.edges = []              # (cycle, new pin value)

    def reg(self, name):
        return {"x": self.x, "y": self.y, "isr": self.isr, "osr": self.osr, "null": 0}[name]

    def put(self, name, v):
        setattr(self, name, v & MASK32)

    def step(self, cycle):
        if self.stalled or cycle < self.busy_until:
            return
        ins = self.prog[self.pc]
        if ins.op == "pull" and not self.fifo:
            self.stalled = True
            self.set_pin(cycle, ins.side_v)
            return
        self.set_pin(cycle, ins.side_v)
        nxt = self.wrap_target if self.pc == self.wrap else self.pc + 1
        a = ins.args
        if ins.op == "set":
            assert 0 <= a[1] <= 31, "set immediate is 5 bits"
            self.put(a[0], a[1])
        elif ins.op == "mov":
            self.put(a[0], self.reg(a[1]))
        elif ins.op == "in_":
            self.isr = ((self.isr << a[1]) | (self.reg(a[0]) & ((1 << a[1]) - 1))) & MASK32
        elif ins.op == "out":
            self.put(a[0], self.osr & ((1 << a[1]) - 1))
            self.osr >>= a[1]
        elif ins.op == "pull":
            self.osr = self.fifo.popleft()
        elif ins.op == "jmp":
            if len(a) == 1:
                nxt = self.labels[a[0]]
            else:
                reg = {"x_dec": "x", "y_dec": "y"}[a[0]]
                if getattr(self, reg) != 0:
                    nxt = self.labels[a[1]]
                self.put(reg, getattr(self, reg) - 1)
        self.pc = nxt
        self.busy_until = cycle + 1 + ins.delay

    def set_pin(self, cycle, v):
        assert v in (0, 1), "every instruction must side-set the pin"
        if v != self.pin:
            self.pin = v
            self.edges.append((cycle, v))


def run(strobe_words, cam_word, max_cycles=200_000):
    strobe_sm = SM(firmware.strobe_pio_program, strobe_words)
    cam_sm = SM(firmware.cam_pio_program, [cam_word])
    for cycle in range(max_cycles):
        strobe_sm.step(cycle)
        cam_sm.step(cycle)
        if strobe_sm.stalled and cam_sm.stalled:
            break
    else:
        pytest.fail("state machines never stalled")
    return strobe_sm, cam_sm


def pulses(edges):
    """[(start_us, width_us)] from rising/falling edges at the firmware's PIO clock."""
    us_per_cycle = 1e6 / firmware.PIO_FREQ
    assert [v for _, v in edges] == [1, 0] * (len(edges) // 2) and len(edges) % 2 == 0
    return [(edges[i][0] * us_per_cycle, (edges[i + 1][0] - edges[i][0]) * us_per_cycle)
            for i in range(0, len(edges), 2)]


CONFIGS = [
    {},
    {"pre_us": 0},
    {"flashes": 1},
    {"flashes": 8, "pulse_us": 50, "spacing_us": 200},
    {"flashes": 8, "pulse_us": 1, "spacing_us": 5000, "pre_us": 1000},
    {"flashes": 3, "pulse_us": 17, "spacing_us": 333, "pre_us": 7},
]


@pytest.mark.parametrize("fields", CONFIGS)
def test_flash_train_and_camera_window_match_schedule(fields):
    cfg = validate(fields)
    strobe_sm, cam_sm = run(firmware.strobe_words(cfg), firmware.cam_word(cfg))
    (cam_start, cam_width), = pulses(cam_sm.edges)
    flashes = pulses(strobe_sm.edges)
    assert cam_start == firmware.CAM_LEAD_US
    assert cam_width == exposure_us(cfg)
    assert [s - cam_start for s, _ in flashes] == schedule(cfg)      # relative to the trigger
    assert all(w == cfg["pulse_us"] for _, w in flashes)
    assert strobe_sm.pin == 0 and cam_sm.pin == 0                    # both idle low, stalled


@pytest.mark.parametrize("requested", [49, 50, 51, 63])
def test_pio_caps_pulse_at_50us_whatever_the_fifo_says(requested):
    word = 0 | ((requested - 1) << 13)                               # a raw word, bypassing validate
    strobe_sm, _ = run([word], 0)
    (_, width), = pulses(strobe_sm.edges)
    assert width == min(requested, firmware.MAX_PULSE_US) and width <= 50


def test_pulse_field_cannot_exceed_six_bits_of_request():
    strobe_sm, _ = run([0 | (0x3FFFF << 13)], 0)                     # garbage in high bits too
    (_, width), = pulses(strobe_sm.edges)
    assert width <= 50


def test_program_fits_pio_limits():
    sizes = [len(assemble(fn)[0]) for fn in (firmware.strobe_pio_program, firmware.cam_pio_program)]
    assert sum(sizes) <= 32
    for fn in (firmware.strobe_pio_program, firmware.cam_pio_program):
        assert all(ins.delay <= 15 for ins in assemble(fn)[0])       # 1 side-set bit leaves 4 delay bits


def test_strobe_words_reject_out_of_range():
    with pytest.raises(ValueError):
        firmware.strobe_words(dict(DEFAULTS, spacing_us=8))          # gap would be negative
    with pytest.raises(ValueError):
        firmware.strobe_words(dict(DEFAULTS, pulse_us=51))
    with pytest.raises(ValueError):
        firmware.strobe_words(dict(DEFAULTS, pre_us=1 << 13))
