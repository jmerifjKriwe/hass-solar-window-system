"""Core data types, reading resolution and data quality for the pure-Python engine."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

# Canonical reading keys used by the rule engine. A mandatory input is usable
# only when its ResolvedReading exists, quality is OK and value is not None.
KEY_GHI = "ghi"
KEY_DHI = "dhi"
KEY_TEMP_OUTDOOR = "temp_outdoor"
KEY_WIND_KMH = "wind_kmh"
KEY_GUST_KMH = "gust_kmh"
KEY_FORECAST_1H = "forecast_1h"
KEY_FORECAST_2H = "forecast_2h"
KEY_DAILY_HIGH = "daily_high"
KEY_DAILY_HIGH_PEAK_AT = "daily_high_peak_at"
KEY_WEATHER_WARNING = "weather_warning"
KEY_MAINTENANCE = "maintenance"
INDOOR_TEMP_KEY_PREFIX = "indoor_temp:"


def indoor_temp_key(window_id: str) -> str:
    """Return the canonical reading key for one window's indoor temperature."""
    return f"{INDOOR_TEMP_KEY_PREFIX}{window_id}"


class Source(StrEnum):
    """Origin of a reading."""

    MEASURED = "measured"
    FORECAST = "forecast"
    MODEL = "model"
    ARCHIVE = "archive"
    EXTERNAL = "external"


class Quality(StrEnum):
    """Verdict on a single reading; the raw value is never clamped or replaced."""

    OK = "ok"
    STALE = "stale"
    MISSING = "missing"
    INVALID = "invalid"
    SUSPICIOUS = "suspicious"


@dataclass(frozen=True, slots=True)
class Reading:
    """A raw reading as supplied by an input source."""

    value: float | None
    observed_at: datetime | None
    source: Source


@dataclass(frozen=True, slots=True)
class SensorSpec:
    """Validation and freshness bounds for one signal.

    `max_age=None` disables the staleness verdict entirely (no STALE);
    persistent helpers whose readable state is authoritative regardless of
    its timestamp use it. All other specs keep a finite bound.
    """

    key: str
    unit: str
    source: Source
    max_age: timedelta | None
    min_value: float
    max_value: float
    clear_sky_max_factor: float | None = None


@dataclass(frozen=True, slots=True)
class ResolvedReading:
    """A reading together with its quality verdict.

    `value` is always the raw value from the input (including NaN, infinities
    or out-of-range values); consumers must inspect `quality` before using it.
    """

    value: float | None
    quality: Quality
    source: Source
    observed_at: datetime | None


@dataclass(frozen=True, slots=True)
class Snapshot:
    """All resolved readings at one evaluation instant."""

    taken_at: datetime
    readings: Mapping[str, ResolvedReading]


@dataclass(frozen=True, slots=True)
class SiteConfig:
    """Geographic site of the installation.

    `timezone_name` is informational for callers; solar calculations accept any
    timezone-aware datetime and convert it internally. `elevation_m` is the
    site elevation above sea level in metres (finite, -500..9000), used for
    the clear-sky GHI pressure correction; it is the last field so existing
    positional construction keeps working.
    """

    latitude_deg: float
    longitude_deg: float
    timezone_name: str = "UTC"
    elevation_m: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.elevation_m, bool):
            raise ValueError(f"elevation_m must be a finite number, got {self.elevation_m!r}")
        try:
            elevation = float(self.elevation_m)
        except TypeError, ValueError:
            raise ValueError(
                f"elevation_m must be a finite number, got {self.elevation_m!r}"
            ) from None
        if not math.isfinite(elevation) or not -500.0 <= elevation <= 9000.0:
            raise ValueError(
                f"elevation_m must be finite and in [-500, 9000], got {self.elevation_m!r}"
            )
        # Store the validated numeric value: a string input must not survive
        # into clear-sky arithmetic (TypeError) just because float() accepted it.
        object.__setattr__(self, "elevation_m", elevation)


@dataclass(frozen=True, slots=True)
class Surface:
    """Window surface orientation.

    `azimuth_deg` is clockwise from north; `tilt_deg` is 0 for a horizontal
    surface facing up and 90 for a vertical surface.
    """

    azimuth_deg: float
    tilt_deg: float


def resolve(
    reading: Reading | None,
    spec: SensorSpec,
    now: datetime,
    clear_sky: float | None = None,
) -> ResolvedReading:
    """Resolve a raw reading into a quality-tagged reading.

    Precedence: missing reading/value -> MISSING; future or absent timestamp ->
    INVALID; age above `spec.max_age` (when not None) -> STALE; non-finite or out-of-range
    value -> INVALID; value above `clear_sky_max_factor * clear_sky` (only when
    both are provided) -> SUSPICIOUS. Values are never clamped or replaced.
    """
    if reading is None:
        return ResolvedReading(
            value=None,
            quality=Quality.MISSING,
            source=spec.source,
            observed_at=None,
        )
    if reading.value is None:
        return ResolvedReading(
            value=None,
            quality=Quality.MISSING,
            source=reading.source,
            observed_at=reading.observed_at,
        )

    value = reading.value

    def invalid() -> ResolvedReading:
        return ResolvedReading(
            value=value,
            quality=Quality.INVALID,
            source=reading.source,
            observed_at=reading.observed_at,
        )

    if reading.observed_at is None:
        return invalid()
    age = now - reading.observed_at
    if age < timedelta(0):
        return invalid()
    if spec.max_age is not None and age > spec.max_age:
        return ResolvedReading(
            value=value,
            quality=Quality.STALE,
            source=reading.source,
            observed_at=reading.observed_at,
        )
    if not math.isfinite(value) or value < spec.min_value or value > spec.max_value:
        return invalid()
    if spec.clear_sky_max_factor is not None and clear_sky is not None:
        if value > spec.clear_sky_max_factor * clear_sky:
            return ResolvedReading(
                value=value,
                quality=Quality.SUSPICIOUS,
                source=reading.source,
                observed_at=reading.observed_at,
            )
    return ResolvedReading(
        value=value,
        quality=Quality.OK,
        source=reading.source,
        observed_at=reading.observed_at,
    )
