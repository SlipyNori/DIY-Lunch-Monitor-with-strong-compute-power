import random

from diylm.shots import make_mock_shot, shot_to_dict


def test_shot_to_dict_has_ui_fields():
    d = shot_to_dict(make_mock_shot(random.Random(1)))
    for key in ("ball_speed_mph", "estimated_carry_yards", "carry_range",
                "launch_angle_vertical", "spin_rpm", "club", "timestamp"):
        assert key in d
    assert "readings" not in d and "mode" not in d


def test_mock_shot_is_plausible_and_deterministic():
    a, b = make_mock_shot(random.Random(7)), make_mock_shot(random.Random(7))
    assert a.ball_speed_mph == b.ball_speed_mph
    assert 120 <= a.ball_speed_mph <= 175       # driver
    assert a.mode == "mock"
