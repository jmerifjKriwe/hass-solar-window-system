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
  `T += (Q_solar - H * (T - T_out)) * (step_seconds / 3600) / (C * 1000)`.
  The recorder has no room heat-flux sensor, so GHI in W/m² is used as a
  `solar_open_w` proxy and converted to W with the window's open-glass solar
  gain: `solar_w = ghi_wm2 * g_value * effective_glass_area_m2`
  (`solar_gain_factor_w_per_wm2`, where the window beam/diffuse detail is
  intentionally collapsed to GHI). The factor is supplied by the caller from
  the active window geometry; the default 1.0 leaves raw GHI W/m².

All three output tuples preserve chronological snapshot order (`at`) and
always have equal length: a snapshot is retained only when all three readings
are usable, so gaps are omitted deterministically (never interpolated).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from .engine.model import KEY_GHI, KEY_TEMP_OUTDOOR, Quality, indoor_temp_key

__all__ = [
    "DEFAULT_DAYS",
    "MAX_DAYS",
    "MIN_DAYS",
    "O4_NOTE",
    "THERMAL_STEP",
    "build_thermal_series",
]

DEFAULT_DAYS = 14
MIN_DAYS = 1
MAX_DAYS = 30
THERMAL_STEP = timedelta(minutes=15)

O4_NOTE = (
    "O4: Die Kalibrierung ist kein Regeleingang und wird von keiner Regel "
    "und keiner Policy (LIVE/REPLAY) gelesen."
)


def _usable_value(readings: Mapping[str, Any], key: str) -> float | None:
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
    return number


def build_thermal_series(
    timed_snapshots: Sequence[Any],
    window_id: str,
    *,
    solar_gain_factor_w_per_wm2: float = 1.0,
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    """Build aligned (room_c, outdoor_c, solar_w) series, dropping gaps.

    Input items expose `.at` and `.snapshot.readings` (TimedSnapshot or a
    test stand-in). Snapshots are processed in ascending `.at` order. A
    snapshot contributes only when indoor (for `window_id`), outdoor and GHI
    readings are all `Quality.OK` with finite values. No interpolation, no
    fallback values.

    `solar_gain_factor_w_per_wm2` must be finite and positive; it converts
    GHI W/m² into the `solar_open_w` heat input in W (see module docstring).
    """
    factor = float(solar_gain_factor_w_per_wm2)
    if not math.isfinite(factor) or factor <= 0.0:
        raise ValueError(f"solar_gain_factor_w_per_wm2 must be finite and positive, got {factor!r}")

    indoor_key = indoor_temp_key(window_id)
    ordered = sorted(timed_snapshots, key=lambda item: item.at)
    room: list[float] = []
    outdoor: list[float] = []
    solar: list[float] = []
    for timed in ordered:
        readings = timed.snapshot.readings
        indoor_value = _usable_value(readings, indoor_key)
        outdoor_value = _usable_value(readings, KEY_TEMP_OUTDOOR)
        ghi_value = _usable_value(readings, KEY_GHI)
        if indoor_value is None or outdoor_value is None or ghi_value is None:
            continue
        room.append(indoor_value)
        outdoor.append(outdoor_value)
        solar.append(ghi_value * factor)
    return tuple(room), tuple(outdoor), tuple(solar)
