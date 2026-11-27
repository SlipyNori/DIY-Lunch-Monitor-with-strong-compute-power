import random

from diylm.openflight.launch_monitor import summarize_shots
from diylm.session import SessionState
from diylm.shots import make_mock_shot, shot_to_dict


def test_empty_stats_match_openflight():
    s = SessionState(mode="mock")
    assert s.stats() == summarize_shots([], "mock")
    assert s.shots() == []


def test_three_shot_stats_match_openflight():
    rng = random.Random(3)
    shots = [make_mock_shot(rng) for _ in range(3)]
    s = SessionState(mode="mock")
    added = [s.add_shot(shot) for shot in shots]
    assert [d["shot_number"] for d in added] == [1, 2, 3]
    assert added == [shot_to_dict(shot) for shot in shots]
    assert s.shots() == added
    assert s.stats() == summarize_shots(shots, "mock")
    assert s.stats()["shot_count"] == 3


def test_clear_empties_session_and_numbering_continues():
    rng = random.Random(4)
    s = SessionState(mode="mock")
    s.add_shot(make_mock_shot(rng))
    s.add_shot(make_mock_shot(rng))
    s.clear()
    assert s.shots() == []
    assert s.stats() == summarize_shots([], "mock")
    # Like OpenFlight, clearing rows does not reset the session shot sequence.
    assert s.add_shot(make_mock_shot(rng))["shot_number"] == 3
