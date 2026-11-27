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


# --- exposure (final review F3) ---------------------------------------------

class RecordingCap(FakeCap):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.sets = []
        self.reject = set()

    def set(self, prop, value):
        self.sets.append((prop, value))
        return prop not in self.reject


@pytest.mark.parametrize("us, expected", [(2000, -9), (1000, -10), (1895, -9), (500, -11),
                                          (31250, -5), (1_000_000, 0)])
def test_dshow_exposure_is_log2_seconds(us, expected):
    assert opencv_source.exposure_value(opencv_source.cv2.CAP_DSHOW, us) == expected


@pytest.mark.parametrize("us, expected", [(2000, 20), (1895, 19), (100, 1), (50, 1)])
def test_v4l2_exposure_is_100us_units(us, expected):
    assert opencv_source.exposure_value(opencv_source.cv2.CAP_V4L2, us) == expected


def test_manual_auto_exposure_value_per_backend():
    cv2 = opencv_source.cv2
    assert opencv_source.manual_exposure_mode(cv2.CAP_DSHOW) == 0.25
    assert opencv_source.manual_exposure_mode(cv2.CAP_V4L2) == 1


@pytest.mark.parametrize("backend", ["dshow", "v4l2"])
def test_set_exposure_turns_auto_off_first_then_sets_units(monkeypatch, backend):
    cv2 = opencv_source.cv2
    made = []
    monkeypatch.setattr(cv2, "VideoCapture", lambda *a, **k: made.append(RecordingCap()) or made[-1])
    b = cv2.CAP_DSHOW if backend == "dshow" else cv2.CAP_V4L2
    cam = OpenCvCamera("c", 0, backend=b)
    cam.open()
    try:
        assert cam.set_exposure_us(2000) is True
        sets = [s for s in made[0].sets if s[0] in (cv2.CAP_PROP_AUTO_EXPOSURE, cv2.CAP_PROP_EXPOSURE)]
        if backend == "dshow":
            assert sets == [(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25), (cv2.CAP_PROP_EXPOSURE, -9.0)]
        else:
            assert sets == [(cv2.CAP_PROP_AUTO_EXPOSURE, 1.0), (cv2.CAP_PROP_EXPOSURE, 20.0)]
    finally:
        cam.close()


@pytest.mark.parametrize("rejected", ["auto", "exposure"])
def test_set_exposure_returns_false_and_warns_when_rejected(monkeypatch, caplog, rejected):
    cv2 = opencv_source.cv2
    cap = RecordingCap()
    cap.reject.add(cv2.CAP_PROP_AUTO_EXPOSURE if rejected == "auto" else cv2.CAP_PROP_EXPOSURE)
    monkeypatch.setattr(cv2, "VideoCapture", lambda *a, **k: cap)
    cam = OpenCvCamera("c", 0, backend=cv2.CAP_V4L2)
    cam.open()
    try:
        with caplog.at_level("WARNING"):
            assert cam.set_exposure_us(2000) is False
        assert "not accepted" in caplog.text
    finally:
        cam.close()


def test_set_exposure_without_open_raises():
    with pytest.raises(CameraDisconnected):
        OpenCvCamera("c", 0).set_exposure_us(2000)


def test_fake_camera_accepts_exposure():
    from diylm.camera.fake import FakeCamera
    cam = FakeCamera("f")
    assert cam.set_exposure_us(1500) is True and cam.exposure_us == 1500


# --- trigger method (final review F4) ---------------------------------------

def test_default_trigger_method_is_none():
    assert OpenCvCamera("c", 0).trigger_method == "none"


def test_unknown_trigger_method_rejected():
    with pytest.raises(ValueError):
        OpenCvCamera("c", 0, trigger_method="opencv-prop")


def test_manual_trigger_method_only_flushes(monkeypatch):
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

    cap = OneFrame()
    monkeypatch.setattr(opencv_source.cv2, "VideoCapture", lambda *a, **k: cap)
    cam = OpenCvCamera("c", 0, trigger_method="manual")
    cam.open()
    try:
        time.sleep(0.1)                 # a free-run frame is waiting in the slot
        cam.set_triggered(True)         # no raise: the vendor tool set trigger mode
        assert cam.grab(0.1) is None    # ...and the stale frame was flushed
        cam.set_triggered(False)
    finally:
        gate.set()
        cam.close()
