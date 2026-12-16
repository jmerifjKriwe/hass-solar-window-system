"""Pure helpers for panel-driven thermal model calibration (F5, O4).

This module builds the three measured series consumed by
`engine.thermal.calibrate_thermal` from resolved recorder snapshots. It is
integration-side glue and deliberately contains no Home Assistant imports, no
clock and no rule logic.

O4 boundary: calibration only persists fitted parameters
(`ThermalCalibration`) under a room key in the config entry for display and
future simulation. No rule, policy or `evaluate()` call reads the stored
calibration; missing measured indoor temperature still yields UNKNOWN.

Series semantics passed to `calibrate_thermal(room, outdoor, solar)`:

- `room`: measured indoor temperature in °C at the window's effective indoor
  entity (key `indoor_temp:<window_id>`). Snapshots whose reading is absent,
  not `Quality.OK`, or non-finite are dropped.
- `outdoor`: measured outdoor temperature in °C (`temp_outdoor`), from the
  same retained snapshots.
- `solar`: `calibrate_thermal` integrates a heat input Q_solar in watts:
  `T += (Q_solar - H * (T - T_out)) * (dt / 3600) / (C * 1000)`.
  The recorder has no room heat-flux sensor, so GHI in W/m² is used as a
  `solar_open_w` proxy and converted to W with the window's open-glass solar
  gain: `solar_w = ghi_wm2 * g_value * effective_glass_area_m2`
  (`solar_gain_factor_w_per_wm2`, where the window beam/diffuse detail is
  intentionally collapsed to GHI). The factor is supplied by the caller from
  the active window geometry; the default 1.0 leaves raw GHI W/m².

All three output tuples preserve chronological snapshot order (`at`) and
always have equal length: a snapshot is retained only when all three readings
are usable, so gaps are omitted deterministically (never interpolated).

Contiguous runs and statistics: `build_thermal_series_timed` also returns the
elapsed seconds for every adjacent retained pair. A pair is valid only when
its timestamp delta equals the expected grid step exactly; a gap yields
`None` so `calibrate_thermal` (via `elapsed_seconds`) never pairs across a
real elapsed gap. For statistics-sourced loads (`hourly=True`) samples are
deduplicated to one per hourly statistic observation (using the reading's
`observed_at` hour, not the 15-min expansion grid) and expected to be 3600 s
apart.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .engine.model import KEY_GHI, KEY_TEMP_OUTDOOR, Quality, ResolvedReading, indoor_temp_key

__all__ = [
    "DEFAULT_DAYS",
    "MAX_DAYS",
    "MIN_DAYS",
    "O4_NOTE",
    "THERMAL_STEP",
    "ThermalSeries",
    "build_thermal_series",
    "build_thermal_series_timed",
]

DEFAULT_DAYS = 14
MIN_DAYS = 1
MAX_DAYS = 30
THERMAL_STEP = timedelta(minutes=15)

O4_NOTE = (
    "O4: Die Kalibrierung ist kein Regeleingang und wird von keiner Regel "
    "und keiner Policy (LIVE/REPLAY) gelesen."
)


@dataclass(frozen=True, slots=True)
class ThermalSeries:
    """Aligned series plus per-transition elapsed seconds (`None` at gaps)."""

    room_c: tuple[float, ...]
    outdoor_c: tuple[float, ...]
    solar_w: tuple[float, ...]
    elapsed_seconds: tuple[float | None, ...]


def _usable_reading(readings: Mapping[str, Any], key: str) -> ResolvedReading | None:
    reading = readings.get(key)
    if reading is None:
        return None
    if reading.quality is not Quality.OK:
        return None
    value = reading.value
    if value is None:
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    if not math.isfinite(number):
        return None
    return reading


def _hour_floor(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        utc = value.replace(tzinfo=UTC)
    else:
        utc = value.astimezone(UTC)
    return utc.replace(minute=0, second=0, microsecond=0)


def _retained_rows(
    timed_snapshots: Sequence[Any],
    window_id: str,
    solar_gain_factor_w_per_wm2: float,
    *,
    hourly: bool,
) -> list[tuple[datetime, float, float, float]]:
    factor = float(solar_gain_factor_w_per_wm2)
    if not math.isfinite(factor) or factor <= 0.0:
        raise ValueError(f"solar_gain_factor_w_per_wm2 must be finite and positive, got {factor!r}")

    indoor_key = indoor_temp_key(window_id)
    rows: list[tuple[datetime, float, float, float]] = []
    seen_hours: set[datetime] = set()
    for timed in sorted(timed_snapshots, key=lambda item: item.at):
        readings = timed.snapshot.readings
        indoor_reading = _usable_reading(readings, indoor_key)
        outdoor_reading = _usable_reading(readings, KEY_TEMP_OUTDOOR)
        ghi_reading = _usable_reading(readings, KEY_GHI)
        if indoor_reading is None or outdoor_reading is None or ghi_reading is None:
            continue
        room = float(indoor_reading.value)  # type: ignore[arg-type]
        outdoor = float(outdoor_reading.value)  # type: ignore[arg-type]
        ghi = float(ghi_reading.value)  # type: ignore[arg-type]
        if hourly:
            observed = indoor_reading.observed_at or timed.at
            effective_at = _hour_floor(observed)
            if effective_at in seen_hours:
                continue
            seen_hours.add(effective_at)
        else:
            effective_at = timed.at
        rows.append((effective_at, room, outdoor, ghi * factor))
    rows.sort(key=lambda row: row[0])
    return rows


def build_thermal_series(
    timed_snapshots: Sequence[Any],
    window_id: str,
    *,
    solar_gain_factor_w_per_wm2: float = 1.0,
    hourly: bool = False,
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    """Build aligned (room_c, outdoor_c, solar_w) series, dropping gaps.

    Input items expose `.at` and `.snapshot.readings` (TimedSnapshot or a
    test stand-in). Snapshots are processed in ascending `.at` order. A
    snapshot contributes only when indoor (for `window_id`), outdoor and GHI
    readings are all `Quality.OK` with finite values. No interpolation, no
    fallback values.

    `solar_gain_factor_w_per_wm2` must be finite and positive; it converts
    GHI W/m² into the `solar_open_w` heat input in W (see module docstring).
    `hourly=True` deduplicates statistics grids to one sample per hourly
    reading observation. This function discards timing information: callers
    that calibrate must use `build_thermal_series_timed` and pass
    `elapsed_seconds` so gaps are never paired across.
    """
    rows = _retained_rows(
        timed_snapshots,
        window_id,
        solar_gain_factor_w_per_wm2,
        hourly=hourly,
    )
    return (
        tuple(row[1] for row in rows),
        tuple(row[2] for row in rows),
        tuple(row[3] for row in rows),
    )


def build_thermal_series_timed(
    timed_snapshots: Sequence[Any],
    window_id: str,
    *,
    solar_gain_factor_w_per_wm2: float = 1.0,
    hourly: bool = False,
    grid_step_seconds: float = 900.0,
) -> ThermalSeries:
    """Build series with elapsed seconds per adjacent retained pair.

    Adjacent pairs whose elapsed time is not exactly `grid_step_seconds`
    (for example across a real recording gap) get `None`; passing the result
    to `calibrate_thermal(..., elapsed_seconds=...)` excludes those pairs.
    `hourly=True` uses the statistic observation hour as the effective time
    and expects consecutive hourly samples 3600 s apart.
    """
    step = float(grid_step_seconds)
    if not math.isfinite(step) or step <= 0.0:
        raise ValueError(f"grid_step_seconds must be finite and positive, got {step!r}")
    rows = _retained_rows(
        timed_snapshots,
        window_id,
        solar_gain_factor_w_per_wm2,
        hourly=hourly,
    )
    elapsed: list[float | None] = []
    for previous, current in zip(rows, rows[1:], strict=False):
        delta = (current[0] - previous[0]).total_seconds()
        elapsed.append(delta if math.isclose(delta, step, rel_tol=0.0, abs_tol=1e-6) else None)
    return ThermalSeries(
        room_c=tuple(row[1] for row in rows),
        outdoor_c=tuple(row[2] for row in rows),
        solar_w=tuple(row[3] for row in rows),
        elapsed_seconds=tuple(elapsed),
    )
