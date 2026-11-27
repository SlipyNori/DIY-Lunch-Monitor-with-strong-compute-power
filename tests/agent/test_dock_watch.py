import logging
from types import SimpleNamespace

from diylm.agent.dock_watch import BackendController, DockWatcher


class Rig:
    def __init__(self):
        self.ports = []  # list of device names currently enumerated
        self.probe_results = {}
        self.probed = []
        self.starts = 0
        self.stops = 0
        self.stop_raises = False
        self.t = 0.0
        self.w = DockWatcher(self.list_ports, self.probe, self.start, self.stop,
                             clock=lambda: self.t)

    def list_ports(self):
        return [SimpleNamespace(device=d, vid=0x2E8A) for d in self.ports] + [
            SimpleNamespace(device="COM1", vid=0x0403)]

    def probe(self, port):
        self.probed.append(port)
        return self.probe_results.get(port, True)

    def start(self):
        self.starts += 1

    def stop(self):
        self.stops += 1
        if self.stop_raises:
            raise RuntimeError("boom")

    def ticks(self, n):
        return [self.w.tick() for _ in range(n)]


def test_present_one_tick_no_start_two_ticks_one_start():
    r = Rig()
    r.ports = ["COM7"]
    assert r.w.tick() == "undocked"
    assert r.starts == 0
    assert r.w.tick() == "docked"
    assert r.starts == 1
    r.ticks(5)
    assert r.starts == 1


def test_absent_two_ticks_stops_once():
    r = Rig()
    r.ports = ["COM7"]
    r.ticks(2)
    r.ports = []
    assert r.w.tick() == "docked"
    assert r.stops == 0
    assert r.w.tick() == "undocked"
    assert r.stops == 1
    r.ticks(4)
    assert r.stops == 1


def test_flapping_does_nothing():
    r = Rig()
    for i in range(10):
        r.ports = ["COM7"] if i % 2 == 0 else []
        r.w.tick()
    assert (r.starts, r.stops) == (0, 0)


def test_flapping_while_docked_does_not_stop():
    r = Rig()
    r.ports = ["COM7"]
    r.ticks(2)
    for i in range(10):
        r.ports = [] if i % 2 == 0 else ["COM7"]
        r.w.tick()
    assert r.stops == 0


def test_non_diylm_pico_never_docked_and_probed_once():
    r = Rig()
    r.ports = ["COM9"]
    r.probe_results["COM9"] = False
    assert set(r.ticks(6)) == {"undocked"}
    assert r.starts == 0
    assert r.probed == ["COM9"]
    # reprobed after it disappears and reappears
    r.ports = []
    r.w.tick()
    r.ports = ["COM9"]
    r.w.tick()
    assert r.probed == ["COM9", "COM9"]


def test_probe_never_called_while_docked():
    r = Rig()
    r.ports = ["COM7"]
    r.ticks(2)
    n = len(r.probed)
    r.ticks(10)
    assert len(r.probed) == n
    # a second pico appearing while docked is not probed either
    r.ports = ["COM7", "COM8"]
    r.ticks(3)
    assert len(r.probed) == n


def test_paused_blocks_start_then_unpause_starts():
    r = Rig()
    r.w.paused = True
    r.ports = ["COM7"]
    assert set(r.ticks(5)) == {"undocked"}
    assert r.starts == 0
    r.w.paused = False
    assert r.w.tick() == "docked"
    assert r.starts == 1


def test_stop_raising_is_logged_and_redock_restarts(caplog):
    r = Rig()
    r.stop_raises = True
    r.ports = ["COM7"]
    r.ticks(2)
    r.ports = []
    with caplog.at_level(logging.ERROR):
        assert r.ticks(2)[-1] == "undocked"
    assert "boom" in caplog.text or "stop" in caplog.text
    r.ports = ["COM7"]
    r.ticks(2)
    assert r.starts == 2


def test_start_raising_stays_docked_without_retry():
    r = Rig()

    def bad():
        r.starts += 1
        raise RuntimeError("x")
    r.w = DockWatcher(r.list_ports, r.probe, bad, r.stop, clock=lambda: r.t)
    r.ports = ["COM7"]
    assert r.ticks(6)[-1] == "docked"
    assert r.starts == 1


def test_probe_raising_then_succeeding_docks_without_replug():
    r = Rig()
    r.ports = ["COM7"]
    calls = []

    def flaky(port):
        calls.append(port)
        if len(calls) < 3:
            raise OSError("busy")
        return True
    r.w._probe = flaky
    states = r.ticks(5)
    assert states[-1] == "docked"
    assert r.starts == 1
    assert len(calls) == 3  # retried each tick while raising, not after success


def test_false_then_true_after_5s_docks():
    r = Rig()
    r.ports = ["COM7"]
    r.probe_results["COM7"] = False
    r.ticks(3)
    assert r.starts == 0
    r.probe_results["COM7"] = True
    r.t = 4.9
    r.ticks(2)
    assert r.starts == 0
    r.t = 5.0
    assert r.ticks(2)[-1] == "docked"
    assert r.starts == 1


def test_foreign_pico_probed_at_most_once_per_5s():
    r = Rig()
    r.ports = ["COM9"]
    r.probe_results["COM9"] = False
    for i in range(30):  # 30 s at 1 tick/s
        r.t = float(i)
        r.w.tick()
    assert len(r.probed) == 6  # t=0,5,10,15,20,25


def test_flapping_diylm_port_reprobed_and_redocks():
    r = Rig()
    r.ports = ["COM7"]
    r.ticks(2)
    r.ports = []
    r.ticks(2)
    assert r.w.state == "undocked"
    n = len(r.probed)
    r.ports = ["COM7"]
    r.ticks(2)
    assert len(r.probed) == n + 1
    assert (r.starts, r.stops) == (2, 1)


# ---------------------------------------------------------------- controller

class FakeProc:
    def __init__(self, exits_on_interrupt=True):
        self.pid = 4242
        self.exits_on_interrupt = exits_on_interrupt
        self.returncode = None
        self.interrupted = False
        self.killed = False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def interrupt(self):
        self.interrupted = True
        if self.exits_on_interrupt:
            self.returncode = 0


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def make_ctl(healthy_after=0.0, exits=True):
    clock = Clock()
    proc = FakeProc(exits)
    log = []

    def popen(cmd, **kw):
        log.append(("popen", cmd, kw))
        return proc

    def http_get(url):
        return clock.t >= healthy_after

    ctl = BackendController(
        popen=popen, http_get=http_get,
        open_ui=lambda url: (log.append(("open", url)) or "ui"),
        close_ui=lambda h: log.append(("close", h)),
        interrupt=lambda p: p.interrupt(),
        sleep=clock.sleep, clock=clock.now,
        command=["py", "-m", "diylm.server"])
    return ctl, proc, clock, log


def test_start_waits_for_health_then_opens_ui():
    ctl, proc, clock, log = make_ctl(healthy_after=3.0)
    ctl.start()
    assert [e[0] for e in log] == ["popen", "open"]
    assert 3.0 <= clock.t < 4.0
    assert ctl.last_error is None


def test_start_health_timeout_stops_backend_and_sets_error():
    ctl, proc, clock, log = make_ctl(healthy_after=999)
    ctl.start()
    assert proc.interrupted
    assert "open" not in [e[0] for e in log]
    assert ctl.last_error
    assert 10.0 <= clock.t < 12.0


def test_start_detects_early_backend_exit():
    ctl, proc, clock, log = make_ctl(healthy_after=999)
    proc.returncode = 1
    ctl.start()
    assert ctl.last_error
    assert clock.t < 10.0


def test_stop_graceful_closes_ui_and_does_not_kill():
    ctl, proc, clock, log = make_ctl()
    ctl.start()
    ctl.stop()
    assert proc.interrupted and not proc.killed
    assert ("close", "ui") in log


def test_stop_kills_after_2_5s():
    # Final review F5: undock -> backend gone within 5 s. Detection takes at
    # most 2 polls of 0.5 s (+ one poll of phase), the kill comes 2.5 s later.
    ctl, proc, clock, log = make_ctl(exits=False)
    ctl.start()
    t0 = clock.t
    ctl.stop()
    assert proc.killed
    assert 2.5 <= clock.t - t0 < 3.0


def test_undock_to_kill_budget_under_5s():
    from diylm.agent import dock_watch
    detect = (2 + 1) * dock_watch.POLL_S  # debounce 2 polls, worst-case phase 1 poll
    assert dock_watch.POLL_S == 0.5 and dock_watch.STOP_TIMEOUT_S == 2.5
    assert detect + dock_watch.STOP_TIMEOUT_S < 5.0


def test_agent_poll_loop_uses_half_second_interval():
    from diylm.agent.__main__ import _poll

    waits, ticks = [], []

    class Evt:
        def wait(self, t):
            waits.append(t)
            return len(waits) > 3

    class W:
        def tick(self):
            ticks.append(1)

    _poll(W(), Evt())
    assert waits == [0.5] * 4 and len(ticks) == 3


def test_stop_without_start_is_noop():
    ctl, proc, clock, log = make_ctl()
    ctl.stop()
    assert log == []
