# shot_to_dict is copied verbatim from open-flight/openflight @ bc936c1c3b97c617a88465d329f8635face438f3
# (src/openflight/server.py), AGPL-3.0-or-later.
"""Shot helpers: UI shot schema and deterministic mock shots."""

import random
from datetime import datetime

from .openflight.clubs.physics import get_club_physics, get_club_simulation_profile
from .openflight.launch_monitor import ClubType, Shot


# Copied from open-flight/openflight @ bc936c1c3b97c617a88465d329f8635face438f3, AGPL-3.0-or-later.
# (src/openflight/server.py, shot_to_dict)
def shot_to_dict(shot: Shot) -> dict:
    """Return the UI shot schema with display-oriented rounding."""
    data = shot.to_dict()
    for log_only_field in ("mode", "readings", "readings_count"):
        data.pop(log_only_field)
    for field, digits in {
        "ball_speed_mph": 1,
        "ball_speed_raw_mph": 1,
        "club_speed_mph": 1,
        "smash_factor": 2,
        "estimated_carry_yards": None,
        "spin_rpm": None,
        "spin_rpm_measured": None,
        "spin_confidence": 2,
        "spin_multipath_fade_hz": 2,
        "spin_snr": 2,
        "spin_modulation_depth": 4,
        "spin_peak_freq_hz": 2,
        "spin_candidate_rpm": None,
        "spin_seam_cycles": 2,
        "spin_phase_rpm": None,
        "spin_phase_snr": 2,
        "spin_phase_agreement_pct": 1,
        "carry_spin_adjusted": None,
    }.items():
        if data[field] is not None:
            data[field] = round(data[field], digits) if digits is not None else round(data[field])
    data["carry_range"] = [round(value) for value in data["carry_range"]]
    return data


def make_mock_shot(rng: random.Random, club: ClubType = ClubType.DRIVER) -> Shot:
    """Build a plausible, seed-deterministic mock shot (mode="mock")."""
    physics = get_club_physics(club)
    profile = get_club_simulation_profile(club)
    avg = physics.average_ball_speed_mph
    ball_speed = min(1.22 * avg, max(0.84 * avg, rng.gauss(avg, profile.ball_speed_std_dev_mph)))
    smash = profile.average_smash + rng.uniform(-0.03, 0.03)
    confidence = round(rng.uniform(0.5, 0.95), 2)
    return Shot(
        ball_speed_mph=ball_speed,
        club_speed_mph=ball_speed / smash,
        timestamp=datetime.now(),
        club=club,
        spin_rpm=max(1000.0, rng.gauss(profile.average_spin_rpm, profile.spin_std_dev_rpm)),
        spin_confidence=0.8,
        launch_angle_vertical=round(max(5.0, rng.gauss(physics.optimal_launch_deg, profile.launch_std_dev_deg)), 1),
        launch_angle_confidence=confidence,
        launch_angle_vertical_confidence=confidence,
        launch_angle_vertical_source="mock",
        mode="mock",
    )
