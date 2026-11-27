import time

import numpy as np
import pytest

from diylm.camera.base import CameraDisconnected, CameraSource, Frame
from diylm.camera.fake import FakeCamera
from diylm.camera.opencv_source import OpenCvCamera


def test_grab_returns_injected_with_increasing_index():
    cam = FakeCamera("c1")
    cam.open()
    a = np.zeros((800, 1280), np.uint8)
    cam.inject(a)
    cam.inject(a + 1)
    f1, f2 = cam.grab(0.1), cam.grab(0.1)
    assert isinstance(f1, Frame)
    assert f1.image is a and f2.index == f1.index + 1


def test_grab_times_out_with_none():
    cam = FakeCamera("c1")
    t = time.monotonic()
    assert cam.grab(0.1) is None
    assert time.monotonic() - t <= 0.3


def test_fail_on_grab_raises_disconnected():
    cam = FakeCamera("c1")
    cam.fail_on_grab(OSError())
    with pytest.raises(CameraDisconnected):
        cam.grab(0.1)


def test_both_satisfy_protocol():
    assert isinstance(FakeCamera("a"), CameraSource)
    assert isinstance(OpenCvCamera("b", 0), CameraSource)


def test_fake_flush_drops_queued():
    cam = FakeCamera("c")
    cam.inject(np.zeros((2, 2), np.uint8))
    cam.flush()
    assert cam.grab(0.05) is None
