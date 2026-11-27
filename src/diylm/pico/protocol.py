"""Line protocol shared by the Pico firmware and the host.

Newline-delimited compact JSON. Runs unchanged under CPython and MicroPython:
only ``json`` is imported.

Events (Pico -> host) carry a ``"t"`` key, commands (host -> Pico) a ``"c"`` key.
"""
import json

PROTOCOL_VERSION = 1
APP_ID = "diylm"


def encode(msg):
    """Encode a message dict as compact JSON followed by a newline."""
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


def decode(line):
    """Decode one line; return a dict, or None for anything that is not ours.

    None is returned for blank lines, boot banners, partial/cut lines,
    non-UTF-8 bytes, non-objects, and objects that have neither or both of
    ``"t"`` and ``"c"``.
    """
    try:
        text = line.decode("utf-8").strip()
    except (UnicodeError, AttributeError):
        return None
    if not text:
        return None
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    if ("t" in obj) == ("c" in obj):
        return None
    return obj
