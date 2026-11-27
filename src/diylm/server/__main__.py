"""``python -m diylm.server [--mock] [--port 8080] ...``"""
import argparse
import logging
import signal
import sys
from pathlib import Path

from diylm.server.app import create_app, opencv_camera_factory


def _camera_spec(text: str) -> tuple:
    name, sep, index = text.partition("=")
    if not sep or not name or not index.strip().isdigit():
        raise argparse.ArgumentTypeError(f"expected NAME=INDEX, got {text!r}")
    return name, int(index)


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m diylm.server", description=__doc__)
    p.add_argument("--mock", action="store_true", help="no hardware; simulate_shot makes mock shots")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--ui-dir", type=Path, default=Path("ui/dist"))
    p.add_argument("--capture-dir", type=Path, default=Path("captures"))
    p.add_argument("--camera", type=_camera_spec, action="append", default=[], metavar="NAME=INDEX",
                   help="camera to open in hardware mode (repeatable; default cam1=0)")
    p.add_argument("--trigger-method", choices=["none", "manual"], default="none",
                   help="how cameras enter hardware-trigger mode: 'manual' = already set "
                        "with the vendor's tool (camera_trigger_check.py --method manual "
                        "passed); 'none' (default) = not available, the Pico stays disarmed")
    return p.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    factory = opencv_camera_factory(args.camera or [("cam1", 0)], args.trigger_method)
    app, socketio, runtime = create_app(mock=args.mock, ui_dir=args.ui_dir,
                                        capture_dir=args.capture_dir, camera_factory=factory)

    def stop(signum, _frame):
        logging.getLogger(__name__).info("signal %s: shutting down", signum)
        runtime.shutdown()
        raise SystemExit(0)

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):  # SIGBREAK exists on Windows only
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, stop)
    try:
        socketio.run(app, host=args.host, port=args.port, allow_unsafe_werkzeug=True)
    finally:
        runtime.shutdown()


if __name__ == "__main__":
    main(sys.argv[1:])
