import pytest

from diylm.pico.strobe import DEFAULTS, _check_on_time, exposure_us, schedule, validate


def test_defaults_validate():
    assert validate({}) == DEFAULTS


@pytest.mark.parametrize("bad", [{"flashes": 0}, {"flashes": 9}, {"pulse_us": 51},
    {"spacing_us": 199}, {"lockout_ms": 999}, {"flashes": 8, "pulse_us": 51}])
def test_caps(bad):
    with pytest.raises(ValueError):
        validate(bad)


def test_total_on_time_cap():
    assert validate({"flashes": 8, "pulse_us": 50})["pulse_us"] == 50   # 400 µs: allowed
    with pytest.raises(ValueError, match="on-time"):
        _check_on_time(9, 50)                                             # 450 µs: refused


def test_schedule_and_exposure():
    cfg = validate({})
    assert schedule(cfg) == [20, 620, 1220, 1820]
    assert exposure_us(cfg) == 20 + 3 * 600 + 5 + 50


@pytest.mark.parametrize("bad", [{"flashes": 4.0}, {"flashes": True}, {"pulse_us": "5"},
                                 {"flashes": None}, {"pre_us": 1001}, {"pre_us": -1}])
def test_rejects_bad_values_naming_field(bad):
    field = next(iter(bad))
    with pytest.raises(ValueError, match=field):
        validate(bad)


def test_rejects_unknown_keys():
    with pytest.raises(ValueError, match="pulse_ms"):
        validate({"pulse_ms": 5})


def test_pre_us_bounds_ok():
    assert validate({"pre_us": 0})["pre_us"] == 0
    assert validate({"pre_us": 1000})["pre_us"] == 1000


def test_validate_does_not_mutate_defaults():
    validate({"flashes": 2})
    assert DEFAULTS["flashes"] == 4
