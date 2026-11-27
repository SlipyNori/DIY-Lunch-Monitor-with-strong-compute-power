"""Strobe configuration, safety caps and flash schedule.

Runs unchanged under CPython and MicroPython (no imports needed).
"""

DEFAULTS = {"flashes": 4, "spacing_us": 600, "pulse_us": 5, "lockout_ms": 1500, "pre_us": 20}

# field -> (min, max); None means unbounded on that side.
_LIMITS = {
    "flashes": (1, 8),
    "pulse_us": (1, 50),
    "spacing_us": (200, 5000),
    "lockout_ms": (1000, None),
    "pre_us": (0, 1000),
}

MAX_ON_TIME_US = 400


def _check_on_time(flashes, pulse_us):
    """Refuse configurations whose total on-time per shot exceeds the cap."""
    total = flashes * pulse_us
    if total > MAX_ON_TIME_US:
        raise ValueError(
            "on-time %d us (flashes * pulse_us) exceeds %d us" % (total, MAX_ON_TIME_US)
        )


def validate(cfg):
    """Merge ``cfg`` onto DEFAULTS and check every cap; return the new dict."""
    out = dict(DEFAULTS)
    for key in cfg:
        if key not in DEFAULTS:
            raise ValueError("unknown field: %s" % key)
        out[key] = cfg[key]
    for key in _LIMITS:
        value = out[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("%s must be an integer" % key)
        lo, hi = _LIMITS[key]
        if value < lo or (hi is not None and value > hi):
            raise ValueError("%s=%d outside allowed range %s..%s" % (key, value, lo, hi))
    _check_on_time(out["flashes"], out["pulse_us"])
    return out


def schedule(cfg):
    """Flash start offsets in microseconds from the trigger."""
    return [cfg["pre_us"] + i * cfg["spacing_us"] for i in range(cfg["flashes"])]


def exposure_us(cfg):
    """Exposure window needed to capture every flash, in microseconds."""
    return cfg["pre_us"] + (cfg["flashes"] - 1) * cfg["spacing_us"] + cfg["pulse_us"] + 50
