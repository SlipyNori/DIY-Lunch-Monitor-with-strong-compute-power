import json
import time

import numpy as np

from diylm.camera.fake import FakeCamera
from diylm.capture import ShotCapture

CFG = {"flashes": 4, "spacing_us": 600, "pulse_us": 5}


def shot(i=1):
    return {"t": "shot", "id": i, "src": "test", "trig_us": 10, "flash_us": [1, 2, 3, 4], "exp_us": 2000}


def img():
    return np.full((8, 8), 7, np.uint8)


def make(tmp_path, cams, clock=time.monotonic, **kw):
    results, statuses = [], []
    sc = ShotCapture(cams, tmp_path, results.append, lambda s, d=None: statuses.append((s, d)),
                     session_id="S", clock=clock, **kw)
    return sc, results, statuses


def test_happy_path(tmp_path):
    c1, c2 = FakeCamera("cam1"), FakeCamera("cam2")
    sc, results, statuses = make(tmp_path, [c1, c2])
    sc.arm(CFG)
    assert c1.triggered and c1.exposure_us
    c1.inject(img()); c2.inject(img())
    sc.handle_event(shot())
    d = tmp_path / "S" / "0001"
    assert (d / "cam1.png").exists() and (d / "cam2.png").exists() and (d / "meta.json").exists()
    assert results[0].missing == [] and results[0].saved_dir == d
    meta = json.loads((d / "meta.json").read_text())
    assert set(meta["cameras"]) == {"cam1", "cam2"} and meta["cfg"]["pre_us"] == 20
    assert statuses == [("capturing", None), ("failed", "measurement arrives in phase 2")]


def test_missing_camera(tmp_path):
    c1, c2 = FakeCamera("cam1"), FakeCamera("cam2")
    sc, results, statuses = make(tmp_path, [c1, c2], frame_timeout_s=0.05)
    sc.arm(CFG)
    c1.inject(img())
    sc.handle_event(shot())
    assert results[0].missing == ["cam2"]
    assert json.loads((results[0].saved_dir / "meta.json").read_text())["missing"] == ["cam2"]
    assert [s for s, _ in statuses] == ["capturing", "failed"]


def test_double_trigger(tmp_path):
    t = [0.0]
    c1 = FakeCamera("cam1")
    sc, results, _ = make(tmp_path, [c1], clock=lambda: t[0], frame_timeout_s=0.05)
    sc.arm(CFG)
    c1.inject(img()); sc.handle_event(shot(1))
    t[0] = 0.5
    c1.inject(img()); sc.handle_event(shot(2))
    assert len(results) == 1
    t[0] = 2.5
    sc.handle_event(shot(3))
    assert len(results) == 2


def test_unplug_mid_capture(tmp_path):
    c1, c2 = FakeCamera("cam1"), FakeCamera("cam2")
    c1.open(); c2.open()
    sc, results, statuses = make(tmp_path, [c1, c2])
    sc.arm(CFG)
    c1.fail_on_grab(OSError())
    sc.handle_event(shot())
    assert not c1.is_open and not c2.is_open
    assert statuses[-1] == ("failed", "device disconnected") and results == []


def test_pico_disconnected(tmp_path):
    c1 = FakeCamera("cam1"); c1.open()
    sc, _, statuses = make(tmp_path, [c1])
    sc.arm(CFG)
    sc.handle_event({"t": "disconnected"})
    assert not c1.is_open and statuses[-1] == ("failed", "device disconnected")


def test_concurrent_grab(tmp_path):
    cams = [FakeCamera(f"c{i}") for i in range(4)]
    sc, results, _ = make(tmp_path, cams, frame_timeout_s=0.3)
    sc.arm(CFG)
    t0 = time.monotonic()
    sc.handle_event(shot())
    assert time.monotonic() - t0 < 0.8
    assert len(results[0].missing) == 4


def test_not_armed_ignored(tmp_path):
    c1 = FakeCamera("cam1")
    sc, results, statuses = make(tmp_path, [c1])
    c1.inject(img())
    sc.handle_event(shot())
    assert results == [] and statuses == []
    sc.arm(CFG); sc.disarm()
    sc.handle_event(shot())
    assert results == []


def test_unknown_events_ignored(tmp_path):
    sc, results, statuses = make(tmp_path, [FakeCamera("cam1")])
    sc.arm(CFG)
    for t in ("armed", "cfg", "hello", "err", "bogus"):
        sc.handle_event({"t": t})
    sc.handle_event({})
    assert results == [] and statuses == []


def test_unexpected_exception(tmp_path):
    c1 = FakeCamera("cam1")
    sc, results, statuses = make(tmp_path, [c1], frame_timeout_s=0.05)
    sc.arm(CFG)
    c1.inject(img())
    sc.handle_event({"t": "shot"})  # missing id -> KeyError
    assert statuses[-1] == ("failed", "internal error")
