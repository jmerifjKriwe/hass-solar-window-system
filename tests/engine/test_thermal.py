"""Tests for the isolated 1R1C thermal model, calibration and warm-up."""

from __future__ import annotations

import ast
import json
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.solar_window_system.engine.engine import (
    Policy,
    SystemConfig,
    WindowConfig,
    evaluate,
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
    RuleKind,
)
from custom_components.solar_window_system.engine.thermal import (
    DEFAULT_C_KWH_PER_K,
    DEFAULT_H_W_PER_K,
    SHADED_SOLAR_FACTOR,
    ThermalCalibration,
    ThermalRun,
    calibrate_thermal,
    shaded_solar,
    simulate_thermal,
)
from custom_components.solar_window_system.engine.window import WindowGeometry

ENGINE_DIR = (
    Path(__file__).resolve().parents[2] / "custom_components" / "solar_window_system" / "engine"
)


# ---------------------------------------------------------------------------
# Thermal simulation


def test_simulate_thermal_known_h_c_matches_hand_computed_sequence() -> None:
    # Step duration 1 h, H=100 W/K, C=1 kWh/K, outdoor=10 C, start=20 C.
    # Open Q=2000 W: step 1: (2000-1000)/1000 = +1.0 -> 21.0
    #               step 2: (2000-1100)/1000 = +0.9 -> 21.9
    #               step 3: (2000-1190)/1000 = +0.81 -> 22.71
    # Shaded Q=600 W: step 1: (600-1000)/1000 = -0.4 -> 19.6
    #                 step 2: (600-960)/1000 = -0.36 -> 19.24
    #                 step 3: (600-924)/1000 = -0.324 -> 18.916
    run = simulate_thermal(
        (10.0, 10.0, 10.0),
        (2000.0, 2000.0, 2000.0),
        (600.0, 600.0, 600.0),
        start_temp_c=20.0,
        h_w_per_k=100.0,
        c_kwh_per_k=1.0,
        step_seconds=3600,
    )

    assert isinstance(run, ThermalRun)
    assert run.warmup_discarded == 0
    assert run.open_c == pytest.approx((21.0, 21.9, 22.71))
    assert run.shaded_c == pytest.approx((19.6, 19.24, 18.916))


def test_simulate_thermal_default_step_is_15_minutes() -> None:
    # 900 s = 0.25 h; start 20 C, outdoor 10 C, Q=0, H=100, C=1 kWh/K:
    # delta = (0 - 100 * (20 - 10)) * 0.25 / 1000 = -0.25 -> 19.75 C.
    run = simulate_thermal(
        (10.0,),
        (0.0,),
        (0.0,),
        start_temp_c=20.0,
        h_w_per_k=100.0,
        c_kwh_per_k=1.0,
    )

    assert run.open_c == pytest.approx((19.75,))
    assert run.shaded_c == pytest.approx((19.75,))


def test_shaded_solar_scales_series_and_uses_legacy_default_factor() -> None:
    assert SHADED_SOLAR_FACTOR == pytest.approx(0.30)
    assert DEFAULT_H_W_PER_K == pytest.approx(70.0)
    assert DEFAULT_C_KWH_PER_K == pytest.approx(4.0)

    scaled = shaded_solar((1000.0, 0.0, 400.0))
    assert isinstance(scaled, tuple)
    assert scaled == pytest.approx((300.0, 0.0, 120.0))
    assert shaded_solar((1000.0,), factor=0.5) == pytest.approx((500.0,))


def test_simulate_thermal_open_trajectory_at_least_shaded_under_sun() -> None:
    outdoor = tuple(15.0 + 0.5 * i for i in range(8))
    solar_open = tuple(800.0 + 25.0 * i for i in range(8))
    solar_shaded = shaded_solar(solar_open, factor=SHADED_SOLAR_FACTOR)

    run = simulate_thermal(
        outdoor,
        solar_open,
        solar_shaded,
        start_temp_c=20.0,
        h_w_per_k=DEFAULT_H_W_PER_K,
        c_kwh_per_k=DEFAULT_C_KWH_PER_K,
    )

    assert len(run.open_c) == len(run.shaded_c) == 8
    for open_temp, shaded_temp in zip(run.open_c, run.shaded_c, strict=True):
        assert open_temp >= shaded_temp
    assert any(
        open_temp > shaded_temp
        for open_temp, shaded_temp in zip(run.open_c, run.shaded_c, strict=True)
    )


def test_simulate_thermal_warmup_discards_four_hours_and_returns_post_warmup() -> None:
    length = 24
    outdoor = tuple(10.0 + 0.5 * i for i in range(length))
    solar_open = tuple(500.0 + 10.0 * i for i in range(length))
    solar_shaded = shaded_solar(solar_open)

    full = simulate_thermal(
        outdoor,
        solar_open,
        solar_shaded,
        start_temp_c=outdoor[0],
        h_w_per_k=70.0,
        c_kwh_per_k=4.0,
        step_seconds=900,
    )
    warm = simulate_thermal(
        outdoor,
        solar_open,
        solar_shaded,
        start_temp_c=None,
        h_w_per_k=70.0,
        c_kwh_per_k=4.0,
        step_seconds=900,
    )

    # ceil(4 h / 15 min) = 16 warm-up steps.
    assert full.warmup_discarded == 0
    assert len(full.open_c) == length
    assert warm.warmup_discarded == 16
    assert len(warm.open_c) == length - 16
    assert warm.open_c == pytest.approx(full.open_c[16:])
    assert warm.shaded_c == pytest.approx(full.shaded_c[16:])


def test_simulate_thermal_warmup_count_is_capped_at_series_length() -> None:
    warm = simulate_thermal(
        (10.0, 11.0, 12.0, 13.0, 14.0),
        (0.0, 0.0, 0.0, 0.0, 0.0),
        (0.0, 0.0, 0.0, 0.0, 0.0),
        start_temp_c=None,
        h_w_per_k=70.0,
        c_kwh_per_k=4.0,
        step_seconds=900,
    )

    assert warm.warmup_discarded == 5
    assert warm.open_c == ()
    assert warm.shaded_c == ()


@pytest.mark.parametrize(("step_seconds", "expected_discarded"), [(1000, 15), (18000, 1)])
def test_simulate_thermal_warmup_ceils_partial_steps(
    step_seconds: int, expected_discarded: int
) -> None:
    length = 20
    outdoor = tuple(10.0 + 0.2 * i for i in range(length))
    solar = tuple(300.0 for _ in range(length))

    warm = simulate_thermal(
        outdoor,
        solar,
        shaded_solar(solar),
        start_temp_c=None,
        h_w_per_k=70.0,
        c_kwh_per_k=4.0,
        step_seconds=step_seconds,
    )
    full = simulate_thermal(
        outdoor,
        solar,
        shaded_solar(solar),
        start_temp_c=outdoor[0],
        h_w_per_k=70.0,
        c_kwh_per_k=4.0,
        step_seconds=step_seconds,
    )

    # ceil(4 h / step) covers a partial step: 14400/1000 -> 15, 14400/18000 -> 1.
    assert warm.warmup_discarded == expected_discarded
    assert len(warm.open_c) == length - expected_discarded
    assert warm.open_c == pytest.approx(full.open_c[expected_discarded:])
    assert warm.shaded_c == pytest.approx(full.shaded_c[expected_discarded:])


@pytest.mark.parametrize(
    ("outdoor", "solar_open", "solar_shaded", "start", "h", "c", "step"),
    [
        ((10.0,), (0.0, 0.0), (0.0,), 20.0, 70.0, 4.0, 900),
        ((), (), (), 20.0, 70.0, 4.0, 900),
        ((10.0,), (float("nan"),), (0.0,), 20.0, 70.0, 4.0, 900),
        ((10.0,), (0.0,), (0.0,), 20.0, 0.0, 4.0, 900),
        ((10.0,), (0.0,), (0.0,), 20.0, 70.0, 0.0, 900),
        ((10.0,), (0.0,), (0.0,), 20.0, 70.0, 4.0, 0),
        ((10.0,), (0.0,), (0.0,), float("inf"), 70.0, 4.0, 900),
    ],
)
def test_simulate_thermal_rejects_invalid_inputs(
    outdoor: tuple[float, ...],
    solar_open: tuple[float, ...],
    solar_shaded: tuple[float, ...],
    start: float | None,
    h: float,
    c: float,
    step: int,
) -> None:
    with pytest.raises(ValueError):
        simulate_thermal(
            outdoor,
            solar_open,
            solar_shaded,
            start_temp_c=start,
            h_w_per_k=h,
            c_kwh_per_k=c,
            step_seconds=step,
        )


# ---------------------------------------------------------------------------
# Calibration


def _synthetic_room(
    h_w_per_k: float,
    c_kwh_per_k: float,
    *,
    step_seconds: int = 900,
    length: int = 120,
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    outdoor = tuple(12.0 + 6.0 * math.sin(2.0 * math.pi * i / 96.0) for i in range(length))
    solar = tuple(
        max(0.0, 700.0 * math.sin(2.0 * math.pi * (i - 24) / 96.0)) for i in range(length)
    )
    room = [22.0]
    factor = (step_seconds / 3600.0) / (c_kwh_per_k * 1000.0)
    for i in range(length - 1):
        current = room[i]
        next_temp = current + (solar[i] - h_w_per_k * (current - outdoor[i])) * factor
        room.append(next_temp)
    return tuple(room), outdoor, solar


def test_calibrate_thermal_recovers_known_synthetic_parameters() -> None:
    room, outdoor, solar = _synthetic_room(85.0, 3.7)

    calibration = calibrate_thermal(room, outdoor, solar, step_seconds=900)
    again = calibrate_thermal(room, outdoor, solar, step_seconds=900)

    assert calibration == again  # deterministic
    assert calibration.valid is True
    assert calibration.n_samples == 119
    assert calibration.rmse_c is not None
    assert calibration.rmse_c <= 1e-6
    assert calibration.h_w_per_k == pytest.approx(85.0, abs=1.5)
    assert calibration.c_kwh_per_k == pytest.approx(3.7, abs=0.15)


def test_calibrate_thermal_recovers_off_grid_parameters_from_noisy_series() -> None:
    h_w_per_k = 83.3
    c_kwh_per_k = 3.42
    step_seconds = 777
    length = 240
    outdoor = tuple(11.0 + 5.0 * math.sin(2.0 * math.pi * i / 110.0) for i in range(length))
    solar = tuple(
        max(0.0, 650.0 * math.sin(2.0 * math.pi * (i - 40) / 110.0)) for i in range(length)
    )
    factor = (step_seconds / 3600.0) / (c_kwh_per_k * 1000.0)
    room = [21.0]
    for i in range(length - 1):
        current = room[i]
        next_temp = current + (solar[i] - h_w_per_k * (current - outdoor[i])) * factor
        # Deterministic measurement noise, well below the RMSE limit.
        room.append(next_temp + 0.05 * math.sin(1.3 * i))

    calibration = calibrate_thermal(room, outdoor, solar, step_seconds=step_seconds)

    assert calibration.valid is True
    assert calibration.n_samples == length - 1
    assert calibration.rmse_c is not None
    assert calibration.rmse_c <= 0.1
    assert calibration.h_w_per_k == pytest.approx(h_w_per_k, abs=2.0)
    assert calibration.c_kwh_per_k == pytest.approx(c_kwh_per_k, abs=0.25)


def test_calibrate_thermal_flat_series_is_unidentifiable_and_invalid() -> None:
    # Constant room, outdoor and solar: every (H, C) pair predicts the same
    # delta, so a "valid" corner result would be meaningless.
    calibration = calibrate_thermal((20.0,) * 40, (20.0,) * 40, (0.0,) * 40)

    assert calibration.valid is False
    assert calibration.h_w_per_k == pytest.approx(DEFAULT_H_W_PER_K)
    assert calibration.c_kwh_per_k == pytest.approx(DEFAULT_C_KWH_PER_K)
    assert calibration.rmse_c is None
    assert calibration.n_samples == 39


def test_calibrate_thermal_too_short_series_returns_invalid_defaults() -> None:
    calibration = calibrate_thermal(
        (20.0,) * 10,
        (10.0,) * 10,
        (0.0,) * 10,
    )

    assert calibration.valid is False
    assert calibration.h_w_per_k == pytest.approx(DEFAULT_H_W_PER_K)
    assert calibration.c_kwh_per_k == pytest.approx(DEFAULT_C_KWH_PER_K)
    assert calibration.rmse_c is None
    assert calibration.n_samples == 9


def test_calibrate_thermal_ignores_non_finite_samples_and_invalidates_if_too_few() -> None:
    room = tuple(float("nan") if i < 16 else 20.0 for i in range(40))
    outdoor = (15.0,) * 40
    solar = (0.0,) * 40

    calibration = calibrate_thermal(room, outdoor, solar)

    assert calibration.valid is False
    assert calibration.h_w_per_k == pytest.approx(DEFAULT_H_W_PER_K)
    assert calibration.c_kwh_per_k == pytest.approx(DEFAULT_C_KWH_PER_K)
    assert calibration.rmse_c is None
    assert calibration.n_samples == 23


def test_calibrate_thermal_noisy_series_above_rmse_limit_is_invalid() -> None:
    room = tuple(20.0 if i % 2 == 0 else 30.0 for i in range(40))
    outdoor = (20.0,) * 40
    solar = (0.0,) * 40

    calibration = calibrate_thermal(room, outdoor, solar)

    assert calibration.valid is False
    assert calibration.h_w_per_k == pytest.approx(DEFAULT_H_W_PER_K)
    assert calibration.c_kwh_per_k == pytest.approx(DEFAULT_C_KWH_PER_K)
    assert calibration.rmse_c is None
    assert calibration.n_samples == 39


def test_calibrate_thermal_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError):
        calibrate_thermal((20.0,) * 5, (10.0,) * 4, (0.0,) * 5)
    with pytest.raises(ValueError):
        calibrate_thermal((20.0,) * 5, (10.0,) * 5, (0.0,) * 6)


def test_thermal_calibration_serializes_to_json_safe_dict_and_back() -> None:
    calibration = ThermalCalibration(
        h_w_per_k=70.0,
        c_kwh_per_k=4.0,
        rmse_c=0.5,
        valid=True,
        n_samples=40,
    )

    data = calibration.to_dict()

    assert set(data) == {"h_w_per_k", "c_kwh_per_k", "rmse_c", "valid", "n_samples"}
    json.dumps(data)  # JSON-safe
    assert ThermalCalibration.from_dict(data) == calibration

    invalid_data = calibration.to_dict()
    invalid_data["rmse_c"] = None
    invalid_data["valid"] = False
    assert ThermalCalibration.from_dict(invalid_data).valid is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("h_w_per_k", 0.0),
        ("h_w_per_k", float("nan")),
        ("c_kwh_per_k", -1.0),
        ("c_kwh_per_k", float("inf")),
        ("rmse_c", -0.1),
        ("rmse_c", float("nan")),
        ("valid", "yes"),
        ("valid", 1),
        ("n_samples", -1),
        ("n_samples", True),
        ("n_samples", 1.5),
    ],
)
def test_thermal_calibration_from_dict_validates_fields(field: str, value: object) -> None:
    data = ThermalCalibration(70.0, 4.0, 0.5, True, 40).to_dict()
    data[field] = value

    with pytest.raises(ValueError):
        ThermalCalibration.from_dict(data)


def test_thermal_calibration_from_dict_requires_all_fields() -> None:
    data = ThermalCalibration(70.0, 4.0, 0.5, True, 40).to_dict()
    del data["h_w_per_k"]

    with pytest.raises(ValueError):
        ThermalCalibration.from_dict(data)


def test_thermal_calibration_from_dict_rejects_valid_without_rmse() -> None:
    data = ThermalCalibration(70.0, 4.0, 0.5, True, 40).to_dict()
    data["rmse_c"] = None

    with pytest.raises(ValueError):
        ThermalCalibration.from_dict(data)


# ---------------------------------------------------------------------------
# Import isolation (O4)


def _imported_paths(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    paths: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                paths.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                paths.append((node.lineno, node.module))
                for alias in node.names:
                    paths.append((node.lineno, f"{node.module}.{alias.name}"))
            else:
                for alias in node.names:
                    paths.append((node.lineno, alias.name))
    return paths


def test_rules_and_engine_never_import_thermal() -> None:
    offending: list[str] = []
    for filename in ("rules.py", "engine.py"):
        path = ENGINE_DIR / filename
        for lineno, imported in _imported_paths(path):
            if "thermal" in imported.split("."):
                offending.append(f"{filename}:{lineno} imports {imported}")

    assert offending == []


def test_thermal_never_imports_rules_or_engine() -> None:
    offending: list[str] = []
    path = ENGINE_DIR / "thermal.py"
    for lineno, imported in _imported_paths(path):
        if any(part in {"rules", "engine"} for part in imported.split(".")):
            offending.append(f"thermal.py:{lineno} imports {imported}")

    assert offending == []


# ---------------------------------------------------------------------------
# Replay provenance: model temperatures are never rule inputs


SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
NOW = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
WINDOW_ID = "w"


def _window() -> WindowConfig:
    geometry = WindowGeometry(
        window_id=WINDOW_ID,
        azimuth_deg=180.0,
        width_m=1.2,
        height_m=1.0,
        frame_width_m=0.125,
    )
    return WindowConfig(
        window_id=WINDOW_ID,
        name="Test window",
        geometry=geometry,
        schwelle_poa_an=300.0,
        schwelle_poa_diffus=1000.0,
        schwelle_poa_c=1000.0,
        temp_innen_a=22.0,
        temp_innen_b=26.0,
        temp_innen_c=26.0,
        temp_aussen_a=30.0,
        temp_aussen_b=35.0,
        temp_aussen_c=35.0,
        temp_prognose_c=35.0,
        kinderschutz=False,
        start_hour=None,
    )


def _snapshot(indoor_source: Source) -> Snapshot:
    def reading(value: float, source: Source) -> ResolvedReading:
        return ResolvedReading(
            value=value,
            quality=Quality.OK,
            source=source,
            observed_at=NOW,
        )

    readings = {
        KEY_GHI: reading(800.0, Source.MEASURED),
        KEY_DHI: reading(100.0, Source.MEASURED),
        KEY_TEMP_OUTDOOR: reading(20.0, Source.MEASURED),
        KEY_WIND_KMH: reading(5.0, Source.MEASURED),
        KEY_GUST_KMH: reading(10.0, Source.MEASURED),
        KEY_FORECAST_1H: reading(22.0, Source.FORECAST),
        KEY_FORECAST_2H: reading(23.0, Source.FORECAST),
        KEY_DAILY_HIGH: reading(25.0, Source.FORECAST),
        KEY_DAILY_HIGH_PEAK_AT: reading(NOW.timestamp() + 3600.0, Source.FORECAST),
        KEY_WEATHER_WARNING: reading(0.0, Source.EXTERNAL),
        KEY_MAINTENANCE: reading(0.0, Source.EXTERNAL),
        indoor_temp_key(WINDOW_ID): reading(24.0, indoor_source),
    }
    return Snapshot(taken_at=NOW, readings=readings)


def test_replay_model_indoor_temperature_never_drives_mode4_or_shading() -> None:
    config = SystemConfig(site=SITE, windows=(_window(),))

    measured = evaluate(_snapshot(Source.MEASURED), config, None, NOW, Policy.REPLAY)
    assert measured.windows[WINDOW_ID].modes[4].state is ConditionState.TRUE
    assert measured.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is Decision.ON

    modeled = evaluate(_snapshot(Source.MODEL), config, None, NOW, Policy.REPLAY)
    mode4 = modeled.windows[WINDOW_ID].modes[4]

    assert mode4.state is ConditionState.UNKNOWN
    assert modeled.windows[WINDOW_ID].rules[RuleKind.SHADING].raw_decision is Decision.UNKNOWN
    indoor_condition = next(
        condition
        for condition in mode4.conditions
        if condition.key == "indoor_above_ziel_a_preheat"
    )
    assert indoor_condition.state is ConditionState.UNKNOWN
    assert indoor_condition.reason == "source_model_not_allowed"
