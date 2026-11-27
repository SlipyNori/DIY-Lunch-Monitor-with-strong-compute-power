import queue
import time

import pytest
import serial

from diylm.pico.link import (
    PICO_VID,
    PicoDisconnected,
    PicoLink,
    candidate_ports,
    find_pico,
    probe,
)
from diylm.pico.protocol import encode

HELLO = encode({"t": "hello", "app": "diylm", "proto": 1, "fw": "0.1.0"})


class P:
    def __init__(self, device, vid):
        self.device = device
        self.vid = vid


class FakeSerial:
    def __init__(self, lines=(), timeout=0.05):
        self.q = queue.Queue()
        for ln in lines:
            self.q.put(ln)
        self.timeout = timeout
        self.written = []
        self.closed = False
        self._fail = False

    def push(self, line):
        self.q.put(line)

    def fail(self):
        self._fail = True
        self.q.put(None)

    def readline(self):
        if self._fail:
            raise serial.SerialException("unplugged")
        try:
            item = self.q.get(timeout=self.timeout)
        except queue.Empty:
            return b""
        if item is None:
            raise serial.SerialException("unplugged")
        return item

    def write(self, data):
        if self._fail:
            raise serial.SerialException("unplugged")
        self.written.append(data)
        return len(data)

    def close(self):
        self.closed = True


def fake_opener(replies, opened=None):
    def opener(port, baudrate=115200, timeout=None, **kw):
        fs = FakeSerial(replies.get(port, []), timeout=timeout or 0.05)
        if opened is not None:
            opened[port] = fs
        return fs

    return opener


def wait_for(cond, t=2.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_candidate_ports_filters_by_vid():
    ports = [P("A", PICO_VID), P("B", 0x1234), P("C", None)]
    assert candidate_ports(ports) == ["A"]


def test_find_ignores_other_pico_projects():
    ports = [P("COM3", 0x2E8A), P("COM4", 0x2E8A), P("COM5", 0x1234)]
    replies = {"COM3": [b"hi from other project\n"], "COM4": [HELLO]}
    assert find_pico(lambda: ports, open_serial=fake_opener(replies)) == "COM4"


def test_find_returns_none_when_nothing():
    assert find_pico(lambda: [P("X", 0x1234)], open_serial=fake_opener({})) is None


def test_probe_sends_only_ping_skips_boot_text_and_closes():
    opened = {}
    op = fake_opener({"p": [b"boot\n", b"\x00\xff\n", HELLO]}, opened)
    assert probe("p", open_serial=op, timeout_s=1.0) is True
    assert opened["p"].written == [encode({"c": "ping"})]
    assert opened["p"].closed


def test_probe_wrong_app_false_and_closes():
    opened = {}
    bad = encode({"t": "hello", "app": "other", "proto": 1})
    assert probe("p", open_serial=fake_opener({"p": [bad]}, opened), timeout_s=0.3) is False
    assert opened["p"].closed


@pytest.mark.parametrize("hello", [{"t": "hello", "app": "diylm", "proto": 2},
                                   {"t": "hello", "app": "diylm"},
                                   {"t": "hello", "app": "diylm", "proto": "1"}])
def test_probe_requires_matching_protocol_version(hello):
    opened = {}
    assert probe("p", open_serial=fake_opener({"p": [encode(hello)]}, opened),
                 timeout_s=0.3) is False
    assert opened["p"].closed


def test_probe_open_failure_false():
    def opener(*a, **k):
        raise serial.SerialException("busy")

    assert probe("p", open_serial=opener, timeout_s=0.2) is False


def test_probe_closes_on_exception():
    opened = {}

    def opener(port, **kw):
        fs = FakeSerial()
        fs.fail()
        opened[port] = fs
        return fs

    assert probe("p", open_serial=opener, timeout_s=0.2) is False
    assert opened["p"].closed


def test_garbage_lines_skipped_then_event_delivered():
    shot = {"t": "shot", "n": 1}
    fake = FakeSerial([b"\x00\xffjunk\n", b'{"t":"sh', encode(shot)])
    events = []
    link = PicoLink("p", events.append, open_serial=lambda *a, **k: fake)
    link.start()
    assert wait_for(lambda: events == [shot])
    link.close()
    assert events == [shot]


def test_unplug_reports_disconnected_once_and_thread_exits():
    fake = FakeSerial()
    events = []
    link = PicoLink("p", events.append, open_serial=lambda *a, **k: fake)
    link.start()
    fake.fail()
    link._thread.join(timeout=2)
    assert not link._thread.is_alive()
    assert events == [{"t": "disconnected"}]
    assert link.connected is False
    link.close()
    assert events == [{"t": "disconnected"}]


def test_send_after_disconnect_raises_cleanly():
    fake = FakeSerial()
    link = PicoLink("p", lambda e: None, open_serial=lambda *a, **k: fake)
    link.start()
    fake.fail()
    link._thread.join(timeout=2)
    with pytest.raises(PicoDisconnected):
        link.send({"c": "ping"})


def test_send_write_error_raises_picodisconnected():
    fake = FakeSerial()
    link = PicoLink("p", lambda e: None, open_serial=lambda *a, **k: fake)
    link.start()
    fake._fail = True
    with pytest.raises(PicoDisconnected):
        link.send({"c": "ping"})
    link.close()


def test_send_writes_encoded():
    fake = FakeSerial()
    link = PicoLink("p", lambda e: None, open_serial=lambda *a, **k: fake)
    link.start()
    link.send({"c": "ping"})
    link.close()
    assert fake.written == [encode({"c": "ping"})]


def test_close_idempotent_no_disconnected_event_and_stops_thread():
    fake = FakeSerial()
    events = []
    link = PicoLink("p", events.append, open_serial=lambda *a, **k: fake)
    link.start()
    link.close()
    link.close()
    assert not link._thread.is_alive()
    assert fake.closed
    assert events == []
    assert link.connected is False
    with pytest.raises(PicoDisconnected):
        link.send({"c": "ping"})


def test_callback_exception_does_not_kill_link():
    fake = FakeSerial([encode({"t": "a"}), encode({"t": "b"})])
    seen = []

    def cb(ev):
        seen.append(ev)
        raise RuntimeError("buggy consumer")

    link = PicoLink("p", cb, open_serial=lambda *a, **k: fake)
    link.start()
    assert wait_for(lambda: len(seen) == 2)
    assert link.connected
    link.close()


def test_close_returns_while_send_blocked_in_write():
    import threading

    class BlockingWrite(FakeSerial):
        def __init__(self):
            super().__init__()
            self.in_write = threading.Event()
            self.release = threading.Event()

        def write(self, data):
            self.in_write.set()
            self.release.wait(10)
            raise serial.SerialException("closed")

        def close(self):
            super().close()
            self.release.set()

    fake = BlockingWrite()
    link = PicoLink("p", lambda e: None, open_serial=lambda *a, **k: fake)
    link.start()
    errs = []

    def sender():
        try:
            link.send({"c": "ping"})
        except PicoDisconnected as e:
            errs.append(e)

    t = threading.Thread(target=sender)
    t.start()
    assert fake.in_write.wait(2)
    t0 = time.monotonic()
    closer = threading.Thread(target=link.close)
    closer.start()
    closer.join(2)
    assert not closer.is_alive()
    assert time.monotonic() - t0 < 2
    fake.release.set()
    t.join(2)
    assert errs


def test_write_timeout_raises_picodisconnected_and_opens_with_write_timeout():
    kwargs = {}
    fake = FakeSerial()

    def w(data):
        raise serial.SerialTimeoutException("write timeout")

    fake.write = w

    def opener(*a, **k):
        kwargs.update(k)
        return fake

    link = PicoLink("p", lambda e: None, open_serial=opener)
    link.start()
    assert kwargs.get("write_timeout")
    with pytest.raises(PicoDisconnected):
        link.send({"c": "ping"})
    assert link.connected is False
    link.close()


def test_reader_unexpected_exception_reports_disconnected_once():
    fake = FakeSerial()

    def bad():
        raise ValueError("I/O operation on closed file")

    fake.readline = bad
    events = []
    link = PicoLink("p", events.append, open_serial=lambda *a, **k: fake)
    link.start()
    link._thread.join(timeout=2)
    assert not link._thread.is_alive()
    assert events == [{"t": "disconnected"}]
    assert link.connected is False
    link.close()
    assert events == [{"t": "disconnected"}]
