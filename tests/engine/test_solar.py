"""Tests for solar geometry against the committed pvlib reference fixture."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.solar_window_system.engine.model import SiteConfig, Surface
from custom_components.solar_window_system.engine.solar import (
    SunPosition,
    incidence_deg,
    sun_position,
)

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "noaa_reference.json"
SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")


def angular_difference(left: float, right: float) -> float:
    return abs((left - right + 180.0) % 360.0 - 180.0)


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValueError):
        sun_position(SITE, datetime(2026, 6, 21, 11, 30))


def test_timezone_handling_returns_same_instant() -> None:
    instant_utc = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    instant_berlin = instant_utc.astimezone(timezone(timedelta(hours=2)))

    from_utc = sun_position(SITE, instant_utc)
    from_berlin = sun_position(SITE, instant_berlin)

    assert from_utc.elevation_deg == pytest.approx(from_berlin.elevation_deg, abs=1e-9)
    assert angular_difference(from_utc.azimuth_deg, from_berlin.azimuth_deg) < 1e-9


def test_reference_fixture_metadata() -> None:
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    metadata = fixture["metadata"]

    assert metadata["site"]["latitude_deg"] == 50.29
    assert metadata["site"]["longitude_deg"] == 8.87
    assert metadata["tolerance_deg"] == 0.2
    assert "refraction" in metadata["method"].lower()
    assert fixture["cases"]


def test_sun_position_matches_pvlib_geometric_fixture() -> None:
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    tolerance = fixture["metadata"]["tolerance_deg"]
    labels = {case["label"] for case in fixture["cases"]}
    assert any("summer" in label for label in labels)
    assert any("winter" in label for label in labels)
    assert any("sunrise" in label for label in labels)

    for case in fixture["cases"]:
        at = datetime.fromisoformat(case["time_utc"]).astimezone(UTC)
        sun = sun_position(SITE, at)
        assert sun.elevation_deg == pytest.approx(case["elevation_deg"], abs=tolerance), (
            f"{case['label']} elevation"
        )
        assert angular_difference(sun.azimuth_deg, case["azimuth_deg"]) <= tolerance, (
            f"{case['label']} azimuth"
        )


def test_summer_and_winter_solstice_noon_behaviour() -> None:
    summer = sun_position(SITE, datetime(2026, 6, 21, 11, 30, tzinfo=UTC))
    winter = sun_position(SITE, datetime(2026, 12, 21, 11, 30, tzinfo=UTC))

    assert summer.elevation_deg == pytest.approx(63.1, abs=0.2)
    assert winter.elevation_deg == pytest.approx(16.3, abs=0.2)
    assert angular_difference(summer.azimuth_deg, 180.0) < 2.0
    assert angular_difference(winter.azimuth_deg, 180.0) < 2.0
    assert summer.elevation_deg > winter.elevation_deg


def test_azimuth_is_clockwise_from_north() -> None:
    morning = sun_position(SITE, datetime(2026, 6, 21, 4, 0, tzinfo=UTC))
    noon = sun_position(SITE, datetime(2026, 6, 21, 11, 30, tzinfo=UTC))
    evening = sun_position(SITE, datetime(2026, 6, 21, 17, 0, tzinfo=UTC))

    assert 45.0 < morning.azimuth_deg < 90.0
    assert 170.0 < noon.azimuth_deg < 190.0
    assert 250.0 < evening.azimuth_deg < 290.0


def test_night_elevation_is_negative() -> None:
    midnight = sun_position(SITE, datetime(2026, 12, 21, 0, 0, tzinfo=UTC))

    assert midnight.elevation_deg < -30.0


def test_incidence_zero_when_sun_is_on_surface_normal() -> None:
    sun = SunPosition(elevation_deg=30.0, azimuth_deg=180.0)
    surface = Surface(azimuth_deg=180.0, tilt_deg=60.0)

    assert incidence_deg(sun, surface) == pytest.approx(0.0, abs=1e-9)


def test_incidence_90_perpendicular_and_above_90_behind() -> None:
    horizontal = Surface(azimuth_deg=180.0, tilt_deg=0.0)
    horizon_sun = SunPosition(elevation_deg=0.0, azimuth_deg=180.0)
    assert incidence_deg(horizon_sun, horizontal) == pytest.approx(90.0, abs=1e-9)

    vertical_south = Surface(azimuth_deg=180.0, tilt_deg=90.0)
    east_horizon_sun = SunPosition(elevation_deg=0.0, azimuth_deg=90.0)
    assert incidence_deg(east_horizon_sun, vertical_south) == pytest.approx(90.0, abs=1e-9)

    behind_sun = SunPosition(elevation_deg=30.0, azimuth_deg=0.0)
    assert incidence_deg(behind_sun, vertical_south) > 90.0


def test_incidence_horizontal_surface_equals_zenith_angle() -> None:
    sun = SunPosition(elevation_deg=42.0, azimuth_deg=123.0)
    surface = Surface(azimuth_deg=210.0, tilt_deg=0.0)

    assert incidence_deg(sun, surface) == pytest.approx(48.0, abs=1e-9)
    assert not math.isnan(incidence_deg(sun, surface))
