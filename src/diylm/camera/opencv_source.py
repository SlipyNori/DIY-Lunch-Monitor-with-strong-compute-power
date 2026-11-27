"""OpenCV-backed camera. Windows-specific backend selection lives here only."""
import logging
import math
import queue
import sys
import threading
import time
from typing import Optional

import cv2

from diylm.camera.base import CameraDisconnected, Frame, TriggerUnsupported

log = logging.getLogger(__name__)

READER_JOIN_TIMEOUT_S = 2.0
# How set_triggered(True) puts the camera in hardware-trigger mode:
#   "none"    no confirmed method: TriggerUnsupported (the Pico stays disarmed)
#   "manual"  the vendor's own tool already did it (camera_trigger_check.py
#             --method manual passed); set_triggered only flushes
# A method the trigger check found in code (e.g. opencv-prop) must be added
# here before the server can use it.
TRIGGER_METHODS = ("none", "manual")


def default_backend() -> int:
    """DirectShow on Windows, V4L2 elsewhere (used by every OpenCV camera open)."""
    return cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_V4L2


def manual_exposure_mode(backend: int) -> float:
    """CAP_PROP_AUTO_EXPOSURE value that selects MANUAL exposure.

    DirectShow (Windows): 0.25 on many drivers. V4L2 (and anything else):
    1 = V4L2_EXPOSURE_MANUAL.
    """
    return 0.25 if backend == cv2.CAP_DSHOW else 1


def exposure_value(backend: int, us: int) -> int:
    """CAP_PROP_EXPOSURE value for ``us`` microseconds, in the backend's units.

    DirectShow: log2 of the exposure in seconds, rounded (2000 us -> -9, i.e.
    1/512 s ~= 1953 us). V4L2: exposure_absolute in 100 us units (min 1).
    """
    if backend == cv2.CAP_DSHOW:
        return round(math.log2(us / 1e6))
    return max(1, round(us / 100))


class _Session:
    """State of one open capture. The cap is released exactly once, and only
    after the reader thread has left ``read()``."""

    def __init__(self, name, cap):
        self.name = name
        self.cap = cap
        self.stop = threading.Event()
        self.q: "queue.Queue" = queue.Queue(maxsize=1)
        self.lock = threading.Lock()
        self.exited = False
        self.orphaned = False
        self.released = False
        self.error: Optional[BaseException] = None
        self.thread: Optional[threading.Thread] = None

    def release_once(self) -> None:
        with self.lock:
            if self.released:
                return
            self.released = True
        try:
            self.cap.release()
        except Exception:  # noqa: BLE001
            log.debug("release failed", exc_info=True)

    def put_latest(self, item) -> None:
        while True:
            try:
                self.q.put_nowait(item)
                return
            except queue.Full:
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    pass

    def run(self) -> None:
        try:
            while not self.stop.is_set():
                ok, image = self.cap.read()
                if self.stop.is_set():
                    return
                if not ok or image is None:
                    self.error = CameraDisconnected(f"{self.name}: read failed")
                    return
                self.put_latest((image, time.monotonic()))
        except Exception as exc:  # noqa: BLE001 - any failure means the camera is unusable
            if not self.stop.is_set():
                self.error = exc
        finally:
            with self.lock:
                self.exited = True
                orphaned = self.orphaned
            if orphaned:  # close() gave up waiting; we release now that read() returned
                self.release_once()


class OpenCvCamera:
    """``read()`` has no timeout, so a reader thread keeps the latest frame in a
    1-slot queue and ``grab`` waits on it."""

    def __init__(self, name: str, device_index: int, backend: Optional[int] = None,
                 trigger_method: str = "none"):
        if trigger_method not in TRIGGER_METHODS:
            raise ValueError(f"trigger_method must be one of {TRIGGER_METHODS}, "
                             f"got {trigger_method!r}")
        self.name = name
        self.device_index = device_index
        self.trigger_method = trigger_method
        if backend is None:
            backend = default_backend()
        self.backend = backend
        self._s: Optional[_Session] = None
        self._index = 0

    @property
    def _cap(self):
        return self._s.cap if self._s is not None else None

    @property
    def _thread(self):
        return self._s.thread if self._s is not None else None

    def open(self) -> None:
        if self._s is not None:
            return
        cap = cv2.VideoCapture(self.device_index, self.backend)
        if not cap.isOpened():
            cap.release()
            raise CameraDisconnected(f"{self.name}: cannot open device {self.device_index}")
        s = _Session(self.name, cap)
        s.thread = threading.Thread(target=s.run, name=f"cam-{self.name}", daemon=True)
        self._s = s
        s.thread.start()

    def close(self) -> None:
        s, self._s = self._s, None
        if s is None:
            return
        s.stop.set()
        t = s.thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=READER_JOIN_TIMEOUT_S)
        with s.lock:
            exited = s.exited or t is None
            if not exited:
                s.orphaned = True
        if exited:
            s.release_once()
        else:
            log.warning("%s: reader still blocked in read(); release deferred to it", self.name)

    def flush(self) -> None:
        s = self._s
        if s is None:
            return
        while True:
            try:
                s.q.get_nowait()
            except queue.Empty:
                return

    def set_triggered(self, enabled: bool) -> None:
        self.flush()
        if self.trigger_method == "manual":
            return  # trigger mode was set with the vendor's tool; nothing to switch
        raise TriggerUnsupported(
            "no trigger-enable method confirmed yet; run "
            "scripts/hardware/camera_trigger_check.py (see docs/hardware/phase1-bringup.md)")

    def set_exposure_us(self, us: int) -> bool:
        """Turn auto exposure off, then set ``us`` in the backend's units.

        Returns True only if the driver accepted both sets (it may still round
        the value); False is logged as a warning.
        """
        cap = self._cap
        if cap is None:
            raise CameraDisconnected(self.name)
        auto_ok = bool(cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, float(manual_exposure_mode(self.backend))))
        value = exposure_value(self.backend, us)
        exp_ok = bool(cap.set(cv2.CAP_PROP_EXPOSURE, float(value)))
        accepted = auto_ok and exp_ok
        if not accepted:
            log.warning("%s: exposure %d us (backend value %s) was not accepted "
                        "(manual mode set: %s, exposure set: %s)",
                        self.name, us, value, auto_ok, exp_ok)
        return accepted

    def grab(self, timeout_s: float) -> Optional[Frame]:
        s = self._s
        if s is None:
            raise CameraDisconnected(self.name)
        try:
            image, host_time = s.q.get(timeout=max(timeout_s, 0))
        except queue.Empty:
            if s.error is not None:
                raise CameraDisconnected(self.name) from s.error
            return None
        self._index += 1
        return Frame(image=image, host_time=host_time, index=self._index)
