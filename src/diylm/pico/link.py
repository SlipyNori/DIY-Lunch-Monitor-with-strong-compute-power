"""Host-side serial link to the Pico firmware.

Discovery is by ``hello`` reply (``app == "diylm"``), never by USB VID alone.
"""
import logging
import threading
import time
from typing import Callable, Iterable, Optional

import serial
import serial.tools.list_ports

from diylm.pico import protocol

log = logging.getLogger(__name__)

PICO_VID = 0x2E8A
BAUD = 115200


class PicoDisconnected(Exception):
    """Raised by ``PicoLink.send`` when the link is closed or lost."""


def candidate_ports(ports: Iterable) -> list:
    """Device names of ports whose USB vendor ID is the Raspberry Pi Pico's."""
    return [p.device for p in ports if getattr(p, "vid", None) == PICO_VID]


def probe(port: str, open_serial=serial.Serial, timeout_s: float = 1.0) -> bool:
    """Ping ``port``; True only if a ``hello`` with app "diylm" and our
    PROTOCOL_VERSION arrives in time (other firmware versions are not ours).

    Always closes the port. Only the ping is written.
    """
    try:
        ser = open_serial(port, baudrate=BAUD, timeout=0.1)
    except (serial.SerialException, OSError):
        return False
    try:
        ser.write(protocol.encode({"c": "ping"}))
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            msg = protocol.decode(ser.readline())
            if msg and msg.get("t") == "hello" and msg.get("app") == protocol.APP_ID:
                if msg.get("proto") == protocol.PROTOCOL_VERSION:
                    return True
                log.warning("%s: diylm firmware speaks protocol %r, need %d; redeploy it",
                            port, msg.get("proto"), protocol.PROTOCOL_VERSION)
                return False
        return False
    except (serial.SerialException, OSError):
        return False
    finally:
        try:
            ser.close()
        except Exception:  # noqa: BLE001
            log.debug("close failed during probe", exc_info=True)


def find_pico(list_ports=serial.tools.list_ports.comports,
              open_serial=serial.Serial) -> Optional[str]:
    """Return the first Pico-VID port that answers as our firmware, else None."""
    for port in candidate_ports(list_ports()):
        if probe(port, open_serial=open_serial):
            return port
    return None


class PicoLink:
    """Reader thread plus writer for one Pico serial port."""

    def __init__(self, port: str, on_event: Callable[[dict], None],
                 open_serial=serial.Serial):
        self._port = port
        self._on_event = on_event
        self._open_serial = open_serial
        self._ser = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._connected = False
        self._closing = False

    @property
    def connected(self) -> bool:
        return self._connected

    def start(self) -> None:
        self._ser = self._open_serial(self._port, baudrate=BAUD, timeout=0.1,
                                    write_timeout=1)
        self._connected = True
        self._thread = threading.Thread(target=self._run, name="pico-reader",
                                        daemon=True)
        self._thread.start()

    def _emit(self, event: dict) -> None:
        try:
            self._on_event(event)
        except Exception:  # noqa: BLE001 - a buggy consumer must not kill the link
            log.exception("on_event callback raised")

    def _run(self) -> None:
        ser = self._ser
        while not self._closing:
            try:
                line = ser.readline()
                msg = protocol.decode(line) if line else None
            except Exception:  # noqa: BLE001 - any failure here means the link is unusable
                if not self._closing:
                    log.warning("Pico link lost on %s", self._port, exc_info=True)
                    self._connected = False
                    self._emit({"t": "disconnected"})
                return
            if not line:
                continue
            if msg is None:
                log.debug("ignoring non-protocol line: %r", line[:80])
                continue
            self._emit(msg)

    def send(self, cmd: dict) -> None:
        """Send a command. Only ever writes ``protocol.encode`` output: a raw
        0x03 byte would drop the MicroPython firmware to its REPL (JSON never
        contains it)."""
        data = protocol.encode(cmd)
        with self._lock:
            ser = self._ser
            if not self._connected or ser is None:
                raise PicoDisconnected(self._port)
            try:
                ser.write(data)
            except (serial.SerialException, OSError, ValueError) as exc:
                self._connected = False
                raise PicoDisconnected(self._port) from exc

    def close(self) -> None:
        """Idempotent; stops the reader and closes the port. Emits no event."""
        self._closing = True
        # Do not take the send lock: a write blocked in the OS would hang us.
        # Closing the port from here unblocks it.
        self._connected = False
        ser, self._ser = self._ser, None
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=2)
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001
                log.debug("close failed", exc_info=True)
