"""Dock detection and backend lifecycle.

Windows-only calls (CTRL_BREAK_EVENT, Edge launch) live here, in the agent.

Key rule: the running backend holds the Pico's serial port open and a second
open fails on Windows, so we never probe while docked. While docked, presence
is just "the docked port is still enumerated"; probing happens only while
undocked, once per port appearance.
"""
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from typing import Callable, Optional

from diylm.pico.link import candidate_ports

log = logging.getLogger(__name__)

UI_URL = "http://localhost:8080"
HEALTH_URL = UI_URL + "/healthz"
HEALTH_TIMEOUT_S = 10.0
# Undock -> backend gone within 5 s: the agent polls every POLL_S, an undock
# is confirmed after 2 polls (DockWatcher debounce), then the backend gets
# STOP_TIMEOUT_S to exit before it is killed: (2 + 1) * 0.5 + 2.5 = 4 s.
POLL_S = 0.5
STOP_TIMEOUT_S = 2.5
REPROBE_S = 5.0  # re-probe a port that answered "not ours" (may still be booting)


class DockWatcher:
    def __init__(self, list_ports: Callable, probe: Callable[[str], bool],
                 start: Callable[[], None], stop: Callable[[], None],
                 debounce_polls: int = 2, clock: Callable[[], float] = time.monotonic,
                 reprobe_s: float = REPROBE_S):
        self._list_ports = list_ports
        self._probe = probe
        self._start = start
        self._stop = stop
        self._debounce = debounce_polls
        self._clock = clock
        self._reprobe_s = reprobe_s
        self.paused = False
        self._state = "undocked"
        self._present = 0
        self._absent = 0
        self._probed: dict[str, tuple[bool, float]] = {}  # device -> (is ours, when)
        self._docked_port: Optional[str] = None

    @property
    def state(self) -> str:
        return self._state

    def tick(self) -> str:
        try:
            ports = candidate_ports(self._list_ports())
        except Exception:  # noqa: BLE001
            log.exception("port enumeration failed")
            return self._state
        if self._state == "docked":
            self._tick_docked(ports)
        else:
            self._tick_undocked(ports)
        return self._state

    def _tick_docked(self, ports: list) -> None:
        # No probing here: the backend owns the serial port.
        if self._docked_port in ports:
            self._absent = 0
            return
        self._absent += 1
        if self._absent < self._debounce:
            return
        try:
            self._stop()
        except Exception:  # noqa: BLE001
            log.exception("stop failed")
        self._state = "undocked"
        self._docked_port = None
        self._absent = 0
        self._present = 0
        self._probed.clear()

    def _tick_undocked(self, ports: list) -> None:
        for gone in [p for p in self._probed if p not in ports]:
            del self._probed[gone]
        found = None
        now = self._clock()
        for p in ports:
            cached = self._probed.get(p)
            if cached is None or (not cached[0] and now - cached[1] >= self._reprobe_s):
                try:
                    self._probed[p] = (bool(self._probe(p)), now)
                except Exception:  # noqa: BLE001
                    # Transient (booting/busy): don't cache, retry next tick.
                    log.exception("probe failed for %s", p)
                    continue
            if self._probed[p][0] and found is None:
                found = p
        if found is None:
            self._present = 0
            return
        self._present += 1
        if self._present < self._debounce or self.paused:
            return
        self._state = "docked"
        self._docked_port = found
        self._absent = 0
        try:
            self._start()
        except Exception:  # noqa: BLE001
            log.exception("start failed; staying docked until undock")


# ------------------------------------------------------------ real plumbing

def _http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=1.0) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def _interrupt(proc) -> None:
    if sys.platform == "win32":
        os.kill(proc.pid, signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
    else:
        proc.terminate()


def find_edge() -> Optional[str]:
    exe = shutil.which("msedge")
    if exe:
        return exe
    base = os.environ.get("ProgramFiles(x86)")
    if base:
        path = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
        if os.path.exists(path):
            return path
    return None


def open_ui(url: str):
    """Open the UI; returns the Edge Popen (closable) or None."""
    edge = find_edge() if sys.platform == "win32" else None
    if edge:
        profile = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                               "diylm", "edge-profile")
        return subprocess.Popen([edge, f"--app={url}", "--start-fullscreen",
                                 f"--user-data-dir={profile}"])
    log.warning("Edge not used; opening default browser, window will not auto-close")
    webbrowser.open(url)
    return None


def close_ui(handle) -> None:
    if handle is None:
        return
    try:
        handle.terminate()
    except Exception:  # noqa: BLE001
        log.exception("closing UI window failed")


class BackendController:
    def __init__(self, popen=subprocess.Popen, http_get=_http_ok, open_ui=open_ui,
                 close_ui=close_ui, interrupt=_interrupt, sleep=time.sleep,
                 clock=time.monotonic, command=None, url: str = UI_URL):
        self._popen = popen
        self._http_get = http_get
        self._open_ui = open_ui
        self._close_ui = close_ui
        self._interrupt = interrupt
        self._sleep = sleep
        self._clock = clock
        self._command = command or [sys.executable, "-m", "diylm.server"]
        self._url = url
        self._proc = None
        self._ui = None
        self.last_error: Optional[str] = None

    def start(self) -> None:
        self.last_error = None
        kw = {}
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        self._proc = self._popen(self._command, **kw)
        deadline = self._clock() + HEALTH_TIMEOUT_S
        while True:
            if self._proc.poll() is not None:
                self.last_error = f"backend exited early (code {self._proc.poll()})"
                break
            if self._http_get(self._url + "/healthz"):
                self._ui = self._open_ui(self._url)
                return
            if self._clock() >= deadline:
                self.last_error = f"backend not healthy after {HEALTH_TIMEOUT_S:.0f}s"
                break
            self._sleep(0.25)
        log.error(self.last_error)
        self._stop_proc()

    def stop(self) -> None:
        if self._ui is not None or self._proc is not None:
            if self._ui is not None:
                self._close_ui(self._ui)
                self._ui = None
        self._stop_proc()

    def _stop_proc(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        try:
            self._interrupt(proc)
        except Exception:  # noqa: BLE001
            log.exception("interrupt failed")
        deadline = self._clock() + STOP_TIMEOUT_S
        while proc.poll() is None and self._clock() < deadline:
            self._sleep(0.1)
        if proc.poll() is None:
            log.warning("backend did not exit in %.1fs; killing", STOP_TIMEOUT_S)
            proc.kill()
