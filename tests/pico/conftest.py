"""Make the Pico firmware importable under CPython.

On the Pico, ``main.py``, ``protocol.py`` and ``strobe.py`` all sit in the
filesystem root, so the firmware does ``import protocol, strobe``. Mirror that
by putting both source folders on ``sys.path``.
"""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIRMWARE_DIR = ROOT / "firmware" / "pico"
SHARED_DIR = ROOT / "src" / "diylm" / "pico"

for _p in (str(FIRMWARE_DIR), str(SHARED_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def load_firmware():
    """Import firmware/pico/main.py under a unique module name (``main`` is too generic)."""
    name = "diylm_pico_firmware_main"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, FIRMWARE_DIR / "main.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module
