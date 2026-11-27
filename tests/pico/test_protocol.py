import ast
import inspect

import pytest

from diylm.pico import protocol, strobe
from diylm.pico.protocol import decode, encode


def test_roundtrip():
    msg = {"t": "shot", "id": 3, "src": "sound", "trig_us": 10, "flash_us": [30, 630], "exp_us": 700}
    assert decode(encode(msg)) == msg
    assert encode(msg).endswith(b"\n")


@pytest.mark.parametrize("line", [b"", b"\r\n", b"MicroPython v1.24 on 2026", b"{bad", b"[1,2]", b'{"x":1}', b'{"t":"sh'])
def test_garbage_is_ignored(line):
    assert decode(line) is None


@pytest.mark.parametrize("line", [b"\xff\xfe{\"t\":\"armed\"}\n", b'{"t":"armed","c":"arm"}\n', b'{}\n'])
def test_non_utf8_and_ambiguous_ignored(line):
    assert decode(line) is None


def test_decode_accepts_crlf():
    assert decode(b'{"t":"armed"}\r\n') == {"t": "armed"}
    assert decode(b'{"c":"ping"}\r\n') == {"c": "ping"}


def test_constants():
    assert protocol.PROTOCOL_VERSION == 1
    assert protocol.APP_ID == "diylm"


def test_micropython_safe_imports():
    for mod in (protocol, strobe):
        tree = ast.parse(inspect.getsource(mod))
        names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                 for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert names <= {"json", None}
