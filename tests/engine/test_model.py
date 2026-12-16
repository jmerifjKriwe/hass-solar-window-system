"""Tests for the pure-Python engine core model and data quality resolution."""

from __future__ import annotations

import ast
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.solar_window_system.engine.model import (
    KEY_DAILY_HIGH,
    KEY_DHI,
    KEY_FORECAST_1H,
    KEY_FORECAST_2H,
    KEY_GHI,
    KEY_GUST_KMH,
    KEY_MAINTENANCE,
    KEY_TEMP_OUTDOOR,
    KEY_WEATHER_WARNING,
    KEY_WIND_KMH,
    Quality,
    Reading,
    ResolvedReading,
    SensorSpec,
    SiteConfig,
    Snapshot,
    Source,
    Surface,
    indoor_temp_key,
    resolve,
)

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def make_spec(**overrides: object) -> SensorSpec:
    values: dict[str, object] = {
        "key": "ghi",
        "unit": "W/m2",
        "source": Source.MEASURED,
        "max_age": timedelta(minutes=10),
        "min_value": 0.0,
        "max_value": 1400.0,
    }
    values.update(overrides)
    return SensorSpec(**values)  # type: ignore[arg-type]


def make_reading(**overrides: object) -> Reading:
    values: dict[str, object] = {
        "value": 500.0,
        "observed_at": NOW - timedelta(minutes=1),
        "source": Source.MEASURED,
    }
    values.update(overrides)
    return Reading(**values)  # type: ignore[arg-type]


def test_enum_members() -> None:
    assert {member.name for member in Source} == {
        "MEASURED",
        "FORECAST",
        "MODEL",
        "ARCHIVE",
        "EXTERNAL",
    }
    assert {member.name for member in Quality} == {
        "OK",
        "STALE",
        "MISSING",
        "INVALID",
        "SUSPICIOUS",
    }


def test_valid_reading_resolves_ok() -> None:
    reading = make_reading()
    resolved = resolve(reading, make_spec(), NOW)

    assert resolved == ResolvedReading(
        value=500.0,
        quality=Quality.OK,
        source=Source.MEASURED,
        observed_at=NOW - timedelta(minutes=1),
    )


def test_none_reading_and_none_value_are_missing() -> None:
    spec = make_spec()

    resolved_none = resolve(None, spec, NOW)
    assert resolved_none.quality is Quality.MISSING
    assert resolved_none.value is None
    assert resolved_none.source is Source.MEASURED
    assert resolved_none.observed_at is None

    resolved_value_none = resolve(make_reading(value=None), spec, NOW)
    assert resolved_value_none.quality is Quality.MISSING
    assert resolved_value_none.value is None


def test_future_observed_at_is_invalid() -> None:
    reading = make_reading(observed_at=NOW + timedelta(seconds=1))
    resolved = resolve(reading, make_spec(), NOW)

    assert resolved.quality is Quality.INVALID
    assert resolved.value == 500.0


def test_missing_timestamp_with_value_is_invalid() -> None:
    resolved = resolve(make_reading(observed_at=None), make_spec(), NOW)

    assert resolved.quality is Quality.INVALID
    assert resolved.value == 500.0


def test_stale_when_age_exceeds_max_age() -> None:
    spec = make_spec(max_age=timedelta(minutes=10))

    stale = resolve(make_reading(observed_at=NOW - timedelta(minutes=10, seconds=1)), spec, NOW)
    assert stale.quality is Quality.STALE
    assert stale.value == 500.0

    at_limit = resolve(make_reading(observed_at=NOW - timedelta(minutes=10)), spec, NOW)
    assert at_limit.quality is Quality.OK


def test_no_max_age_never_stale() -> None:
    spec = make_spec(max_age=None)
    resolved = resolve(make_reading(observed_at=NOW - timedelta(days=365)), spec, NOW)
    assert resolved.quality is Quality.OK
    assert resolved.value == 500.0


@pytest.mark.parametrize("bad_value", [math.nan, math.inf, -math.inf, -0.1, 1400.1])
def test_non_finite_or_out_of_range_is_invalid_and_never_clamped(bad_value: float) -> None:
    resolved = resolve(make_reading(value=bad_value), make_spec(), NOW)

    assert resolved.quality is Quality.INVALID
    if math.isnan(bad_value):
        assert math.isnan(resolved.value)
    else:
        assert resolved.value == bad_value


def test_ghi_above_clear_sky_factor_is_suspicious_and_raw_value_kept() -> None:
    spec = make_spec(clear_sky_max_factor=1.2)
    reading = make_reading(value=1200.0)

    suspicious = resolve(reading, spec, NOW, clear_sky=900.0)
    assert suspicious.quality is Quality.SUSPICIOUS
    assert suspicious.value == 1200.0

    at_threshold = resolve(make_reading(value=1080.0), spec, NOW, clear_sky=900.0)
    assert at_threshold.quality is Quality.OK


def test_clear_sky_check_requires_factor_and_clear_sky_value() -> None:
    reading = make_reading(value=1300.0)

    assert resolve(reading, make_spec(clear_sky_max_factor=None), NOW, clear_sky=900.0).quality is (
        Quality.OK
    )
    assert resolve(reading, make_spec(clear_sky_max_factor=1.2), NOW, clear_sky=None).quality is (
        Quality.OK
    )
    assert resolve(reading, make_spec(clear_sky_max_factor=1.2), NOW).quality is Quality.OK


def test_resolved_reading_preserves_source_and_timestamp() -> None:
    observed_at = NOW - timedelta(minutes=2)
    reading = Reading(
        value=12.5,
        observed_at=observed_at,
        source=Source.FORECAST,
    )
    resolved = resolve(reading, make_spec(source=Source.FORECAST), NOW)

    assert resolved.quality is Quality.OK
    assert resolved.source is Source.FORECAST
    assert resolved.observed_at == observed_at


def test_stale_precedes_nan_and_over_clear_sky() -> None:
    stale_at = NOW - timedelta(minutes=11)
    spec = make_spec(clear_sky_max_factor=1.2)

    stale_nan = resolve(
        make_reading(value=math.nan, observed_at=stale_at), spec, NOW, clear_sky=900.0
    )
    assert stale_nan.quality is Quality.STALE
    assert math.isnan(stale_nan.value)

    stale_too_high = resolve(
        make_reading(value=1300.0, observed_at=stale_at), spec, NOW, clear_sky=900.0
    )
    assert stale_too_high.quality is Quality.STALE
    assert stale_too_high.value == 1300.0


@pytest.mark.parametrize(
    ("constant", "expected"),
    [
        (KEY_GHI, "ghi"),
        (KEY_DHI, "dhi"),
        (KEY_TEMP_OUTDOOR, "temp_outdoor"),
        (KEY_WIND_KMH, "wind_kmh"),
        (KEY_GUST_KMH, "gust_kmh"),
        (KEY_FORECAST_1H, "forecast_1h"),
        (KEY_FORECAST_2H, "forecast_2h"),
        (KEY_DAILY_HIGH, "daily_high"),
        (KEY_WEATHER_WARNING, "weather_warning"),
        (KEY_MAINTENANCE, "maintenance"),
    ],
)
def test_canonical_reading_keys(constant: str, expected: str) -> None:
    assert constant == expected


def test_indoor_temp_key_is_per_window() -> None:
    assert indoor_temp_key("eg_wz_sued1") == "indoor_temp:eg_wz_sued1"
    assert indoor_temp_key("a") != indoor_temp_key("b")


def test_snapshot_holds_taken_at_and_readings() -> None:
    resolved = resolve(make_reading(), make_spec(), NOW)
    snapshot = Snapshot(taken_at=NOW, readings={"ghi": resolved})

    assert snapshot.taken_at == NOW
    assert snapshot.readings["ghi"] == resolved


def test_surface_geometry_fields() -> None:
    surface = Surface(azimuth_deg=180.0, tilt_deg=90.0)

    assert surface.azimuth_deg == 180.0
    assert surface.tilt_deg == 90.0


def test_site_config_elevation_defaults_validates_and_is_last_field() -> None:
    default = SiteConfig(latitude_deg=50.0, longitude_deg=8.0)
    assert default.elevation_m == 0.0
    # Positional compatibility: timezone stays third, elevation is last.
    positional = SiteConfig(50.0, 8.0, "Europe/Berlin")
    assert positional.timezone_name == "Europe/Berlin"
    assert positional.elevation_m == 0.0
    with_elevation = SiteConfig(
        latitude_deg=50.0, longitude_deg=8.0, timezone_name="UTC", elevation_m=1234.5
    )
    assert with_elevation.elevation_m == 1234.5
    # Inclusive bounds.
    assert SiteConfig(50.0, 8.0, elevation_m=-500.0).elevation_m == -500.0
    assert SiteConfig(50.0, 8.0, elevation_m=9000.0).elevation_m == 9000.0
    for bad in (math.nan, math.inf, -math.inf, -500.1, 9000.1):
        with pytest.raises(ValueError, match="elevation_m"):
            SiteConfig(latitude_deg=50.0, longitude_deg=8.0, elevation_m=bad)


def test_site_config_stores_elevation_as_float() -> None:
    from_string = SiteConfig(50.0, 8.0, elevation_m="1234.5")  # type: ignore[arg-type]
    from_int = SiteConfig(50.0, 8.0, elevation_m=100)

    assert from_string.elevation_m == 1234.5
    assert isinstance(from_string.elevation_m, float)
    assert from_int.elevation_m == 100.0
    assert isinstance(from_int.elevation_m, float)


def test_engine_package_has_no_homeassistant_imports() -> None:
    engine_dir = (
        Path(__file__).resolve().parents[2] / "custom_components" / "solar_window_system" / "engine"
    )
    offending: list[str] = []
    for path in sorted(engine_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(name == "homeassistant" or name.startswith("homeassistant.") for name in names):
                offending.append(f"{path.name}:{node.lineno}")

    assert offending == []
