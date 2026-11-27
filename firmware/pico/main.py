"""DIY launch monitor - Raspberry Pi Pico 2 (RP2350) trigger and strobe firmware.

MicroPython 1.24+. Deploy next to ``protocol.py`` and ``strobe.py`` (from
``src/diylm/pico``) in the Pico's filesystem root; see ``scripts/pico/deploy.py``.

When the sound sensor (GP15) sees club impact while armed, the Pico raises the
stereo camera trigger (GP16) for the exposure window and fires the IR LED
flash train on the MOSFET gate (GP17), then reports a ``shot`` event over USB
serial. All timing lives here, in PIO hardware; the host only reads events.

Pins
    GP15  sound sensor GATE in (rising edge, pull-down) - hard IRQ
    GP16  stereo camera trigger out (CAM1 + CAM2)       - PIO SM1 side-set
    GP17  strobe MOSFET gate out                        - PIO SM0 side-set
    GP18  CAM3 trigger out, unused in phase 1, held low
    GP19  spare club-trigger input (pull-down), unused in phase 1
    LED   on while armed

Hardware requirement: an external pull-down resistor (10 kOhm) from the
MOSFET gate / GP17 to GND is REQUIRED. GP17 floats while the RP2350 is in
reset, in the bootloader, before main.py starts and after it stops, and the
firmware cannot hold the gate low in those states. (A pull-down on the camera
trigger line GP16 is recommended for the same reason.)

Protocol (newline-delimited JSON, see protocol.py)
    commands: ping, arm, disarm, config, test_fire
    events:   hello, armed, disarmed, cfg, err, shot

Rules
    * Starts disarmed; sends ``hello`` at boot and in reply to ``ping``.
    * ``config`` sets the FULL strobe config: DEFAULTS plus the fields given.
      Fields not named go back to their defaults (they do not keep earlier
      values). The ``"c"`` key is stripped before ``strobe.validate``; on any
      error an ``err`` is sent and the old config stays.
    * Sound edges are ignored while disarmed. Every trigger (sound or
      ``test_fire``) is ignored within ``lockout_ms`` of the last shot.
      ``test_fire`` works while disarmed (bench test) but obeys the lockout
      and answers ``err`` when it is refused.
    * Each shot increments ``id`` and sends
      ``{"t":"shot","id","src","trig_us","flash_us","exp_us"}``.
    * Host watchdog: while armed, if no valid command (ping, arm, disarm,
      config, test_fire) has arrived for HOST_TIMEOUT_MS, the Pico disarms
      itself and sends ``{"t":"disarmed","reason":"host timeout"}``. The host
      server pings every 0.5 s while connected, so this only fires when the
      host is gone (crashed, killed, unplugged) and nothing would receive a
      capture: the strobe must not keep flashing for nobody.

Timestamps
    ``trig_us`` is the Pico's ``time.ticks_us()`` at the camera trigger's rising
    edge; it wraps every 2**30 us (~17.9 min). ``flash_us`` are the scheduled
    flash starts, ``trig_us + offset``, never wrapped within a shot (so
    ``flash_us[i] - trig_us`` is always right). They come from the PIO
    program's fixed cycle timing, not from a measurement of the LEDs.

Safety (in addition to strobe.validate's caps)
    * The PIO program limits every flash to 50 us by its own cycle count,
      whatever word it is fed (see ``strobe_pio_program``).
    * At most 8 flash words fit the joined TX FIFO, loaded while the state
      machine is stopped, so one trigger can never exceed 8 x 50 = 400 us.
    * The state machines are reloaded ("primed") only after the lockout has
      expired, so even a spurious IRQ inside the lockout cannot flash.
    * Shutdown (Ctrl-C from mpremote, fatal error) drives GP17 and GP16 low as
      plain GPIO before anything else.
    * The hard IRQ does no I/O and no scheduling: the shot event is sent from
      the main loop, and every prime re-registers the GP15 IRQ, so a handler
      that MicroPython disabled after an IRQ error comes back on the next shot.
"""
import select
import sys
import time

import protocol
import strobe

try:  # Hardware modules exist only on the Pico. Under CPython (tests) none of the glue runs.
    import machine
    import micropython
    import rp2
    HARDWARE = True
except ImportError:
    HARDWARE = False

FW_VERSION = "0.1.0"
SRC_SOUND = "sound"
SRC_TEST = "test"

# time.ticks_diff() spans +-2**29 us (~536 s); keep the lockout well inside that.
MAX_LOCKOUT_MS = 500000
HOST_TIMEOUT_MS = 3000     # armed + no host command this long -> auto-disarm
_HOST_COMMANDS = ("ping", "arm", "disarm", "config", "test_fire")


def _sub(a, b):
    return a - b


class Controller:
    """Protocol and trigger logic, free of hardware so it runs under CPython.

    clock_us()  -> int    current time in us (Pico: time.ticks_us)
    fire(cfg)   -> (trig_us, flash_us_list) after starting the flash train, or
                   None if the hardware was not ready (then nothing happened).
    send(dict)            write one event to the host.

    Optional hooks (the Pico glue uses them; tests may leave them out):
    prime(cfg)            load the hardware for the next shot.
    deferred=True         do not send the shot event from the trigger path; poll()
                          (main loop) sends it. The Pico uses this so the hard IRQ
                          never builds or writes anything.
    diff_us(a, b) -> int  a - b on the clock_us scale (time.ticks_diff).
    led(bool)             armed indicator.

    ``on_sound_edge`` runs inside a hard IRQ on the Pico, so the trigger path
    (``_trigger``) must not allocate: it only compares ints, calls ``fire`` and
    stores references. The event is built later in ``_flush``.

    IRQ/main-loop invariant: while ``_last`` is not None the hardware is
    unprimed (every successful fire unprimes it, and ``prime`` is only called
    once ``_last`` is None), so no IRQ can succeed in that state. Code that
    checks the lockout therefore reads ``_last`` BEFORE the clock: an IRQ that
    lands after that read sees primed hardware only if ``_last`` was None, and
    then the newer ``_last`` it writes is never mistaken for an expired one.
    """

    def __init__(self, clock_us, fire, send, prime=None, deferred=False, diff_us=None, led=None):
        self.clock_us = clock_us
        self.fire = fire
        self.send = send
        self._prime = prime
        self._deferred = deferred
        self._diff = diff_us if diff_us is not None else _sub
        self._led = led
        self.cfg = strobe.validate({})
        self.lockout_us = 0
        self._set_lockout()
        self.armed = False
        self.shots = 0
        self._host_us = clock_us()  # clock_us of the last valid host command (main loop only)
        # Every attribute the IRQ path writes is created here: adding one later
        # could grow the instance dict, i.e. allocate inside the IRQ.
        self._last = None          # clock_us of the last shot while its lockout may run
        self._need_prime = False
        self._pend = None          # fire() result awaiting _flush
        self._pend_id = 0
        self._pend_src = SRC_SOUND
        self._pend_cfg = self.cfg

    # --- host-facing -------------------------------------------------------

    def start(self):
        self._led_set(False)
        self._hello()
        self._need_prime = True
        self.poll()

    def handle_command(self, msg):
        if "c" not in msg:
            if "t" not in msg:
                self._err("not a command")
            return                 # an event ("t") echoed back is ignored quietly
        c = msg["c"]
        if c in _HOST_COMMANDS:
            self._host_us = self.clock_us()   # before dispatch: test_fire polls
        if c == "ping":
            self._hello()
        elif c == "arm":
            self.armed = True
            self._led_set(True)
            self.send({"t": "armed"})
        elif c == "disarm":
            self.armed = False
            self._led_set(False)
            self.send({"t": "disarmed"})
        elif c == "config":
            self._configure(msg)
        elif c == "test_fire":
            self.on_test_fire()
        else:
            self._err("unknown command: %s" % (c,))

    def poll(self):
        """Call often from the main loop: sends a pending shot, expires the lockout
        (also guarding against tick-counter wrap aliasing), disarms when the
        host has gone quiet, then re-primes."""
        self._flush()
        last = self._last          # read _last before the clock (see class docstring)
        now = self.clock_us()
        if last is not None and not self._in_lockout(last, now):
            self._last = None      # safe: hardware is unprimed while _last is set
        if self.armed and self._host_silent(now):
            self.armed = False     # the IRQ only reads this flag
            self._led_set(False)
            self.send({"t": "disarmed", "reason": "host timeout"})
        if self._need_prime and self._last is None:
            self._need_prime = False
            if self._prime is not None:
                self._prime(self.cfg)

    # --- triggers ----------------------------------------------------------

    def on_sound_edge(self):
        """Sound sensor rising edge. Runs in a hard IRQ on the Pico: no allocation."""
        if self.armed:
            self._trigger(SRC_SOUND)

    def on_test_fire(self):
        """Bench test: fires even while disarmed, but never inside the lockout."""
        self.poll()
        if self._trigger(SRC_TEST):
            self._flush()
        else:
            if self._last is not None:
                self._err("test_fire ignored: in lockout")
            else:
                self._err("test_fire ignored: strobe not ready")

    def _trigger(self, src):
        last = self._last          # before the clock: see class docstring
        now = self.clock_us()
        if (last is not None and self._in_lockout(last, now)) or self._pend is not None:
            return False
        cfg = self.cfg
        res = self.fire(cfg)
        if res is None:
            return False
        self._last = now
        self._need_prime = True
        self.shots += 1
        self._pend_id = self.shots
        self._pend_src = src
        self._pend_cfg = cfg
        self._pend = res
        if not self._deferred:
            self._flush()
        return True

    def _host_silent(self, now):
        d = self._diff(now, self._host_us)
        return d < 0 or d >= HOST_TIMEOUT_MS * 1000   # negative = wrapped: long silent

    def _in_lockout(self, last, now):
        d = self._diff(now, last)
        return 0 <= d < self.lockout_us   # negative = tick counter wrapped: expired

    def _flush(self):
        res = self._pend
        if res is None:
            return
        try:
            trig = res[0]
            flash_us = [trig + self._diff(f, trig) for f in res[1]]
            msg = {"t": "shot", "id": self._pend_id, "src": self._pend_src, "trig_us": trig,
                   "flash_us": flash_us, "exp_us": strobe.exposure_us(self._pend_cfg)}
        finally:
            self._pend = None
        self.send(msg)

    # --- helpers -----------------------------------------------------------

    def _configure(self, msg):
        fields = {}
        for key in msg:
            if key != "c":
                fields[key] = msg[key]
        try:
            new = strobe.validate(fields)
        except ValueError as e:
            self._err("config rejected: %s" % (e,))
            return
        self.cfg = new
        self._set_lockout()
        self._need_prime = True
        self.poll()                # primes now, or once the running lockout ends
        self.send({"t": "cfg", "cfg": new})

    def _set_lockout(self):
        self.lockout_us = min(self.cfg["lockout_ms"], MAX_LOCKOUT_MS) * 1000

    def _hello(self):
        self.send({"t": "hello", "app": protocol.APP_ID, "proto": protocol.PROTOCOL_VERSION,
                   "fw": FW_VERSION})

    def _err(self, text):
        self.send({"t": "err", "msg": text})

    def _led_set(self, on):
        if self._led is not None:
            self._led(on)


class LineBuffer:
    """Split a byte stream into lines; a line longer than max_len is dropped whole."""

    def __init__(self, max_len=512):
        self.max_len = max_len
        self._buf = bytearray()
        self._overflow = False

    def feed(self, data):
        lines = []
        for b in data:
            if b == 10:                                   # "\n"
                if not self._overflow:
                    lines.append(bytes(self._buf))
                self._buf = bytearray()
                self._overflow = False
            elif not self._overflow:
                if len(self._buf) >= self.max_len:
                    self._overflow = True
                    self._buf = bytearray()
                else:
                    self._buf.append(b)
        return lines


# --- PIO -------------------------------------------------------------------
#
# Both state machines run at PIO_FREQ = 2 MHz: one cycle = 0.5 us (RP2350 at its
# default 150 MHz: clock divider 75, exact). Every wait loop takes 2 cycles per
# pass, i.e. 1 us. Both SMs are loaded while stopped and then enabled in the
# same clock cycle (with clock-divider restart) by one write to PIO0 CTRL.
#
# Camera SM (GP16), FIFO word e = exposure_us - 1:
#   cycle 0 pull, 1 mov, 2..9 nop[7]   -> pin high at cycle 10 (CAM_LEAD_US = 5 us)
#   "hi" loop runs e+1 passes x 2 cycles -> high for 2(e+1) cycles = exposure_us
#   then low, wrap to pull: stalls on the empty FIFO, pin low.
#
# Strobe SM (GP17), one FIFO word per flash: bits 0-12 d (delay), bits 13-18 r.
#   prologue (cycles 0-3): ISR = (24 << 1) | 1 = 49 = CAP, the pulse limit.
#   per flash: pull, out x 13, delay loop (d+1 passes, 2 cycles each),
#   out x 6 (r), mov y isr (y = CAP), then the ON loop with the pin high:
#       jmp y-- chk ; jmp off ; chk: jmp x-- on    (2 cycles per pass)
#   It ends after min(r, CAP)+1 passes either way, so the pin is high for
#   2 * (min(r, CAP) + 1) cycles = min(r, 49) + 1 us <= 50 us. r = pulse_us - 1.
#   "off" (nop[1]) drops the pin for 2 cycles, then wraps to pull; after the
#   last word the pull stalls with the pin low.
#
#   First flash: pin high at cycle 4 + 1 + 1 + 2(d+1) + 2 = 10 + 2d, i.e. d us
#   after the camera edge  -> d = pre_us.
#   Next flash:  rise-to-rise = 2p (on) + 2 (off) + 4 + 2(d+1) = 2p + 2d + 8
#   cycles = p + d + 4 us -> d = spacing_us - pulse_us - 4.

PIO_FREQ = 2000000
CAM_LEAD_US = 5            # camera edge comes 10 PIO cycles after the SM enable
MAX_PULSE_US = 50          # CAP + 1, enforced by strobe_pio_program itself
_DELAY_BITS = 13
_PULSE_BITS = 6


# These two functions are rp2.asm_pio programs. They are assembled in
# Hardware.__init__ (rp2.asm_pio swaps in the instruction names); on CPython
# they are only ever run against a test recorder.
def strobe_pio_program():  # noqa: F821 - names come from the rp2.asm_pio DSL
    set(x, 24)          .side(0)         # prologue: ISR = 49, the ON-loop cap
    mov(isr, x)         .side(0)
    set(y, 1)           .side(0)
    in_(y, 1)           .side(0)
    wrap_target()
    pull(block)         .side(0)         # one word per flash; stall = idle, pin low
    out(x, 13)          .side(0)         # x = d
    label("dly")
    jmp(x_dec, "dly")   .side(0) [1]     # d+1 passes x 2 cycles
    out(x, 6)           .side(0)         # x = r (requested pulse - 1)
    mov(y, isr)         .side(0)         # y = CAP
    label("on")
    jmp(y_dec, "chk")   .side(1)         # pin high; cap reached -> fall through
    jmp("off")          .side(1)
    label("chk")
    jmp(x_dec, "on")    .side(1)         # requested width reached -> fall through
    label("off")
    nop()               .side(0) [1]
    wrap()


def cam_pio_program():  # noqa: F821 - names come from the rp2.asm_pio DSL
    pull(block)         .side(0)         # e = exposure_us - 1; stall = idle, pin low
    mov(x, osr)         .side(0)
    nop()               .side(0) [7]     # pad so the camera edge lands on cycle 10
    label("hi")
    jmp(x_dec, "hi")    .side(1) [1]     # e+1 passes x 2 cycles
    nop()               .side(0)


def strobe_words(cfg):
    """FIFO words for the strobe SM: one per flash, see the cycle math above."""
    p = cfg["pulse_us"]
    words = []
    for i in range(cfg["flashes"]):
        d = cfg["pre_us"] if i == 0 else cfg["spacing_us"] - p - 4
        if not 0 <= d < (1 << _DELAY_BITS) or not 1 <= p <= MAX_PULSE_US:
            raise ValueError("config outside what the strobe PIO program can time")
        words.append(d | ((p - 1) << _DELAY_BITS))
    return words


def cam_word(cfg):
    return strobe.exposure_us(cfg) - 1


# --- hardware glue (Pico only) ---------------------------------------------

_PIO0_CTRL_SET = 0x50200000 + 0x2000   # PIO0 CTRL, atomic bit-set alias
_SM_MASK = 0b11                        # SM0 (strobe) and SM1 (camera) of PIO0
_START = (_SM_MASK << 8) | _SM_MASK    # CLKDIV_RESTART + SM_ENABLE, as pio_enable_sm_mask_in_sync


class Hardware:
    def __init__(self):
        Pin = machine.Pin
        # Drive outputs low first so the MOSFET gate never floats high.
        self._pin_cam = Pin(16, Pin.OUT, value=0)
        self._pin_strobe = Pin(17, Pin.OUT, value=0)
        self._pin_cam3 = Pin(18, Pin.OUT, value=0)
        self._pin_club = Pin(19, Pin.IN, Pin.PULL_DOWN)
        self._pin_sound = Pin(15, Pin.IN, Pin.PULL_DOWN)
        self._led = Pin("LED", Pin.OUT, value=0)
        PIO = rp2.PIO
        self._strobe_prog = rp2.asm_pio(sideset_init=PIO.OUT_LOW, out_shiftdir=PIO.SHIFT_RIGHT,
                                        in_shiftdir=PIO.SHIFT_LEFT, fifo_join=PIO.JOIN_TX)(
            strobe_pio_program)
        self._cam_prog = rp2.asm_pio(sideset_init=PIO.OUT_LOW, out_shiftdir=PIO.SHIFT_RIGHT)(
            cam_pio_program)
        self._sm_strobe = rp2.StateMachine(0)
        self._sm_cam = rp2.StateMachine(1)
        self._ready = False
        self._cfg = None
        self._offs = []
        self._flash = []
        self._ret = [0, self._flash]
        self._edge = None
        self._irq_cb = self._on_irq

    def prime(self, cfg):
        """Stop both SMs, reload their programs and FIFOs for one shot of ``cfg``.

        Normal context only. Also re-registers the GP15 IRQ (if attached), in
        case MicroPython disabled the handler after an exception inside it.
        """
        self._ready = False
        words = strobe_words(cfg)
        if len(words) > 8:
            raise ValueError("more flash words than the TX FIFO holds")
        self._sm_strobe.init(self._strobe_prog, freq=PIO_FREQ, sideset_base=self._pin_strobe)
        self._sm_cam.init(self._cam_prog, freq=PIO_FREQ, sideset_base=self._pin_cam)
        for w in words:
            self._sm_strobe.put(w)
        self._sm_cam.put(cam_word(cfg))
        self._offs = strobe.schedule(cfg)
        self._flash = [0] * len(self._offs)
        self._ret = [0, self._flash]
        self._cfg = cfg
        if self._edge is not None:
            self._register_irq()
        self._ready = True

    def fire(self, cfg):
        """Start the primed SMs. Hard-IRQ safe: no allocation, ints stay below 2**30.

        Called from the GP15 hard IRQ and from the main loop (test_fire). The
        ready check and its clearing happen with IRQs disabled, so the two can
        never both claim one primed shot.
        """
        state = machine.disable_irq()
        ok = self._ready and cfg is self._cfg
        if ok:
            self._ready = False
        machine.enable_irq(state)
        if not ok:
            return None
        t = time.ticks_us()
        machine.mem32[_PIO0_CTRL_SET] = _START
        trig = time.ticks_add(t, CAM_LEAD_US)
        offs = self._offs
        fl = self._flash
        i = 0
        n = len(offs)
        while i < n:
            fl[i] = time.ticks_add(trig, offs[i])
            i += 1
        self._ret[0] = trig
        return self._ret

    def led(self, on):
        self._led.value(1 if on else 0)

    def attach(self, on_edge):
        self._edge = on_edge
        self._register_irq()

    def _register_irq(self):
        self._pin_sound.irq(handler=self._irq_cb, trigger=machine.Pin.IRQ_RISING, hard=True)

    def _on_irq(self, _pin):
        self._edge()

    def shutdown(self):
        """Leave every output low. The gate goes low FIRST: an SM stopped
        mid-pulse would otherwise hold GP17 high, and a second Ctrl-C between
        the steps must not leave it there."""
        micropython.kbd_intr(-1)        # no KeyboardInterrupt while we make safe
        try:
            Pin = machine.Pin
            Pin(17, Pin.OUT, value=0)   # strobe gate: back to plain GPIO, low
            Pin(16, Pin.OUT, value=0)   # camera trigger
            self._ready = False
            self._pin_sound.irq(handler=None)
            self._sm_strobe.active(0)
            self._sm_cam.active(0)
            self._led.value(0)
        finally:
            micropython.kbd_intr(3)     # Ctrl-C works again (mpremote needs it)


def _write(msg):
    sys.stdout.buffer.write(protocol.encode(msg))


def run():
    micropython.alloc_emergency_exception_buf(128)
    hw = Hardware()
    ctl = Controller(clock_us=time.ticks_us, fire=hw.fire, send=_write, prime=hw.prime,
                     deferred=True, diff_us=time.ticks_diff, led=hw.led)
    poller = select.poll()
    poller.register(sys.stdin, select.POLLIN)
    lines = LineBuffer()
    try:
        ctl.start()
        hw.attach(ctl.on_sound_edge)
        while True:
            try:
                n = 0
                while n < 64 and poller.poll(1):
                    for line in lines.feed(sys.stdin.buffer.read(1)):
                        msg = protocol.decode(line)
                        if msg is not None:
                            ctl.handle_command(msg)
                    n += 1
                ctl.poll()             # also sends the event of a shot fired by the IRQ
            except Exception as e:  # report, keep serving
                _write({"t": "err", "msg": "firmware error: %s" % (e,)})
    finally:  # KeyboardInterrupt (mpremote) or a fatal error: leave every output low
        hw.shutdown()


if HARDWARE:
    run()
