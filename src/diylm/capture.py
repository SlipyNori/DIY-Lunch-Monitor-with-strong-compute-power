"""Shot capture coordinator: Pico ``shot`` events -> grab frames -> save to disk."""
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import cv2

from diylm.camera.base import CameraDisconnected, CameraSource, Frame
from diylm.pico import strobe

log = logging.getLogger(__name__)

_STALE_S = 0.1
# The host-side lockout is the Pico's lockout_ms minus this margin, so jitter
# in event delivery never drops a shot the Pico itself accepted.
LOCKOUT_MARGIN_S = 0.2


@dataclass
class CaptureResult:
    shot_id: int
    trig_us: int
    flash_us: list
    frames: dict
    missing: list
    saved_dir: Path


class ShotCapture:
    def __init__(
        self,
        cameras: list,
        out_dir: Path,
        on_result: Callable[[CaptureResult], None],
        on_status: Callable[[str, Optional[str]], None],
        frame_timeout_s: float = 0.25,
        *,
        session_id: Optional[str] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        # NOTE: ``clock`` must share a timebase with Frame.host_time (real
        # cameras use time.monotonic); frames are filtered against it.
        self._cameras = list(cameras)
        self._out_dir = Path(out_dir)
        self._on_result = on_result
        self._on_status = on_status
        self._lockout_s = 0.0  # set by arm() from cfg["lockout_ms"]
        self._frame_timeout_s = frame_timeout_s
        self._session = session_id or time.strftime("%Y%m%d-%H%M%S")
        self._clock = clock
        self._lock = threading.Lock()
        self._armed = False
        self._gen = 0
        self._cfg: Optional[dict] = None
        self._last_shot: Optional[float] = None

    def arm(self, cfg: dict) -> None:
        cfg = strobe.validate(cfg)
        exp = strobe.exposure_us(cfg)
        with self._lock:
            self._cfg = dict(cfg)
            self._lockout_s = max(0.0, cfg["lockout_ms"] / 1000.0 - LOCKOUT_MARGIN_S)
            for cam in self._cameras:
                cam.set_triggered(True)
                cam.set_exposure_us(exp)
                cam.flush()
            self._armed = True
            self._last_shot = None

    def disarm(self) -> None:
        with self._lock:
            self._armed = False
            self._gen += 1
            for cam in self._cameras:
                try:
                    cam.set_triggered(False)
                except Exception:
                    log.exception("set_triggered(False) failed on %s", cam.name)

    def close(self) -> None:
        with self._lock:
            self._armed = False
            self._gen += 1
            self._close_cameras()

    def _close_cameras(self) -> None:
        for cam in self._cameras:
            try:
                cam.close()
            except Exception:
                log.exception("close failed on %s", getattr(cam, "name", "?"))

    def _status(self, state: str, detail: Optional[str] = None) -> None:
        try:
            self._on_status(state, detail)
        except Exception:
            log.exception("on_status callback raised")

    def _disconnected(self) -> None:
        self.close()
        self._status("failed", "device disconnected")

    def handle_event(self, evt: dict) -> None:
        try:
            kind = evt.get("t") if isinstance(evt, dict) else None
            if kind == "disconnected":
                self._disconnected()
            elif kind == "shot":
                self._on_shot(evt)
            else:
                log.debug("ignoring event %r", kind)
        except Exception:
            log.exception("capture failed unexpectedly")
            self._status("failed", "internal error")

    def _grab(self, cam: CameraSource, t_rx: float) -> Optional[Frame]:
        """Newest-enough frame: discard frames older than t_rx - 0.1 s."""
        deadline = t_rx + self._frame_timeout_s
        while True:
            fr = cam.grab(max(deadline - self._clock(), 0.0))
            if fr is None or fr.host_time >= t_rx - _STALE_S:
                return fr
            log.info("discarding stale frame from %s", cam.name)

    def _grab_all(self, cams, t_rx):
        """Return [(cam, frame_or_None, exc_or_None)], grabbing concurrently."""
        out = []
        with ThreadPoolExecutor(max_workers=len(cams)) as pool:
            futures = [(c, pool.submit(self._grab, c, t_rx)) for c in cams]
            for c, f in futures:
                try:
                    out.append((c, f.result(), None))
                except Exception as exc:
                    out.append((c, None, exc))
        return out

    @staticmethod
    def _valid(evt: dict) -> bool:
        def isint(v):
            return isinstance(v, int) and not isinstance(v, bool)

        fl = evt.get("flash_us")
        return (
            isint(evt.get("id"))
            and isint(evt.get("trig_us"))
            and isint(evt.get("exp_us"))
            and isinstance(fl, list)
            and all(isint(x) for x in fl)
        )

    def _on_shot(self, evt: dict) -> None:
        if not self._valid(evt):
            log.warning("malformed shot event ignored: %r", evt)
            return
        with self._lock:
            if not self._armed:
                log.info("shot ignored: not armed")
                return
            now = self._clock()
            if self._last_shot is not None and now - self._last_shot < self._lockout_s:
                log.info("shot ignored: inside lockout")
                return
            self._last_shot = now
            gen = self._gen
            cfg = self._cfg
            cams = list(self._cameras)

        t_rx = self._clock()
        self._status("capturing", None)
        frames: dict = {}
        missing: list = []
        results = self._grab_all(cams, t_rx) if cams else []
        errors = [(c, e) for c, _, e in results if e is not None]
        with self._lock:
            if gen != self._gen:
                log.info("capture dropped: disarmed/closed during grab")
                return
        if errors:
            for c, e in errors:
                log.error("grab failed on %s: %r", c.name, e)
            self._disconnected()
            return
        for c, fr, _ in results:
            if fr is None:
                missing.append(c.name)
            else:
                frames[c.name] = fr

        shot_id = int(evt["id"])
        saved = self._out_dir / self._session / f"{shot_id:04d}"
        saved.mkdir(parents=True, exist_ok=True)
        for name, fr in frames.items():
            if not cv2.imwrite(str(saved / f"{name}.png"), fr.image):
                raise OSError(f"could not write {name}.png")
        meta = {
            "shot_id": shot_id,
            "src": evt.get("src"),
            "trig_us": evt.get("trig_us"),
            "flash_us": evt.get("flash_us"),
            "exp_us": evt.get("exp_us"),
            "cfg": cfg,
            "missing": missing,
            "cameras": {n: {"host_time": f.host_time, "index": f.index} for n, f in frames.items()},
        }
        (saved / "meta.json").write_text(json.dumps(meta, indent=2))

        result = CaptureResult(
            shot_id=shot_id,
            trig_us=int(evt.get("trig_us", 0)),
            flash_us=list(evt.get("flash_us", [])),
            frames=frames,
            missing=missing,
            saved_dir=saved,
        )
        for c in cams:
            try:
                c.flush()
            except Exception:
                log.exception("flush failed on %s", c.name)
        self._on_result(result)
        # Phase 1: no measurement exists yet, so every real capture ends here.
        self._status("failed", "measurement arrives in phase 2")
