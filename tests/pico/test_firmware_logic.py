"""Hardware-free tests of the Pico firmware's Controller (firmware/pico/main.py)."""
import pytest

from .conftest import load_firmware

firmware = load_firmware()
Controller = firmware.Controller

from strobe import DEFAULTS, exposure_us, schedule  # noqa: E402  (top-level, as on the Pico)


def make():
    t = [0]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: (t[0], [t[0] + o for o in schedule(cfg)]),
                   send=sent.append)
    return c, t, sent


def test_hello_on_start():
    c, t, sent = make(); c.start()
    assert sent[0]["t"] == "hello" and sent[0]["app"] == "diylm" and sent[0]["proto"] == 1


def test_ping_answers_hello():
    c, t, sent = make(); c.start(); c.handle_command({"c": "ping"})
    assert sent[-1]["t"] == "hello"


def test_ignores_edges_when_disarmed():
    c, t, sent = make(); c.start(); c.on_sound_edge()
    assert not [m for m in sent if m["t"] == "shot"]


def test_lockout_drops_double_trigger():
    c, t, sent = make(); c.start(); c.handle_command({"c": "arm"})
    c.on_sound_edge(); t[0] += 1_000_000; c.on_sound_edge()      # 1.0 s < 1.5 s lockout
    t[0] += 600_000; c.on_sound_edge()                            # 1.6 s > lockout
    shots = [m for m in sent if m["t"] == "shot"]
    assert [s["id"] for s in shots] == [1, 2]


def test_bad_config_keeps_old():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "config", "pulse_us": 500})
    assert sent[-1]["t"] == "err" and c.cfg["pulse_us"] == 5


# --- beyond the brief -------------------------------------------------------

def shots(sent):
    return [m for m in sent if m["t"] == "shot"]


def test_hello_carries_firmware_version():
    c, t, sent = make(); c.start()
    assert sent[0] == {"t": "hello", "app": "diylm", "proto": 1, "fw": "0.1.0"}


def test_starts_disarmed_and_arm_disarm_reply():
    c, t, sent = make(); c.start()
    assert c.armed is False
    c.handle_command({"c": "arm"})
    assert sent[-1] == {"t": "armed"} and c.armed is True
    c.handle_command({"c": "disarm"})
    assert sent[-1] == {"t": "disarmed"} and c.armed is False
    c.on_sound_edge()
    assert not shots(sent)


def test_shot_event_contents():
    c, t, sent = make(); c.start(); c.handle_command({"c": "arm"})
    t[0] = 12_345
    c.on_sound_edge()
    cfg = dict(DEFAULTS)
    assert sent[-1] == {"t": "shot", "id": 1, "src": "sound", "trig_us": 12_345,
                        "flash_us": [12_345 + o for o in schedule(cfg)], "exp_us": exposure_us(cfg)}


def test_config_strips_command_key_and_replies_cfg():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "config", "pulse_us": 10, "flashes": 3})
    expected = dict(DEFAULTS, pulse_us=10, flashes=3)
    assert sent[-1] == {"t": "cfg", "cfg": expected}
    assert c.cfg == expected


def test_config_is_full_replacement_from_defaults():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "config", "pulse_us": 10})
    c.handle_command({"c": "config", "flashes": 2})
    assert c.cfg == dict(DEFAULTS, flashes=2)          # pulse_us back to the default 5


@pytest.mark.parametrize("bad", [{"bogus": 1}, {"flashes": "4"}, {"lockout_ms": 999},
                                 {"flashes": 8, "pulse_us": 50, "spacing_us": 199}])
def test_rejected_configs_send_err_and_keep_old(bad):
    c, t, sent = make(); c.start()
    c.handle_command({"c": "config", "pulse_us": 7})
    before = dict(c.cfg)
    c.handle_command(dict(bad, c="config"))
    assert sent[-1]["t"] == "err" and isinstance(sent[-1]["msg"], str)
    assert c.cfg == before


def test_shot_uses_new_config():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "config", "flashes": 2, "spacing_us": 1000})
    c.handle_command({"c": "arm"}); c.on_sound_edge()
    s = shots(sent)[-1]
    assert s["flash_us"] == [20, 1020]
    assert s["exp_us"] == 20 + 1000 + 5 + 50


def test_lockout_follows_configured_lockout_ms():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "config", "lockout_ms": 3000}); c.handle_command({"c": "arm"})
    c.on_sound_edge(); t[0] += 2_000_000; c.on_sound_edge()
    assert len(shots(sent)) == 1
    t[0] += 1_000_000; c.on_sound_edge()
    assert len(shots(sent)) == 2


def test_test_fire_works_when_disarmed():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "test_fire"})
    s = shots(sent)
    assert len(s) == 1 and s[0]["src"] == "test" and s[0]["id"] == 1
    assert c.armed is False


def test_test_fire_obeys_lockout_and_says_so():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "test_fire"})
    t[0] += 500_000
    c.handle_command({"c": "test_fire"})
    assert len(shots(sent)) == 1
    assert sent[-1]["t"] == "err" and "lockout" in sent[-1]["msg"]
    t[0] += 1_100_000
    c.on_test_fire()
    assert [s["id"] for s in shots(sent)] == [1, 2]


def test_test_fire_starts_lockout_for_sound_edges():
    c, t, sent = make(); c.start(); c.handle_command({"c": "arm"})
    c.on_test_fire(); t[0] += 100_000; c.on_sound_edge()
    assert [s["src"] for s in shots(sent)] == ["test"]


def test_unknown_or_missing_command_sends_err():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "self_destruct"})
    assert sent[-1]["t"] == "err" and "self_destruct" in sent[-1]["msg"]
    n = len(sent)
    c.handle_command({"x": 1})
    assert len(sent) == n + 1 and sent[-1]["t"] == "err"


def test_host_events_are_ignored_quietly():
    c, t, sent = make(); c.start(); n = len(sent)
    c.handle_command({"t": "hello"})           # an echo of our own event: not a command
    assert len(sent) == n


def test_fire_refusal_is_not_a_shot():
    t = [0]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: None, send=sent.append)
    c.start(); c.handle_command({"c": "arm"}); c.on_sound_edge()
    assert not shots(sent)


def test_deferred_mode_poll_sends_the_shot_without_schedule():
    # On the Pico the hard IRQ only fires; the main loop's poll() sends the event.
    t = [0]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: (t[0], [t[0] + o for o in schedule(cfg)]),
                   send=sent.append, deferred=True)
    c.start(); c.handle_command({"c": "arm"}); c.on_sound_edge()
    assert not shots(sent)
    t[0] += 1000; c.poll()
    assert [s["id"] for s in shots(sent)] == [1]
    c.poll()
    assert len(shots(sent)) == 1                 # sent exactly once


def test_deferred_mode_test_fire_replies_at_once():
    t = [0]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: (t[0], [t[0] + o for o in schedule(cfg)]),
                   send=sent.append, deferred=True)
    c.start(); c.handle_command({"c": "test_fire"})
    assert sent[-1]["t"] == "shot" and sent[-1]["src"] == "test"


class FakeHw:
    """Primed/unprimed like the Pico glue: fire works once per prime."""

    def __init__(self, t):
        self.t, self.ready, self.primes, self.fires = t, False, 0, 0

    def prime(self, cfg):
        self.primes += 1
        self.ready = True

    def fire(self, cfg):
        if not self.ready:
            return None
        self.ready = False
        self.fires += 1
        return self.t[0], [self.t[0] + o for o in schedule(cfg)]


def test_irq_during_poll_clock_read_keeps_lockout_and_does_not_reprime():
    # Regression (review r1 #1): the IRQ lands between poll()'s clock read and its
    # read of _last. The new shot must keep its lockout and the running state
    # machines must not be re-primed under it.
    t = [1_000_000]; sent = []; inject = [False]
    hw = FakeHw(t)

    def clock():
        now = t[0]
        if inject[0]:
            inject[0] = False
            t[0] += 5                               # the IRQ comes a few us later
            c.on_sound_edge()
        return now

    c = Controller(clock_us=clock, fire=hw.fire, send=sent.append, prime=hw.prime, deferred=True)
    c.start(); c.handle_command({"c": "arm"})
    assert hw.primes == 1 and hw.ready
    inject[0] = True
    c.poll()
    assert hw.fires == 1
    assert c._last == 1_000_005                    # lockout survives
    assert hw.primes == 1 and not hw.ready         # not re-primed mid-train
    c.poll()
    assert [s["id"] for s in shots(sent)] == [1]
    t[0] += 1_000_000; c.on_sound_edge(); c.poll()
    assert hw.fires == 1 and hw.primes == 1        # still in lockout
    t[0] += 600_000; c.poll()
    assert hw.primes == 2


def test_irq_during_test_fire_clock_read_is_not_a_double_shot():
    t = [0]; sent = []; inject = [False]
    hw = FakeHw(t)

    def clock():
        now = t[0]
        if inject[0]:
            inject[0] = False
            t[0] += 5
            c.on_sound_edge()
        return now

    c = Controller(clock_us=clock, fire=hw.fire, send=sent.append, prime=hw.prime, deferred=True)
    c.start(); c.handle_command({"c": "arm"})
    inject[0] = True
    c.handle_command({"c": "test_fire"})
    assert hw.fires == 1 and sent[-1] == {"t": "err", "msg": "test_fire ignored: in lockout"}
    c.poll()
    assert [s["src"] for s in shots(sent)] == ["sound"]


def test_prime_hook_runs_on_start_config_and_after_lockout_only():
    t = [0]; sent = []; primed = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: (t[0], [t[0] + o for o in schedule(cfg)]),
                   send=sent.append, prime=lambda cfg: primed.append(dict(cfg)))
    c.start()
    assert primed == [DEFAULTS]
    c.handle_command({"c": "config", "flashes": 2})
    assert primed[-1]["flashes"] == 2 and len(primed) == 2
    c.handle_command({"c": "arm"}); c.on_sound_edge()
    c.poll()
    assert len(primed) == 2                     # still in lockout: hardware stays unloaded
    c.handle_command({"c": "config", "flashes": 3})
    assert len(primed) == 2                     # config during lockout waits too
    t[0] += 1_500_000; c.poll()
    assert len(primed) == 3 and primed[-1]["flashes"] == 3


def test_led_hook_tracks_armed_state():
    t = [0]; leds = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: None, send=lambda m: None, led=leds.append)
    c.start(); c.handle_command({"c": "arm"}); c.handle_command({"c": "disarm"})
    assert leds == [False, True, False]


TICKS = 1 << 30


def ticks_diff(a, b):
    return ((a - b + TICKS // 2) % TICKS) - TICKS // 2


def test_ticks_wrap_flash_times_stay_monotonic():
    t = [TICKS - 100]; sent = []
    c = Controller(clock_us=lambda: t[0],
                   fire=lambda cfg: (t[0], [(t[0] + o) % TICKS for o in schedule(cfg)]),
                   send=sent.append, diff_us=ticks_diff)
    c.start(); c.on_test_fire()
    s = shots(sent)[0]
    assert s["trig_us"] == TICKS - 100
    assert s["flash_us"] == [TICKS - 100 + o for o in schedule(DEFAULTS)]


def test_ticks_wrap_lockout_expires_across_wrap():
    t = [TICKS - 500_000]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: (t[0], [t[0] + o for o in schedule(cfg)]),
                   send=sent.append, diff_us=ticks_diff)
    c.start(); c.handle_command({"c": "arm"}); c.on_sound_edge()
    t[0] = (t[0] + 1_000_000) % TICKS; c.on_sound_edge()       # 1.0 s later, past the wrap: locked
    t[0] = (t[0] + 600_000) % TICKS; c.on_sound_edge()         # 1.6 s: free
    assert [s["id"] for s in shots(sent)] == [1, 2]


def test_stale_lockout_does_not_alias_after_long_idle():
    # ticks_diff only spans +-2**29 us; poll() must forget the last shot so that a
    # wrap of the tick counter cannot recreate a phantom lockout window.
    t = [0]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: (t[0], [t[0] + o for o in schedule(cfg)]),
                   send=sent.append, diff_us=ticks_diff)
    c.start(); c.handle_command({"c": "arm"}); c.on_sound_edge()
    t[0] = 2_000_000; c.poll()                                  # main loop runs regularly
    t[0] = (TICKS + 100_000) % TICKS; c.on_sound_edge()        # exactly one wrap later
    assert len(shots(sent)) == 2


def test_huge_lockout_is_clamped_to_tick_range():
    c, t, sent = make(); c.start()
    c.handle_command({"c": "config", "lockout_ms": 10_000_000})
    assert c.cfg["lockout_ms"] == 10_000_000
    assert c.lockout_us <= (1 << 29)


# --- pure helpers used by the hardware glue ---------------------------------

def test_line_buffer_splits_and_drops_overlong_lines():
    buf = firmware.LineBuffer(max_len=8)
    assert buf.feed(b'{"c":') == []
    assert buf.feed(b'"x"}\nshort\n') == [b"short"]                # 9-byte line dropped
    buf = firmware.LineBuffer(max_len=16)
    assert buf.feed(b'{"c":"ping"}\r\n{"c":') == [b'{"c":"ping"}\r']
    assert buf.feed(b'"arm"}\n') == [b'{"c":"arm"}']
    assert buf.feed(b"x" * 40 + b"\n" + b"ok\n") == [b"ok"]       # overlong line dropped whole


def test_strobe_words_encode_schedule():
    cfg = dict(DEFAULTS)
    words = firmware.strobe_words(cfg)
    assert len(words) == 4
    assert [w & 0x1FFF for w in words] == [20, 600 - 5 - 4, 591, 591]
    assert {w >> 13 for w in words} == {4}
    assert firmware.cam_word(cfg) == exposure_us(cfg) - 1


def test_hardware_not_touched_on_cpython():
    assert firmware.HARDWARE is False


# --- host-liveness watchdog (final review F1) -------------------------------

def test_host_timeout_constant():
    assert firmware.HOST_TIMEOUT_MS == 3000


def test_armed_stays_armed_inside_host_timeout():
    c, t, sent = make(); c.start(); c.handle_command({"c": "arm"})
    t[0] += 2_900_000; c.poll()
    assert c.armed is True
    assert sent[-1] == {"t": "armed"}


def test_armed_auto_disarms_after_host_silence():
    leds = []
    t = [0]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: (t[0], [t[0] + o for o in schedule(cfg)]),
                   send=sent.append, led=leds.append)
    c.start(); c.handle_command({"c": "arm"})
    t[0] += 3_000_000; c.poll()
    assert c.armed is False and leds[-1] is False
    assert sent[-1] == {"t": "disarmed", "reason": "host timeout"}
    c.on_sound_edge()
    assert not shots(sent)
    t[0] += 10_000_000; c.poll()
    assert sent[-1] == {"t": "disarmed", "reason": "host timeout"}   # sent once only
    assert len([m for m in sent if m["t"] == "disarmed"]) == 1


@pytest.mark.parametrize("cmd", [{"c": "ping"}, {"c": "config"}, {"c": "test_fire"},
                                 {"c": "arm"}])
def test_any_host_command_resets_host_timer(cmd):
    c, t, sent = make(); c.start(); c.handle_command({"c": "arm"})
    t[0] += 2_000_000; c.handle_command(dict(cmd)); c.poll()
    t[0] += 2_000_000; c.poll()                       # 4 s since arm, 2 s since cmd
    assert c.armed is True
    t[0] += 1_000_000; c.poll()                       # 3 s since cmd
    assert c.armed is False and sent[-1]["reason"] == "host timeout"


def test_disarm_command_counts_as_host_contact():
    c, t, sent = make(); c.start(); c.handle_command({"c": "arm"})
    t[0] += 2_000_000; c.handle_command({"c": "disarm"}); c.handle_command({"c": "arm"})
    t[0] += 2_900_000; c.poll()
    assert c.armed is True


def test_unknown_command_does_not_reset_host_timer():
    c, t, sent = make(); c.start(); c.handle_command({"c": "arm"})
    t[0] += 2_000_000; c.handle_command({"c": "bogus"})
    t[0] += 1_000_000; c.poll()
    assert c.armed is False


def test_disarmed_pico_sends_nothing_on_host_silence():
    c, t, sent = make(); c.start(); n = len(sent)
    t[0] += 60_000_000; c.poll()
    assert len(sent) == n and c.armed is False


def test_host_timeout_is_wrap_safe():
    t = [TICKS - 1_000_000]; sent = []
    c = Controller(clock_us=lambda: t[0], fire=lambda cfg: None, send=sent.append,
                   diff_us=ticks_diff)
    c.start(); c.handle_command({"c": "arm"})
    t[0] = (t[0] + 2_900_000) % TICKS; c.poll()      # past the wrap, 2.9 s
    assert c.armed is True
    t[0] = (t[0] + 100_000) % TICKS; c.poll()
    assert c.armed is False
