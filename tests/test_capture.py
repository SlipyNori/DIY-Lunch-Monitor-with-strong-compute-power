import json
import threading
import time

import numpy as np
import pytest

from diylm.camera.base import Frame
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


def lockout_rig(tmp_path, cfg):
    t = [100.0]
    c1 = QueueCam("cam1")
    sc, results, _ = make(tmp_path, [c1], clock=lambda: t[0], frame_timeout_s=0.05)
    sc.arm(cfg)

    def fire(i):
        c1.put(Frame(img(), t[0], i))
        sc.handle_event(shot(i))
    return t, fire, results


def test_double_trigger(tmp_path):
    # Default lockout_ms 1500 -> host lockout 1.3 s (0.2 s margin, M1).
    t, fire, results = lockout_rig(tmp_path, CFG)
    fire(1)
    t[0] += 1.29; fire(2)
    assert len(results) == 1
    t[0] += 0.02; fire(3)
    assert [r.shot_id for r in results] == [1, 3]


def test_host_lockout_follows_cfg_lockout_ms(tmp_path):
    t, fire, results = lockout_rig(tmp_path, dict(CFG, lockout_ms=3000))
    fire(1)
    t[0] += 2.79; fire(2)
    t[0] += 0.02; fire(3)
    assert [r.shot_id for r in results] == [1, 3]


def test_no_hardcoded_lockout_parameter(tmp_path):
    with pytest.raises(TypeError):
        ShotCapture([], tmp_path, lambda r: None, lambda s, d=None: None, lockout_s=1.5)


class QueueCam(FakeCamera):
    """Returns queued Frames verbatim (so tests control host_time)."""

    def put(self, frame):
        self._q.put(frame)

    def grab(self, timeout_s):
        import queue
        try:
            return self._q.get(timeout=max(timeout_s, 0))
        except queue.Empty:
            return None


def test_stale_frame_not_saved(tmp_path):
    c1 = QueueCam("cam1")
    sc, results, _ = make(tmp_path, [c1], frame_timeout_s=0.05)
    sc.arm(CFG)
    c1.put(Frame(img(), time.monotonic() - 2.0, 1))  # stale
    sc.handle_event(shot())
    assert results[0].missing == ["cam1"] and not (results[0].saved_dir / "cam1.png").exists()


def test_stale_discarded_fresh_kept(tmp_path):
    c1 = QueueCam("cam1")
    sc, results, _ = make(tmp_path, [c1], frame_timeout_s=0.2)
    sc.arm(CFG)
    c1.put(Frame(img(), time.monotonic() - 2.0, 1))
    c1.put(Frame(img(), time.monotonic(), 2))
    sc.handle_event(shot())
    assert results[0].missing == [] and results[0].frames["cam1"].index == 2


def test_flush_after_capture(tmp_path):
    c1 = FakeCamera("cam1")
    sc, results, _ = make(tmp_path, [c1])
    sc.arm(CFG)
    c1.inject(img()); c1.inject(img())
    sc.handle_event(shot())
    assert c1._q.empty()


class SlowCam(FakeCamera):
    def __init__(self, name):
        super().__init__(name)
        self.entered = threading.Event()
        self.release = threading.Event()

    def grab(self, timeout_s):
        self.entered.set()
        self.release.wait(2)
        return Frame(img(), time.monotonic(), 1)


def _mid_grab(tmp_path, action):
    c1 = SlowCam("cam1")
    sc, results, statuses = make(tmp_path, [c1])
    sc.arm(CFG)
    th = threading.Thread(target=sc.handle_event, args=(shot(),))
    th.start()
    assert c1.entered.wait(2)
    action(sc)
    c1.release.set()
    th.join(3)
    assert not th.is_alive()
    assert results == [] and statuses == [("capturing", None)]
    assert not (tmp_path / "S").exists()


def test_disarm_mid_grab_drops(tmp_path):
    _mid_grab(tmp_path, lambda sc: sc.disarm())


def test_close_mid_grab_drops(tmp_path):
    _mid_grab(tmp_path, lambda sc: sc.close())


@pytest.mark.parametrize("exc", [OSError("x"), RuntimeError("y")])
def test_raw_grab_error_is_disconnect(tmp_path, exc):
    class Boom(FakeCamera):
        def grab(self, timeout_s):
            raise exc

    c1, c2 = Boom("cam1"), FakeCamera("cam2")
    c1.open(); c2.open()
    sc, results, statuses = make(tmp_path, [c1, c2], frame_timeout_s=0.05)
    sc.arm(CFG)
    sc.handle_event(shot())
    assert not c1.is_open and not c2.is_open and results == []
    assert statuses[-1] == ("failed", "device disconnected")


def test_malformed_shot_ignored(tmp_path):
    c1 = FakeCamera("cam1")
    sc, results, statuses = make(tmp_path, [c1])
    sc.arm(CFG)
    for bad in ({"t": "shot"}, {**shot(), "id": "1"}, {**shot(), "flash_us": "x"}, {**shot(), "trig_us": None}):
        sc.handle_event(bad)
    assert results == [] and statuses == []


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
    results, statuses = [], []

    def boom(r):
        raise RuntimeError("cb")

    sc = ShotCapture([c1], tmp_path, boom, lambda s, d=None: statuses.append((s, d)), session_id="S")
    sc.arm(CFG)
    c1.inject(img())
    sc.handle_event(shot())
    assert statuses[-1] == ("failed", "internal error")
