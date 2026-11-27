# Copied from open-flight/openflight @ bc936c1c3b97c617a88465d329f8635face438f3, AGPL-3.0-or-later.
"""Radar reading types (verbatim from OpenFlight ops243.py)."""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class Direction(Enum):
    """Direction of detected object."""

    INBOUND = "inbound"
    OUTBOUND = "outbound"
    UNKNOWN = "unknown"


@dataclass
class SpeedReading:
    """A single speed reading from the radar."""

    speed: float
    direction: Direction
    magnitude: Optional[float] = None
    timestamp: Optional[float] = None
    unit: str = "mph"

