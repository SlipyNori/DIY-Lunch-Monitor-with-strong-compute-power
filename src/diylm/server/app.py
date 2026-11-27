"""Slim Socket.IO server for the OpenFlight UI, with mock and hardware modes.

Speaks the subset of OpenFlight's event protocol the UI needs. In hardware
mode a supervisor thread keeps the Pico link and cameras alive: it retries
``find_pico`` while undocked and tears everything down when the Pico goes away.
Phase 1 real captures produce no shot numbers, only ``shot_processing``.
"""
import logging
import random
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from flask import Flask, Response, jsonify, send_from_directory
from flask_socketio import SocketIO, emit

from diylm.camera.base import TriggerUnsupported
from diylm.capture import CaptureResult, ShotCapture
from diylm.openflight.launch_monitor import ClubType
from diylm.pico import strobe
from diylm.pico.link import PicoDisconnected, PicoLink, find_pico
from diylm.session import SessionState
from diylm.shots import make_mock_shot

log = logging.getLogger(__name__)

RETRY_S = 2.0  # find_pico retry interval while no link
POLL_S = 0.5  # link health check + Pico ping interval while connected
# The firmware disarms itself after 3 s (HOST_TIMEOUT_MS in firmware/pico/main.py)
# without a host command; the supervisor pings every POLL_S to keep it armed.
UI_MISSING = "UI not built: run npm run build in ui/"
JOIN_S = 1.0  # shutdown: wait for the supervisor while the Pico is connected
LOST_JOIN_S = 0.2  # ...and once the Pico is already gone (undock: exit fast)


def opencv_camera_factory(specs: Iterable[tuple],
                          trigger_method: str = "none") -> Callable[[], list]:
    """Factory building one ``OpenCvCamera(name, index, trigger_method=...)``
    per (name, index)."""
    specs = list(specs)

    def factory() -> list:
        from diylm.camera.opencv_source import OpenCvCamera

        return [OpenCvCamera(name, index, trigger_method=trigger_method)
                for name, index in specs]

    return factory


default_camera_factory = opencv_camera_factory([("cam1", 0)])


class _Conn:
    """One docking: the Pico link plus the cameras/capture opened for it."""

    def __init__(self):
        self.link = None
        self.capture: Optional[ShotCapture] = None
        self.cameras = "none"
        self.lost = False


class Runtime:
    """Owns the hardware lifecycle. ``shutdown()`` is idempotent."""

    def __init__(self, *, mock: bool, socketio: SocketIO, capture_dir: Path,
                 pico_finder: Callable[[], Optional[str]], camera_factory: Callable[[], list],
                 link_factory: Callable, retry_s: float = RETRY_S, poll_s: float = POLL_S):
        self.mock = mock
        self._socketio = socketio
        self._capture_dir = Path(capture_dir)
        self._pico_finder = pico_finder
        self._camera_factory = camera_factory
        self._link_factory = link_factory
        self._retry_s = retry_s
        self._poll_s = min(poll_s, retry_s)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._conn: Optional[_Conn] = None
        self._thread: Optional[threading.Thread] = None
        self._shut = False

    # ----- lifecycle -----

    def start(self) -> None:
        """Start the Pico supervisor (hardware mode only)."""
        if self.mock or self._thread is not None or self._stop.is_set():
            return
        self._thread = threading.Thread(target=self._run, name="pico-supervisor", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        """Stop retrying, disarm the Pico, release cameras and the link.

        On undock the agent allows the server 2.5 s to exit. When the Pico is
        already gone (no connection, or it is lost) there is nothing to disarm,
        so shutdown neither sends the disarm nor waits out slow joins (a
        camera or serial close blocked on a vanished device): the release runs
        on a daemon thread and process exit finishes it.
        """
        with self._lock:
            if self._shut:
                return
            self._shut = True
            self._stop.set()
        self._wake.set()
        lost = self._is_lost(self._conn)
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=LOST_JOIN_S if lost else JOIN_S)
            if t.is_alive():
                log.warning("Pico supervisor still busy; it closes what it opens on exit")
        with self._lock:
            conn, self._conn = self._conn, None
        if conn is None:
            return
        if self._is_lost(conn):
            log.info("Pico already gone: skipping disarm, releasing in the background")
            rel = threading.Thread(target=self._close_conn, args=(conn,),
                                   name="pico-release", daemon=True)
            rel.start()
            rel.join(timeout=LOST_JOIN_S)
        else:
            self._close_conn(conn, disarm=True)

    @staticmethod
    def _is_lost(conn: Optional[_Conn]) -> bool:
        return conn is None or conn.lost or not conn.link.connected

    def health(self) -> dict:
        out = {"ok": True, "mode": "mock" if self.mock else "hardware", "pico": False}
        conn = self._conn
        if conn is not None:
            out["pico"] = bool(conn.link.connected) and not conn.lost
            out["cameras"] = conn.cameras
        return out

    # ----- supervisor -----

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                conn = self._conn
                if conn is not None and (conn.lost or not conn.link.connected):
                    log.warning("Pico disconnected; releasing cameras, will retry")
                    self._drop()
                    conn = None
                if conn is None:
                    self._connect()
                else:
                    self._ping(conn)
            except Exception:  # noqa: BLE001 - the supervisor must keep running
                log.exception("Pico supervisor error")
            self._wake.wait(self._poll_s if self._conn is not None else self._retry_s)

    def _connect(self) -> None:
        port = self._pico_finder()
        if not port:
            return
        conn = _Conn()
        conn.link = self._link_factory(port, lambda evt: self._on_pico_event(conn, evt))
        try:
            conn.link.start()
        except Exception:  # noqa: BLE001
            log.warning("could not open Pico on %s", port, exc_info=True)
            self._close_conn(conn)
            return
        try:
            cams = self._open_cameras()
            conn.capture = ShotCapture(cams, self._capture_dir, self._on_capture_result,
                                       self._on_capture_status)
            conn.link.send({"c": "config", **strobe.DEFAULTS})
            conn.cameras = self._arm_capture(conn.capture, cams)
            if conn.cameras == "ok":
                conn.link.send({"c": "arm"})
            else:  # no strobe flashes without a capture to receive them
                self._send_disarm(conn.link)
        except PicoDisconnected:
            log.warning("Pico on %s went away while arming; will retry", port)
            self._close_conn(conn)
            return
        except Exception:
            self._close_conn(conn)  # never leak an open port or camera
            raise
        with self._lock:
            published = not self._stop.is_set()
            if published:
                self._conn = conn
        if not published:  # shutdown raced us: release what we opened
            self._close_conn(conn, disarm=True)
            return
        log.info("Pico connected on %s; cameras: %s", port, conn.cameras)

    def _ping(self, conn: _Conn) -> None:
        """Keep the firmware's host watchdog fed; a failed send marks the link
        lost, which the next pass handles."""
        try:
            conn.link.send({"c": "ping"})
        except PicoDisconnected:
            log.debug("ping failed: Pico link lost")
            self._wake.set()

    def _open_cameras(self) -> list:
        try:
            cams = list(self._camera_factory())
        except Exception:  # noqa: BLE001
            log.exception("camera factory failed")
            return []
        opened = []
        for cam in cams:
            try:
                cam.open()
                opened.append(cam)
            except Exception as exc:  # noqa: BLE001
                log.warning("camera %s unavailable: %s", getattr(cam, "name", "?"), exc)
                try:
                    cam.close()
                except Exception:  # noqa: BLE001
                    log.debug("close after failed open", exc_info=True)
        return opened

    @staticmethod
    def _arm_capture(capture: ShotCapture, cams: list) -> str:
        if not cams:
            log.warning("no camera available; the Pico stays disarmed")
            return "none"
        try:
            capture.arm(strobe.DEFAULTS)
            return "ok"
        except TriggerUnsupported as exc:
            log.warning(
                "Cameras cannot be hardware-triggered yet (%s). The Pico stays connected "
                "but disarmed until the camera trigger check passes.", exc)
            capture.disarm()  # don't leave some cameras half-armed
            return "trigger-unsupported"
        except Exception:  # noqa: BLE001
            log.exception("arming cameras failed; releasing them, the Pico stays disarmed")
            capture.close()
            return "none"

    def _drop(self) -> None:
        with self._lock:
            conn, self._conn = self._conn, None
        if conn is not None:
            self._close_conn(conn)

    @staticmethod
    def _send_disarm(link) -> None:
        """Best effort: a dead link is caught by the supervisor's next check."""
        try:
            link.send({"c": "disarm"})
        except Exception:  # noqa: BLE001
            log.warning("could not send disarm to the Pico", exc_info=True)

    @classmethod
    def _close_conn(cls, conn: _Conn, disarm: bool = False) -> None:
        if disarm and conn.link.connected:
            cls._send_disarm(conn.link)
        if conn.capture is not None:
            try:
                conn.capture.close()
            except Exception:  # noqa: BLE001
                log.exception("closing capture failed")
        try:
            conn.link.close()
        except Exception:  # noqa: BLE001
            log.exception("closing Pico link failed")

    # ----- callbacks (Pico reader thread) -----

    def _on_pico_event(self, conn: _Conn, evt: dict) -> None:
        kind = evt.get("t") if isinstance(evt, dict) else None
        if kind == "disconnected":
            conn.lost = True
            self._wake.set()
        elif kind == "hello":  # reply to the supervisor's ping
            log.debug("Pico hello: %r", evt)
            return
        elif kind == "err":
            log.warning("Pico error: %s", evt.get("msg"))
            return
        elif kind == "disarmed" and evt.get("reason"):
            log.warning("Pico disarmed itself: %s", evt.get("reason"))
        capture = conn.capture
        if capture is not None:
            capture.handle_event(evt)
        else:
            log.debug("Pico event before capture ready: %r", evt)

    def _on_capture_status(self, state: str, detail: Optional[str] = None) -> None:
        payload = {"state": state}
        if detail:
            payload["detail"] = detail
        self._socketio.emit("shot_processing", payload)

    @staticmethod
    def _on_capture_result(result: CaptureResult) -> None:
        log.info("capture %d saved to %s (missing cameras: %s)", result.shot_id,
                 result.saved_dir, ", ".join(result.missing) or "none")


def create_app(*, mock: bool, ui_dir: Path, capture_dir: Path,
               pico_finder: Callable[[], Optional[str]] = find_pico,
               camera_factory: Callable[[], list] = default_camera_factory,
               link_factory: Callable = PicoLink,
               rng: Optional[random.Random] = None,
               retry_s: float = RETRY_S,
               poll_s: float = POLL_S) -> tuple:
    """Build ``(app, socketio, runtime)``. Hardware is only touched by the
    supervisor thread, which starts here in hardware mode."""
    ui_dir = Path(ui_dir).resolve()
    rng = rng or random.Random()
    app = Flask(__name__, static_folder=None)
    socketio = SocketIO(app, async_mode="threading")
    session = SessionState(mode="mock" if mock else "hardware")
    runtime = Runtime(mock=mock, socketio=socketio, capture_dir=capture_dir,
                      pico_finder=pico_finder, camera_factory=camera_factory,
                      link_factory=link_factory, retry_s=retry_s, poll_s=poll_s)
    profile = {"id": "default", "name": "Player",
               "created_at": datetime.now().isoformat(timespec="seconds"), "settings": {}}

    # ----- HTTP -----

    def index():
        if not (ui_dir / "index.html").is_file():
            return Response(UI_MISSING, status=503, mimetype="text/plain")
        return send_from_directory(ui_dir, "index.html")

    app.add_url_rule("/", "index", index)
    app.add_url_rule("/display", "display", index)

    @app.get("/healthz")
    def healthz():
        return jsonify(runtime.health())

    @app.get("/<path:path>")
    def static_file(path):
        return send_from_directory(ui_dir, path)

    # ----- Socket.IO -----

    def session_state() -> dict:
        return {"stats": session.stats(), "shots": session.shots(),
                "club": ClubType.DRIVER.value, "mock_mode": mock, "debug_mode": False}

    @socketio.on("get_session")
    def on_get_session(*_):
        emit("session_state", session_state())

    @socketio.on("get_profiles")
    def on_get_profiles(*_):
        emit("profiles", {"profiles": [dict(profile)], "active_profile_id": "default"})

    @socketio.on("clear_session")
    def on_clear_session(*_):
        session.clear()
        socketio.emit("session_cleared", {"profile_id": "default", "shots": session.shots()})

    @socketio.on("simulate_shot")
    def on_simulate_shot(*_):
        if not mock:
            log.info("simulate_shot ignored: not in mock mode")
            return
        shot = session.add_shot(make_mock_shot(rng))
        socketio.emit("shot", {"shot": shot, "stats": session.stats()})

    def no_reply(name):
        def handler(*_):
            log.debug("%s: not supported, no reply", name)
        return handler

    for name in ("get_trigger_status", "get_radar_config", "get_camera_capture_settings"):
        socketio.on_event(name, no_reply(name))

    runtime.start()
    return app, socketio, runtime
