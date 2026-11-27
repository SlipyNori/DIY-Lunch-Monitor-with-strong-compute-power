"""Go/no-go check: does the camera expose frames on the Pico's trigger pulse?

    uv run python scripts/hardware/camera_trigger_check.py --list
    uv run python scripts/hardware/camera_trigger_check.py --camera 0 [--method auto|manual|<name>]

Tries trigger-enable methods in order (vendor UVC extension unit, OpenCV
property, vendor SDK). For each that reports success it arms the Pico, fires
``test_fire`` 20 times at 1 s intervals, counts frames received within 200 ms
of each ``shot`` event, measures host_time minus event receipt, and checks the
frames show the flash (mean brightness > 2x a no-flash frame). Writes
``captures/trigger_check_report.json``. ``--method manual`` means trigger mode
was already enabled with the vendor's own tool before running.

PASS = missed == 0 and flash_visible_ratio >= 0.95 (see passes_gate).
"""
import argparse
import json
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np

SHOTS = 20
# Keep the gap between commands well under the firmware's 3 s host watchdog
# (HOST_TIMEOUT_MS): the Pico disarms itself when the host goes quiet that long.
INTERVAL_S = 1.0
FRAME_WINDOW_S = 0.2
FLASH_FACTOR = 2.0
NOT_IMPLEMENTED = ("not implemented — fill in from the camera vendor's documentation "
                   "(see docs/hardware/phase1-bringup.md)")


class MethodFailed(Exception):
    pass


@dataclass
class ShotResult:
    frame_received: bool
    latency_s: Optional[float]
    flash_visible: bool


def flash_visible(frame: np.ndarray, dark_frame: np.ndarray) -> bool:
    """Mean brightness of ``frame`` is more than 2x that of the no-flash frame."""
    return float(np.mean(frame)) > FLASH_FACTOR * float(np.mean(dark_frame))


def summarize(method: str, results: List[ShotResult]) -> dict:
    got = [r for r in results if r.frame_received]
    lat = [r.latency_s * 1000.0 for r in got if r.latency_s is not None]
    return {
        "method": method,
        "frames_received": len(got),
        "missed": len(results) - len(got),
        "median_latency_ms": statistics.median(lat) if lat else None,
        "flash_visible_ratio": (sum(r.flash_visible for r in got) / len(got)) if got else 0.0,
    }


class NoDarkReference(Exception):
    pass


def frame_counts(host_time: float, t_fire: float) -> bool:
    """A frame counts for a shot only if captured after test_fire was sent
    and within FRAME_WINDOW_S of it (excludes stale free-running frames)."""
    return t_fire <= host_time <= t_fire + FRAME_WINDOW_S


def capture_dark(cam, attempts: int = 5, timeout_s: float = 1.0) -> np.ndarray:
    """Free-run no-flash reference frame; call BEFORE enabling trigger mode."""
    cam.flush()
    for _ in range(attempts):
        f = cam.grab(timeout_s)
        if f is not None:
            return validate_dark(f.image)
    raise NoDarkReference("no dark reference")


def validate_dark(image) -> np.ndarray:
    if image is None or getattr(image, "size", 0) == 0:
        raise NoDarkReference("no dark reference")
    return image


def safe_disarm(link) -> None:
    """Best effort: never leave the Pico armed when the check ends."""
    try:
        link.send({"c": "disarm"})
    except Exception:  # noqa: BLE001 - the link may already be gone
        pass


def passes_gate(report: dict) -> bool:
    return report["missed"] == 0 and report["flash_visible_ratio"] >= 0.95


class Method:
    name = ""

    def available(self) -> Tuple[bool, str]:
        return True, ""

    def enable(self, cam) -> None:
        raise NotImplementedError


class VendorUvcXuMethod(Method):
    name = "vendor-uvc-xu"

    def available(self):
        return False, NOT_IMPLEMENTED


class OpenCvPropMethod(Method):
    name = "opencv-prop"

    def available(self):
        return hasattr(cv2, "CAP_PROP_TRIGGER"), "cv2.CAP_PROP_TRIGGER missing in this build"

    def enable(self, cam) -> None:
        cap = cam._cap
        if not cap.set(cv2.CAP_PROP_TRIGGER, 1):
            raise MethodFailed("cap.set(CAP_PROP_TRIGGER) returned False")
        if hasattr(cv2, "CAP_PROP_TRIGGER_DELAY"):
            if not cap.set(cv2.CAP_PROP_TRIGGER_DELAY, 0):
                print("  note: CAP_PROP_TRIGGER_DELAY set returned False")


class VendorSdkMethod(Method):
    name = "vendor-sdk"

    def available(self):
        return False, NOT_IMPLEMENTED


class ManualMethod(Method):
    name = "manual"

    def enable(self, cam) -> None:
        print("  manual: assuming trigger mode was enabled with the vendor's tool")


METHODS: List[Method] = [VendorUvcXuMethod(), OpenCvPropMethod(), VendorSdkMethod()]


def select_methods(choice: str) -> List[Method]:
    if choice == "auto":
        return list(METHODS)
    if choice == "manual":
        return [ManualMethod()]
    return [m for m in METHODS if m.name == choice]


def list_cameras(max_index: int = 8) -> List[int]:
    found = []
    for i in range(max_index):
        cap = cv2.VideoCapture(i)
        if cap.isOpened():
            found.append(i)
        cap.release()
    return found


def drain(cam, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        cam.grab(0.05)


def run_shots(cam, link, events, dark_frame) -> List[ShotResult]:
    """Fire SHOTS test shots; ``events`` is a queue.Queue fed by the link callback."""
    import queue

    results = []
    for n in range(SHOTS):
        while not events.empty():
            events.get_nowait()
        cam.flush()
        t_fire = time.monotonic()
        link.send({"c": "test_fire"})
        shot_rx = None
        try:
            while True:
                # 1 s + INTERVAL_S keeps even a missed shot under the 3 s watchdog.
                ev = events.get(timeout=1.0)
                if ev.get("t") == "shot":
                    shot_rx = time.monotonic()
                    break
        except queue.Empty:
            pass
        frame = None
        if shot_rx is not None:
            deadline = t_fire + FRAME_WINDOW_S
            while time.monotonic() < deadline:
                f = cam.grab(max(deadline - time.monotonic(), 0.01))
                if f is not None and frame_counts(f.host_time, t_fire):
                    frame = f
                    break
        if frame is None:
            results.append(ShotResult(False, None, False))
        else:
            results.append(ShotResult(True, frame.host_time - shot_rx,
                                      flash_visible(frame.image, dark_frame)))
        time.sleep(INTERVAL_S)
        print(f"  shot {n + 1}/{SHOTS}: {'frame' if frame is not None else 'MISSED'}")
    return results


def main(argv=None) -> int:
    import queue

    from diylm.camera.opencv_source import OpenCvCamera
    from diylm.pico.link import PicoLink, find_pico

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--list", action="store_true", help="list camera indexes and exit")
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--method", default="auto",
                    choices=["auto", "manual"] + [m.name for m in METHODS])
    ap.add_argument("--exposure-us", type=int, default=2000)
    ap.add_argument("--out", default="captures/trigger_check_report.json")
    args = ap.parse_args(argv)

    if args.list:
        print("cameras:", list_cameras())
        return 0

    port = find_pico()
    if port is None:
        print("FAIL: no diylm Pico found")
        return 2
    events: "queue.Queue[dict]" = queue.Queue()
    link = PicoLink(port, events.put)
    link.start()
    reports = []
    try:
        for method in select_methods(args.method):
            ok, reason = method.available()
            print(f"method {method.name}: {'available' if ok else 'unavailable: ' + reason}")
            if not ok:
                continue
            cam = OpenCvCamera(f"cam{args.camera}", args.camera)
            try:
                cam.open()
                cam.set_exposure_us(args.exposure_us)
                try:
                    dark_img = capture_dark(cam)  # free-run, before trigger mode
                except NoDarkReference as exc:
                    print(f"FAIL: {exc}")
                    reports.append({"method": method.name, "error": str(exc)})
                    return _write(args.out, reports)
                try:
                    method.enable(cam)
                except Exception as exc:  # noqa: BLE001
                    print(f"  enable failed: {exc}")
                    continue
                print("  enable reported success")
                link.send({"c": "config"})
                link.send({"c": "arm"})
                drain(cam, 1.0)
                cam.flush()
                results = run_shots(cam, link, events, dark_img)
                link.send({"c": "disarm"})
                rep = summarize(method.name, results)
                reports.append(rep)
                print(f"  report: {rep}  gate={'PASS' if passes_gate(rep) else 'FAIL'}")
                if passes_gate(rep):
                    break
            finally:
                cam.close()
    finally:
        safe_disarm(link)
        link.close()

    return _write(args.out, reports)


def _write(out_path: str, reports: list) -> int:
    if not reports:
        print("FAIL: no method could be tried")
        return 1
    scored = [r for r in reports if "error" not in r]
    best = (max(scored, key=lambda r: (passes_gate(r), r["frames_received"]))
            if scored else reports[0])
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(best, indent=2))
    print(f"wrote {out}")
    return 0 if "error" not in best and passes_gate(best) else 1


if __name__ == "__main__":
    sys.exit(main())
