import importlib.util
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "camera_trigger_check", ROOT / "scripts/hardware/camera_trigger_check.py")
tc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tc)


def test_flash_visible_requires_double_brightness():
    dark = np.full((8, 8), 10, np.uint8)
    assert tc.flash_visible(np.full((8, 8), 21, np.uint8), dark)
    assert not tc.flash_visible(np.full((8, 8), 20, np.uint8), dark)


def test_flash_visible_with_black_dark_frame():
    dark = np.zeros((8, 8), np.uint8)
    assert tc.flash_visible(np.full((8, 8), 1, np.uint8), dark)
    assert not tc.flash_visible(dark, dark)


def test_summarize():
    results = [
        tc.ShotResult(True, 0.010, True),
        tc.ShotResult(True, 0.030, False),
        tc.ShotResult(False, None, False),
        tc.ShotResult(True, 0.020, True),
    ]
    rep = tc.summarize("opencv-prop", results)
    assert rep["flash_visible_ratio"] == pytest.approx(2 / 3)
    del rep["flash_visible_ratio"]
    assert rep == {"method": "opencv-prop", "frames_received": 3, "missed": 1,
                   "median_latency_ms": 20.0}


def test_summarize_no_frames():
    rep = tc.summarize("m", [tc.ShotResult(False, None, False)] * 2)
    assert rep["frames_received"] == 0 and rep["median_latency_ms"] is None
    assert rep["flash_visible_ratio"] == 0.0


def test_summarize_empty():
    assert tc.summarize("m", [])["missed"] == 0


def test_passes_gate():
    assert tc.passes_gate({"missed": 0, "flash_visible_ratio": 0.95})
    assert not tc.passes_gate({"missed": 1, "flash_visible_ratio": 1.0})
    assert not tc.passes_gate({"missed": 0, "flash_visible_ratio": 0.9})


def test_method_order_and_stubs():
    names = [m.name for m in tc.METHODS]
    assert names == ["vendor-uvc-xu", "opencv-prop", "vendor-sdk"]
    for m in tc.METHODS:
        if m.name in ("vendor-uvc-xu", "vendor-sdk"):
            ok, reason = m.available()
            assert not ok and "not implemented" in reason


def test_opencv_prop_reports_set_result():
    class Cap:
        def __init__(self, ok):
            self.ok = ok
            self.calls = []

        def set(self, prop, val):
            self.calls.append(prop)
            return self.ok

    class Cam:
        def __init__(self, ok):
            self._cap = Cap(ok)

    m = tc.OpenCvPropMethod()
    ok_cam = Cam(True)
    m.enable(ok_cam)
    assert ok_cam._cap.calls
    try:
        m.enable(Cam(False))
    except tc.MethodFailed:
        pass
    else:
        raise AssertionError("expected MethodFailed")


def test_select_methods():
    assert [m.name for m in tc.select_methods("manual")] == ["manual"]
    assert [m.name for m in tc.select_methods("auto")][-1] != "manual"


def test_frame_counts_window():
    assert tc.frame_counts(10.0, 10.0)
    assert tc.frame_counts(10.2, 10.0)
    assert not tc.frame_counts(9.99, 10.0)  # stale, before test_fire
    assert not tc.frame_counts(10.21, 10.0)


def test_validate_dark():
    img = np.zeros((2, 2), np.uint8)
    assert tc.validate_dark(img) is img
    for bad in (None, np.zeros((0,), np.uint8)):
        with pytest.raises(tc.NoDarkReference, match="no dark reference"):
            tc.validate_dark(bad)


def test_capture_dark_uses_fake_camera_and_fails_when_empty():
    from diylm.camera.fake import FakeCamera
    cam = FakeCamera("c")
    with pytest.raises(tc.NoDarkReference, match="no dark reference"):
        tc.capture_dark(cam, attempts=2, timeout_s=0.05)
    import threading
    threading.Timer(0.05, cam.inject, [np.full((2, 2), 3, np.uint8)]).start()
    assert int(tc.capture_dark(cam)[0, 0]) == 3


def test_safe_disarm_sends_disarm_and_swallows_errors():
    sent = []

    class Link:
        def send(self, msg):
            sent.append(msg)
    tc.safe_disarm(Link())
    assert sent == [{"c": "disarm"}]

    class Dead:
        def send(self, msg):
            raise OSError("gone")
    tc.safe_disarm(Dead())


def test_shot_interval_stays_inside_pico_host_timeout():
    # The firmware disarms after 3 s without a host command (F1).
    assert tc.INTERVAL_S < 3.0
