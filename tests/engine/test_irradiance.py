"""Tests for POA irradiance (Erbs decomposition and Hay-Davies sky diffuse)."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.solar_window_system.engine.irradiance import (
    SOLAR_CONSTANT_WM2,
    PoaIrradiance,
    _extraterrestrial_normal_wm2,
    clearness_index,
    poa_irradiance,
)
from custom_components.solar_window_system.engine.model import SiteConfig, Surface
from custom_components.solar_window_system.engine.solar import (
    SunPosition,
    sun_position,
)

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "irradiance_reference.json"
SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")


def load_fixture() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def make_sun(case: dict[str, object]) -> SunPosition:
    sun_data = case["sun"]
    assert isinstance(sun_data, dict)
    return SunPosition(
        elevation_deg=float(sun_data["elevation_deg"]),
        azimuth_deg=float(sun_data["azimuth_deg"]),
        day_of_year=int(case["day_of_year"]),
    )


def make_surface(case: dict[str, object]) -> Surface:
    surface_data = case["surface"]
    assert isinstance(surface_data, dict)
    return Surface(
        azimuth_deg=float(surface_data["azimuth_deg"]),
        tilt_deg=float(surface_data["tilt_deg"]),
    )


def test_fixture_metadata() -> None:
    fixture = load_fixture()
    metadata = fixture["metadata"]

    assert metadata["pvlib_version"] == "0.16.1"
    assert metadata["site"]["latitude_deg"] == 50.29
    assert metadata["site"]["longitude_deg"] == 8.87
    assert metadata["tolerance_haydavies_wm2"] == 1.0
    assert fixture["erbs_cases"]
    assert fixture["haydavies_cases"]
    assert fixture["low_sun_cases"]


def test_sun_position_carries_day_of_year() -> None:
    sun = sun_position(SITE, datetime(2026, 6, 21, 11, 30, tzinfo=UTC))
    assert sun.day_of_year == 172


def test_extraterrestrial_normal_falls_back_to_solar_constant_and_validates_day() -> None:
    assert _extraterrestrial_normal_wm2(None) == pytest.approx(SOLAR_CONSTANT_WM2)
    for bad_day in (-1, 0, 367):
        with pytest.raises(ValueError):
            _extraterrestrial_normal_wm2(bad_day)


def test_poa_dataclass_exposes_diffuse_sum() -> None:
    poa = PoaIrradiance(
        beam_wm2=10.0,
        sky_diffuse_wm2=20.0,
        ground_reflected_wm2=5.0,
        total_wm2=35.0,
        low_sun=False,
    )

    assert poa.diffuse_wm2 == pytest.approx(25.0)


def test_erbs_reference_cases_match_pvlib() -> None:
    fixture = load_fixture()
    cases = fixture["erbs_cases"]
    assert {float(case["surface"]["azimuth_deg"]) for case in cases} >= {90.0, 180.0, 270.0}

    for case in cases:
        expected = case["expected"]
        poa = poa_irradiance(
            ghi=float(case["ghi_wm2"]),
            dhi=None,
            sun=make_sun(case),
            surface=make_surface(case),
            albedo=float(case["albedo"]),
        )

        assert poa.low_sun is False, case["label"]
        assert poa.beam_wm2 is not None
        assert poa.total_wm2 is not None
        assert poa.beam_wm2 == pytest.approx(float(expected["beam_wm2"]), abs=0.1), case["label"]
        assert poa.sky_diffuse_wm2 == pytest.approx(float(expected["sky_diffuse_wm2"]), abs=1.0), (
            case["label"]
        )
        assert poa.ground_reflected_wm2 == pytest.approx(
            float(expected["ground_reflected_wm2"]), abs=0.01
        ), case["label"]
        assert poa.total_wm2 == pytest.approx(float(expected["total_wm2"]), abs=1.1), case["label"]


def test_haydavies_sky_diffuse_matches_pvlib_within_one_wm2() -> None:
    fixture = load_fixture()
    max_deviation = 0.0

    for case in fixture["haydavies_cases"]:
        expected = case["expected"]
        poa = poa_irradiance(
            ghi=float(case["ghi_wm2"]),
            dhi=float(case["dhi_wm2"]),
            sun=make_sun(case),
            surface=make_surface(case),
            albedo=float(case["albedo"]),
        )

        deviation = abs(poa.sky_diffuse_wm2 - float(expected["sky_diffuse_wm2"]))
        max_deviation = max(max_deviation, deviation)
        assert deviation <= 1.0, f"{case['label']}: {deviation:.4f} W/m2"
        assert poa.beam_wm2 is not None
        assert poa.beam_wm2 == pytest.approx(float(expected["beam_wm2"]), abs=0.1), case["label"]
        assert poa.ground_reflected_wm2 == pytest.approx(
            float(expected["ground_reflected_wm2"]), abs=0.01
        ), case["label"]
        assert poa.total_wm2 is not None
        assert poa.total_wm2 == pytest.approx(float(expected["total_wm2"]), abs=1.1), case["label"]

    assert max_deviation <= 1.0


def test_south_east_west_facades_react_to_sun_direction() -> None:
    morning_sun = SunPosition(elevation_deg=32.6, azimuth_deg=91.8, day_of_year=172)
    afternoon_sun = SunPosition(elevation_deg=21.9, azimuth_deg=280.8, day_of_year=172)
    east = Surface(azimuth_deg=90.0, tilt_deg=90.0)
    south = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    west = Surface(azimuth_deg=270.0, tilt_deg=90.0)

    east_morning = poa_irradiance(600.0, 100.0, morning_sun, east)
    west_morning = poa_irradiance(600.0, 100.0, morning_sun, west)
    south_noon = poa_irradiance(850.0, 120.0, SunPosition(63.1, 181.9, 172), south)
    east_afternoon = poa_irradiance(500.0, 90.0, afternoon_sun, east)
    west_afternoon = poa_irradiance(500.0, 90.0, afternoon_sun, west)

    assert east_morning.beam_wm2 is not None and east_morning.beam_wm2 > 0.0
    assert west_morning.beam_wm2 == 0.0
    assert west_morning.diffuse_wm2 > 0.0
    assert south_noon.beam_wm2 is not None and south_noon.beam_wm2 > 0.0
    assert west_afternoon.beam_wm2 is not None and west_afternoon.beam_wm2 > 0.0
    assert east_afternoon.beam_wm2 == 0.0
    assert east_afternoon.diffuse_wm2 > 0.0


def test_sun_behind_facade_has_zero_beam_but_positive_diffuse() -> None:
    sun = SunPosition(elevation_deg=30.0, azimuth_deg=180.0, day_of_year=355)
    north = Surface(azimuth_deg=0.0, tilt_deg=90.0)

    poa = poa_irradiance(ghi=500.0, dhi=100.0, sun=sun, surface=north)

    assert poa.low_sun is False
    assert poa.beam_wm2 == 0.0
    assert poa.sky_diffuse_wm2 > 0.0
    assert poa.ground_reflected_wm2 > 0.0
    assert poa.total_wm2 is not None
    assert poa.total_wm2 == pytest.approx(poa.diffuse_wm2)


def test_low_sun_fixture_cases_use_isotropic_guard() -> None:
    fixture = load_fixture()
    for case in fixture["low_sun_cases"]:
        expected = case["expected"]
        dhi_value = case.get("dhi_wm2")
        poa = poa_irradiance(
            ghi=float(case["ghi_wm2"]),
            dhi=None if dhi_value is None else float(dhi_value),
            sun=make_sun(case),
            surface=make_surface(case),
            albedo=float(case["albedo"]),
        )

        assert poa.low_sun is True, case["label"]
        assert poa.beam_wm2 is None, case["label"]
        assert poa.total_wm2 is None, case["label"]
        assert poa.sky_diffuse_wm2 == pytest.approx(float(expected["sky_diffuse_wm2"]), abs=0.01), (
            case["label"]
        )
        assert poa.ground_reflected_wm2 == pytest.approx(
            float(expected["ground_reflected_wm2"]), abs=0.01
        ), case["label"]
        assert poa.diffuse_wm2 == pytest.approx(poa.sky_diffuse_wm2 + poa.ground_reflected_wm2)


def test_elevation_below_three_degrees_is_low_sun() -> None:
    sun = SunPosition(elevation_deg=2.0, azimuth_deg=180.0, day_of_year=172)
    south = Surface(azimuth_deg=180.0, tilt_deg=90.0)

    poa = poa_irradiance(ghi=15.0, dhi=8.0, sun=sun, surface=south, albedo=0.2)

    assert poa.low_sun is True
    assert poa.beam_wm2 is None
    assert poa.total_wm2 is None
    assert poa.sky_diffuse_wm2 == pytest.approx(8.0 * (1.0 + math.cos(math.radians(90.0))) / 2.0)
    assert poa.ground_reflected_wm2 == pytest.approx(15.0 * 0.2 * 0.5)


def test_elevation_exactly_three_degrees_uses_normal_path() -> None:
    sun = SunPosition(elevation_deg=3.0, azimuth_deg=180.0, day_of_year=172)
    south = Surface(azimuth_deg=180.0, tilt_deg=90.0)

    poa = poa_irradiance(ghi=20.0, dhi=8.0, sun=sun, surface=south)

    assert poa.low_sun is False
    assert poa.beam_wm2 is not None
    assert poa.total_wm2 is not None


def test_night_with_zero_ghi_uses_low_sun_guard() -> None:
    night_sun = SunPosition(elevation_deg=-20.0, azimuth_deg=0.0, day_of_year=355)
    south = Surface(azimuth_deg=180.0, tilt_deg=90.0)

    poa = poa_irradiance(ghi=0.0, dhi=None, sun=night_sun, surface=south)

    assert poa.low_sun is True
    assert poa.beam_wm2 is None
    assert poa.sky_diffuse_wm2 == 0.0
    assert poa.ground_reflected_wm2 == 0.0
    assert poa.total_wm2 is None


def test_below_horizon_with_positive_ghi_uses_low_sun_guard() -> None:
    sun = SunPosition(elevation_deg=-1.0, azimuth_deg=180.0, day_of_year=355)
    south = Surface(azimuth_deg=180.0, tilt_deg=90.0)

    poa = poa_irradiance(ghi=5.0, dhi=2.0, sun=sun, surface=south)

    assert poa.low_sun is True
    assert poa.beam_wm2 is None
    assert poa.total_wm2 is None
    assert poa.sky_diffuse_wm2 == pytest.approx(2.0 * 0.5)


def test_dhi_greater_than_ghi_raises() -> None:
    sun = SunPosition(elevation_deg=40.0, azimuth_deg=180.0, day_of_year=172)
    south = Surface(azimuth_deg=180.0, tilt_deg=90.0)

    with pytest.raises(ValueError):
        poa_irradiance(ghi=100.0, dhi=101.0, sun=sun, surface=south)


@pytest.mark.parametrize(
    ("ghi", "dhi", "albedo"),
    [
        (-1.0, None, 0.2),
        (100.0, -1.0, 0.2),
        (100.0, None, -0.1),
        (100.0, None, 1.1),
        (float("nan"), None, 0.2),
        (float("inf"), None, 0.2),
        (100.0, float("nan"), 0.2),
        (100.0, float("inf"), 0.2),
        (100.0, None, float("nan")),
    ],
)
def test_invalid_numeric_inputs_raise(ghi: float, dhi: float | None, albedo: float) -> None:
    sun = SunPosition(elevation_deg=40.0, azimuth_deg=180.0, day_of_year=172)
    south = Surface(azimuth_deg=180.0, tilt_deg=90.0)

    with pytest.raises(ValueError):
        poa_irradiance(ghi=ghi, dhi=dhi, sun=sun, surface=south, albedo=albedo)


def test_clearness_index_matches_spec_formula() -> None:
    ghi = 800.0
    elevation = 63.13859077041805
    sin_el = math.sin(math.radians(elevation))
    air_mass = 1.0 / (sin_el + 0.50572 * (6.07995 + elevation) ** -1.6364)
    ghi_clear = 1353.0 * 0.7 ** (air_mass**0.678) * sin_el
    expected = min(ghi / ghi_clear, 1.0)

    assert clearness_index(ghi, elevation) == pytest.approx(expected)
    assert expected < 1.0
    assert clearness_index(2000.0, elevation) == 1.0


def test_clearness_index_below_three_degrees_is_none() -> None:
    assert clearness_index(500.0, 2.999) is None
    assert clearness_index(500.0, 0.0) is None
    assert clearness_index(500.0, -10.0) is None


def test_clearness_index_at_three_degrees_and_zero_ghi_are_defined() -> None:
    at_three = clearness_index(20.0, 3.0)
    assert at_three is not None
    assert 0.0 < at_three <= 1.0
    assert clearness_index(0.0, 45.0) == 0.0


@pytest.mark.parametrize(
    ("ghi", "elevation"),
    [
        (-1.0, 45.0),
        (float("nan"), 45.0),
        (float("inf"), 45.0),
        (100.0, float("nan")),
        (100.0, float("inf")),
    ],
)
def test_clearness_index_rejects_non_finite_or_negative(ghi: float, elevation: float) -> None:
    with pytest.raises(ValueError):
        clearness_index(ghi, elevation)


def test_non_finite_angles_raise() -> None:
    south = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    good_sun = SunPosition(elevation_deg=40.0, azimuth_deg=180.0, day_of_year=172)

    with pytest.raises(ValueError):
        poa_irradiance(100.0, 20.0, SunPosition(float("nan"), 180.0), south)
    with pytest.raises(ValueError):
        poa_irradiance(100.0, 20.0, SunPosition(40.0, float("inf")), south)
    with pytest.raises(ValueError):
        poa_irradiance(100.0, 20.0, good_sun, Surface(float("nan"), 90.0))
    with pytest.raises(ValueError):
        poa_irradiance(100.0, 20.0, good_sun, Surface(180.0, float("inf")))
