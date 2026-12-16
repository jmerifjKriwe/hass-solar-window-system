"""Tests for the rule chain, config validation, debounce and policies."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.solar_window_system.engine.engine import (
    EngineState,
    Policy,
    RuleKind,
    SystemConfig,
    WindowConfig,
    effective_threshold,
    effective_thresholds,
    evaluate,
    threshold_factor,
)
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
    ResolvedReading,
    SiteConfig,
    Snapshot,
    Source,
    indoor_temp_key,
)
from custom_components.solar_window_system.engine.rules import (
    ConditionState,
    Decision,
    ModeResult,
    RuleState,
)
from custom_components.solar_window_system.engine.window import WindowGeometry

SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
NOW = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)  # local 13:30 CEST, high summer sun
WINDOW_ID = "w"

T = ConditionState.TRUE
F = ConditionState.FALSE
U = ConditionState.UNKNOWN
ON = Decision.ON
OFF = Decision.OFF
UNKNOWN = Decision.UNKNOWN


def make_window(*, azimuth_deg: float = 180.0, **overrides: object) -> WindowConfig:
    window_id = str(overrides.pop("window_id", WINDOW_ID))
    geometry = WindowGeometry(
        window_id=window_id,
        azimuth_deg=azimuth_deg,
        width_m=1.2,
        height_m=1.0,
        frame_width_m=0.125,
    )
    values: dict[str, object] = {
        "window_id": window_id,
        "name": "Test window",
        "geometry": geometry,
        "schwelle_poa_an": 1000.0,
        "schwelle_poa_diffus": 1000.0,
        "schwelle_poa_c": 1000.0,
        "temp_innen_a": 26.0,
        "temp_innen_b": 26.0,
        "temp_innen_c": 26.0,
        "temp_aussen_a": 35.0,
        "temp_aussen_b": 35.0,
        "temp_aussen_c": 35.0,
        "temp_prognose_c": 35.0,
        "kinderschutz": False,
        "start_hour": None,
    }
    values.update(overrides)
    return WindowConfig(**values)  # type: ignore[arg-type]


def make_config(*windows: WindowConfig, **overrides: object) -> SystemConfig:
    if not windows:
        windows = (make_window(),)
    site = overrides.pop("site", SITE)
    return SystemConfig(site=site, windows=tuple(windows), **overrides)  # type: ignore[arg-type]


def make_snapshot(
    now: datetime = NOW,
    *,
    source_ghi: Source = Source.MEASURED,
    source_dhi: Source = Source.MEASURED,
    values: dict[str, float | ResolvedReading | None] | None = None,
    drop: tuple[str, ...] = (),
) -> Snapshot:
    defaults: dict[str, float] = {
        KEY_GHI: 800.0,
        KEY_DHI: 100.0,
        KEY_TEMP_OUTDOOR: 20.0,
        KEY_WIND_KMH: 5.0,
        KEY_GUST_KMH: 10.0,
        KEY_FORECAST_1H: 22.0,
        KEY_FORECAST_2H: 23.0,
        KEY_DAILY_HIGH: 25.0,
        KEY_DAILY_HIGH_PEAK_AT: now.timestamp() + 3600.0,
        KEY_WEATHER_WARNING: 0.0,
        KEY_MAINTENANCE: 0.0,
        indoor_temp_key(WINDOW_ID): 20.0,
    }

    def source_for(key: str) -> Source:
        if key == KEY_GHI:
            return source_ghi
        if key == KEY_DHI:
            return source_dhi
        if key in (KEY_FORECAST_1H, KEY_FORECAST_2H, KEY_DAILY_HIGH, KEY_DAILY_HIGH_PEAK_AT):
            return Source.FORECAST
        if key in (KEY_WEATHER_WARNING, KEY_MAINTENANCE):
            return Source.EXTERNAL
        return Source.MEASURED

    readings: dict[str, ResolvedReading] = {
        key: ResolvedReading(
            value=value, quality=Quality.OK, source=source_for(key), observed_at=now
        )
        for key, value in defaults.items()
    }
    for key, override in (values or {}).items():
        if override is None:
            readings.pop(key, None)
        elif isinstance(override, ResolvedReading):
            readings[key] = override
        else:
            readings[key] = ResolvedReading(
                value=float(override),
                quality=Quality.OK,
                source=source_for(key),
                observed_at=now,
            )
    for key in drop:
        readings.pop(key, None)
    return Snapshot(taken_at=now, readings=readings)


def step(
    snapshot: Snapshot,
    config: SystemConfig,
    state: EngineState | None = None,
    policy: Policy = Policy.LIVE,
    now: datetime | None = None,
):
    return evaluate(snapshot, config, state, now or snapshot.taken_at, policy)


def mode_of(result, mode: int, window_id: str = WINDOW_ID) -> ModeResult:
    return result.windows[window_id].modes[mode]


def pre_stable_state(now: datetime, window_id: str = WINDOW_ID) -> EngineState:
    return EngineState(
        rules={(window_id, kind): RuleState() for kind in RuleKind},
        wind_stable_since=now - timedelta(minutes=20),
        wind_stable=True,
        last_eval_at=now - timedelta(minutes=2),
    )


def wind_values(now: datetime = NOW, **overrides: object) -> dict[str, float | None]:
    values: dict[str, float | None] = {
        KEY_GHI: 40.0,
        KEY_DHI: 30.0,
        KEY_TEMP_OUTDOOR: 25.0,
        KEY_WIND_KMH: 10.0,
        KEY_GUST_KMH: 20.0,
        KEY_FORECAST_1H: 18.0,
        KEY_FORECAST_2H: 17.0,
        KEY_DAILY_HIGH: 25.0,
        KEY_DAILY_HIGH_PEAK_AT: now.timestamp() - 60.0,
        indoor_temp_key(WINDOW_ID): 24.0,
    }
    values.update(overrides)  # type: ignore[arg-type]
    return values


# ---------------------------------------------------------------------------
# Config, factors, thresholds and start_hour


@pytest.mark.parametrize(
    ("field_name", "bad_value"),
    [
        ("preset_factor", 1.5),
        ("sensitivity", 0.49),
        ("sensitivity", 2.01),
        ("children_factor", 0.29),
        ("children_factor", 1.51),
        ("temp_offset", -5.1),
        ("temp_offset", 5.1),
        ("hysterese", -0.1),
        ("hysterese", 3.1),
        ("preheat_margin", -0.1),
        ("preheat_margin", 3.1),
        ("cooling_release_threshold", 199.0),
        ("cooling_release_threshold", 601.0),
        ("thermal_forecast_threshold", 23.9),
        ("thermal_forecast_threshold", 38.1),
        ("thermal_indoor_min", 17.9),
        ("thermal_indoor_min", 28.1),
        ("eval_interval", timedelta(0)),
        ("debounce_shading_on", timedelta(seconds=-1)),
        ("wind_stable_delay", timedelta(seconds=-1)),
    ],
)
def test_system_config_rejects_out_of_range_values(field_name: str, bad_value: object) -> None:
    with pytest.raises(ValueError):
        make_config(**{field_name: bad_value})


def test_system_config_accepts_range_boundaries() -> None:
    config = make_config(
        sensitivity=0.5,
        children_factor=0.3,
        temp_offset=-5.0,
        hysterese=0.0,
        preheat_margin=3.0,
        cooling_release_threshold=200.0,
        thermal_forecast_threshold=38.0,
        thermal_indoor_min=18.0,
    )
    assert config.sensitivity == 0.5
    assert config.hysterese == 0.0


@pytest.mark.parametrize(
    ("azimuth", "expected"),
    [
        (118.0, 7),
        (28.0, 8),
        (208.0, 9),
        (298.0, 11),
        (180.0, 9),
        (0.0, 9),
        # Float azimuths near a bucket resolve to it; outside tolerance they do not.
        (118.4, 7),
        (117.6, 7),
        (28.4, 8),
        (207.8, 9),
        (298.2, 11),
        (29.0, 9),
    ],
)
def test_start_hour_default_resolves_from_azimuth(azimuth: float, expected: int) -> None:
    assert make_window(azimuth_deg=azimuth).start_hour == expected


def test_start_hour_explicit_and_invalid() -> None:
    assert make_window(start_hour=6).start_hour == 6
    with pytest.raises(ValueError):
        make_window(start_hour=24)
    with pytest.raises(ValueError):
        make_window(start_hour=-1)
    with pytest.raises(ValueError):
        make_window(schwelle_poa_an=-1.0)


def test_kinderschutz_flag_uses_children_factor() -> None:
    protected = make_window(
        window_id="kind",
        schwelle_poa_an=400.0,
        schwelle_poa_diffus=300.0,
        schwelle_poa_c=250.0,
        kinderschutz=True,
    )
    assert protected.kinderschutz is True
    config = make_config(protected, children_factor=0.8)
    assert effective_threshold(400.0, config, protected) == round(400.0 * 0.8)


def test_threshold_factor_effective_threshold_and_kinderschutz() -> None:
    normal = make_window(schwelle_poa_an=400.0, schwelle_poa_diffus=300.0, schwelle_poa_c=250.0)
    kinderschutz = make_window(
        window_id="kind",
        schwelle_poa_an=400.0,
        schwelle_poa_diffus=300.0,
        schwelle_poa_c=250.0,
        kinderschutz=True,
    )
    config = make_config(
        normal, kinderschutz, preset_factor=1.2, sensitivity=0.8, children_factor=0.8
    )

    assert threshold_factor(config) == pytest.approx(1.5)
    assert effective_threshold(400.0, config, normal) == round(400.0 * 1.5)
    assert effective_threshold(400.0, config, kinderschutz) == round(400.0 * 1.5 * 0.8)
    direct, diffuse, heat = effective_thresholds(config, kinderschutz)
    assert direct == round(400.0 * 1.5 * 0.8)
    assert diffuse == round(300.0 * 1.5 * 0.8)
    assert heat == round(250.0 * 1.5 * 0.8)


def test_kinderschutz_effective_threshold_changes_mode4_result() -> None:
    window_regular = make_window(
        schwelle_poa_an=400.0,
        temp_innen_a=22.0,
        temp_aussen_a=30.0,
    )
    window_schutz = make_window(
        window_id="kind",
        schwelle_poa_an=400.0,
        temp_innen_a=22.0,
        temp_aussen_a=30.0,
        kinderschutz=True,
    )
    config_regular = make_config(
        window_regular, preset_factor=1.2, sensitivity=0.8, children_factor=0.8
    )
    config_schutz = make_config(
        window_schutz, preset_factor=1.2, sensitivity=0.8, children_factor=0.8
    )
    values = {indoor_temp_key(WINDOW_ID): 24.0}
    snapshot = make_snapshot(values=values)
    snapshot_schutz = make_snapshot(values={indoor_temp_key("kind"): 24.0})

    # Regular effective threshold 600 W/m2 > total 484.7 -> mode 4 false.
    regular = step(snapshot, config_regular)
    assert mode_of(regular, 4).state is F
    assert regular.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is OFF

    # Kinderschutz effective threshold round(480) W/m2 passes via the 60% secondary branch.
    protected = step(snapshot_schutz, config_schutz)
    assert mode_of(protected, 4, "kind").state is T


# ---------------------------------------------------------------------------
# Modes 0, 1, 7, O1/O2


def _active_solar_window(**overrides: object) -> WindowConfig:
    defaults: dict[str, object] = {
        "schwelle_poa_an": 300.0,
        "temp_innen_a": 22.0,
        "temp_aussen_a": 30.0,
    }
    defaults.update(overrides)
    return make_window(**defaults)


def test_mode0_maintenance_active_turns_all_raw_outputs_off() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 24.0,
            KEY_MAINTENANCE: 1.0,
        }
    )

    result = step(snapshot, config)

    assert mode_of(result, 0).state is T
    for kind in RuleKind:
        rule = result.windows[WINDOW_ID].rules[kind]
        assert rule.raw_decision is OFF
        assert rule.trace.code == "maintenance"
    assert result.engine_state.last_eval_at == NOW


def test_mode0_maintenance_missing_yields_unknown_for_all() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0},
        drop=(KEY_MAINTENANCE,),
    )

    result = step(snapshot, config)

    assert mode_of(result, 0).state is U
    for kind in RuleKind:
        rule = result.windows[WINDOW_ID].rules[kind]
        assert rule.raw_decision is UNKNOWN
        assert rule.trace.code == "maintenance"


def test_mode1_weather_warning_active_turns_all_raw_outputs_off() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 24.0,
            KEY_WEATHER_WARNING: 1.0,
        }
    )

    result = step(snapshot, config)

    assert mode_of(result, 1).state is T
    for kind in RuleKind:
        rule = result.windows[WINDOW_ID].rules[kind]
        assert rule.raw_decision is OFF
        assert rule.trace.code == "weather_warning"


def test_mode1_weather_warning_unavailable_is_unknown_and_never_invented() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0},
        drop=(KEY_WEATHER_WARNING,),
    )

    result = step(snapshot, config)

    assert mode_of(result, 1).state is U
    for kind in RuleKind:
        rule = result.windows[WINDOW_ID].rules[kind]
        assert rule.raw_decision is UNKNOWN
        assert rule.trace.code == "weather_warning"


def test_mode4_solar_direct_triggers_with_physical_visibility_and_clearness() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0})

    result = step(snapshot, config)
    mode4 = mode_of(result, 4)
    rule = result.windows[WINDOW_ID].rules[RuleKind.SHADING]

    assert mode4.state is T
    assert rule.raw_decision is ON
    assert rule.trace.code == "solar_direct"
    assert rule.trace.mode == 4
    assert any(c.key == "clearness_index" and c.state is T for c in mode4.conditions)
    assert any(c.key == "visible" and c.state is T for c in mode4.conditions)


def test_mode4_uses_secondary_threshold_branch_and_kt_gate() -> None:
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0})
    # Beam 354.4 <= 400, total 484.7 > 400 and beam > 0.6*400 = 240 -> true.
    secondary = make_config(
        make_window(schwelle_poa_an=400.0, temp_innen_a=22.0, temp_aussen_a=30.0)
    )
    assert mode_of(step(snapshot, secondary), 4).state is T

    # Threshold 500 is above both beam and total -> false.
    too_high = make_config(
        make_window(schwelle_poa_an=500.0, temp_innen_a=22.0, temp_aussen_a=30.0)
    )
    assert mode_of(step(snapshot, too_high), 4).state is F

    # Low GHI keeps kt <= 0.35 even with a tiny threshold.
    dim = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0, KEY_GHI: 200.0, KEY_DHI: 40.0})
    low_threshold = make_config(
        make_window(schwelle_poa_an=10.0, temp_innen_a=22.0, temp_aussen_a=30.0)
    )
    low_result = step(dim, low_threshold)
    assert mode_of(low_result, 4).state is F
    assert any(
        c.key == "clearness_index" and c.state is F for c in mode_of(low_result, 4).conditions
    )


def test_mode4_requires_physical_visibility() -> None:
    north = make_window(
        azimuth_deg=0.0,
        schwelle_poa_an=10.0,
        temp_innen_a=22.0,
        temp_aussen_a=30.0,
    )
    config = make_config(north)
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0})

    result = step(snapshot, config)
    mode4 = mode_of(result, 4)
    assert mode4.state is F
    assert any(c.key == "visible" and c.state is F for c in mode4.conditions)


def test_o1_daily_high_never_triggers_or_blocks_solar_direct() -> None:
    config = make_config(_active_solar_window())
    cold = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 15.0,
            KEY_TEMP_OUTDOOR: 15.0,
            KEY_DAILY_HIGH: 45.0,
        }
    )
    cold_result = step(cold, config)
    assert mode_of(cold_result, 4).state is F
    assert all(c.key != "daily_high" for c in mode_of(cold_result, 4).conditions)

    # One valid measured temperature can satisfy O1, independent of daily_high.
    outdoor_only = make_config(
        make_window(
            schwelle_poa_an=300.0,
            temp_innen_a=22.0,
            temp_aussen_a=15.0,
        )
    )
    outdoor_snapshot = make_snapshot(
        values={KEY_TEMP_OUTDOOR: 20.0},
        drop=(indoor_temp_key(WINDOW_ID),),
    )
    assert mode_of(step(outdoor_snapshot, outdoor_only), 4).state is T


def test_o1_indoor_missing_outdoor_not_exceeding_yields_unknown() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(
        values={KEY_TEMP_OUTDOOR: 20.0},
        drop=(indoor_temp_key(WINDOW_ID),),
    )
    result = step(snapshot, config)
    assert mode_of(result, 4).state is U
    # Unknown mode 4 blocks an OFF aggregation result for shading.
    shading = result.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading.raw_decision is UNKNOWN


def test_o1_indoor_missing_forces_mode4_unknown_even_without_solar_load() -> None:
    # Solar load is false at the default 1000 W/m2 threshold, but the missing
    # measured indoor temperature still makes the mandatory thermal criterion UNKNOWN.
    config = make_config(make_window())
    snapshot = make_snapshot(
        values={KEY_TEMP_OUTDOOR: 20.0},
        drop=(indoor_temp_key(WINDOW_ID),),
    )
    assert mode_of(step(snapshot, config), 4).state is U


def test_inconsistent_dhi_above_ghi_makes_load_unusable() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0, KEY_GHI: 300.0, KEY_DHI: 400.0}
    )
    result = step(snapshot, config)
    assert result.windows[WINDOW_ID].load is None
    assert mode_of(result, 4).state is U


def test_mode5_diffuse_heat_and_scenario_b() -> None:
    window = make_window(
        schwelle_poa_diffus=100.0,
        temp_innen_b=22.0,
        temp_aussen_b=15.0,
    )
    config = make_config(window)
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0})

    result = step(snapshot, config)
    assert mode_of(result, 5).state is T
    shading = result.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading.raw_decision is ON
    assert shading.trace.code == "diffuse_heat"
    assert shading.trace.mode == 5

    disabled = step(snapshot, make_config(window, scenario_b=False))
    assert mode_of(disabled, 5).state is F
    assert disabled.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is OFF


def test_temp_offset_is_applied_to_goal_thresholds() -> None:
    config = make_config(
        make_window(schwelle_poa_diffus=100.0, temp_innen_b=22.0, temp_aussen_b=15.0),
        temp_offset=0.5,
    )
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0})

    result = step(snapshot, config)
    cond = next(c for c in mode_of(result, 5).conditions if c.key == "indoor_above_ziel_b")
    assert cond.threshold == pytest.approx(22.5)
    assert cond.value == 24.0
    assert cond.state is T


def test_mode5_missing_ghi_load_is_unknown() -> None:
    config = make_config(
        make_window(schwelle_poa_diffus=100.0, temp_innen_b=22.0, temp_aussen_b=15.0)
    )
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0},
        drop=(KEY_GHI,),
    )
    result = step(snapshot, config)
    assert mode_of(result, 5).state is U
    assert result.windows[WINDOW_ID].load is None
    assert result.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is UNKNOWN


def test_missing_dhi_uses_erbs_but_keeps_load() -> None:
    config = make_config(
        make_window(schwelle_poa_diffus=50.0, temp_innen_b=22.0, temp_aussen_b=15.0)
    )
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0},
        drop=(KEY_DHI,),
    )
    result = step(snapshot, config)
    assert result.windows[WINDOW_ID].load is not None
    assert mode_of(result, 5).state is T


def test_mode6_heatday_solar_and_start_hour_and_timezone() -> None:
    window = make_window(
        schwelle_poa_c=400.0,
        temp_innen_c=22.0,
        temp_aussen_c=15.0,
        temp_prognose_c=28.0,
        start_hour=9,
    )
    config = make_config(window)
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0, KEY_DAILY_HIGH: 30.0})
    result = step(snapshot, config)
    assert mode_of(result, 6).state is T
    shading = result.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading.raw_decision is ON
    assert shading.trace.code == "heatday_solar"
    assert mode_of(result, 6).state is T

    # relevant_temp_c uses max(outdoor, daily_high).
    hot_outdoor = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 24.0,
            KEY_TEMP_OUTDOOR: 30.0,
            KEY_DAILY_HIGH: 20.0,
            KEY_FORECAST_1H: 31.0,
            KEY_FORECAST_2H: 32.0,
        }
    )
    assert mode_of(step(hot_outdoor, config), 6).state is T

    disabled = step(snapshot, make_config(window, scenario_c=False))
    assert mode_of(disabled, 6).state is F

    # At 08:00 UTC it is 10:00 CEST; start_hour 9 passes, start_hour 11 blocks.
    morning = datetime(2026, 6, 21, 8, 0, tzinfo=UTC)
    morning_snapshot = make_snapshot(
        now=morning,
        values={indoor_temp_key(WINDOW_ID): 24.0, KEY_DAILY_HIGH: 30.0},
    )
    morning_window = make_window(
        schwelle_poa_c=200.0,
        temp_innen_c=22.0,
        temp_aussen_c=15.0,
        temp_prognose_c=28.0,
        start_hour=9,
    )
    assert mode_of(step(morning_snapshot, make_config(morning_window)), 6).state is T

    late_window = make_window(
        schwelle_poa_c=200.0,
        temp_innen_c=22.0,
        temp_aussen_c=15.0,
        temp_prognose_c=28.0,
        start_hour=11,
    )
    assert mode_of(step(morning_snapshot, make_config(late_window)), 6).state is F

    utc_site = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="UTC")
    utc_result = step(morning_snapshot, make_config(morning_window, site=utc_site))
    assert mode_of(utc_result, 6).state is F


def test_mode7_thermal_barrier() -> None:
    window = make_window()
    config = make_config(window)
    values = {
        indoor_temp_key(WINDOW_ID): 22.0,
        KEY_TEMP_OUTDOOR: 26.0,
        KEY_DAILY_HIGH: 30.0,
        KEY_FORECAST_1H: 27.0,
        KEY_FORECAST_2H: 28.0,
    }
    snapshot = make_snapshot(values=values)
    result = step(snapshot, config)
    assert mode_of(result, 7).state is T
    shading = result.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading.raw_decision is ON
    assert shading.trace.code == "thermal_barrier"
    assert shading.trace.mode == 7

    disabled = step(snapshot, make_config(window, thermal_protection=False))
    assert mode_of(disabled, 7).state is F

    below_min = step(
        make_snapshot(values={**values, indoor_temp_key(WINDOW_ID): 21.0, KEY_TEMP_OUTDOOR: 24.0}),
        config,
    )
    assert mode_of(below_min, 7).state is F


def test_shading_priority_order_and_trace() -> None:
    # Mode 4 and 5 both true -> row 4 wins trace.
    window = make_window(
        schwelle_poa_an=300.0,
        schwelle_poa_diffus=100.0,
        temp_innen_a=22.0,
        temp_innen_b=22.0,
        temp_aussen_a=15.0,
        temp_aussen_b=15.0,
    )
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0})
    result = step(snapshot, make_config(window))
    assert mode_of(result, 4).state is T
    assert mode_of(result, 5).state is T
    trace = result.windows[WINDOW_ID].rules[RuleKind.SHADING].trace
    assert trace.code == "solar_direct"
    assert trace.mode == 4

    # Mode 5 and 6 both true -> row 5 wins.
    window56 = make_window(
        schwelle_poa_diffus=100.0,
        schwelle_poa_c=400.0,
        temp_innen_b=22.0,
        temp_innen_c=22.0,
        temp_aussen_b=15.0,
        temp_aussen_c=15.0,
        temp_prognose_c=28.0,
    )
    result56 = step(
        make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0, KEY_DAILY_HIGH: 30.0}),
        make_config(window56),
    )
    assert mode_of(result56, 5).state is T
    assert mode_of(result56, 6).state is T
    assert result56.windows[WINDOW_ID].rules[RuleKind.SHADING].trace.code == "diffuse_heat"

    # Mode 6 and 7 both true -> row 6 wins.
    window67 = make_window(
        schwelle_poa_c=400.0,
        temp_innen_c=18.0,
        temp_aussen_c=15.0,
        temp_prognose_c=28.0,
        start_hour=9,
    )
    values67 = {
        indoor_temp_key(WINDOW_ID): 20.0,
        KEY_TEMP_OUTDOOR: 26.0,
        KEY_DAILY_HIGH: 30.0,
        KEY_FORECAST_1H: 27.0,
        KEY_FORECAST_2H: 28.0,
    }
    result67 = step(
        make_snapshot(values=values67),
        make_config(window67, thermal_indoor_min=18.0),
    )
    assert mode_of(result67, 6).state is T
    assert mode_of(result67, 7).state is T
    assert result67.windows[WINDOW_ID].rules[RuleKind.SHADING].trace.code == "heatday_solar"


def test_shading_off_when_no_mode_active_and_unknown_blocks_off() -> None:
    config = make_config(make_window())
    inactive = make_snapshot()
    result = step(inactive, config)
    shading = result.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading.raw_decision is OFF
    assert shading.trace.code == "none"

    # Missing forecast_2h makes mandatory modes 2 and 3 UNKNOWN; the highest
    # priority unknown mode supplies the trace reason.
    missing_fc2 = make_snapshot(drop=(KEY_FORECAST_2H,))
    unknown_result = step(missing_fc2, config)
    assert mode_of(unknown_result, 2).state is U
    assert mode_of(unknown_result, 3).state is U
    unknown_shading = unknown_result.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert unknown_shading.raw_decision is UNKNOWN
    assert unknown_shading.trace.code == "wind_cooling"


# ---------------------------------------------------------------------------
# Mode 2 wind cooling and wind stability


def test_mode2_wind_cooling_requires_ten_minute_stability() -> None:
    config = make_config(make_window(), eval_interval=timedelta(minutes=10))
    t0 = NOW
    snap0 = make_snapshot(now=t0, values=wind_values(t0))
    first = step(snap0, config)
    assert first.engine_state.wind_stable_since == t0
    assert first.engine_state.wind_stable is False
    assert mode_of(first, 2).state is F
    assert first.windows[WINDOW_ID].rules[RuleKind.WIND_COOLING].raw_decision is OFF

    t_before = t0 + timedelta(minutes=9, seconds=59)
    before = step(
        make_snapshot(now=t_before, values=wind_values(t_before)), config, first.engine_state
    )
    assert before.engine_state.wind_stable is False
    assert mode_of(before, 2).state is F

    t_after = t0 + timedelta(minutes=10)
    after = step(
        make_snapshot(now=t_after, values=wind_values(t_after)), config, before.engine_state
    )
    assert after.engine_state.wind_stable is True
    assert mode_of(after, 2).state is T
    wind_cooling = after.windows[WINDOW_ID].rules[RuleKind.WIND_COOLING]
    ventilate = after.windows[WINDOW_ID].rules[RuleKind.VENTILATE]
    shading = after.windows[WINDOW_ID].rules[RuleKind.SHADING]
    close = after.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW]
    assert wind_cooling.raw_decision is ON
    assert ventilate.raw_decision is ON
    assert shading.raw_decision is OFF
    assert close.raw_decision is OFF


def test_wind_stability_resets_immediately_on_false_and_must_rebuild() -> None:
    config = make_config(make_window(), eval_interval=timedelta(minutes=10))
    t0 = NOW
    state = pre_stable_state(t0)
    stable_snap = make_snapshot(now=t0, values=wind_values(t0))
    stable = step(stable_snap, config, state)
    assert stable.engine_state.wind_stable is True
    assert mode_of(stable, 2).state is T

    t1 = t0 + timedelta(minutes=1)
    dropped = step(
        make_snapshot(now=t1, values=wind_values(t1, **{KEY_WIND_KMH: 5.0})),
        config,
        stable.engine_state,
    )
    assert dropped.engine_state.wind_stable is False
    assert dropped.engine_state.wind_stable_since is None
    assert mode_of(dropped, 2).state is F

    t2 = t1 + timedelta(minutes=1)
    rebuilt = step(
        make_snapshot(now=t2, values=wind_values(t2)),
        config,
        dropped.engine_state,
    )
    assert rebuilt.engine_state.wind_stable_since == t2
    assert rebuilt.engine_state.wind_stable is False
    assert mode_of(rebuilt, 2).state is F


def test_wind_stability_unknown_resets_and_jump_resets_stability() -> None:
    config = make_config(make_window(), eval_interval=timedelta(minutes=10))
    t0 = NOW
    state = pre_stable_state(t0)
    unknown_snap = make_snapshot(now=t0, values=wind_values(t0, **{KEY_GUST_KMH: None}))
    unknown = step(unknown_snap, config, state)
    # wind/gust/warning/forecast are all true except missing gust -> raw UNKNOWN.
    assert unknown.engine_state.wind_stable is False
    assert unknown.engine_state.wind_stable_since is None
    assert mode_of(unknown, 2).state is U

    # Jump larger than 3 * eval_interval resets the stability timer.
    stable_state = pre_stable_state(t0)
    t_later = t0 + timedelta(minutes=45)
    jumped = step(
        make_snapshot(now=t_later, values=wind_values(t_later)),
        config,
        stable_state,
    )
    assert jumped.engine_state.wind_stable_since == t_later
    assert jumped.engine_state.wind_stable is False
    assert mode_of(jumped, 2).state is F


def test_ventilate_and_wind_cooling_debounce_5_on_5_off() -> None:
    config = make_config(make_window(), eval_interval=timedelta(minutes=5))
    t0 = NOW
    state = pre_stable_state(t0)

    first = step(make_snapshot(now=t0, values=wind_values(t0)), config, state)
    for kind in (RuleKind.VENTILATE, RuleKind.WIND_COOLING):
        rule = first.windows[WINDOW_ID].rules[kind]
        assert rule.raw_decision is ON, kind
        assert rule.decision is UNKNOWN, kind

    t4 = t0 + timedelta(minutes=4, seconds=59)
    almost = step(make_snapshot(now=t4, values=wind_values(t4)), config, first.engine_state)
    for kind in (RuleKind.VENTILATE, RuleKind.WIND_COOLING):
        assert almost.windows[WINDOW_ID].rules[kind].decision is UNKNOWN, kind

    t5 = t0 + timedelta(minutes=5)
    confirmed = step(make_snapshot(now=t5, values=wind_values(t5)), config, almost.engine_state)
    for kind in (RuleKind.VENTILATE, RuleKind.WIND_COOLING):
        rule = confirmed.windows[WINDOW_ID].rules[kind]
        assert rule.decision is ON, kind
        assert rule.rule_state.confirmed_since == t5, kind

    # Wind drops below the minimum: both raw decisions turn OFF immediately,
    # but the confirmed ON holds until the 5 minute off delay elapsed.
    t6 = t5 + timedelta(minutes=5)
    dropped = step(
        make_snapshot(now=t6, values=wind_values(t6, **{KEY_WIND_KMH: 5.0})),
        config,
        confirmed.engine_state,
    )
    for kind in (RuleKind.VENTILATE, RuleKind.WIND_COOLING):
        rule = dropped.windows[WINDOW_ID].rules[kind]
        assert rule.raw_decision is OFF, kind
        assert rule.decision is ON, kind

    t10 = t6 + timedelta(minutes=4, seconds=59)
    held = step(
        make_snapshot(now=t10, values=wind_values(t10, **{KEY_WIND_KMH: 5.0})),
        config,
        dropped.engine_state,
    )
    for kind in (RuleKind.VENTILATE, RuleKind.WIND_COOLING):
        assert held.windows[WINDOW_ID].rules[kind].decision is ON, kind

    t11 = t6 + timedelta(minutes=5)
    released = step(
        make_snapshot(now=t11, values=wind_values(t11, **{KEY_WIND_KMH: 5.0})),
        config,
        held.engine_state,
    )
    for kind in (RuleKind.VENTILATE, RuleKind.WIND_COOLING):
        rule = released.windows[WINDOW_ID].rules[kind]
        assert rule.decision is OFF, kind
        assert rule.rule_state.confirmed_since == t11, kind


def test_mode2_switch_off_is_false_not_unknown() -> None:
    config = make_config(make_window(), wind_cooling=False)
    state = pre_stable_state(NOW)
    snapshot = make_snapshot(values=wind_values(NOW))
    result = step(snapshot, config, state)
    assert mode_of(result, 2).state is F
    assert result.windows[WINDOW_ID].rules[RuleKind.WIND_COOLING].raw_decision is OFF


def test_mode2_unknown_stability_blocks_off_aggregation() -> None:
    config = make_config(make_window())
    snapshot = make_snapshot(values=wind_values(NOW, **{KEY_WIND_KMH: None}))
    result = step(snapshot, config)
    assert mode_of(result, 2).state is U
    assert result.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is UNKNOWN
    assert result.windows[WINDOW_ID].rules[RuleKind.VENTILATE].raw_decision is UNKNOWN


def test_mode2_peak_missing_uses_kleene_or_with_time_condition() -> None:
    config = make_config(make_window())
    state = pre_stable_state(NOW)
    snapshot = make_snapshot(values=wind_values(NOW, **{KEY_DAILY_HIGH_PEAK_AT: None}))
    result = step(snapshot, config, state)
    # hour 13 < 17, sun el 63 >= 20, peak missing -> time OR is UNKNOWN -> mode 2 UNKNOWN.
    assert mode_of(result, 2).state is U

    evening = datetime(2026, 6, 21, 15, 30, tzinfo=UTC)  # 17:30 CEST
    evening_values = wind_values(evening, **{KEY_DAILY_HIGH_PEAK_AT: None})
    evening_snapshot = make_snapshot(now=evening, values=evening_values)
    evening_state = pre_stable_state(evening)
    evening_result = step(evening_snapshot, config, evening_state)
    # hour >= 17 makes the time OR true even without the peak timestamp.
    assert mode_of(evening_result, 2).state is T


def test_inconsistent_dhi_above_ghi_reports_load_reason_in_trace() -> None:
    result = step(
        make_snapshot(values={KEY_DHI: 900.0}),
        make_config(_active_solar_window()),
    )

    mode4 = mode_of(result, 4)
    visible = next(condition for condition in mode4.conditions if condition.key == "visible")
    assert visible.state is U
    assert visible.reason == "dhi_exceeds_ghi"


def test_shading_on_wins_even_if_lower_priority_mode_is_unknown() -> None:
    config = make_config(_active_solar_window())
    # Forecast falls and wind missing -> mode 2 raw stability UNKNOWN, but mode 4 is TRUE.
    snapshot = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 24.0,
            KEY_FORECAST_1H: 18.0,
            KEY_FORECAST_2H: 17.0,
        },
        drop=(KEY_WIND_KMH,),
    )
    result = step(snapshot, config)
    assert mode_of(result, 2).state is U
    assert mode_of(result, 4).state is T
    shading = result.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading.raw_decision is ON
    assert shading.trace.code == "solar_direct"


# ---------------------------------------------------------------------------
# Mode 3 cooling release and mode priority


def _cooling_release_snapshot(**overrides: object) -> Snapshot:
    values: dict[str, float | ResolvedReading | None] = {
        indoor_temp_key(WINDOW_ID): 24.0,
        KEY_GHI: 350.0,
        KEY_DHI: 80.0,
        KEY_TEMP_OUTDOOR: 20.0,
        KEY_FORECAST_1H: 18.0,
        KEY_FORECAST_2H: 17.0,
    }
    values.update(overrides)  # type: ignore[arg-type]
    return make_snapshot(values=values)


def test_mode3_cooling_release_ventilates_and_overrides_shading() -> None:
    config = make_config(make_window(schwelle_poa_an=50.0, temp_innen_a=22.0))
    snapshot = _cooling_release_snapshot()
    result = step(snapshot, config)
    assert mode_of(result, 3).state is T
    assert mode_of(result, 4).state is F  # mode 4 excludes cooling_release
    ventilate = result.windows[WINDOW_ID].rules[RuleKind.VENTILATE]
    shading = result.windows[WINDOW_ID].rules[RuleKind.SHADING]
    close = result.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW]
    assert ventilate.raw_decision is ON
    assert ventilate.trace.code == "cooling_release"
    assert shading.raw_decision is OFF
    assert close.raw_decision is OFF


def test_mode3_mandatory_inputs_missing_make_mode_unknown() -> None:
    config = make_config(make_window())
    mandatory = (
        indoor_temp_key(WINDOW_ID),
        KEY_GHI,
        KEY_TEMP_OUTDOOR,
        KEY_FORECAST_1H,
        KEY_FORECAST_2H,
    )
    for key in mandatory:
        snapshot = _cooling_release_snapshot(**{key: None})
        result = step(snapshot, config)
        assert mode_of(result, 3).state is U, key


@pytest.mark.parametrize(
    "missing_key",
    [
        KEY_WIND_KMH,
        KEY_GUST_KMH,
        KEY_WEATHER_WARNING,
        KEY_FORECAST_1H,
        KEY_FORECAST_2H,
        KEY_TEMP_OUTDOOR,
        KEY_GHI,
        indoor_temp_key(WINDOW_ID),
    ],
)
def test_mode2_mandatory_inputs_missing_make_mode_unknown(missing_key: str) -> None:
    config = make_config(make_window())
    state = pre_stable_state(NOW)
    snapshot = make_snapshot(values=wind_values(NOW, **{missing_key: None}))
    result = step(snapshot, config, state)
    assert mode_of(result, 2).state is U, missing_key


# ---------------------------------------------------------------------------
# Close window formula


def test_close_window_formula_via_thermal_barrier_and_indoor_outdoor_gate() -> None:
    config = make_config(make_window())
    values = {
        indoor_temp_key(WINDOW_ID): 22.0,
        KEY_TEMP_OUTDOOR: 26.0,
        KEY_DAILY_HIGH: 30.0,
        KEY_FORECAST_1H: 27.0,
        KEY_FORECAST_2H: 28.0,
    }
    snapshot = make_snapshot(values=values)
    result = step(snapshot, config)
    assert mode_of(result, 7).state is T
    close = result.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW]
    assert close.raw_decision is ON
    assert close.trace.code == "close_window"


def test_close_window_formula_via_solar_direct_needs_outdoor_warmer_than_indoor() -> None:
    window = make_window(
        schwelle_poa_an=300.0,
        temp_innen_a=18.0,
        temp_aussen_a=30.0,
    )
    config = make_config(window)
    warmer_outdoor = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 20.0,
            KEY_TEMP_OUTDOOR: 25.0,
            KEY_FORECAST_1H: 27.0,
            KEY_FORECAST_2H: 28.0,
        }
    )
    result = step(warmer_outdoor, config)
    assert mode_of(result, 4).state is T
    assert result.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW].raw_decision is ON

    cool_outdoor = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0})
    cool_result = step(cool_outdoor, config)
    assert mode_of(cool_result, 4).state is T
    assert cool_result.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW].raw_decision is OFF


def test_close_window_unknown_ventilation_blocks_on() -> None:
    config = make_config(make_window())
    # Mode 7 true; forecast_2h missing makes mode 3 mandatory UNKNOWN -> ventilation UNKNOWN.
    values = {
        indoor_temp_key(WINDOW_ID): 22.0,
        KEY_TEMP_OUTDOOR: 26.0,
        KEY_DAILY_HIGH: 30.0,
        KEY_FORECAST_1H: 27.0,
        KEY_FORECAST_2H: None,
    }
    snapshot = make_snapshot(values=values)
    result = step(snapshot, config)
    assert mode_of(result, 7).state is T
    assert mode_of(result, 3).state is U
    close = result.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW]
    assert close.raw_decision is UNKNOWN
    formula = {c.key: c for c in close.trace.conditions}
    assert formula["not_ventilation_recommended"].state is U


def test_close_window_off_when_ventilation_is_recommended() -> None:
    config = make_config(make_window())
    snapshot = _cooling_release_snapshot()
    result = step(snapshot, config)
    assert mode_of(result, 3).state is T
    close = result.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW]
    assert close.raw_decision is OFF
    formula = {c.key: c for c in close.trace.conditions}
    assert formula["not_ventilation_recommended"].state is F


# ---------------------------------------------------------------------------
# Mandatory inputs for modes 4-7


@pytest.mark.parametrize("missing_key", [KEY_GHI])
def test_mode4_mandatory_missing_ghi_is_unknown(missing_key: str) -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0},
        drop=(missing_key,),
    )
    assert mode_of(step(snapshot, config), 4).state is U


@pytest.mark.parametrize("missing_key", [KEY_GHI, indoor_temp_key(WINDOW_ID), KEY_TEMP_OUTDOOR])
def test_mode5_mandatory_inputs_missing_make_mode_unknown(missing_key: str) -> None:
    config = make_config(
        make_window(schwelle_poa_diffus=100.0, temp_innen_b=22.0, temp_aussen_b=15.0)
    )
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0},
        drop=(missing_key,),
    )
    assert mode_of(step(snapshot, config), 5).state is U, missing_key


@pytest.mark.parametrize(
    "missing_key", [KEY_GHI, KEY_DAILY_HIGH, indoor_temp_key(WINDOW_ID), KEY_TEMP_OUTDOOR]
)
def test_mode6_mandatory_inputs_missing_make_mode_unknown(missing_key: str) -> None:
    config = make_config(
        make_window(
            schwelle_poa_c=400.0,
            temp_innen_c=22.0,
            temp_aussen_c=15.0,
            temp_prognose_c=28.0,
            start_hour=9,
        )
    )
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0, KEY_DAILY_HIGH: 30.0},
        drop=(missing_key,),
    )
    assert mode_of(step(snapshot, config), 6).state is U, missing_key


@pytest.mark.parametrize(
    "missing_key", [KEY_DAILY_HIGH, indoor_temp_key(WINDOW_ID), KEY_TEMP_OUTDOOR]
)
def test_mode7_mandatory_inputs_missing_make_mode_unknown(missing_key: str) -> None:
    config = make_config(make_window())
    values: dict[str, float | None] = {
        indoor_temp_key(WINDOW_ID): 22.0,
        KEY_TEMP_OUTDOOR: 26.0,
        KEY_DAILY_HIGH: 30.0,
        KEY_FORECAST_1H: 27.0,
        KEY_FORECAST_2H: 28.0,
        missing_key: None,
    }
    snapshot = make_snapshot(values=values)
    assert mode_of(step(snapshot, config), 7).state is U, missing_key


# ---------------------------------------------------------------------------
# Debounce, jump reset and purity


def test_engine_shading_debounce_3_on_5_off_and_off_from_unconfirmed() -> None:
    config = make_config(_active_solar_window())
    t0 = NOW
    on_values = {indoor_temp_key(WINDOW_ID): 24.0}
    off_values = {indoor_temp_key(WINDOW_ID): 15.0}

    res0 = step(make_snapshot(now=t0, values=on_values), config)
    shading0 = res0.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading0.raw_decision is ON
    assert shading0.decision is UNKNOWN

    t1 = t0 + timedelta(minutes=2)
    res1 = step(make_snapshot(now=t1, values=on_values), config, res0.engine_state)
    assert res1.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is UNKNOWN

    t2 = t0 + timedelta(minutes=3)
    res2 = step(make_snapshot(now=t2, values=on_values), config, res1.engine_state)
    shading2 = res2.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading2.decision is ON
    assert shading2.rule_state.confirmed_since == t2

    # Flap: raw OFF for 2 minutes, then raw ON for 1 -> no OFF confirmation.
    t3 = t2 + timedelta(minutes=1)
    res3 = step(make_snapshot(now=t3, values=off_values), config, res2.engine_state)
    assert res3.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON
    assert res3.windows[WINDOW_ID].rules[RuleKind.SHADING].rule_state.candidate is OFF

    t4 = t3 + timedelta(minutes=2)
    res4 = step(make_snapshot(now=t4, values=on_values), config, res3.engine_state)
    shading4 = res4.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading4.decision is ON
    assert shading4.rule_state.candidate is None

    # Raw OFF must hold 5 minutes continuously.
    t5 = t4 + timedelta(minutes=1)
    res5 = step(make_snapshot(now=t5, values=off_values), config, res4.engine_state)
    assert res5.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON

    t6 = t5 + timedelta(minutes=4)
    res6 = step(make_snapshot(now=t6, values=off_values), config, res5.engine_state)
    assert res6.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON

    t7 = t5 + timedelta(minutes=5)
    res7 = step(make_snapshot(now=t7, values=off_values), config, res6.engine_state)
    shading7 = res7.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading7.decision is OFF
    assert shading7.rule_state.confirmed_since == t7

    # From confirmed=None, raw OFF also requires the full 5 minute off delay.
    fresh_off = step(make_snapshot(now=t0, values=off_values), config)
    assert fresh_off.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is UNKNOWN
    almost_off = step(
        make_snapshot(now=t0 + timedelta(minutes=4, seconds=59), values=off_values),
        config,
        fresh_off.engine_state,
    )
    assert almost_off.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is UNKNOWN
    confirmed_off = step(
        make_snapshot(now=t0 + timedelta(minutes=5), values=off_values),
        config,
        almost_off.engine_state,
    )
    assert confirmed_off.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is OFF


def test_o2_warning_unavailable_clears_candidate_and_holds_confirmed_on() -> None:
    config = make_config(_active_solar_window())
    t0 = NOW
    active = {indoor_temp_key(WINDOW_ID): 24.0}
    res0 = step(make_snapshot(now=t0, values=active), config)
    res1 = step(
        make_snapshot(now=t0 + timedelta(minutes=3), values=active),
        config,
        res0.engine_state,
    )
    assert res1.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON

    off_values = {indoor_temp_key(WINDOW_ID): 15.0}
    t4 = t0 + timedelta(minutes=4)
    res2 = step(make_snapshot(now=t4, values=off_values), config, res1.engine_state)
    assert res2.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON
    assert res2.windows[WINDOW_ID].rules[RuleKind.SHADING].rule_state.candidate is OFF

    t5 = t0 + timedelta(minutes=5)
    missing_warning = step(
        make_snapshot(now=t5, values=off_values, drop=(KEY_WEATHER_WARNING,)),
        config,
        res2.engine_state,
    )
    held = missing_warning.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert held.raw_decision is UNKNOWN
    assert held.decision is ON
    assert held.rule_state.candidate is None
    assert held.rule_state.confirmed_since == t0 + timedelta(minutes=3)

    # Warning returns, OFF candidate restarts and must hold a full 5 minutes.
    t6 = t5 + timedelta(minutes=1)
    res3 = step(make_snapshot(now=t6, values=off_values), config, missing_warning.engine_state)
    assert res3.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON

    t10 = t6 + timedelta(minutes=4)
    res4 = step(make_snapshot(now=t10, values=off_values), config, res3.engine_state)
    assert res4.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON

    t11 = t6 + timedelta(minutes=5)
    res5 = step(make_snapshot(now=t11, values=off_values), config, res4.engine_state)
    assert res5.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is OFF


def test_multiple_rules_debounce_independently_3_and_10_minutes() -> None:
    config = make_config(
        make_window(schwelle_poa_an=300.0, temp_innen_a=18.0, temp_aussen_a=30.0),
        eval_interval=timedelta(minutes=5),
    )
    t0 = NOW
    active = {
        indoor_temp_key(WINDOW_ID): 20.0,
        KEY_TEMP_OUTDOOR: 25.0,
        KEY_FORECAST_1H: 27.0,
        KEY_FORECAST_2H: 28.0,
    }
    res0 = step(make_snapshot(now=t0, values=active), config)
    rules0 = res0.windows[WINDOW_ID].rules
    assert rules0[RuleKind.SHADING].raw_decision is ON
    assert rules0[RuleKind.CLOSE_WINDOW].raw_decision is ON
    assert rules0[RuleKind.SHADING].decision is UNKNOWN
    assert rules0[RuleKind.CLOSE_WINDOW].decision is UNKNOWN

    t3 = t0 + timedelta(minutes=3)
    res3 = step(make_snapshot(now=t3, values=active), config, res0.engine_state)
    assert res3.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON
    assert res3.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW].decision is UNKNOWN

    t6 = t0 + timedelta(minutes=6)
    res6 = step(make_snapshot(now=t6, values=active), config, res3.engine_state)
    assert res6.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON
    assert res6.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW].decision is UNKNOWN

    t9 = t0 + timedelta(minutes=9)
    res9 = step(make_snapshot(now=t9, values=active), config, res6.engine_state)
    assert res9.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW].decision is UNKNOWN

    t10 = t0 + timedelta(minutes=10)
    res10 = step(make_snapshot(now=t10, values=active), config, res9.engine_state)
    assert res10.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON
    close10 = res10.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW]
    assert close10.decision is ON
    assert close10.rule_state.confirmed_since == t10
    assert res10.windows[WINDOW_ID].rules[RuleKind.SHADING].rule_state.confirmed_since == t3

    # Turning everything off: both need 5 minutes OFF; step in 4 minute chunks.
    inactive = {indoor_temp_key(WINDOW_ID): 15.0}
    t14 = t10 + timedelta(minutes=4)
    res14 = step(make_snapshot(now=t14, values=inactive), config, res10.engine_state)
    assert res14.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON
    assert res14.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW].decision is ON

    t18 = t14 + timedelta(minutes=4)
    res18 = step(make_snapshot(now=t18, values=inactive), config, res14.engine_state)
    assert res18.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON
    assert res18.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW].decision is ON

    t19 = t14 + timedelta(minutes=5)
    res19 = step(make_snapshot(now=t19, values=inactive), config, res18.engine_state)
    assert res19.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is OFF
    assert res19.windows[WINDOW_ID].rules[RuleKind.CLOSE_WINDOW].decision is OFF


def test_multiple_windows_state_is_independent() -> None:
    w1 = make_window(window_id="w1", schwelle_poa_an=300.0, temp_innen_a=22.0)
    w2 = make_window(window_id="w2", schwelle_poa_an=300.0, temp_innen_a=22.0)
    config = make_config(w1, w2)
    t0 = NOW
    snapshot0 = make_snapshot(
        values={
            indoor_temp_key("w1"): 24.0,
            indoor_temp_key("w2"): 15.0,
        }
    )
    res0 = step(snapshot0, config)
    assert res0.windows["w1"].rules[RuleKind.SHADING].raw_decision is ON
    assert res0.windows["w2"].rules[RuleKind.SHADING].raw_decision is OFF

    t3 = t0 + timedelta(minutes=3)
    snapshot3 = make_snapshot(
        now=t3,
        values={
            indoor_temp_key("w1"): 24.0,
            indoor_temp_key("w2"): 15.0,
        },
    )
    res3 = step(snapshot3, config, res0.engine_state)
    assert res3.windows["w1"].rules[RuleKind.SHADING].decision is ON
    assert res3.windows["w2"].rules[RuleKind.SHADING].decision is UNKNOWN


def test_negative_delta_and_large_delta_reset_candidates_without_confirming() -> None:
    config = make_config(_active_solar_window())  # eval_interval 120 s -> jump > 6 min
    t0 = NOW
    active = {indoor_temp_key(WINDOW_ID): 24.0}
    res0 = step(make_snapshot(now=t0, values=active), config)
    assert res0.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is UNKNOWN

    # Negative delta: jump back before last_eval_at resets and restarts candidate.
    back = t0 - timedelta(seconds=30)
    res_back = step(make_snapshot(now=back, values=active), config, res0.engine_state)
    assert res_back.engine_state.last_eval_at == back
    shading_back = res_back.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading_back.decision is UNKNOWN
    assert shading_back.rule_state.candidate_since == back

    # Forward delta > 3 * eval_interval resets a long-running candidate.
    res1 = step(
        make_snapshot(now=t0 + timedelta(minutes=1), values=active),
        config,
        res0.engine_state,
    )
    assert res1.windows[WINDOW_ID].rules[RuleKind.SHADING].rule_state.candidate_since == t0
    jump = t0 + timedelta(minutes=8)
    res_jump = step(make_snapshot(now=jump, values=active), config, res1.engine_state)
    shading_jump = res_jump.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading_jump.decision is UNKNOWN
    assert shading_jump.rule_state.candidate_since == jump

    confirmed = step(
        make_snapshot(now=jump + timedelta(minutes=3), values=active),
        config,
        res_jump.engine_state,
    )
    shading_confirmed = confirmed.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading_confirmed.decision is ON
    assert shading_confirmed.rule_state.confirmed_since == jump + timedelta(minutes=3)


def test_jump_keeps_confirmed_state_but_clears_candidate() -> None:
    config = make_config(_active_solar_window())
    t0 = NOW
    active = {indoor_temp_key(WINDOW_ID): 24.0}
    res0 = step(make_snapshot(now=t0, values=active), config)
    res3 = step(
        make_snapshot(now=t0 + timedelta(minutes=3), values=active),
        config,
        res0.engine_state,
    )
    assert res3.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON

    jump = t0 + timedelta(minutes=30)
    res_jump = step(make_snapshot(now=jump, values=active), config, res3.engine_state)
    shading = res_jump.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading.decision is ON
    assert shading.rule_state.confirmed is ON
    assert shading.rule_state.candidate is None
    assert shading.rule_state.confirmed_since == t0 + timedelta(minutes=3)


def test_timezone_offset_does_not_look_like_a_jump_or_confirm_early() -> None:
    config = make_config(_active_solar_window(), eval_interval=timedelta(minutes=2))
    t0 = NOW
    active = {indoor_temp_key(WINDOW_ID): 24.0}
    res0 = step(make_snapshot(now=t0, values=active), config)
    assert res0.windows[WINDOW_ID].rules[RuleKind.SHADING].rule_state.candidate_since == t0

    # Same absolute instant +1 minute, represented with +02:00 wall time.
    t1 = datetime(2026, 6, 21, 13, 31, tzinfo=timezone(timedelta(hours=2)))
    snapshot1 = make_snapshot(now=t1, values=active)
    res1 = step(snapshot1, config, res0.engine_state, now=t1)
    shading1 = res1.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert shading1.decision is UNKNOWN
    assert shading1.rule_state.candidate_since == t0


def test_evaluate_does_not_mutate_input_state_and_repeat_is_deterministic() -> None:
    config = make_config(_active_solar_window())
    t0 = NOW
    active = {indoor_temp_key(WINDOW_ID): 24.0}
    res0 = step(make_snapshot(now=t0, values=active), config)
    state1 = res0.engine_state
    assert state1.rules[(WINDOW_ID, RuleKind.SHADING)].candidate is ON
    assert state1.rules[(WINDOW_ID, RuleKind.SHADING)].confirmed is None
    assert state1.last_eval_at == t0

    t3 = t0 + timedelta(minutes=3)
    snapshot3 = make_snapshot(now=t3, values=active)
    first = step(snapshot3, config, state1)
    second = step(snapshot3, config, state1)

    assert first == second
    assert state1.rules[(WINDOW_ID, RuleKind.SHADING)].candidate is ON
    assert state1.rules[(WINDOW_ID, RuleKind.SHADING)].confirmed is None
    assert state1.rules[(WINDOW_ID, RuleKind.SHADING)].candidate_since == t0
    assert state1.last_eval_at == t0
    assert first.engine_state.rules[(WINDOW_ID, RuleKind.SHADING)].confirmed is ON


# ---------------------------------------------------------------------------
# Night and LIVE/REPLAY


def test_night_turns_all_raw_outputs_off_even_without_readings() -> None:
    night = datetime(2026, 12, 15, 22, 0, tzinfo=UTC)
    config = make_config(_active_solar_window())
    snapshot = Snapshot(taken_at=night, readings={})

    result = step(snapshot, config, now=night)

    for kind in RuleKind:
        rule = result.windows[WINDOW_ID].rules[kind]
        assert rule.raw_decision is OFF
        assert rule.trace.code == "night"
    assert result.windows[WINDOW_ID].load is None


def test_night_still_computes_load_when_ghi_is_usable() -> None:
    night = datetime(2026, 12, 15, 22, 0, tzinfo=UTC)
    config = make_config(make_window())
    snapshot = make_snapshot(
        now=night,
        values={KEY_GHI: 0.0, KEY_DHI: 0.0},
        drop=(
            indoor_temp_key(WINDOW_ID),
            KEY_TEMP_OUTDOOR,
            KEY_WIND_KMH,
            KEY_GUST_KMH,
            KEY_FORECAST_1H,
            KEY_FORECAST_2H,
            KEY_DAILY_HIGH,
            KEY_DAILY_HIGH_PEAK_AT,
            KEY_WEATHER_WARNING,
            KEY_MAINTENANCE,
        ),
    )
    result = step(snapshot, config, now=night)
    assert result.windows[WINDOW_ID].load is not None
    for kind in RuleKind:
        rule = result.windows[WINDOW_ID].rules[kind]
        assert rule.raw_decision is OFF
        assert rule.trace.code == "night"


def test_night_modes_are_documented_pre_gate_evaluations() -> None:
    night = datetime(2026, 12, 15, 22, 0, tzinfo=UTC)
    config = make_config(_active_solar_window())
    snapshot = Snapshot(taken_at=night, readings={})
    result = step(snapshot, config, now=night)
    # Documented semantics: modes are the retained pre-night-gate
    # daytime evaluations (consumers such as the acceptance report
    # count them); decisions/traces are the published night verdict.
    assert len(result.windows[WINDOW_ID].modes) == 8
    for kind in RuleKind:
        assert result.windows[WINDOW_ID].rules[kind].raw_decision is OFF
        assert result.windows[WINDOW_ID].rules[kind].trace.code == "night"
        assert result.windows[WINDOW_ID].rules[kind].trace.mode is None


def test_live_rejects_archive_radiation_and_replay_accepts_it() -> None:
    config = make_config(_active_solar_window())
    archive_values = {
        indoor_temp_key(WINDOW_ID): 24.0,
        KEY_GHI: 800.0,
        KEY_DHI: 100.0,
    }
    archive_snapshot = make_snapshot(
        values=archive_values,
        source_ghi=Source.ARCHIVE,
        source_dhi=Source.ARCHIVE,
    )

    live = step(archive_snapshot, config, policy=Policy.LIVE)
    assert live.not_live_equivalent is False
    assert live.resolution_limited is False
    assert live.windows[WINDOW_ID].load is None
    assert mode_of(live, 4).state is U
    live_shading = live.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert live_shading.raw_decision is not ON
    assert live_shading.raw_decision is UNKNOWN

    replay = step(archive_snapshot, config, policy=Policy.REPLAY)
    assert replay.not_live_equivalent is True
    assert replay.resolution_limited is False
    assert replay.windows[WINDOW_ID].load is not None
    assert mode_of(replay, 4).state is T
    replay_shading = replay.windows[WINDOW_ID].rules[RuleKind.SHADING]
    assert replay_shading.raw_decision is ON

    t3 = NOW + timedelta(minutes=3)
    replay_confirmed = step(
        make_snapshot(
            now=t3, values=archive_values, source_ghi=Source.ARCHIVE, source_dhi=Source.ARCHIVE
        ),
        config,
        replay.engine_state,
        policy=Policy.REPLAY,
    )
    assert replay_confirmed.windows[WINDOW_ID].rules[RuleKind.SHADING].decision is ON


def test_forecast_ghi_is_never_usable_even_in_replay() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(
        values={indoor_temp_key(WINDOW_ID): 24.0},
        source_ghi=Source.FORECAST,
        source_dhi=Source.FORECAST,
    )
    replay = step(snapshot, config, policy=Policy.REPLAY)
    assert replay.windows[WINDOW_ID].load is None
    assert mode_of(replay, 4).state is U
    assert replay.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is not ON


def test_measured_radiation_is_accepted_in_both_policies_and_marked() -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): 24.0})
    live = step(snapshot, config, policy=Policy.LIVE)
    replay = step(snapshot, config, policy=Policy.REPLAY)
    assert live.not_live_equivalent is False
    assert replay.not_live_equivalent is True
    assert live.windows[WINDOW_ID].load is not None
    assert replay.windows[WINDOW_ID].load is not None


# ---------------------------------------------------------------------------
# Fix round 1: mandatory inputs, source provenance, derived wind opportunity


def _resolved(value: float, source: Source, now: datetime = NOW) -> ResolvedReading:
    return ResolvedReading(value=value, quality=Quality.OK, source=source, observed_at=now)


@pytest.mark.parametrize("missing_key", [indoor_temp_key(WINDOW_ID), KEY_GHI])
def test_mode2_missing_mandatory_is_unknown_even_with_calm_wind(missing_key: str) -> None:
    config = make_config(make_window())
    values = wind_values(NOW)
    values[KEY_WIND_KMH] = 5.0
    values[missing_key] = None

    result = step(make_snapshot(values=values), config)

    assert mode_of(result, 2).state is U
    assert result.windows[WINDOW_ID].rules[RuleKind.WIND_COOLING].raw_decision is UNKNOWN


@pytest.mark.parametrize("missing_key", [indoor_temp_key(WINDOW_ID), KEY_GHI])
def test_mode2_missing_mandatory_is_unknown_before_stability(missing_key: str) -> None:
    config = make_config(make_window())
    values = wind_values(NOW)
    values[missing_key] = None

    # Fresh state: raw stability is true but the 10-minute timer is not stable yet.
    result = step(make_snapshot(values=values), config)

    assert result.engine_state.wind_stable is False
    assert mode_of(result, 2).state is U


def test_mode2_complete_inputs_before_stability_is_legitimate_false() -> None:
    config = make_config(make_window())
    result = step(make_snapshot(values=wind_values(NOW)), config)

    assert result.engine_state.wind_stable is False
    assert mode_of(result, 2).state is F


def test_mode2_dhi_above_ghi_load_failure_is_unknown_without_stability() -> None:
    config = make_config(make_window())
    values = wind_values(NOW)
    values[KEY_DHI] = 50.0  # > GHI 40 -> load unusable / GHI mandatory missing

    result = step(make_snapshot(values=values), config)

    assert result.windows[WINDOW_ID].load is None
    assert result.engine_state.wind_stable is False
    assert mode_of(result, 2).state is U


@pytest.mark.parametrize("source", [Source.MODEL, Source.FORECAST, Source.ARCHIVE, Source.EXTERNAL])
@pytest.mark.parametrize("policy", [Policy.LIVE, Policy.REPLAY])
def test_indoor_temperature_requires_measured_source(source: Source, policy: Policy) -> None:
    config = make_config(_active_solar_window())
    snapshot = make_snapshot(values={indoor_temp_key(WINDOW_ID): _resolved(24.0, source)})

    result = step(snapshot, config, policy=policy)
    mode4 = mode_of(result, 4)

    assert mode4.state is U
    indoor_cond = next(c for c in mode4.conditions if c.key == "indoor_above_ziel_a_preheat")
    assert indoor_cond.state is U
    assert indoor_cond.reason == f"source_{source.value}_not_allowed"
    assert result.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is not ON


def test_archive_outdoor_temperature_only_accepted_in_replay() -> None:
    config = make_config(make_window(schwelle_poa_an=300.0, temp_innen_a=22.0, temp_aussen_a=15.0))
    snapshot = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 15.0,
            KEY_TEMP_OUTDOOR: _resolved(25.0, Source.ARCHIVE),
        }
    )

    replay = step(snapshot, config, policy=Policy.REPLAY)
    live = step(snapshot, config, policy=Policy.LIVE)

    assert mode_of(replay, 4).state is T
    assert mode_of(live, 4).state is U
    assert live.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is not ON


@pytest.mark.parametrize("source", [Source.MODEL, Source.FORECAST, Source.EXTERNAL])
def test_outdoor_wrong_source_rejected_even_in_replay(source: Source) -> None:
    config = make_config(make_window(schwelle_poa_an=300.0, temp_innen_a=22.0, temp_aussen_a=15.0))
    snapshot = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 15.0,
            KEY_TEMP_OUTDOOR: _resolved(25.0, source),
        }
    )

    result = step(snapshot, config, policy=Policy.REPLAY)

    assert mode_of(result, 4).state is U
    assert result.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is not ON


def test_archive_wind_and_gust_only_accepted_in_replay() -> None:
    config = make_config(make_window())
    values = wind_values(NOW)
    values[KEY_WIND_KMH] = _resolved(10.0, Source.ARCHIVE)
    values[KEY_GUST_KMH] = _resolved(20.0, Source.ARCHIVE)
    snapshot = make_snapshot(values=values)

    replay = step(snapshot, config, pre_stable_state(NOW), policy=Policy.REPLAY)
    live = step(snapshot, config, pre_stable_state(NOW), policy=Policy.LIVE)

    assert mode_of(replay, 2).state is T
    assert mode_of(live, 2).state is U


@pytest.mark.parametrize(
    ("key", "value"),
    [(KEY_TEMP_OUTDOOR, 25.0), (KEY_WIND_KMH, 10.0), (KEY_GUST_KMH, 20.0)],
)
@pytest.mark.parametrize("policy", [Policy.LIVE, Policy.REPLAY])
def test_model_source_is_inadmissible_everywhere(key: str, value: float, policy: Policy) -> None:
    config = make_config(make_window())
    values = wind_values(NOW)
    values[key] = _resolved(value, Source.MODEL)

    result = step(make_snapshot(values=values), config, pre_stable_state(NOW), policy=policy)

    assert mode_of(result, 2).state is U


@pytest.mark.parametrize("source", [Source.MEASURED, Source.ARCHIVE, Source.MODEL, Source.EXTERNAL])
def test_forecast_1h_requires_forecast_source(source: Source) -> None:
    config = make_config(make_window())
    values = wind_values(NOW)
    values[KEY_FORECAST_1H] = _resolved(18.0, source)

    result = step(make_snapshot(values=values), config, pre_stable_state(NOW))

    assert mode_of(result, 2).state is U


def test_forecast_2h_requires_forecast_source() -> None:
    config = make_config(make_window())
    values = wind_values(NOW)
    values[KEY_FORECAST_2H] = _resolved(17.0, Source.MEASURED)

    result = step(make_snapshot(values=values), config, pre_stable_state(NOW))

    assert mode_of(result, 2).state is U


@pytest.mark.parametrize("source", [Source.MEASURED, Source.ARCHIVE, Source.MODEL, Source.EXTERNAL])
def test_daily_high_requires_forecast_source(source: Source) -> None:
    config = make_config(make_window())
    snapshot = make_snapshot(
        values={
            indoor_temp_key(WINDOW_ID): 22.0,
            KEY_TEMP_OUTDOOR: 26.0,
            KEY_DAILY_HIGH: _resolved(30.0, source),
            KEY_FORECAST_1H: 27.0,
            KEY_FORECAST_2H: 28.0,
        }
    )

    result = step(snapshot, config, policy=Policy.REPLAY)

    assert mode_of(result, 7).state is U
    assert result.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is not ON


@pytest.mark.parametrize("source", [Source.MEASURED, Source.ARCHIVE, Source.MODEL, Source.EXTERNAL])
def test_daily_high_peak_at_requires_forecast_source(source: Source) -> None:
    config = make_config(make_window())
    values = wind_values(NOW)
    values[KEY_DAILY_HIGH_PEAK_AT] = _resolved(NOW.timestamp() - 60.0, source)

    result = step(make_snapshot(values=values), config, pre_stable_state(NOW))

    # Rejected peak -> time OR UNKNOWN (hour 13 < 17, sun el >= 20).
    assert mode_of(result, 2).state is U


@pytest.mark.parametrize("source", [Source.MEASURED, Source.ARCHIVE, Source.MODEL, Source.FORECAST])
@pytest.mark.parametrize("policy", [Policy.LIVE, Policy.REPLAY])
def test_warning_and_maintenance_require_external_source(source: Source, policy: Policy) -> None:
    config = make_config(make_window())

    warning_result = step(
        make_snapshot(values={KEY_WEATHER_WARNING: _resolved(0.0, source)}),
        config,
        policy=policy,
    )
    assert mode_of(warning_result, 1).state is U
    assert warning_result.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is UNKNOWN

    maintenance_result = step(
        make_snapshot(values={KEY_MAINTENANCE: _resolved(0.0, source)}),
        config,
        policy=policy,
    )
    assert mode_of(maintenance_result, 0).state is U
    assert maintenance_result.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is UNKNOWN


def test_mode7_stays_blocked_by_derived_wind_opportunity_when_switch_off() -> None:
    config = make_config(make_window(), wind_cooling=False)
    values = {
        indoor_temp_key(WINDOW_ID): 22.0,
        KEY_TEMP_OUTDOOR: 26.0,
        KEY_DAILY_HIGH: 30.0,
        KEY_FORECAST_1H: 22.0,
        KEY_FORECAST_2H: 21.0,
        KEY_DAILY_HIGH_PEAK_AT: NOW.timestamp() - 60.0,
        KEY_GHI: 40.0,
        KEY_DHI: 30.0,
        KEY_WIND_KMH: 10.0,
        KEY_GUST_KMH: 20.0,
    }
    snapshot = make_snapshot(values=values)

    result = step(snapshot, config, pre_stable_state(NOW))
    mode7_conditions = {c.key: c for c in mode_of(result, 7).conditions}

    assert mode_of(result, 2).state is F
    assert mode7_conditions["wind_cooling_opportunity"].state is T
    assert mode7_conditions["not_wind_cooling_opportunity"].state is F
    assert mode_of(result, 7).state is F
    assert result.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is OFF
