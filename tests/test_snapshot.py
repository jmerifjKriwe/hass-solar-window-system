"""Tests for the snapshot builder: specs, start freshness, units, clear-sky."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.solar_window_system.config import (
    initial_entry_data,
    parse_entry_data,
)
from custom_components.solar_window_system.const import (
    DEFAULT_ENTITY_IDS,
    DEFAULT_EVAL_INTERVAL_S,
    DOMAIN,
)
from custom_components.solar_window_system.engine.engine import Policy, evaluate
from custom_components.solar_window_system.engine.model import (
    KEY_DAILY_HIGH,
    KEY_DAILY_HIGH_PEAK_AT,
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
    SensorSpec,
    SiteConfig,
    Source,
    indoor_temp_key,
)
from custom_components.solar_window_system.engine.rules import (
    ConditionState,
    Decision,
    RuleKind,
)
from custom_components.solar_window_system.snapshot import (
    DEFAULT_SPECS,
    INDOOR_TEMP_TEMPLATE_KEY,
    SnapshotBuilder,
    SnapshotConfig,
    clear_sky_ghi,
)

SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
STARTED = datetime(2026, 6, 21, 10, 0, tzinfo=UTC)
NOW = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
FRESH = NOW - timedelta(minutes=2)
PEAK_DT = datetime(2026, 6, 21, 13, 0, tzinfo=UTC)


def _default_entity(key: str) -> str:
    value = DEFAULT_ENTITY_IDS[key]
    return value[0] if isinstance(value, tuple) else value


ENTITY_GHI = _default_entity("ghi")
ENTITY_TEMP_OUTDOOR = _default_entity("temp_outdoor")
ENTITY_WIND = _default_entity("wind_kmh")
ENTITY_GUST = _default_entity("gust_kmh")
ENTITY_DAILY_HIGH = _default_entity("daily_high")
ENTITY_PEAK_AT = _default_entity("daily_high_peak_at")
ENTITY_FORECAST = _default_entity("forecast_1h")
ENTITY_WARNING = _default_entity("weather_warning")
ENTITY_MAINTENANCE = _default_entity("maintenance")
ENTITY_INDOOR_W1 = "sensor.indoor_w1"
ENTITY_INDOOR_W2 = "sensor.indoor_w2"


@dataclass
class FakeState:
    state: str
    attributes: dict = field(default_factory=dict)
    last_reported: datetime | None = FRESH
    last_updated: datetime | None = None

    def __post_init__(self) -> None:
        if self.last_updated is None:
            self.last_updated = self.last_reported


class FakeStates:
    def __init__(self, states: dict) -> None:
        self._states = states

    def get(self, entity_id: str) -> FakeState | None:
        return self._states.get(entity_id)


class FakeHass:
    def __init__(self, states: dict) -> None:
        self.states = FakeStates(states)


def fake_state(
    value: str,
    *,
    reported: datetime | None = FRESH,
    unit: str | None = None,
    attrs: dict | None = None,
    updated: datetime | None = None,
) -> FakeState:
    attributes: dict = {}
    if unit is not None:
        attributes["unit_of_measurement"] = unit
    if attrs:
        attributes.update(attrs)
    return FakeState(
        state=value,
        attributes=attributes,
        last_reported=reported,
        last_updated=updated,
    )


def fresh_states(**overrides: FakeState) -> dict:
    states = {
        ENTITY_GHI: fake_state("500", unit="W/m²"),
        ENTITY_TEMP_OUTDOOR: fake_state("21.5", unit="°C"),
        ENTITY_WIND: fake_state("10", unit="km/h"),
        ENTITY_GUST: fake_state("15", unit="km/h"),
        ENTITY_DAILY_HIGH: fake_state("26", unit="°C"),
        ENTITY_PEAK_AT: fake_state("2026-06-21T13:00:00+00:00"),
        # State deliberately differs from in_1h: the v1 binding maps
        # forecast_1h to the state, so the fixture must distinguish them.
        ENTITY_FORECAST: fake_state(
            "21.0", unit="°C", attrs={"in_1h": 22.0, "in_2h": 23.5, "in_3h": 24.0}
        ),
        ENTITY_WARNING: fake_state("off"),
        ENTITY_MAINTENANCE: fake_state("on"),
        ENTITY_INDOOR_W1: fake_state("22.0", unit="°C"),
    }
    states.update(overrides)
    return states


def make_builder(
    states: dict,
    *,
    started_at: datetime | None = STARTED,
    specs: dict | None = None,
    indoor: dict | None = None,
    entity_ids: dict | None = None,
    site: SiteConfig | None = None,
) -> SnapshotBuilder:
    config = SnapshotConfig(
        entity_ids=dict(DEFAULT_ENTITY_IDS) if entity_ids is None else entity_ids,
        indoor_entity_ids={"w1": ENTITY_INDOOR_W1} if indoor is None else indoor,
        site=SITE if site is None else site,
        specs=specs,
        started_at=started_at,
    )
    return SnapshotBuilder(FakeHass(states), config)


def test_const_defaults_and_default_specs() -> None:
    assert DOMAIN == "solar_window_system"
    assert DEFAULT_EVAL_INTERVAL_S == 120
    assert DEFAULT_ENTITY_IDS[KEY_GHI] == ENTITY_GHI
    assert DEFAULT_ENTITY_IDS[KEY_TEMP_OUTDOOR] == ENTITY_TEMP_OUTDOOR
    assert DEFAULT_ENTITY_IDS[KEY_WIND_KMH] == ENTITY_WIND
    assert DEFAULT_ENTITY_IDS[KEY_GUST_KMH] == ENTITY_GUST
    assert DEFAULT_ENTITY_IDS[KEY_DAILY_HIGH] == ENTITY_DAILY_HIGH
    assert DEFAULT_ENTITY_IDS[KEY_DAILY_HIGH_PEAK_AT] == ENTITY_PEAK_AT
    assert DEFAULT_ENTITY_IDS[KEY_FORECAST_1H] == ENTITY_FORECAST
    assert DEFAULT_ENTITY_IDS[KEY_FORECAST_2H] == (ENTITY_FORECAST, "in_2h")
    assert DEFAULT_ENTITY_IDS[KEY_WEATHER_WARNING] == ENTITY_WARNING
    assert DEFAULT_ENTITY_IDS[KEY_MAINTENANCE] == ENTITY_MAINTENANCE

    ghi = DEFAULT_SPECS[KEY_GHI]
    assert ghi.source is Source.MEASURED
    assert ghi.max_age == timedelta(minutes=15)
    assert (ghi.min_value, ghi.max_value) == (0.0, 1400.0)
    assert ghi.clear_sky_max_factor == 1.3

    temp = DEFAULT_SPECS[KEY_TEMP_OUTDOOR]
    assert temp.source is Source.MEASURED
    assert temp.max_age == timedelta(minutes=15)
    assert (temp.min_value, temp.max_value) == (-40.0, 70.0)

    for key in (KEY_WIND_KMH, KEY_GUST_KMH):
        spec = DEFAULT_SPECS[key]
        assert spec.source is Source.MEASURED
        assert spec.max_age == timedelta(minutes=15)
        assert (spec.min_value, spec.max_value) == (0.0, 250.0)

    for key in (KEY_FORECAST_1H, KEY_FORECAST_2H):
        spec = DEFAULT_SPECS[key]
        assert spec.source is Source.FORECAST
        assert spec.max_age == timedelta(hours=3)
        assert (spec.min_value, spec.max_value) == (-40.0, 45.0)

    daily_high = DEFAULT_SPECS[KEY_DAILY_HIGH]
    assert daily_high.source is Source.FORECAST
    assert daily_high.max_age == timedelta(hours=3)
    assert (daily_high.min_value, daily_high.max_value) == (-40.0, 50.0)

    peak_at = DEFAULT_SPECS[KEY_DAILY_HIGH_PEAK_AT]
    assert peak_at.source is Source.FORECAST
    assert peak_at.max_age == timedelta(hours=3)
    assert (peak_at.min_value, peak_at.max_value) == (0.0, 4102444800.0)

    warning_spec = DEFAULT_SPECS[KEY_WEATHER_WARNING]
    assert warning_spec.source is Source.EXTERNAL
    assert warning_spec.max_age == timedelta(hours=6)
    assert (warning_spec.min_value, warning_spec.max_value) == (0.0, 1.0)

    # Persistent helper: no staleness bound (see exemption in snapshot.py).
    maintenance_spec = DEFAULT_SPECS[KEY_MAINTENANCE]
    assert maintenance_spec.source is Source.EXTERNAL
    assert maintenance_spec.max_age is None
    assert (maintenance_spec.min_value, maintenance_spec.max_value) == (0.0, 1.0)

    indoor = DEFAULT_SPECS["indoor_temp:*"]
    assert indoor.source is Source.MEASURED
    assert indoor.max_age == timedelta(minutes=30)
    assert (indoor.min_value, indoor.max_value) == (-40.0, 70.0)


def test_all_signals_resolve_ok_with_sources_and_values() -> None:
    builder = make_builder(fresh_states())
    snapshot = builder.build(NOW)
    readings = snapshot.readings

    assert snapshot.taken_at == NOW

    ghi = readings[KEY_GHI]
    assert ghi.quality is Quality.OK
    assert ghi.source is Source.MEASURED
    assert ghi.value == pytest.approx(500.0)

    temp = readings[KEY_TEMP_OUTDOOR]
    assert temp.quality is Quality.OK
    assert temp.source is Source.MEASURED
    assert temp.value == pytest.approx(21.5)

    assert readings[KEY_WIND_KMH].value == pytest.approx(10.0)
    assert readings[KEY_WIND_KMH].source is Source.MEASURED
    assert readings[KEY_GUST_KMH].value == pytest.approx(15.0)
    assert readings[KEY_GUST_KMH].source is Source.MEASURED

    forecast_1h = readings[KEY_FORECAST_1H]
    assert forecast_1h.quality is Quality.OK
    assert forecast_1h.source is Source.FORECAST
    assert forecast_1h.value == pytest.approx(21.0)

    forecast_2h = readings[KEY_FORECAST_2H]
    assert forecast_2h.quality is Quality.OK
    assert forecast_2h.source is Source.FORECAST
    assert forecast_2h.value == pytest.approx(23.5)

    daily_high = readings[KEY_DAILY_HIGH]
    assert daily_high.quality is Quality.OK
    assert daily_high.source is Source.FORECAST
    assert daily_high.value == pytest.approx(26.0)

    peak_at = readings[KEY_DAILY_HIGH_PEAK_AT]
    assert peak_at.quality is Quality.OK
    assert peak_at.source is Source.FORECAST
    assert peak_at.value == pytest.approx(PEAK_DT.timestamp())

    warning = readings[KEY_WEATHER_WARNING]
    assert warning.quality is Quality.OK
    assert warning.source is Source.EXTERNAL
    assert warning.value == pytest.approx(0.0)

    maintenance = readings[KEY_MAINTENANCE]
    assert maintenance.quality is Quality.OK
    assert maintenance.source is Source.EXTERNAL
    assert maintenance.value == pytest.approx(1.0)

    indoor = readings[indoor_temp_key("w1")]
    assert indoor.quality is Quality.OK
    assert indoor.source is Source.MEASURED
    assert indoor.value == pytest.approx(22.0)


def test_missing_entity_is_missing() -> None:
    states = fresh_states()
    del states[ENTITY_GHI]
    del states[ENTITY_INDOOR_W1]
    readings = make_builder(states).build(NOW).readings

    ghi = readings[KEY_GHI]
    assert ghi.quality is Quality.MISSING
    assert ghi.value is None
    assert ghi.source is Source.MEASURED

    indoor = readings[indoor_temp_key("w1")]
    assert indoor.quality is Quality.MISSING
    assert indoor.value is None


@pytest.mark.parametrize("state_value", ["unavailable", "unknown", "not-a-number", ""])
def test_unavailable_unknown_and_unparseable_are_missing(state_value: str) -> None:
    states = fresh_states(**{ENTITY_TEMP_OUTDOOR: fake_state(state_value, unit="°C")})
    readings = make_builder(states).build(NOW).readings

    temp = readings[KEY_TEMP_OUTDOOR]
    assert temp.quality is Quality.MISSING
    assert temp.value is None


def test_stale_reading_and_stale_precedence_over_invalid() -> None:
    stale_at = NOW - timedelta(minutes=20)

    states = fresh_states(**{ENTITY_TEMP_OUTDOOR: fake_state("21.5", reported=stale_at, unit="°C")})
    readings = make_builder(states).build(NOW).readings
    temp = readings[KEY_TEMP_OUTDOOR]
    assert temp.quality is Quality.STALE
    assert temp.value == pytest.approx(21.5)

    # Stale takes precedence over out-of-range (pinned resolve() ruling).
    states = fresh_states(**{ENTITY_TEMP_OUTDOOR: fake_state("100", reported=stale_at, unit="°C")})
    readings = make_builder(states).build(NOW).readings
    assert readings[KEY_TEMP_OUTDOOR].quality is Quality.STALE


def test_pre_start_state_is_missing_even_if_age_would_pass() -> None:
    started = datetime(2026, 6, 21, 11, 0, tzinfo=UTC)
    reported = datetime(2026, 6, 21, 10, 55, tzinfo=UTC)
    build_now = datetime(2026, 6, 21, 11, 5, tzinfo=UTC)
    states = fresh_states(**{ENTITY_TEMP_OUTDOOR: fake_state("21.5", reported=reported, unit="°C")})
    readings = make_builder(states, started_at=started).build(build_now).readings

    temp = readings[KEY_TEMP_OUTDOOR]
    assert temp.quality is Quality.MISSING
    assert temp.value is None


def test_restored_state_from_before_start_is_missing_not_stale() -> None:
    restored_at = datetime(2026, 6, 20, 10, 0, tzinfo=UTC)
    states = fresh_states(
        **{ENTITY_TEMP_OUTDOOR: fake_state("21.5", reported=restored_at, unit="°C")}
    )
    readings = make_builder(states).build(NOW).readings

    temp = readings[KEY_TEMP_OUTDOOR]
    assert temp.quality is Quality.MISSING
    assert temp.value is None


@pytest.mark.parametrize(("state_value", "expected"), [("on", 1.0), ("off", 0.0)])
def test_maintenance_persistent_helper_exempt_from_start_freshness(
    state_value: str, expected: float
) -> None:
    # A readable persistent-helper state counts as observed even when its
    # timestamp predates builder start and is days old (no staleness verdict).
    reported = datetime(2026, 6, 19, 10, 0, tzinfo=UTC)
    states = fresh_states(**{ENTITY_MAINTENANCE: fake_state(state_value, reported=reported)})
    readings = make_builder(states).build(NOW).readings

    maintenance = readings[KEY_MAINTENANCE]
    assert maintenance.quality is Quality.OK
    assert maintenance.value == pytest.approx(expected)
    assert maintenance.source is Source.EXTERNAL


def test_maintenance_without_timestamp_but_readable_is_ok() -> None:
    states = fresh_states(**{ENTITY_MAINTENANCE: fake_state("on", reported=None, updated=None)})
    readings = make_builder(states).build(NOW).readings

    maintenance = readings[KEY_MAINTENANCE]
    assert maintenance.quality is Quality.OK
    assert maintenance.value == pytest.approx(1.0)


def test_maintenance_missing_or_unavailable_is_missing() -> None:
    states = fresh_states()
    del states[ENTITY_MAINTENANCE]
    readings = make_builder(states).build(NOW).readings
    assert readings[KEY_MAINTENANCE].quality is Quality.MISSING
    assert readings[KEY_MAINTENANCE].value is None

    old_reported = datetime(2026, 6, 19, 10, 0, tzinfo=UTC)
    states = fresh_states(**{ENTITY_MAINTENANCE: fake_state("unavailable", reported=old_reported)})
    readings = make_builder(states).build(NOW).readings
    assert readings[KEY_MAINTENANCE].quality is Quality.MISSING
    assert readings[KEY_MAINTENANCE].value is None


def test_weather_warning_pre_start_still_missing_unlike_maintenance() -> None:
    reported = STARTED - timedelta(minutes=5)
    states = fresh_states(
        **{
            ENTITY_WARNING: fake_state("off", reported=reported),
            ENTITY_MAINTENANCE: fake_state("off", reported=reported),
        }
    )
    readings = make_builder(states).build(NOW).readings

    # Asymmetry pinned: weather_warning keeps the seen gate (age 95min is
    # below its 6h bound, so staleness is not the blocker); the persistent
    # maintenance helper is exempt.
    assert readings[KEY_WEATHER_WARNING].quality is Quality.MISSING
    assert readings[KEY_WEATHER_WARNING].value is None
    assert readings[KEY_MAINTENANCE].quality is Quality.OK
    assert readings[KEY_MAINTENANCE].value == pytest.approx(0.0)


def test_new_report_after_start_makes_key_seen() -> None:
    states = fresh_states(
        **{
            ENTITY_TEMP_OUTDOOR: fake_state(
                "21.5", reported=STARTED - timedelta(minutes=1), unit="°C"
            )
        }
    )
    builder = make_builder(states)
    assert builder.build(NOW).readings[KEY_TEMP_OUTDOOR].quality is Quality.MISSING

    states[ENTITY_TEMP_OUTDOOR] = fake_state("21.5", reported=NOW - timedelta(minutes=1), unit="°C")
    readings = builder.build(NOW).readings
    assert readings[KEY_TEMP_OUTDOOR].quality is Quality.OK
    assert readings[KEY_TEMP_OUTDOOR].value == pytest.approx(21.5)


def test_last_updated_fallback_marks_seen() -> None:
    states = fresh_states(
        **{ENTITY_TEMP_OUTDOOR: fake_state("21.5", reported=None, updated=FRESH, unit="°C")}
    )
    readings = make_builder(states).build(NOW).readings

    temp = readings[KEY_TEMP_OUTDOOR]
    assert temp.quality is Quality.OK
    assert temp.value == pytest.approx(21.5)


def test_future_timestamp_is_invalid() -> None:
    states = fresh_states(
        **{ENTITY_TEMP_OUTDOOR: fake_state("21.5", reported=NOW + timedelta(minutes=5), unit="°C")}
    )
    readings = make_builder(states).build(NOW).readings

    temp = readings[KEY_TEMP_OUTDOOR]
    assert temp.quality is Quality.INVALID
    assert temp.value == pytest.approx(21.5)


@pytest.mark.parametrize(
    ("entity_id", "value", "key"),
    [
        (ENTITY_TEMP_OUTDOOR, "100", KEY_TEMP_OUTDOOR),
        (ENTITY_TEMP_OUTDOOR, "-50", KEY_TEMP_OUTDOOR),
        (ENTITY_GHI, "1500", KEY_GHI),
        (ENTITY_WIND, "300", KEY_WIND_KMH),
        (ENTITY_GUST, "-1", KEY_GUST_KMH),
        (ENTITY_FORECAST, "50", KEY_FORECAST_1H),
        (ENTITY_DAILY_HIGH, "60", KEY_DAILY_HIGH),
        (ENTITY_INDOOR_W1, "100", indoor_temp_key("w1")),
    ],
)
def test_out_of_range_values_are_invalid(entity_id: str, value: str, key: str) -> None:
    unit = "W/m²" if entity_id == ENTITY_GHI else "°C"
    if entity_id in (ENTITY_WIND, ENTITY_GUST):
        unit = "km/h"
    states = fresh_states(**{entity_id: fake_state(value, unit=unit)})
    readings = make_builder(states).build(NOW).readings

    assert readings[key].quality is Quality.INVALID


def test_range_boundary_values_are_ok() -> None:
    states = fresh_states(
        **{
            ENTITY_TEMP_OUTDOOR: fake_state("70", unit="°C"),
            ENTITY_WIND: fake_state("250", unit="km/h"),
        }
    )
    readings = make_builder(states).build(NOW).readings
    assert readings[KEY_TEMP_OUTDOOR].quality is Quality.OK
    assert readings[KEY_WIND_KMH].quality is Quality.OK

    states = fresh_states(**{ENTITY_TEMP_OUTDOOR: fake_state("-40", unit="°C")})
    readings = make_builder(states).build(NOW).readings
    assert readings[KEY_TEMP_OUTDOOR].quality is Quality.OK

    # GHI at the 1400 W/m2 bound at night: no clear-sky value applies.
    night_started = datetime(2026, 6, 21, 22, 0, tzinfo=UTC)
    night_now = datetime(2026, 6, 21, 23, 0, tzinfo=UTC)
    states = fresh_states(
        **{
            ENTITY_GHI: fake_state(
                "1400",
                reported=night_now - timedelta(minutes=2),
                unit="W/m²",
            )
        }
    )
    readings = make_builder(states, started_at=night_started).build(night_now).readings
    assert readings[KEY_GHI].quality is Quality.OK


def test_radiation_far_above_clear_sky_is_suspicious_plausible_is_ok() -> None:
    morning_started = datetime(2026, 6, 21, 4, 0, tzinfo=UTC)
    morning_now = datetime(2026, 6, 21, 4, 30, tzinfo=UTC)
    morning_reported = morning_now - timedelta(minutes=2)

    states = fresh_states(
        **{ENTITY_GHI: fake_state("1200", reported=morning_reported, unit="W/m²")}
    )
    builder = make_builder(states, started_at=morning_started)
    readings = builder.build(morning_now).readings
    assert readings[KEY_GHI].quality is Quality.SUSPICIOUS
    assert readings[KEY_GHI].value == pytest.approx(1200.0)

    states[ENTITY_GHI] = fake_state("10", reported=morning_reported, unit="W/m²")
    readings = builder.build(morning_now).readings
    assert readings[KEY_GHI].quality is Quality.OK


def test_clear_sky_ghi_is_higher_at_altitude() -> None:
    sea = SITE
    high = replace(SITE, elevation_m=2000.0)
    ghi_sea = clear_sky_ghi(sea, NOW)
    ghi_high = clear_sky_ghi(high, NOW)
    assert ghi_sea is not None and ghi_high is not None
    assert ghi_high > ghi_sea
    # Below 3 degrees elevation there is still no clear-sky bound at altitude.
    night = datetime(2026, 6, 21, 22, 0, tzinfo=UTC)
    assert clear_sky_ghi(high, night) is None


def test_clear_sky_plausibility_tolerance_uses_altitude_corrected_value() -> None:
    sea = SITE
    high = replace(SITE, elevation_m=2000.0)
    clear_sea = clear_sky_ghi(sea, NOW)
    clear_high = clear_sky_ghi(high, NOW)
    assert clear_sea is not None and clear_high is not None
    assert clear_sea < clear_high
    # Reading between the sea-level and 2000 m clear-sky bounds is OK at
    # altitude but SUSPICIOUS at sea level: same 1.3 tolerance factor.
    reading_value = 1.3 * clear_sea + 10.0
    assert reading_value < 1.3 * clear_high
    states = fresh_states(
        **{ENTITY_GHI: fake_state(repr(reading_value), reported=FRESH, unit="W/m\u00b2")}
    )
    assert make_builder(states, site=sea).build(NOW).readings[KEY_GHI].quality is Quality.SUSPICIOUS
    assert make_builder(states, site=high).build(NOW).readings[KEY_GHI].quality is Quality.OK

    at_bound_states = fresh_states(
        **{ENTITY_GHI: fake_state(repr(1.3 * clear_high), reported=FRESH, unit="W/m\u00b2")}
    )
    assert (
        make_builder(at_bound_states, site=high).build(NOW).readings[KEY_GHI].quality is Quality.OK
    )


def test_unit_conversions() -> None:
    def build_with(entity_id: str, value: str, unit: str | None):
        states = fresh_states(**{entity_id: fake_state(value, unit=unit)})
        return make_builder(states).build(NOW).readings

    readings = build_with(ENTITY_WIND, "10", "m/s")
    assert readings[KEY_WIND_KMH].quality is Quality.OK
    assert readings[KEY_WIND_KMH].value == pytest.approx(36.0)

    readings = build_with(ENTITY_GUST, "5", "m/s")
    assert readings[KEY_GUST_KMH].value == pytest.approx(18.0)

    readings = build_with(ENTITY_WIND, "36", "km/h")
    assert readings[KEY_WIND_KMH].value == pytest.approx(36.0)

    readings = build_with(ENTITY_WIND, "10", "mph")
    assert readings[KEY_WIND_KMH].quality is Quality.MISSING
    assert readings[KEY_WIND_KMH].value is None

    readings = build_with(ENTITY_TEMP_OUTDOOR, "68", "°F")
    assert readings[KEY_TEMP_OUTDOOR].quality is Quality.OK
    assert readings[KEY_TEMP_OUTDOOR].value == pytest.approx(20.0)

    readings = build_with(ENTITY_TEMP_OUTDOOR, "21.5", None)
    assert readings[KEY_TEMP_OUTDOOR].value == pytest.approx(21.5)

    readings = build_with(ENTITY_TEMP_OUTDOOR, "294", "K")
    assert readings[KEY_TEMP_OUTDOOR].quality is Quality.MISSING

    readings = build_with(ENTITY_GHI, "0.8", "kW/m²")
    assert readings[KEY_GHI].quality is Quality.OK
    assert readings[KEY_GHI].value == pytest.approx(800.0)

    readings = build_with(ENTITY_GHI, "500", None)
    assert readings[KEY_GHI].value == pytest.approx(500.0)

    readings = build_with(ENTITY_GHI, "500", "lux")
    assert readings[KEY_GHI].quality is Quality.MISSING

    readings = build_with(ENTITY_INDOOR_W1, "71.6", "°F")
    assert readings[indoor_temp_key("w1")].value == pytest.approx(22.0)


def test_forecast_2h_attribute_binding_missing_attribute_and_state_fallback() -> None:
    states = fresh_states(**{ENTITY_FORECAST: fake_state("22", unit="°C", attrs={"in_1h": 22.0})})
    readings = make_builder(states).build(NOW).readings
    assert readings[KEY_FORECAST_1H].quality is Quality.OK
    assert readings[KEY_FORECAST_2H].quality is Quality.MISSING
    assert readings[KEY_FORECAST_2H].value is None

    entity_ids = dict(DEFAULT_ENTITY_IDS)
    entity_ids[KEY_FORECAST_2H] = (ENTITY_FORECAST, None)
    readings = make_builder(fresh_states(), entity_ids=entity_ids).build(NOW).readings
    assert readings[KEY_FORECAST_2H].quality is Quality.OK
    assert readings[KEY_FORECAST_2H].value == pytest.approx(21.0)


@pytest.mark.parametrize(
    "state_value",
    [
        "2026-06-21T13:00:00+00:00",
        "2026-06-21T13:00:00Z",
        str(PEAK_DT.timestamp()),
    ],
)
def test_daily_high_peak_at_parsing(state_value: str) -> None:
    states = fresh_states(**{ENTITY_PEAK_AT: fake_state(state_value)})
    readings = make_builder(states).build(NOW).readings

    peak_at = readings[KEY_DAILY_HIGH_PEAK_AT]
    assert peak_at.quality is Quality.OK
    assert peak_at.value == pytest.approx(PEAK_DT.timestamp())


def test_daily_high_peak_at_garbage_is_missing() -> None:
    states = fresh_states(**{ENTITY_PEAK_AT: fake_state("soon")})
    readings = make_builder(states).build(NOW).readings

    peak_at = readings[KEY_DAILY_HIGH_PEAK_AT]
    assert peak_at.quality is Quality.MISSING
    assert peak_at.value is None


def test_binary_keys_on_off_and_other_states() -> None:
    states = fresh_states(
        **{
            ENTITY_WARNING: fake_state("on"),
            ENTITY_MAINTENANCE: fake_state("yes"),
        }
    )
    readings = make_builder(states).build(NOW).readings

    assert readings[KEY_WEATHER_WARNING].value == pytest.approx(1.0)
    assert readings[KEY_WEATHER_WARNING].quality is Quality.OK
    assert readings[KEY_MAINTENANCE].quality is Quality.MISSING
    assert readings[KEY_MAINTENANCE].value is None


def test_custom_spec_overrides_default_max_age() -> None:
    reported = NOW - timedelta(minutes=10)
    states = fresh_states(**{ENTITY_TEMP_OUTDOOR: fake_state("21.5", reported=reported, unit="°C")})

    default_readings = make_builder(states).build(NOW).readings
    assert default_readings[KEY_TEMP_OUTDOOR].quality is Quality.OK

    custom = SensorSpec(
        key=KEY_TEMP_OUTDOOR,
        unit="°C",
        source=Source.MEASURED,
        max_age=timedelta(minutes=5),
        min_value=-40.0,
        max_value=70.0,
    )
    custom_states = fresh_states(
        **{ENTITY_TEMP_OUTDOOR: fake_state("21.5", reported=reported, unit="°C")}
    )
    readings = make_builder(custom_states, specs={KEY_TEMP_OUTDOOR: custom}).build(NOW).readings
    assert readings[KEY_TEMP_OUTDOOR].quality is Quality.STALE


def test_indoor_per_window_missing_window() -> None:
    states = fresh_states()
    # w2 is configured with an entity that has no state at all.
    readings = (
        make_builder(
            states,
            indoor={"w1": ENTITY_INDOOR_W1, "w2": ENTITY_INDOOR_W2},
        )
        .build(NOW)
        .readings
    )

    assert readings[indoor_temp_key("w1")].quality is Quality.OK
    assert readings[indoor_temp_key("w1")].value == pytest.approx(22.0)
    assert readings[indoor_temp_key("w2")].quality is Quality.MISSING


def test_builder_imports_no_rules_or_evaluate() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "solar_window_system"
        / "snapshot.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    modules: list[str] = []
    imported_names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append(alias.name)
                imported_names.append(alias.name.split(".")[-1])
        elif isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")
            for alias in node.names:
                imported_names.append(alias.name)

    assert "evaluate" not in imported_names
    for module in modules:
        assert not module.endswith(".rules"), module
        assert module != "rules", module
        assert not module.endswith(".engine.engine"), module
        assert "homeassistant" not in module.split("."), module


def test_update_bindings_preserves_started_at_and_seen() -> None:
    states = fresh_states()
    states["sensor.other_ghi"] = fake_state(
        "750", reported=STARTED - timedelta(minutes=1), unit="W/m\u00b2"
    )
    builder = make_builder(states)
    first = builder.build(NOW)
    assert first.readings[KEY_GHI].quality is Quality.OK

    new_entity_ids = dict(DEFAULT_ENTITY_IDS)
    new_entity_ids[KEY_GHI] = "sensor.other_ghi"
    builder.update_bindings(new_entity_ids, {"w1": ENTITY_INDOOR_W1})

    assert builder.started_at == STARTED
    readings = builder.build(NOW).readings
    # The ghi key stayed "seen" across the binding swap: the pre-start
    # reading of the new entity resolves (STALE by age) instead of MISSING.
    assert readings[KEY_GHI].value == pytest.approx(750.0)
    assert readings[KEY_GHI].quality is Quality.STALE


def test_update_bindings_swaps_indoor_and_specs_semantics() -> None:
    reported = NOW - timedelta(minutes=10)
    states = fresh_states(
        **{ENTITY_TEMP_OUTDOOR: fake_state("21.5", reported=reported, unit="\u00b0C")}
    )
    custom = SensorSpec(
        key=KEY_TEMP_OUTDOOR,
        unit="\u00b0C",
        source=Source.MEASURED,
        max_age=timedelta(minutes=5),
        min_value=-40.0,
        max_value=70.0,
    )
    builder = make_builder(states, specs={KEY_TEMP_OUTDOOR: custom})
    assert builder.build(NOW).readings[KEY_TEMP_OUTDOOR].quality is Quality.STALE

    # specs=None keeps the current custom specs.
    builder.update_bindings(dict(DEFAULT_ENTITY_IDS), {"w1": ENTITY_INDOOR_W1})
    assert builder.build(NOW).readings[KEY_TEMP_OUTDOOR].quality is Quality.STALE
    assert builder.config.specs == {KEY_TEMP_OUTDOOR: custom}

    # Passing specs replaces them; {} falls back to the default specs.
    builder.update_bindings(dict(DEFAULT_ENTITY_IDS), {"w1": ENTITY_INDOOR_W1}, specs={})
    assert builder.build(NOW).readings[KEY_TEMP_OUTDOOR].quality is Quality.OK


def test_clone_for_config_shares_started_at_and_copies_seen() -> None:
    states = fresh_states()
    states["sensor.indoor_new"] = fake_state(
        "25.0", reported=STARTED - timedelta(minutes=1), unit="\u00b0C"
    )
    builder = make_builder(states)
    builder.build(NOW)
    seen_before = builder.seen
    assert seen_before

    clone_config = SnapshotConfig(
        entity_ids={KEY_GHI: ENTITY_GHI},
        indoor_entity_ids={"w1": "sensor.indoor_new"},
        site=SITE,
        started_at=NOW,
    )
    clone = builder.clone_for_config(clone_config)
    assert clone.started_at == builder.started_at == STARTED
    assert clone.seen == seen_before

    readings = clone.build(NOW).readings
    # Copied seen-set: the pre-start reading of the new indoor entity
    # resolves (STALE by age) instead of MISSING.
    assert readings[indoor_temp_key("w1")].value == pytest.approx(25.0)
    assert readings[indoor_temp_key("w1")].quality is Quality.STALE
    # Building on the clone never touched the live builder.
    assert builder.seen == seen_before


def test_dhi_spec_uses_key_dhi_and_clear_sky_factor() -> None:
    assert KEY_DHI in DEFAULT_SPECS
    assert DEFAULT_SPECS[KEY_DHI].key == KEY_DHI
    # dhi alone (no ghi binding) still gets the clear-sky plausibility bound.
    entity_ids = {KEY_DHI: "sensor.dhi"}
    # Above 1.3 * clear-sky at NOW (~821 W/m2) but inside the spec's range
    # bound, so the clear-sky factor is what marks it SUSPICIOUS.
    states = {"sensor.dhi": fake_state("1200", unit="W/m²")}
    readings = make_builder(states, entity_ids=entity_ids).build(NOW).readings
    assert readings[KEY_DHI].quality is Quality.SUSPICIOUS
    assert readings[KEY_DHI].value == pytest.approx(1200.0)


def test_forecast_fixture_state_and_attribute_are_distinguishable() -> None:
    readings = make_builder(fresh_states()).build(NOW).readings
    assert readings[KEY_FORECAST_1H].value == pytest.approx(21.0)
    assert readings[KEY_FORECAST_2H].value == pytest.approx(23.5)

    entity_ids = dict(DEFAULT_ENTITY_IDS)
    entity_ids[KEY_FORECAST_1H] = (ENTITY_FORECAST, "in_1h")
    readings = make_builder(fresh_states(), entity_ids=entity_ids).build(NOW).readings
    assert readings[KEY_FORECAST_1H].value == pytest.approx(22.0)


def test_unknown_bound_key_is_a_constructor_error() -> None:
    with pytest.raises(ValueError, match="no sensor spec"):
        make_builder(fresh_states(), entity_ids={"mystery": "sensor.x"})

    custom = SensorSpec(
        key="mystery",
        unit="",
        source=Source.MEASURED,
        max_age=timedelta(minutes=15),
        min_value=0.0,
        max_value=10.0,
    )
    states = {"sensor.x": fake_state("1.0")}
    builder = make_builder(states, entity_ids={"mystery": "sensor.x"}, specs={"mystery": custom})
    assert builder.build(NOW).readings["mystery"].quality is Quality.OK

    # update_bindings validates before assigning: the old config survives
    # even when the same call drops the custom spec that covered the key.
    with pytest.raises(ValueError, match="no sensor spec"):
        builder.update_bindings({"mystery": "sensor.x"}, {}, specs={})
    assert builder.config.entity_ids == {"mystery": "sensor.x"}
    assert builder.config.specs == {"mystery": custom}


def test_clear_sky_ghi_golden_value_shared_with_irradiance() -> None:
    from custom_components.solar_window_system.engine.irradiance import (
        clear_sky_ghi as irradiance_clear_sky_ghi,
    )
    from custom_components.solar_window_system.engine.solar import sun_position

    # Pinned golden value: the snapshot plausibility bound must not drift.
    assert clear_sky_ghi(SITE, NOW) == pytest.approx(821.1181622360376, rel=1e-12)
    sun = sun_position(SITE, NOW)
    assert clear_sky_ghi(SITE, NOW) == pytest.approx(
        irradiance_clear_sky_ghi(sun.elevation_deg, elevation_m=SITE.elevation_m)
    )


def test_binary_key_attribute_binding_reads_attribute() -> None:
    states = fresh_states(**{ENTITY_WARNING: fake_state("off", attrs={"active": "on"})})
    entity_ids = dict(DEFAULT_ENTITY_IDS)
    entity_ids[KEY_WEATHER_WARNING] = (ENTITY_WARNING, "active")
    readings = make_builder(states, entity_ids=entity_ids).build(NOW).readings
    assert readings[KEY_WEATHER_WARNING].value == pytest.approx(1.0)
    assert readings[KEY_WEATHER_WARNING].quality is Quality.OK

    entity_ids[KEY_WEATHER_WARNING] = (ENTITY_WARNING, "missing")
    readings = make_builder(states, entity_ids=entity_ids).build(NOW).readings
    assert readings[KEY_WEATHER_WARNING].quality is Quality.MISSING


def test_indoor_custom_spec_template_and_exact_override() -> None:
    reported = NOW - timedelta(minutes=10)
    states = fresh_states(**{ENTITY_INDOOR_W1: fake_state("22.0", reported=reported, unit="°C")})
    template = SensorSpec(
        key=INDOOR_TEMP_TEMPLATE_KEY,
        unit="°C",
        source=Source.MEASURED,
        max_age=timedelta(minutes=5),
        min_value=-40.0,
        max_value=70.0,
    )
    readings = make_builder(states, specs={INDOOR_TEMP_TEMPLATE_KEY: template}).build(NOW).readings
    assert readings[indoor_temp_key("w1")].quality is Quality.STALE

    exact = SensorSpec(
        key=indoor_temp_key("w1"),
        unit="°C",
        source=Source.MEASURED,
        max_age=timedelta(minutes=30),
        min_value=-40.0,
        max_value=70.0,
    )
    readings = (
        make_builder(
            states,
            specs={INDOOR_TEMP_TEMPLATE_KEY: template, indoor_temp_key("w1"): exact},
        )
        .build(NOW)
        .readings
    )
    assert readings[indoor_temp_key("w1")].quality is Quality.OK


# ---------------------------------------------------------------------------
# Integration chain: layered entry -> parse_entry_data -> real SnapshotBuilder
# against real hass states -> engine. These use the pytest-homeassistant hass
# fixture; parse_entry_data supplies the effective indoor_entity_ids map that
# the builder reads, and the builder resolves the actual entity states.


_LAYERED_DEFAULTS = {
    "schwelle_poa_an": 300.0,
    "schwelle_poa_diffus": 100.0,
    "schwelle_poa_c": 250.0,
    "temp_innen_a": 22.0,
    "temp_innen_b": 22.0,
    "temp_innen_c": 22.0,
    "temp_aussen_a": 15.0,
    "temp_aussen_b": 15.0,
    "temp_aussen_c": 15.0,
    "temp_prognose_c": 28.0,
}


def _layered_window(window_id: str, room_id: str | None = None) -> dict:
    window = {
        "window_id": window_id,
        "name": f"Window {window_id}",
        "geometry": {
            "window_id": window_id,
            "azimuth_deg": 180.0,
            "tilt_deg": 90.0,
            "width_m": 1.2,
            "height_m": 1.0,
            "frame_width_m": 0.125,
            "shade_depth_m": 0.0,
            "shade_offset_m": 0.0,
        },
        "kinderschutz": False,
        "start_hour": None,
    }
    if room_id is not None:
        window["room_id"] = room_id
    return window


def _layered_entry(
    *,
    defaults: dict,
    rooms: list[dict] | None = None,
    windows: list[dict],
    indoor: dict | None = None,
) -> dict:
    data = initial_entry_data(
        "Solar Window System",
        latitude_deg=0.0,
        longitude_deg=0.0,
        timezone_name="UTC",
    )
    data["defaults"] = defaults
    data["rooms"] = list(rooms or [])
    data["windows"] = list(windows)
    data["indoor_entity_ids"] = dict(indoor or {})
    return data


def _set_indoor_state(hass, entity_id: str, value: str = "21.0") -> None:
    hass.states.async_set(entity_id, value, {"unit_of_measurement": "°C"})


def _parse_and_build(hass, data: dict):
    parsed = parse_entry_data(data)
    now = datetime.now(UTC)
    config = replace(
        parsed.snapshot_config,
        started_at=now - timedelta(minutes=5),
    )
    snapshot = SnapshotBuilder(hass, config).build(now)
    return parsed, snapshot, now


def _put_site_at_local_noon(data: dict, now: datetime) -> None:
    """Place the site so the sun is at local solar noon at ``now``."""
    site_now_hours = now.hour + now.minute / 60.0
    longitude = ((12.0 - site_now_hours) * 15.0 + 180.0) % 360.0 - 180.0
    data["site"] = {
        "latitude_deg": 0.0,
        "longitude_deg": longitude,
        "elevation_m": 0.0,
        "timezone_name": "UTC",
    }


def _set_default_input_states(hass) -> None:
    values = {
        "sensor.weather_station_solar_radiation": ("500", {"unit_of_measurement": "W/m²"}),
        "sensor.weather_station_outdoor_temperature": ("21.5", {"unit_of_measurement": "°C"}),
        "sensor.weather_station_wind_speed": ("10", {"unit_of_measurement": "km/h"}),
        "sensor.weather_station_wind_gust_speed": ("15", {"unit_of_measurement": "km/h"}),
        "sensor.pirateweather_daytime_high_temperature_0d": (
            "26",
            {"unit_of_measurement": "°C"},
        ),
        "sensor.pirateweather_daytime_high_temperature_time_0d": (
            "2026-06-21T13:00:00+00:00",
            {},
        ),
        "sensor.temperature_forecast_next_hour": (
            "22",
            {"unit_of_measurement": "°C", "in_1h": 22.0, "in_2h": 23.5},
        ),
        "binary_sensor.wetter_schlechtes_wetter": ("off", {}),
        "input_boolean.solar_maintenance_mode": ("off", {}),
    }
    for entity_id, (state, attributes) in values.items():
        hass.states.async_set(entity_id, state, attributes)


async def test_global_indoor_default_reaches_snapshot_reading(hass) -> None:
    _set_indoor_state(hass, "sensor.indoor_global", "21.0")
    data = _layered_entry(
        defaults={**_LAYERED_DEFAULTS, "indoor_entity_id": "sensor.indoor_global"},
        windows=[_layered_window("w1")],
    )
    parsed, snapshot, _ = _parse_and_build(hass, data)

    assert parsed.snapshot_config.indoor_entity_ids == {"w1": "sensor.indoor_global"}
    reading = snapshot.readings[indoor_temp_key("w1")]
    assert reading.source is Source.MEASURED
    assert reading.quality is Quality.OK
    assert reading.value == pytest.approx(21.0)


async def test_room_indoor_overrides_global_default(hass) -> None:
    _set_indoor_state(hass, "sensor.indoor_global", "20.0")
    _set_indoor_state(hass, "sensor.indoor_room", "24.5")
    data = _layered_entry(
        defaults={**_LAYERED_DEFAULTS, "indoor_entity_id": "sensor.indoor_global"},
        rooms=[
            {
                "id": "r1",
                "name": "Room 1",
                "indoor_entity_id": "sensor.indoor_room",
                "overrides": {},
            }
        ],
        windows=[_layered_window("w_room", room_id="r1"), _layered_window("w_global")],
    )
    parsed, snapshot, _ = _parse_and_build(hass, data)

    assert parsed.snapshot_config.indoor_entity_ids == {
        "w_room": "sensor.indoor_room",
        "w_global": "sensor.indoor_global",
    }
    room_reading = snapshot.readings[indoor_temp_key("w_room")]
    assert room_reading.source is Source.MEASURED
    assert room_reading.quality is Quality.OK
    assert room_reading.value == pytest.approx(24.5)
    global_reading = snapshot.readings[indoor_temp_key("w_global")]
    assert global_reading.source is Source.MEASURED
    assert global_reading.quality is Quality.OK
    assert global_reading.value == pytest.approx(20.0)


async def test_window_indoor_overrides_room(hass) -> None:
    _set_indoor_state(hass, "sensor.indoor_global", "20.0")
    _set_indoor_state(hass, "sensor.indoor_room", "24.5")
    _set_indoor_state(hass, "sensor.indoor_window", "26.0")
    data = _layered_entry(
        defaults={**_LAYERED_DEFAULTS, "indoor_entity_id": "sensor.indoor_global"},
        rooms=[
            {
                "id": "r1",
                "name": "Room 1",
                "indoor_entity_id": "sensor.indoor_room",
                "overrides": {},
            }
        ],
        windows=[
            _layered_window("w_window", room_id="r1"),
            _layered_window("w_room", room_id="r1"),
        ],
        indoor={"w_window": "sensor.indoor_window"},
    )
    parsed, snapshot, _ = _parse_and_build(hass, data)

    assert parsed.snapshot_config.indoor_entity_ids == {
        "w_window": "sensor.indoor_window",
        "w_room": "sensor.indoor_room",
    }
    window_reading = snapshot.readings[indoor_temp_key("w_window")]
    assert window_reading.source is Source.MEASURED
    assert window_reading.quality is Quality.OK
    assert window_reading.value == pytest.approx(26.0)
    room_reading = snapshot.readings[indoor_temp_key("w_room")]
    assert room_reading.source is Source.MEASURED
    assert room_reading.quality is Quality.OK
    assert room_reading.value == pytest.approx(24.5)


async def test_window_without_indoor_anywhere_has_no_reading_and_engine_unknown(hass) -> None:
    _set_default_input_states(hass)
    _set_indoor_state(hass, "sensor.indoor_sibling", "25.0")
    data = _layered_entry(
        defaults=dict(_LAYERED_DEFAULTS),
        rooms=[{"id": "r1", "name": "Room 1", "overrides": {}}],
        windows=[
            _layered_window("w_none"),
            _layered_window("w_room", room_id="r1"),
            _layered_window("w_indoor", room_id="r1"),
        ],
        indoor={"w_indoor": "sensor.indoor_sibling"},
    )
    # Put the configured site at local solar noon so the evaluation is daytime.
    _put_site_at_local_noon(data, datetime.now(UTC))
    parsed, snapshot, now = _parse_and_build(hass, data)

    # The configured sibling must not leak its indoor reading to windows
    # that have no indoor entity anywhere in the chain.
    assert parsed.snapshot_config.indoor_entity_ids == {"w_indoor": "sensor.indoor_sibling"}
    for window_id in ("w_none", "w_room"):
        assert indoor_temp_key(window_id) not in snapshot.readings
    sibling = snapshot.readings[indoor_temp_key("w_indoor")]
    assert sibling.quality is Quality.OK
    assert sibling.value == pytest.approx(25.0)

    result = evaluate(snapshot, parsed.engine_config, None, now, Policy.LIVE)
    window = result.windows["w_none"]
    shading = window.rules[RuleKind.SHADING]
    assert shading.raw_decision is Decision.UNKNOWN
    mode5 = next(mode for mode in window.modes if mode.mode == 5)
    assert mode5.state is ConditionState.UNKNOWN
    assert any(
        condition.key == "indoor_above_ziel_b"
        and condition.state is ConditionState.UNKNOWN
        and condition.reason == "missing"
        for condition in mode5.conditions
    )


@pytest.mark.parametrize("state_value", [None, "unavailable"])
async def test_missing_or_unavailable_indoor_entity_resolves_missing(
    hass, state_value: str | None
) -> None:
    entity_id = "sensor.indoor_configured"
    if state_value is not None:
        hass.states.async_set(entity_id, state_value, {"unit_of_measurement": "°C"})
    data = _layered_entry(
        defaults={**_LAYERED_DEFAULTS, "indoor_entity_id": entity_id},
        windows=[_layered_window("w1")],
    )
    now = datetime.now(UTC)
    _put_site_at_local_noon(data, now)
    parsed, snapshot, _ = _parse_and_build(hass, data)

    assert parsed.snapshot_config.indoor_entity_ids == {"w1": entity_id}
    reading = snapshot.readings[indoor_temp_key("w1")]
    assert reading.quality is Quality.MISSING
    assert reading.value is None
    assert reading.source is Source.MEASURED

    # A missing configured indoor entity must reach the engine as UNKNOWN,
    # never as a confirmed decision.
    result = evaluate(snapshot, parsed.engine_config, None, now, Policy.LIVE)
    window = result.windows["w1"]
    mode5 = next(mode for mode in window.modes if mode.mode == 5)
    assert mode5.state is ConditionState.UNKNOWN
    assert any(
        condition.key == "indoor_above_ziel_b" and condition.state is ConditionState.UNKNOWN
        for condition in mode5.conditions
    )


ROOMS_VIEW_JS = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "solar_window_system"
    / "frontend"
    / "rooms-view.js"
)


def test_frontend_signal_catalog_matches_backend_specs() -> None:
    """The panel's SIGNAL_BINDINGS catalog must not drift from DEFAULT_SPECS."""
    js = ROOMS_VIEW_JS.read_text(encoding="utf-8")
    block = js.split("export const SIGNAL_BINDINGS = [", 1)[1].split("\n];", 1)[0]
    entries: dict[str, dict[str, object]] = {}
    for part in re.split(r'\n  \{\n    key: "', block)[1:]:
        key = part.split('"', 1)[0]
        body = part.split("  },", 1)[0]
        source = re.search(r'sourceHint: "([^"]+)"', body)
        assert source is not None, f"missing sourceHint for {key}"
        entries[key] = {
            "sourceHint": source.group(1),
            "optional": "optional: true" in body,
        }
    expected = set(DEFAULT_SPECS) - {INDOOR_TEMP_TEMPLATE_KEY}
    assert set(entries) == expected
    for key, entry in entries.items():
        assert entry["sourceHint"] == DEFAULT_SPECS[key].source.value.upper(), key
        assert entry["optional"] == (key == KEY_DHI), key
