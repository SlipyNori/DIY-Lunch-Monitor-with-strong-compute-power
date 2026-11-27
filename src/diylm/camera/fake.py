"""In-memory camera for tests; ``inject`` is safe to call from another thread."""
import queue
import threading
import time
from typing import Optional

import numpy as np

from diylm.camera.base import CameraDisconnected, Frame


class FakeCamera:
    def __init__(self, name: str, shape=(800, 1280)):
        self.name = name
        self.shape = shape
        self.triggered = False
        self.exposure_us: Optional[int] = None
        self.is_open = False
        self._q: "queue.Queue[np.ndarray]" = queue.Queue()
        self._lock = threading.Lock()
        self._index = 0
        self._fail: Optional[BaseException] = None

    def open(self) -> None:
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def set_triggered(self, enabled: bool) -> None:
        self.triggered = enabled

    def set_exposure_us(self, us: int) -> bool:
        self.exposure_us = us
        return True

    def inject(self, frame_image: np.ndarray) -> None:
        self._q.put(frame_image)

    def flush(self) -> None:
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return

    def fail_on_grab(self, exc: BaseException) -> None:
        self._fail = exc

    def grab(self, timeout_s: float) -> Optional[Frame]:
        if self._fail is not None:
            raise CameraDisconnected(self.name) from self._fail
        try:
            image = self._q.get(timeout=max(timeout_s, 0))
        except queue.Empty:
            return None
        with self._lock:
            self._index += 1
            idx = self._index
        return Frame(image=image, host_time=time.monotonic(), index=idx)
