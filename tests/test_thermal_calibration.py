"""Tests for the pure panel-driven thermal calibration series builder."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.solar_window_system.engine.model import (
    KEY_GHI,
    KEY_TEMP_OUTDOOR,
    Quality,
    ResolvedReading,
    Snapshot,
    Source,
    indoor_temp_key,
)
from custom_components.solar_window_system.history import LoadOrigin, TimedSnapshot
from custom_components.solar_window_system.thermal_calibration import (
    DEFAULT_DAYS,
    MAX_DAYS,
    MIN_DAYS,
    build_thermal_series,
)

START = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


def _reading(value: float | None, quality: Quality = Quality.OK) -> ResolvedReading:
    return ResolvedReading(
        value=value,
        quality=quality,
        source=Source.MEASURED,
        observed_at=START if value is not None else None,
    )


def _snapshot(
    offset_minutes: int,
    *,
    indoor: float | None = 21.0,
    outdoor: float | None = 15.0,
    ghi: float | None = 400.0,
    indoor_quality: Quality = Quality.OK,
    outdoor_quality: Quality = Quality.OK,
    ghi_quality: Quality = Quality.OK,
    window_id: str = "w1",
) -> TimedSnapshot:
    at = START + timedelta(minutes=offset_minutes)
    readings = {}
    if indoor is not None:
        readings[indoor_temp_key(window_id)] = _reading(indoor, indoor_quality)
    if outdoor is not None:
        readings[KEY_TEMP_OUTDOOR] = _reading(outdoor, outdoor_quality)
    if ghi is not None:
        readings[KEY_GHI] = _reading(ghi, ghi_quality)
    return TimedSnapshot(
        at=at,
        snapshot=Snapshot(taken_at=at, readings=readings),
        origin=LoadOrigin.RECORDER,
    )


def test_constants_pin_frame_bounds() -> None:
    assert DEFAULT_DAYS == 14
    assert MIN_DAYS == 1
    assert MAX_DAYS == 30


def test_build_thermal_series_orders_and_scales_ghi_to_solar_watts() -> None:
    # Deliberately shuffled input: the builder returns chronological order.
    snapshots = [
        _snapshot(30, indoor=22.0, outdoor=16.0, ghi=500.0),
        _snapshot(0, indoor=20.0, outdoor=14.0, ghi=300.0),
        _snapshot(15, indoor=21.0, outdoor=15.0, ghi=400.0),
    ]
    room, outdoor, solar = build_thermal_series(snapshots, "w1", solar_gain_factor_w_per_wm2=0.75)

    assert room == (20.0, 21.0, 22.0)
    assert outdoor == (14.0, 15.0, 16.0)
    # solar_open_w = GHI W/m2 * gain factor (g_value * effective_glass_area_m2).
    assert solar == (225.0, 300.0, 375.0)


def test_build_thermal_series_drops_every_gap_deterministically() -> None:
    snapshots = [
        _snapshot(0, indoor=20.0, outdoor=14.0, ghi=300.0),
        _snapshot(15, indoor=None),  # missing indoor reading
        _snapshot(30, indoor=21.0, outdoor=None),  # missing outdoor reading
        _snapshot(45, indoor=22.0, outdoor=15.0, ghi=None),  # missing ghi reading
        _snapshot(60, indoor=23.0, outdoor=15.0, ghi=500.0, indoor_quality=Quality.STALE),
        _snapshot(75, indoor=24.0, outdoor=16.0, ghi=600.0, outdoor_quality=Quality.INVALID),
        _snapshot(90, indoor=25.0, outdoor=17.0, ghi=700.0, ghi_quality=Quality.SUSPICIOUS),
        _snapshot(105, indoor=23.0, outdoor=16.0, ghi=500.0),
        _snapshot(120, indoor=math.nan, outdoor=17.0, ghi=550.0),
        _snapshot(135, indoor=24.0, outdoor=17.0, ghi=550.0),
    ]
    room, outdoor, solar = build_thermal_series(snapshots, "w1")

    assert room == (20.0, 23.0, 24.0)
    assert outdoor == (14.0, 16.0, 17.0)
    # Default factor 1.0 keeps GHI W/m2 (callers pass the window gain for W).
    assert solar == (300.0, 500.0, 550.0)


def test_build_thermal_series_ignores_other_windows_indoor_readings() -> None:
    other = _snapshot(0, indoor=19.0, window_id="w2")
    own = _snapshot(15, indoor=20.0, window_id="w1")
    room, outdoor, solar = build_thermal_series([other, own], "w1")
    assert room == (20.0,)
    assert outdoor == (15.0,)
    assert solar == (400.0,)


def test_build_thermal_series_rejects_non_positive_or_non_finite_factor() -> None:
    with pytest.raises(ValueError):
        build_thermal_series([], "w1", solar_gain_factor_w_per_wm2=0.0)
    with pytest.raises(ValueError):
        build_thermal_series([], "w1", solar_gain_factor_w_per_wm2=math.nan)


def _model_snapshots(
    count: int = 160,
    *,
    h_w_per_k: float = 85.0,
    c_kwh_per_k: float = 3.7,
    step: timedelta = timedelta(minutes=15),
    gain: float = 0.5 * 0.95 * 0.75,
    skip: set[int] | None = None,
) -> list[TimedSnapshot]:
    skip = skip or set()
    factor = (step.total_seconds() / 3600.0) / (c_kwh_per_k * 1000.0)
    room = 22.0
    snapshots: list[TimedSnapshot] = []
    for index in range(count):
        ghi = max(0.0, 650.0 * math.sin(index / 9.0) + 120.0)
        outdoor = 18.0 + 6.0 * math.sin(index / 14.0)
        at = START + index * step
        if index not in skip:
            readings = {
                indoor_temp_key("w1"): ResolvedReading(
                    value=room, quality=Quality.OK, source=Source.MEASURED, observed_at=at
                ),
                KEY_TEMP_OUTDOOR: ResolvedReading(
                    value=outdoor, quality=Quality.OK, source=Source.MEASURED, observed_at=at
                ),
                KEY_GHI: ResolvedReading(
                    value=ghi, quality=Quality.OK, source=Source.MEASURED, observed_at=at
                ),
            }
            snapshots.append(
                TimedSnapshot(
                    at=at,
                    snapshot=Snapshot(taken_at=at, readings=readings),
                    origin=LoadOrigin.RECORDER,
                )
            )
        solar_w = ghi * gain
        room = room + (solar_w - h_w_per_k * (room - outdoor)) * factor
    return snapshots


def test_timed_series_marks_gap_boundary_and_calibration_never_pairs_across_it() -> None:
    from custom_components.solar_window_system.engine.thermal import calibrate_thermal
    from custom_components.solar_window_system.thermal_calibration import (
        build_thermal_series_timed,
    )

    gain = 0.5 * 0.95 * 0.75
    # Remove a contiguous 3 h block (12 samples at 15 min).
    snapshots = _model_snapshots(160, skip=set(range(40, 52)))
    series = build_thermal_series_timed(snapshots, "w1", solar_gain_factor_w_per_wm2=gain)
    assert len(series.room_c) == len(series.outdoor_c) == len(series.solar_w) == 148
    assert len(series.elapsed_seconds) == 147
    gap_positions = [index for index, value in enumerate(series.elapsed_seconds) if value is None]
    assert gap_positions == [39]
    assert all(value == 900.0 for index, value in enumerate(series.elapsed_seconds) if index != 39)

    calibration = calibrate_thermal(
        series.room_c,
        series.outdoor_c,
        series.solar_w,
        step_seconds=900,
        elapsed_seconds=series.elapsed_seconds,
    )
    assert calibration.valid is True
    assert calibration.n_samples == 146
    assert calibration.h_w_per_k == pytest.approx(85.0, abs=1.5)
    assert calibration.c_kwh_per_k == pytest.approx(3.7, abs=0.15)
    assert calibration.rmse_c is not None and calibration.rmse_c <= 1e-6


def test_timed_series_marks_multiple_gaps_without_pairing_across_them() -> None:
    from custom_components.solar_window_system.engine.thermal import calibrate_thermal
    from custom_components.solar_window_system.thermal_calibration import (
        build_thermal_series_timed,
    )

    gain = 0.5 * 0.95 * 0.75
    skip = set(range(30, 34)) | set(range(80, 92)) | set(range(130, 138))
    snapshots = _model_snapshots(180, skip=skip)
    series = build_thermal_series_timed(snapshots, "w1", solar_gain_factor_w_per_wm2=gain)
    assert [index for index, value in enumerate(series.elapsed_seconds) if value is None] == [
        29,
        75,
        113,
    ]
    calibration = calibrate_thermal(
        series.room_c,
        series.outdoor_c,
        series.solar_w,
        step_seconds=900,
        elapsed_seconds=series.elapsed_seconds,
    )
    assert calibration.valid is True
    assert calibration.h_w_per_k == pytest.approx(85.0, abs=1.5)
    assert calibration.c_kwh_per_k == pytest.approx(3.7, abs=0.15)


def test_calibrate_thermal_elapsed_seconds_can_skip_a_transition() -> None:
    from custom_components.solar_window_system.engine.thermal import calibrate_thermal

    snapshots = _model_snapshots(80)
    room = tuple(snapshot.snapshot.readings[indoor_temp_key("w1")].value for snapshot in snapshots)
    outdoor = tuple(snapshot.snapshot.readings[KEY_TEMP_OUTDOOR].value for snapshot in snapshots)
    solar = tuple(
        snapshot.snapshot.readings[KEY_GHI].value * (0.5 * 0.95 * 0.75) for snapshot in snapshots
    )
    elapsed = [900.0] * (len(room) - 1)
    elapsed[20] = None
    calibration = calibrate_thermal(room, outdoor, solar, step_seconds=900, elapsed_seconds=elapsed)
    assert calibration.valid is True
    assert calibration.n_samples == len(room) - 2
    assert calibration.h_w_per_k == pytest.approx(85.0, abs=1.5)
    assert calibration.c_kwh_per_k == pytest.approx(3.7, abs=0.15)
