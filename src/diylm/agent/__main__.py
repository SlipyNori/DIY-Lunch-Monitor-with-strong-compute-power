"""Agent entry point: poll for the dock, with a tray icon if pystray exists."""
import logging
import threading

import serial.tools.list_ports

from diylm.agent.dock_watch import BackendController, DockWatcher
from diylm.pico.link import probe

log = logging.getLogger("diylm.agent")


def _poll(watcher: DockWatcher, quit_evt: threading.Event) -> None:
    while not quit_evt.wait(1.0):
        watcher.tick()


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ctl = BackendController()
    watcher = DockWatcher(serial.tools.list_ports.comports, probe, ctl.start, ctl.stop)
    quit_evt = threading.Event()
    try:
        import pystray
        from PIL import Image, ImageDraw
    except ImportError:
        log.warning("pystray not installed; running headless")
        try:
            _poll(watcher, quit_evt)
        except KeyboardInterrupt:
            pass
        finally:
            ctl.stop()
        return

    img = Image.new("RGB", (64, 64), "#1b5e20")
    ImageDraw.Draw(img).ellipse((16, 16, 48, 48), fill="white")

    def toggle(icon, item):
        watcher.paused = not watcher.paused

    def quit_(icon, item):
        quit_evt.set()
        icon.stop()

    icon = pystray.Icon(
        "diylm", img, "DIY Launch Monitor",
        pystray.Menu(
            pystray.MenuItem("Pause auto-start", toggle, checked=lambda i: watcher.paused),
            pystray.MenuItem("Quit", quit_)))
    t = threading.Thread(target=_poll, args=(watcher, quit_evt), daemon=True)
    t.start()
    try:
        icon.run()
    finally:
        quit_evt.set()
        t.join(timeout=3)
        ctl.stop()


if __name__ == "__main__":
    main()
