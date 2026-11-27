import sys

import numpy as np
import pytest

from diylm.camera import opencv_source
from diylm.camera.base import CameraDisconnected, TriggerUnsupported
from diylm.camera.opencv_source import OpenCvCamera


class FakeCap:
    def __init__(self, *a, **k):
        self.args = a
        self.released = 0
        self.fail = False
        self.opened = True
        self.n = 0

    def isOpened(self):
        return self.opened

    def read(self):
        import time
        time.sleep(0.01)
        if self.fail:
            return False, None
        self.n += 1
        return True, np.full((4, 4), self.n, np.uint8)

    def set(self, *a):
        return True

    def release(self):
        self.released += 1


@pytest.fixture
def caps(monkeypatch):
    made = []

    def make(*a, **k):
        c = FakeCap(*a, **k)
        made.append(c)
        return c

    monkeypatch.setattr(opencv_source.cv2, "VideoCapture", make)
    return made


def test_backend_dshow_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert OpenCvCamera("c", 0).backend == opencv_source.cv2.CAP_DSHOW


def test_backend_v4l2_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert OpenCvCamera("c", 0).backend == opencv_source.cv2.CAP_V4L2


def test_explicit_backend_kept():
    assert OpenCvCamera("c", 0, backend=7).backend == 7


def test_close_idempotent_and_releases(caps):
    cam = OpenCvCamera("c", 2)
    cam.open()
    assert caps[0].args == (2, cam.backend)
    cam.close()
    cam.close()
    assert caps[0].released == 1
    assert cam._thread is None


def test_close_without_open():
    OpenCvCamera("c", 0).close()


def test_grab_returns_latest_frame(caps):
    cam = OpenCvCamera("c", 0)
    cam.open()
    try:
        f = cam.grab(1.0)
        assert f is not None and f.image.shape == (4, 4)
        g = cam.grab(1.0)
        assert g.index > f.index
    finally:
        cam.close()


def test_read_failure_raises_disconnected(caps):
    cam = OpenCvCamera("c", 0)
    cam.open()
    try:
        caps[0].fail = True
        with pytest.raises(CameraDisconnected):
            for _ in range(50):
                cam.grab(0.2)
    finally:
        cam.close()


def test_open_failure_raises_disconnected(monkeypatch, caps):
    cam = OpenCvCamera("c", 0)
    monkeypatch.setattr(opencv_source.cv2, "VideoCapture",
                        lambda *a, **k: type("C", (), {"isOpened": lambda s: False,
                                                       "release": lambda s: None})())
    with pytest.raises(CameraDisconnected):
        cam.open()


def test_set_triggered_unsupported_until_method_found(caps):
    cam = OpenCvCamera("c", 0)
    cam.open()
    try:
        with pytest.raises(TriggerUnsupported):
            cam.set_triggered(True)
    finally:
        cam.close()


def test_close_with_blocked_read_defers_release(monkeypatch):
    import threading
    import time

    gate = threading.Event()

    class BlockingCap(FakeCap):
        def read(self):
            gate.wait(10)
            return False, None

    made = []

    def make(*a, **k):
        c = BlockingCap()
        made.append(c)
        return c

    monkeypatch.setattr(opencv_source.cv2, "VideoCapture", make)
    monkeypatch.setattr(opencv_source, "READER_JOIN_TIMEOUT_S", 0.2, raising=False)
    cam = OpenCvCamera("c", 0)
    cam.open()
    t = time.monotonic()
    cam.close()
    assert time.monotonic() - t < 3
    assert made[0].released == 0
    cam.close()  # idempotent
    with pytest.raises(CameraDisconnected):
        cam.grab(0.1)
    gate.set()
    for _ in range(100):
        if made[0].released:
            break
        time.sleep(0.02)
    assert made[0].released == 1


def test_reader_records_any_exception(monkeypatch):
    class Boom(FakeCap):
        def read(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(opencv_source.cv2, "VideoCapture", lambda *a, **k: Boom())
    cam = OpenCvCamera("c", 0)
    cam.open()
    try:
        with pytest.raises(CameraDisconnected):
            for _ in range(50):
                cam.grab(0.2)
    finally:
        cam.close()


def test_flush_drops_queued_frame(monkeypatch):
    import threading
    import time

    gate = threading.Event()

    class OneFrame(FakeCap):
        def read(self):
            if self.n:
                gate.wait(5)
                return False, None
            self.n += 1
            return True, np.zeros((2, 2), np.uint8)

    monkeypatch.setattr(opencv_source.cv2, "VideoCapture", lambda *a, **k: OneFrame())
    cam = OpenCvCamera("c", 0)
    cam.open()
    try:
        time.sleep(0.1)  # frame is now sitting in the slot
        cam.flush()
        assert cam.grab(0.1) is None  # stale frame gone, reader blocked
    finally:
        gate.set()
        cam.close()
