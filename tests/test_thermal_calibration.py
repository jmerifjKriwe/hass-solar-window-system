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
