"""OpenCV-backed camera. Windows-specific backend selection lives here only."""
import logging
import queue
import sys
import threading
import time
from typing import Optional

import cv2

from diylm.camera.base import CameraDisconnected, Frame, TriggerUnsupported

log = logging.getLogger(__name__)


class OpenCvCamera:
    """``read()`` has no timeout, so a reader thread keeps the latest frame in a
    1-slot queue and ``grab`` waits on it."""

    def __init__(self, name: str, device_index: int, backend: Optional[int] = None):
        self.name = name
        self.device_index = device_index
        if backend is None:
            backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_V4L2
        self.backend = backend
        self._cap = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._q: "queue.Queue" = queue.Queue(maxsize=1)
        self._error: Optional[BaseException] = None
        self._index = 0

    def open(self) -> None:
        if self._cap is not None:
            return
        cap = cv2.VideoCapture(self.device_index, self.backend)
        if not cap.isOpened():
            cap.release()
            raise CameraDisconnected(f"{self.name}: cannot open device {self.device_index}")
        self._cap = cap
        self._stop.clear()
        self._error = None
        self._q = queue.Queue(maxsize=1)
        self._thread = threading.Thread(target=self._read_loop, args=(cap, self._q),
                                        name=f"cam-{self.name}", daemon=True)
        self._thread.start()

    def _put_latest(self, q, item) -> None:
        while True:
            try:
                q.put_nowait(item)
                return
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass

    def _read_loop(self, cap, q) -> None:
        while not self._stop.is_set():
            try:
                ok, image = cap.read()
            except Exception as exc:  # noqa: BLE001
                ok, image = False, None
                self._error = exc
            if self._stop.is_set():
                return
            if not ok or image is None:
                if self._error is None:
                    self._error = CameraDisconnected(f"{self.name}: read failed")
                return
            self._put_latest(q, (image, time.monotonic()))

    def close(self) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        cap, self._cap = self._cap, None
        if t is not None and t is not threading.current_thread():
            t.join(timeout=2)
        if cap is not None:
            try:
                cap.release()
            except Exception:  # noqa: BLE001
                log.debug("release failed", exc_info=True)

    def set_triggered(self, enabled: bool) -> None:
        raise TriggerUnsupported(
            "no trigger-enable method confirmed yet; run "
            "scripts/hardware/camera_trigger_check.py (see docs/hardware/phase1-bringup.md)")

    def set_exposure_us(self, us: int) -> None:
        if self._cap is None:
            raise CameraDisconnected(self.name)
        # UVC exposure units are backend specific; best effort, logged if rejected.
        if not self._cap.set(cv2.CAP_PROP_EXPOSURE, float(us)):
            log.warning("%s: exposure set to %d us was not accepted", self.name, us)

    def grab(self, timeout_s: float) -> Optional[Frame]:
        if self._cap is None:
            raise CameraDisconnected(self.name)
        try:
            image, host_time = self._q.get(timeout=max(timeout_s, 0))
        except queue.Empty:
            if self._error is not None:
                raise CameraDisconnected(self.name) from self._error
            return None
        self._index += 1
        return Frame(image=image, host_time=host_time, index=self._index)
