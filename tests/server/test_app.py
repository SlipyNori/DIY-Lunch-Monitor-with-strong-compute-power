import random
import time

import numpy as np
import pytest

from diylm.camera.base import TriggerUnsupported
from diylm.camera.fake import FakeCamera
from diylm.pico import strobe
from diylm.pico.link import PicoDisconnected
from diylm.server import create_app
from diylm.server.__main__ import parse_args

SHOT_EVT = {"t": "shot", "id": 1, "src": "test", "trig_us": 10, "flash_us": [20, 620, 1220, 1820],
            "exp_us": 1895}


@pytest.fixture
def ui_dir(tmp_path):
    d = tmp_path / "ui"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<html>diylm ui</html>")
    (d / "assets" / "app.js").write_text("console.log(1)")
    return d


def wait_for(cond, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


PING = {"c": "ping"}


def cmds(link):
    """Commands sent to the fake link, without the supervisor's liveness pings."""
    return [c for c in link.sent if c != PING]


def events(client, name):
    return [e["args"][0] if e["args"] else None for e in client.get_received() if e["name"] == name]


def never(*_a, **_k):
    raise AssertionError("hardware touched in mock mode")


@pytest.fixture
def mock_app(ui_dir, tmp_path):
    app, sio, rt = create_app(mock=True, ui_dir=ui_dir, capture_dir=tmp_path / "cap",
                              pico_finder=never, camera_factory=never, rng=random.Random(1))
    yield app, sio, rt
    rt.shutdown()


# ---------- mock mode ----------

def test_mock_simulate_shot_then_get_session(mock_app):
    app, sio, _ = mock_app
    c = sio.test_client(app)
    c.get_received()
    c.emit("simulate_shot")
    (msg,) = events(c, "shot")
    assert msg["shot"]["shot_number"] == 1
    assert msg["shot"]["profile_id"] == "default"  # the UI scopes shots to the active profile
    assert msg["stats"]["shot_count"] == 1
    c.emit("get_session")
    (state,) = events(c, "session_state")
    assert [s["shot_number"] for s in state["shots"]] == [1]
    assert state["shots"][0] == msg["shot"]
    assert state["stats"]["shot_count"] == 1
    assert state["club"] == "driver" and state["mock_mode"] is True and state["debug_mode"] is False


def test_get_profiles(mock_app):
    app, sio, _ = mock_app
    c = sio.test_client(app)
    c.get_received()
    c.emit("get_profiles")
    (snap,) = events(c, "profiles")
    assert snap["active_profile_id"] == "default"
    (p,) = snap["profiles"]
    assert p["id"] == "default" and p["name"] == "Player" and p["settings"] == {}
    assert isinstance(p["created_at"], str) and p["created_at"]


def test_clear_session(mock_app):
    app, sio, _ = mock_app
    c = sio.test_client(app)
    c.emit("simulate_shot")
    c.get_received()
    c.emit("clear_session")
    (cleared,) = events(c, "session_cleared")
    assert cleared["shots"] == [] and cleared["profile_id"] == "default"
    c.emit("get_session")
    (state,) = events(c, "session_state")
    assert state["shots"] == [] and state["stats"]["shot_count"] == 0


def test_status_queries_get_no_reply(mock_app):
    app, sio, _ = mock_app
    c = sio.test_client(app)
    c.get_received()
    for name in ("get_trigger_status", "get_radar_config", "get_camera_capture_settings"):
        c.emit(name)
    assert c.get_received() == []


def test_mock_healthz_and_ui_routes(mock_app):
    app, _, _ = mock_app
    http = app.test_client()
    r = http.get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "mode": "mock", "pico": False}
    for path in ("/", "/display"):
        r = http.get(path)
        assert r.status_code == 200 and b"diylm ui" in r.data
    r = http.get("/assets/app.js")
    assert r.status_code == 200 and b"console.log" in r.data
    assert http.get("/assets/nope.js").status_code == 404


def test_missing_ui_returns_503(tmp_path):
    app, _, rt = create_app(mock=True, ui_dir=tmp_path / "nothing", capture_dir=tmp_path / "cap")
    try:
        r = app.test_client().get("/")
        assert r.status_code == 503
        assert b"UI not built: run npm run build in ui/" in r.data
        assert app.test_client().get("/display").status_code == 503
    finally:
        rt.shutdown()


# ---------- hardware mode ----------

class FakeLinkFactory:
    """Stands in for PicoLink; records every link it creates."""

    def __init__(self, fail_send=False):
        self.links = []
        self.fail_send = fail_send

    def __call__(self, port, on_event):
        link = _FakeLink(port, on_event, self.fail_send)
        self.links.append(link)
        return link


class _FakeLink:
    def __init__(self, port, on_event, fail_send):
        self.port, self.on_event, self.fail_send = port, on_event, fail_send
        self.sent, self.connected, self.closed = [], False, False

    def start(self):
        self.connected = True

    def send(self, cmd):
        if self.fail_send:
            self.connected = False
            raise PicoDisconnected(self.port)
        if not self.connected:
            raise PicoDisconnected(self.port)
        self.sent.append(cmd)

    def close(self):
        self.connected = False
        self.closed = True


class NoTriggerCamera(FakeCamera):
    def set_triggered(self, enabled):
        if enabled:
            raise TriggerUnsupported(self.name)
        super().set_triggered(enabled)


def hw_app(ui_dir, tmp_path, links, cams_made, cam_cls=FakeCamera, finder=lambda: "COM9"):
    def camera_factory():
        cam = cam_cls("cam1")
        cams_made.append(cam)
        return [cam]

    return create_app(mock=False, ui_dir=ui_dir, capture_dir=tmp_path / "cap",
                      pico_finder=finder, camera_factory=camera_factory,
                      link_factory=links, retry_s=0.05)


def test_hardware_without_pico_reports_false_and_shutdown_twice(ui_dir, tmp_path):
    calls = []

    def finder():
        calls.append(1)
        return None

    app, _, rt = create_app(mock=False, ui_dir=ui_dir, capture_dir=tmp_path / "cap",
                            pico_finder=finder, retry_s=0.05)
    try:
        r = app.test_client().get("/healthz")
        assert r.get_json() == {"ok": True, "mode": "hardware", "pico": False}
        assert wait_for(lambda: len(calls) >= 2)  # keeps retrying
    finally:
        rt.shutdown()
        rt.shutdown()
    n = len(calls)
    time.sleep(0.15)
    assert len(calls) == n  # retry thread stopped


def test_hardware_arms_and_forwards_shot_to_shot_processing(ui_dir, tmp_path):
    links, cams = FakeLinkFactory(), []
    app, sio, rt = hw_app(ui_dir, tmp_path, links, cams)
    try:
        http = app.test_client()
        assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "ok")
        assert http.get("/healthz").get_json() == {"ok": True, "mode": "hardware", "pico": True,
                                                   "cameras": "ok"}
        (link,) = links.links
        assert link.port == "COM9"
        assert cmds(link) == [{"c": "config", **strobe.DEFAULTS}, {"c": "arm"}]
        (cam,) = cams
        assert cam.is_open and cam.triggered and cam.exposure_us == strobe.exposure_us(strobe.DEFAULTS)

        c = sio.test_client(app)
        c.get_received()
        cam.inject(np.zeros((8, 8), np.uint8))
        link.on_event(dict(SHOT_EVT))
        procs = events(c, "shot_processing")
        assert procs[0] == {"state": "capturing"}
        assert procs[-1]["state"] == "failed" and procs[-1]["detail"]
        assert events(c, "shot") == []  # phase 1: no shot numbers from real captures
        assert (tmp_path / "cap").exists()
        assert list((tmp_path / "cap").rglob("cam1.png"))
    finally:
        rt.shutdown()
    assert link.closed and not cam.is_open
    assert cmds(link)[-1] == {"c": "disarm"}


def test_pico_disconnect_event_then_reconnect(ui_dir, tmp_path):
    links, cams = FakeLinkFactory(), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams)
    http = app.test_client()
    try:
        assert wait_for(lambda: http.get("/healthz").get_json()["pico"] is True)
        first = links.links[0]
        first.connected = False
        first.on_event({"t": "disconnected"})
        assert wait_for(lambda: first.closed and not cams[0].is_open)
        assert wait_for(lambda: len(links.links) == 2 and http.get("/healthz").get_json()["pico"])
        assert cmds(links.links[1])[-1] == {"c": "arm"}
    finally:
        rt.shutdown()


def test_pico_lost_without_event_is_detected(ui_dir, tmp_path):
    finder_result = ["COM9"]
    links, cams = FakeLinkFactory(), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams, finder=lambda: finder_result[0])
    http = app.test_client()
    try:
        assert wait_for(lambda: http.get("/healthz").get_json()["pico"] is True)
        finder_result[0] = None  # unplugged: nothing to reconnect to
        links.links[0].connected = False  # a failed send drops it silently
        assert wait_for(lambda: http.get("/healthz").get_json() ==
                        {"ok": True, "mode": "hardware", "pico": False})
        assert links.links[0].closed and not cams[0].is_open
    finally:
        rt.shutdown()


def test_send_failure_during_connect_drops_link_and_retries(ui_dir, tmp_path):
    links, cams = FakeLinkFactory(fail_send=True), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams)
    try:
        assert wait_for(lambda: len(links.links) >= 2)
        assert links.links[0].closed
        assert all(not c.is_open for c in cams[:-1])
        assert app.test_client().get("/healthz").get_json()["pico"] is False
    finally:
        rt.shutdown()


def assert_never_armed(link):
    sent = cmds(link)
    assert {"c": "arm"} not in sent
    assert sent[0] == {"c": "config", **strobe.DEFAULTS}
    assert sent[-1] == {"c": "disarm"}


def test_trigger_unsupported_keeps_link_but_pico_stays_disarmed(ui_dir, tmp_path):
    links, cams = FakeLinkFactory(), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams, cam_cls=NoTriggerCamera)
    http = app.test_client()
    try:
        assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "trigger-unsupported")
        assert http.get("/healthz").get_json()["pico"] is True
        assert len(links.links) == 1 and not links.links[0].closed
        assert_never_armed(links.links[0])
        assert cams[0].is_open and not cams[0].triggered  # capture.disarm() ran
        # Every reconnect re-checks: still never armed.
        links.links[0].connected = False
        links.links[0].on_event({"t": "disconnected"})
        assert wait_for(lambda: len(links.links) == 2 and
                        http.get("/healthz").get_json().get("cameras") == "trigger-unsupported")
        assert_never_armed(links.links[1])
    finally:
        rt.shutdown()


def test_no_cameras_reports_none_and_pico_stays_disarmed(ui_dir, tmp_path):
    links = FakeLinkFactory()
    app, _, rt = create_app(mock=False, ui_dir=ui_dir, capture_dir=tmp_path / "cap",
                            pico_finder=lambda: "COM9", camera_factory=lambda: [],
                            link_factory=links, retry_s=0.05)
    http = app.test_client()
    try:
        assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "none")
        assert_never_armed(links.links[0])
    finally:
        rt.shutdown()


class BrokenExposureCamera(FakeCamera):
    def set_exposure_us(self, us):
        raise RuntimeError("exposure rejected")


def test_generic_arm_failure_reports_none_and_pico_stays_disarmed(ui_dir, tmp_path):
    links, cams = FakeLinkFactory(), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams, cam_cls=BrokenExposureCamera)
    http = app.test_client()
    try:
        assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "none")
        assert_never_armed(links.links[0])
        assert not cams[0].is_open  # released
    finally:
        rt.shutdown()


def test_shutdown_closes_everything_even_if_disarm_send_raises(ui_dir, tmp_path):
    links, cams = FakeLinkFactory(), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams)
    http = app.test_client()
    assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "ok")
    link = links.links[0]

    def boom(cmd):
        raise OSError("write failed")

    link.send = boom
    rt.shutdown()
    assert link.closed and not cams[0].is_open


def test_supervisor_pings_pico_periodically_while_connected(ui_dir, tmp_path):
    # Final review F1: the firmware disarms itself after 3 s without a host
    # command, so the supervisor must keep it fed while the link is up.
    links, cams = FakeLinkFactory(), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams)
    try:
        assert wait_for(lambda: links.links and links.links[0].sent.count(PING) >= 3)
        link = links.links[0]
        assert link.sent[:2] == [{"c": "config", **strobe.DEFAULTS}, {"c": "arm"}]
        assert all(c == PING for c in link.sent[2:])  # only pings after arming
        # Lost link: no more pings to it.
        link.connected = False
        link.on_event({"t": "disconnected"})
        assert wait_for(lambda: link.closed)
        n = link.sent.count(PING)
        time.sleep(0.2)
        assert link.sent.count(PING) == n
    finally:
        rt.shutdown()


def test_hello_replies_and_firmware_events_are_not_forwarded(ui_dir, tmp_path, caplog):
    import logging

    links, cams = FakeLinkFactory(), []
    app, sio, rt = hw_app(ui_dir, tmp_path, links, cams)
    try:
        http = app.test_client()
        assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "ok")
        c = sio.test_client(app)
        c.get_received()
        with caplog.at_level(logging.DEBUG, logger="diylm.server.app"):
            links.links[0].on_event({"t": "hello", "app": "diylm", "proto": 1, "fw": "0.1.0"})
            links.links[0].on_event({"t": "err", "msg": "config rejected: nope"})
        assert c.get_received() == []
        warn = [r for r in caplog.records if r.levelname == "WARNING"]
        assert any("config rejected: nope" in r.getMessage() for r in warn)  # M2
        assert not any("hello" in r.getMessage() for r in warn)
    finally:
        rt.shutdown()


class SlowCloseCamera(FakeCamera):
    """close() blocks like a DirectShow read() on an unplugged camera."""

    def close(self):
        time.sleep(3.0)
        super().close()


def test_shutdown_after_link_lost_is_fast_and_sends_no_disarm(ui_dir, tmp_path):
    # Final review F5: on undock the agent gives the server 2.5 s to exit. With
    # the Pico already gone, shutdown must not try to disarm it or wait out
    # slow joins.
    links, cams = FakeLinkFactory(), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams, cam_cls=SlowCloseCamera)
    http = app.test_client()
    assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "ok")
    link = links.links[0]
    link.connected = False  # unplugged; the supervisor may or may not have noticed yet
    t0 = time.monotonic()
    rt.shutdown()
    assert time.monotonic() - t0 < 1.0
    assert {"c": "disarm"} not in link.sent


def test_shutdown_after_disconnected_event_is_fast(ui_dir, tmp_path):
    links, cams = FakeLinkFactory(), []
    app, _, rt = hw_app(ui_dir, tmp_path, links, cams, cam_cls=SlowCloseCamera,
                        finder=lambda: "COM9" if not links.links else None)
    http = app.test_client()
    assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "ok")
    link = links.links[0]
    link.connected = False
    link.on_event({"t": "disconnected"})
    t0 = time.monotonic()
    rt.shutdown()
    assert time.monotonic() - t0 < 1.0
    assert {"c": "disarm"} not in link.sent


def test_hardware_ignores_simulate_shot(ui_dir, tmp_path):
    app, sio, rt = create_app(mock=False, ui_dir=ui_dir, capture_dir=tmp_path / "cap",
                              pico_finder=lambda: None, retry_s=0.05)
    try:
        c = sio.test_client(app)
        c.get_received()
        c.emit("simulate_shot")
        assert events(c, "shot") == []
    finally:
        rt.shutdown()


def test_manual_trigger_method_arms_with_opencv_camera(ui_dir, tmp_path, monkeypatch):
    # Final review F4: --trigger-method manual (camera put in trigger mode by
    # the vendor's tool) must let the real OpenCvCamera arm.
    from diylm.camera import opencv_source
    from diylm.server.app import opencv_camera_factory

    class Cap:
        def isOpened(self):
            return True

        def read(self):
            time.sleep(0.01)
            return True, np.zeros((4, 4), np.uint8)

        def set(self, *a):
            return True

        def release(self):
            pass

    monkeypatch.setattr(opencv_source.cv2, "VideoCapture", lambda *a, **k: Cap())
    links = FakeLinkFactory()
    app, _, rt = create_app(mock=False, ui_dir=ui_dir, capture_dir=tmp_path / "cap",
                            pico_finder=lambda: "COM9",
                            camera_factory=opencv_camera_factory([("cam1", 0)], "manual"),
                            link_factory=links, retry_s=0.05)
    http = app.test_client()
    try:
        assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") == "ok")
        assert {"c": "arm"} in cmds(links.links[0])
    finally:
        rt.shutdown()


def test_default_trigger_method_stays_trigger_unsupported(ui_dir, tmp_path, monkeypatch):
    from diylm.camera import opencv_source
    from diylm.server.app import opencv_camera_factory

    class Cap:
        def isOpened(self):
            return True

        def read(self):
            time.sleep(0.01)
            return True, np.zeros((4, 4), np.uint8)

        def set(self, *a):
            return True

        def release(self):
            pass

    monkeypatch.setattr(opencv_source.cv2, "VideoCapture", lambda *a, **k: Cap())
    links = FakeLinkFactory()
    app, _, rt = create_app(mock=False, ui_dir=ui_dir, capture_dir=tmp_path / "cap",
                            pico_finder=lambda: "COM9",
                            camera_factory=opencv_camera_factory([("cam1", 0)]),
                            link_factory=links, retry_s=0.05)
    http = app.test_client()
    try:
        assert wait_for(lambda: http.get("/healthz").get_json().get("cameras") ==
                        "trigger-unsupported")
        assert_never_armed(links.links[0])
    finally:
        rt.shutdown()


def test_camera_factory_passes_trigger_method(monkeypatch):
    from diylm.server.app import opencv_camera_factory

    cams = opencv_camera_factory([("a", 0), ("b", 2)], "manual")()
    assert [(c.name, c.device_index, c.trigger_method) for c in cams] == [
        ("a", 0, "manual"), ("b", 2, "manual")]
    assert opencv_camera_factory([("a", 0)])()[0].trigger_method == "none"


# ---------- CLI ----------

def test_cli_defaults():
    a = parse_args([])
    assert (a.mock, a.port, a.host) == (False, 8080, "0.0.0.0")
    assert str(a.ui_dir) == "ui/dist" and str(a.capture_dir) == "captures"
    assert a.camera == []
    assert a.trigger_method == "none"


def test_cli_trigger_method():
    assert parse_args(["--trigger-method", "manual"]).trigger_method == "manual"
    with pytest.raises(SystemExit):
        parse_args(["--trigger-method", "opencv-prop"])


def test_cli_cameras():
    a = parse_args(["--mock", "--camera", "left=0", "--camera", "right=2"])
    assert a.mock and a.camera == [("left", 0), ("right", 2)]
    with pytest.raises(SystemExit):
        parse_args(["--camera", "bad"])
