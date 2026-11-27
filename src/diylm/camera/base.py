"""Camera interface shared by the capture pipeline."""
from dataclasses import dataclass
from typing import Optional, Protocol, runtime_checkable

import numpy as np


@dataclass(frozen=True)
class Frame:
    image: np.ndarray
    host_time: float
    index: int


class CameraDisconnected(Exception):
    """The camera was unplugged or stopped delivering frames."""


class TriggerUnsupported(Exception):
    """No working hardware-trigger enable method is known for this camera."""


@runtime_checkable
class CameraSource(Protocol):
    name: str

    def open(self) -> None: ...

    def close(self) -> None: ...

    def set_triggered(self, enabled: bool) -> None: ...

    def set_exposure_us(self, us: int) -> bool:
        """Set a fixed (manual) exposure. Returns True if the camera accepted
        it, False if the driver rejected it (the camera keeps running)."""
        ...

    def flush(self) -> None: ...

    def grab(self, timeout_s: float) -> Optional[Frame]: ...
