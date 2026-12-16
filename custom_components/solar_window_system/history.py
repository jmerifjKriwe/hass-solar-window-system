"""Bounded replay loaders for recorder history and hourly statistics.

Pure core: :func:`build_grid_snapshots` turns per-key
``(observed_at, value)`` series into a regular grid using last-known-value
semantics (no interpolation ever). Readings are resolved through
``REPLAY_SPECS`` (see below), so gaps either stay within their replay
``max_age`` or turn STALE/MISSING; they are never filled.

Recorder layer (HA-facing, lazy imports only): the synchronous recorder
functions verified against the installed Home Assistant 2026.12.2 in
``.venv`` are

- ``homeassistant.components.recorder.history.state_changes_during_period``
  (opens its own ``session_scope(..., read_only=True)``), and
- ``homeassistant.components.recorder.statistics.statistics_during_period``
  (also read-only), called with ``period="hour"``, ``types={"mean"}``.

Both are blocking database calls, so every fetch runs in an executor: the
recorder instance's ``async_add_executor_job`` (``Recorder`` in
``homeassistant.components.recorder.core``, the same pattern the recorder
websocket API uses via ``get_instance(hass).async_add_executor_job``),
falling back to ``hass.async_add_executor_job`` only when the recorder
instance provides no such method. The recorder instance itself is looked
up lazily via ``homeassistant.helpers.recorder.get_instance``. No other
recorder function is ever called: this module performs no writes.

Boundary states (verified in HA 2026.12.2 source): the main history query
filters ``last_updated_ts > start`` and ``< end`` and the start-time-state
query filters ``last_updated_ts < epoch``, so a state exactly at a chunk
boundary matches neither. Each chunk is therefore fetched with a 1-second
epsilon overlap on both sides, then filtered client-side to
``[chunk_start, chunk_end]`` inclusive (the single start-state seed before
the query window is kept as last-known seed) and identical consecutive
``(at, value)`` pairs are de-duplicated, so boundary states are included
exactly once.

Bounds (hard Pi limits, RAM 4 GB at its limit): the grid-point count from
range/step is preflighted before any DB work in both paths (ValueError
over ``MAX_GRID_POINTS``). Full-resolution history is used only for ranges
up to 48 h and at most 50_000 returned state rows in total (one probe row may be
materialised to detect truncation, never more). Longer ranges
go straight to hourly statistics (warning ``use_statistics``); exceeding
the row budget mid-fetch aborts the full-resolution fetch and falls back
to statistics (warning ``row_limit_fallback_statistics``; statistics
results carry ``truncated=True``). Entities without statistics stay
missing with a ``no_statistics:<key>`` warning. History queries run per
entity in day chunks and statistics fetches in chunks of at most 31 days;
``cancel_event`` is checked between chunks in both paths
(``CancelledLoad``).

Statistics units: ``statistics_during_period`` is called with explicit
target units ``{"speed": "km/h", "temperature": "°C",
"irradiance": "W/m²"}``. In HA 2026.12.2 the ``units`` argument is keyed
by unit class (``_get_statistic_to_display_unit_converter`` in
recorder/statistics.py) and HA converts the stored statistic unit to the
requested target, so means arrive in engine units regardless of the
entity's native/display unit. Note HA has no irradiance converter class,
so the irradiance entry is inert there and W/m² statistics are returned
in their native unit (the unit solar sensors report).

Limitations: history rows carry attributes only at change times. STATE
values are read for every key; a binding with an attribute reads that
attribute from the state row - in the default bindings that is
``forecast_2h`` reading ``attributes["in_2h"]``, which is missing for rows
where the attribute was not (re)reported. Unit conversion mirrors the
snapshot builder (wind m/s -> km/h, radiation kW/m2 -> W/m2,
temperature degF -> degC when a unit attribute is present).
"""

from __future__ import annotations

import bisect
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from typing import Any

from .engine.model import (
    KEY_DAILY_HIGH_PEAK_AT,
    KEY_GHI,
    KEY_MAINTENANCE,
    KEY_TEMP_OUTDOOR,
    KEY_WEATHER_WARNING,
    Reading,
    SensorSpec,
    Snapshot,
    Source,
    indoor_temp_key,
    resolve,
)
from .snapshot import DEFAULT_SPECS, INDOOR_TEMP_TEMPLATE_KEY, SnapshotConfig

__all__ = [
    "FULL_RESOLUTION_MAX_RANGE",
    "MAX_GRID_POINTS",
    "MAX_HISTORY_ROWS",
    "REPLAY_SPECS",
    "CancelledLoad",
    "LoadOrigin",
    "LoadResult",
    "TimedSnapshot",
    "build_grid_snapshots",
    "load_history_snapshots",
]

FULL_RESOLUTION_MAX_RANGE = timedelta(hours=48)
MAX_HISTORY_ROWS = 50_000
MAX_GRID_POINTS = 100_000

_REPLAY_65MIN = timedelta(minutes=65)
_REPLAY_3H = timedelta(hours=3)
_CHUNK_EPSILON = timedelta(seconds=1)
_STATISTICS_CHUNK = timedelta(days=31)
# Target units requested from the recorder statistics API, keyed by HA
# unit class (see module docstring). Speed/temperature are converted by
# HA's unit converters; irradiance has no converter class in HA 2026.12.2
# and is passed for completeness/future-proofing.
STATISTICS_UNITS: dict[str, str] = {
    "speed": "km/h",
    "temperature": "°C",
    "irradiance": "W/m²",
}

# Replay specs: DEFAULT_SPECS with relaxed freshness for replayed data.
# Sources (and value bounds) stay exactly as in DEFAULT_SPECS: recorder
# history readings keep their MEASURED/FORECAST/EXTERNAL per-key source.
# Archive readings are built directly with Source.ARCHIVE and only borrow
# these max_age bounds.
REPLAY_SPECS: dict[str, SensorSpec] = {
    **DEFAULT_SPECS,
    KEY_GHI: replace(DEFAULT_SPECS[KEY_GHI], max_age=_REPLAY_65MIN),
    "dhi": replace(DEFAULT_SPECS["dhi"], max_age=_REPLAY_65MIN),
    KEY_TEMP_OUTDOOR: replace(DEFAULT_SPECS[KEY_TEMP_OUTDOOR], max_age=_REPLAY_65MIN),
    "wind_kmh": replace(DEFAULT_SPECS["wind_kmh"], max_age=_REPLAY_65MIN),
    "gust_kmh": replace(DEFAULT_SPECS["gust_kmh"], max_age=_REPLAY_65MIN),
    INDOOR_TEMP_TEMPLATE_KEY: replace(DEFAULT_SPECS[INDOOR_TEMP_TEMPLATE_KEY], max_age=_REPLAY_3H),
    "forecast_1h": replace(DEFAULT_SPECS["forecast_1h"], max_age=_REPLAY_3H),
    "forecast_2h": replace(DEFAULT_SPECS["forecast_2h"], max_age=_REPLAY_3H),
    "daily_high": replace(DEFAULT_SPECS["daily_high"], max_age=_REPLAY_3H),
    KEY_DAILY_HIGH_PEAK_AT: replace(DEFAULT_SPECS[KEY_DAILY_HIGH_PEAK_AT], max_age=_REPLAY_3H),
    KEY_WEATHER_WARNING: replace(DEFAULT_SPECS[KEY_WEATHER_WARNING], max_age=None),
    KEY_MAINTENANCE: replace(DEFAULT_SPECS[KEY_MAINTENANCE], max_age=None),
}

_BINARY_KEYS = frozenset({KEY_WEATHER_WARNING, KEY_MAINTENANCE})
_WIND_KEYS = frozenset({"wind_kmh", "gust_kmh"})
_RADIATION_KEYS = frozenset({KEY_GHI, "dhi"})
_TEMPERATURE_KEYS = frozenset({KEY_TEMP_OUTDOOR, "forecast_1h", "forecast_2h", "daily_high"})


class LoadOrigin(StrEnum):
    """Where a replay series came from."""

    RECORDER = "recorder"
    STATISTICS = "statistics"
    ARCHIVE = "archive"


@dataclass(frozen=True, slots=True)
class TimedSnapshot:
    """One resolved snapshot at ``at`` together with its loader origin."""

    at: datetime
    snapshot: Snapshot
    origin: LoadOrigin


@dataclass(frozen=True, slots=True)
class LoadResult:
    """Result of a bounded history/archive load.

    ``truncated`` marks results whose resolution was downgraded by the Pi
    bounds (statistics instead of full-resolution history).
    """

    snapshots: tuple[TimedSnapshot, ...]
    warnings: tuple[str, ...]
    source: LoadOrigin
    truncated: bool = False

    @property
    def not_live_equivalent(self) -> bool:
        """Replay loads are never live-equivalent to measured live data."""
        return True


class CancelledLoad(Exception):  # noqa: N818 - name required by task ruling
    """Raised when ``cancel_event`` is set between loader chunks."""


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _check_grid_bound(start: datetime, end: datetime, step: timedelta) -> int:
    """Preflight grid size before any DB work; returns point count."""
    if step <= timedelta(0):
        raise ValueError(f"step must be positive, got {step!r}")
    count = (end - start) // step + 1
    if count > MAX_GRID_POINTS:
        raise ValueError(f"grid of {count} points exceeds the {MAX_GRID_POINTS} point limit")
    return count


def _append_series_point(series, key, observed_at, value) -> None:
    """Append a point, de-duplicating identical consecutive (at, value)."""
    points = series[key]
    point = (observed_at, value)
    if points and points[-1] == point:
        return
    points.append(point)


def _spec_for(key: str, specs: Mapping[str, SensorSpec]) -> SensorSpec:
    if key in specs:
        return specs[key]
    if key.startswith("indoor_temp:"):
        template = specs.get(INDOOR_TEMP_TEMPLATE_KEY) or REPLAY_SPECS[INDOOR_TEMP_TEMPLATE_KEY]
        return SensorSpec(
            key=key,
            unit=template.unit,
            source=template.source,
            max_age=template.max_age,
            min_value=template.min_value,
            max_value=template.max_value,
            clear_sky_max_factor=template.clear_sky_max_factor,
        )
    if key in REPLAY_SPECS:
        return REPLAY_SPECS[key]
    if key in DEFAULT_SPECS:
        return DEFAULT_SPECS[key]
    return SensorSpec(
        key=key,
        unit="",
        source=Source.MEASURED,
        max_age=_REPLAY_65MIN,
        min_value=-1_000_000_000.0,
        max_value=1_000_000_000.0,
    )


def build_grid_snapshots(
    series: Mapping[str, Sequence[tuple[datetime, float]]],
    start: datetime,
    end: datetime,
    step: timedelta = timedelta(minutes=15),
    specs: Mapping[str, SensorSpec] = REPLAY_SPECS,
    origin: LoadOrigin = LoadOrigin.RECORDER,
) -> tuple[TimedSnapshot, ...]:
    """Build grid snapshots from per-key series using last-known values.

    Grid points are ``start, start+step, ...`` while ``<= end`` (aligned
    from ``start``, not wall-clock quarters). Per key the value at a grid
    point is the last known value with ``observed_at <= t`` (binary
    search, never interpolated); without one the reading resolves
    MISSING. Readings are resolved at ``taken_at=t`` through ``specs``
    (per key, no clear-sky plausibility check), so stale values keep
    their raw value with quality STALE. Returns ``()`` for ``end < start``
    and raises ``ValueError`` before materialising a grid larger than
    ``MAX_GRID_POINTS``.
    """
    if step <= timedelta(0):
        raise ValueError(f"step must be positive, got {step!r}")
    start_utc = _as_utc(start)
    end_utc = _as_utc(end)
    if end_utc < start_utc:
        return ()
    count = (end_utc - start_utc) // step + 1
    if count > MAX_GRID_POINTS:
        raise ValueError(f"grid of {count} points exceeds the {MAX_GRID_POINTS} point limit")

    prepared: dict[str, tuple[list[datetime], list[float]]] = {}
    for key, points in series.items():
        cleaned: list[tuple[datetime, float]] = []
        for at, value in points:
            if value is None or isinstance(value, bool):
                continue
            try:
                cleaned.append((_as_utc(at), float(value)))
            except TypeError, ValueError:
                continue
        cleaned.sort(key=lambda point: point[0])
        prepared[key] = (
            [point[0] for point in cleaned],
            [point[1] for point in cleaned],
        )

    snapshots: list[TimedSnapshot] = []
    taken_at = start_utc
    while taken_at <= end_utc:
        readings = {}
        for key, (times, values) in prepared.items():
            spec = _spec_for(key, specs)
            index = bisect.bisect_right(times, taken_at) - 1
            if index < 0:
                reading = Reading(None, None, spec.source)
            else:
                reading = Reading(values[index], times[index], spec.source)
            readings[key] = resolve(reading, spec, taken_at)
        snapshots.append(
            TimedSnapshot(
                at=taken_at,
                snapshot=Snapshot(taken_at=taken_at, readings=readings),
                origin=origin,
            )
        )
        taken_at += step
    return tuple(snapshots)


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledLoad("history load cancelled")


def _bound_bindings(
    config: SnapshotConfig,
) -> list[tuple[str, str, str | None]]:
    """Flatten SnapshotConfig bindings to (key, entity_id, attribute)."""
    by_key: dict[str, tuple[str, str | None]] = {}
    for key, binding in config.entity_ids.items():
        if isinstance(binding, tuple):
            entity_id, attribute = binding
        else:
            entity_id, attribute = binding, None
        by_key[key] = (entity_id, attribute)
    for window_id, entity_id in config.indoor_entity_ids.items():
        by_key[indoor_temp_key(window_id)] = (entity_id, None)
    return [(key, entity_id, attribute) for key, (entity_id, attribute) in by_key.items()]


def _day_chunks(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    if start == end:
        return [(start, end)]
    chunks: list[tuple[datetime, datetime]] = []
    cursor = start
    while cursor < end:
        next_midnight = (cursor + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        chunk_end = min(next_midnight, end)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end
    return chunks


def _statistics_chunks(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Split [start, end] into chunks of at most 31 days (half-open)."""
    chunks: list[tuple[datetime, datetime]] = []
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + _STATISTICS_CHUNK, end)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end
    if not chunks:
        chunks.append((start, end))
    return chunks


def _parse_peak_at_value(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _as_utc(parsed).timestamp()


def _converted_value(key: str, value: float, unit: Any) -> float | None:
    """Mirror SnapshotBuilder unit conversion for recorder state rows."""
    if key in _WIND_KEYS:
        if unit is None or unit == "" or unit == "km/h":
            return value
        if unit == "m/s":
            return value * 3.6
        return None
    if key in _RADIATION_KEYS:
        if unit is None or unit == "" or unit == "W/m²":
            return value
        if unit == "kW/m²":
            return value * 1000.0
        return None
    if key in _TEMPERATURE_KEYS or key.startswith("indoor_temp:"):
        if unit is None or unit == "" or unit == "°C":
            return value
        if unit == "°F":
            return (value - 32.0) * 5.0 / 9.0
        return None
    return value


def _observed_at(state: Any) -> datetime | None:
    reported = getattr(state, "last_reported", None)
    if reported is not None:
        return _as_utc(reported)
    updated = getattr(state, "last_updated", None)
    if updated is not None:
        return _as_utc(updated)
    return None


def _extract_value(key: str, attribute: str | None, state: Any) -> float | None:
    attributes = getattr(state, "attributes", None) or {}
    if key in _BINARY_KEYS:
        raw_state = getattr(state, "state", None)
        if raw_state == "on":
            return 1.0
        if raw_state == "off":
            return 0.0
        return None
    if attribute is not None:
        if attribute not in attributes:
            return None
        raw = attributes[attribute]
    else:
        raw = getattr(state, "state", None)
    if raw is None or isinstance(raw, bool):
        return None
    if key == KEY_DAILY_HIGH_PEAK_AT:
        return _parse_peak_at_value(raw)
    try:
        value = float(raw)
    except TypeError, ValueError:
        return None
    return _converted_value(key, value, attributes.get("unit_of_measurement"))


def _resolve_recorder_instance(hass: Any, recorder_instance: Any) -> Any:
    if recorder_instance is not None:
        return recorder_instance
    try:
        from homeassistant.helpers.recorder import get_instance
    except Exception:  # noqa: BLE001 - no HA recorder available (bare env)
        return None
    try:
        return get_instance(hass)
    except Exception:  # noqa: BLE001 - recorder not set up on this hass
        return None


def _resolve_state_changes_fn(recorder_instance: Any):
    fn = (
        getattr(recorder_instance, "state_changes_during_period", None)
        if recorder_instance is not None
        else None
    )
    if callable(fn):
        return fn
    from homeassistant.components.recorder.history import (
        state_changes_during_period,
    )

    return state_changes_during_period


def _resolve_statistics_fn(recorder_instance: Any):
    fn = (
        getattr(recorder_instance, "statistics_during_period", None)
        if recorder_instance is not None
        else None
    )
    if callable(fn):
        return fn
    from homeassistant.components.recorder.statistics import (
        statistics_during_period,
    )

    return statistics_during_period


async def _run_executor(recorder_instance: Any, hass: Any, target, *args):
    runner: Any = (
        getattr(recorder_instance, "async_add_executor_job", None)
        if recorder_instance is not None
        else None
    )
    if callable(runner):
        awaitable_result: Any = runner(target, *args)
        return await awaitable_result
    return await hass.async_add_executor_job(target, *args)


async def _build_grid(
    hass: Any,
    series: Mapping[str, Sequence[tuple[datetime, float]]],
    start: datetime,
    end: datetime,
    step: timedelta,
    origin: LoadOrigin,
    cancel_event: threading.Event | None,
) -> tuple[TimedSnapshot, ...]:
    """Build grid snapshots off the event loop when hass offers an executor.

    Falls back to an inline build when hass has no callable
    ``async_add_executor_job`` (stub-hass test compatibility).
    ``cancel_event`` is checked before and after the build.
    """
    _check_cancel(cancel_event)
    runner: Any = getattr(hass, "async_add_executor_job", None) if hass is not None else None
    if callable(runner):
        awaitable_result: Any = runner(
            partial(build_grid_snapshots, series, start, end, step=step, origin=origin)
        )
        snapshots = await awaitable_result
    else:
        snapshots = build_grid_snapshots(series, start, end, step=step, origin=origin)
    _check_cancel(cancel_event)
    return snapshots


def _fetch_state_changes(
    fn, hass, chunk_start, chunk_end, entity_id, key_attrs, include_start, limit
):
    """Executor job: fetch one entity/chunk and extract plain points.

    The query window is expanded by a 1-second epsilon on both sides
    because HA's main query uses strict (start, end) bounds and its
    start-state query is strict < start, so states exactly at
    chunk_start/chunk_end would otherwise be lost. Points are then
    filtered client-side to observed_at <= chunk_end (the 1-second
    overlap before chunk_start keeps the true last-known value, which HA's
    strict start-state query cannot see); the single start-state seed
    (observed before the query window) is kept as last-known seed.
    Extraction (including LazyState attribute decoding) stays in the
    executor; only plain (key, observed_at, value) tuples cross back. Returns the raw row
    count for the 50k budget plus the extracted points.
    """
    query_start = chunk_start - _CHUNK_EPSILON
    query_end = chunk_end + _CHUNK_EPSILON
    result = fn(
        hass,
        query_start,
        query_end,
        entity_id=entity_id,
        no_attributes=False,
        descending=False,
        limit=limit,
        include_start_time_state=include_start,
    )
    rows = _rows_from_result(result, entity_id)
    points = []
    for state in rows:
        observed_at = _observed_at(state)
        if observed_at is None:
            continue
        # Keep everything up to the chunk end, including the 1-second
        # overlap before chunk_start: HA's start-state query is strict
        # (< query_start), so the true last-known value can sit inside
        # that epsilon window. Rows after the chunk end belong to the
        # next chunk (the seam duplicate is harmless: the grid builder
        # sorts and bisects).
        if observed_at > chunk_end:
            continue
        for bound_key, bound_attribute in key_attrs:
            value = _extract_value(bound_key, bound_attribute, state)
            if value is None:
                continue
            points.append((bound_key, observed_at, value))
    return len(rows), points


def _fetch_statistics(fn, hass, start, end, statistic_ids):
    return fn(
        hass,
        start,
        end,
        statistic_ids=statistic_ids,
        period="hour",
        units=dict(STATISTICS_UNITS),
        types={"mean"},
    )


def _rows_from_result(result: Any, entity_id: str) -> list:
    if not isinstance(result, Mapping) or not result:
        return []
    rows = result.get(entity_id)
    if rows is None:
        lowered = entity_id.lower()
        for key, value in result.items():
            if str(key).lower() == lowered:
                rows = value
                break
    if rows is None:
        rows = next(iter(result.values()))
    return list(rows)


def _is_statistic_candidate(key: str, attribute: str | None) -> bool:
    return key not in _BINARY_KEYS and attribute is None and key != KEY_DAILY_HIGH_PEAK_AT


async def _load_statistics(
    hass: Any,
    recorder_instance: Any,
    bindings: list[tuple[str, str, str | None]],
    start: datetime,
    end: datetime,
    *,
    step: timedelta,
    cancel_event: threading.Event | None,
    initial_warnings: tuple[str, ...],
) -> LoadResult:
    _check_cancel(cancel_event)
    candidates = [
        (key, entity_id)
        for key, entity_id, attribute in bindings
        if _is_statistic_candidate(key, attribute)
    ]
    statistics_fn = _resolve_statistics_fn(recorder_instance)
    statistic_ids = {entity_id for _key, entity_id in candidates}
    stats: dict[str, list] = {}
    for chunk_start, chunk_end in _statistics_chunks(start, end):
        _check_cancel(cancel_event)
        chunk_stats = await _run_executor(
            recorder_instance,
            hass,
            _fetch_statistics,
            statistics_fn,
            hass,
            chunk_start,
            chunk_end,
            statistic_ids,
        )
        _check_cancel(cancel_event)
        if isinstance(chunk_stats, Mapping):
            for statistic_id, rows in chunk_stats.items():
                stats.setdefault(str(statistic_id), []).extend(rows or [])

    series: dict[str, list[tuple[datetime, float]]] = {
        key: [] for key, _entity_id, _attribute in bindings
    }
    warnings = list(initial_warnings)
    # Non-candidates (binary, attribute-bound, peak_at) have no statistics
    # series: say so per key instead of leaving them silently missing.
    for key, _entity_id, attribute in bindings:
        if not _is_statistic_candidate(key, attribute):
            warnings.append(f"no_statistics:{key}")
    for key, entity_id in candidates:
        rows = stats.get(entity_id)
        if rows is None:
            rows = stats.get(entity_id.lower())
        points: list[tuple[datetime, float]] = []
        for row in rows or []:
            if not isinstance(row, Mapping):
                continue
            mean = row.get("mean")
            start_ts = row.get("start")
            if mean is None or start_ts is None or isinstance(mean, bool):
                continue
            try:
                points.append(
                    (
                        datetime.fromtimestamp(float(start_ts), tz=UTC),
                        float(mean),
                    )
                )
            except TypeError, ValueError, OSError, OverflowError:
                continue
        if points:
            series[key] = points
        else:
            warnings.append(f"no_statistics:{key}")

    snapshots = await _build_grid(
        hass, series, start, end, step, LoadOrigin.STATISTICS, cancel_event
    )
    return LoadResult(
        snapshots=snapshots,
        warnings=tuple(warnings),
        source=LoadOrigin.STATISTICS,
        truncated=True,
    )


async def load_history_snapshots(
    hass,
    snapshot_config: SnapshotConfig,
    start: datetime,
    end: datetime,
    *,
    step: timedelta = timedelta(minutes=15),
    cancel_event: threading.Event | None = None,
    recorder_instance=None,
) -> LoadResult:
    """Load bounded replay snapshots from the recorder (read-only).

    Full-resolution state history is used only when the range is at most
    48 h and the total returned rows stay within 50_000; otherwise the
    loader falls back to hourly statistics (see module docstring for the
    warning strings). Entities are queried per day chunk inside the
    recorder executor; ``cancel_event`` is checked between chunks and
    raises :class:`CancelledLoad`. ``recorder_instance`` may be supplied
    (tests stub it); otherwise it is resolved lazily from ``hass``.
    """
    start_utc = _as_utc(start)
    end_utc = _as_utc(end)
    if end_utc < start_utc:
        raise ValueError("end must not be before start")
    # Preflight in both paths, before any DB work (mirrors the
    # build_grid_snapshots guard): oversized grids are rejected
    # without fetching a single recorder row.
    _check_grid_bound(start_utc, end_utc, step)
    bindings = _bound_bindings(snapshot_config)
    recorder = _resolve_recorder_instance(hass, recorder_instance)

    if end_utc - start_utc > FULL_RESOLUTION_MAX_RANGE:
        return await _load_statistics(
            hass,
            recorder,
            bindings,
            start_utc,
            end_utc,
            step=step,
            cancel_event=cancel_event,
            initial_warnings=("use_statistics",),
        )

    _check_cancel(cancel_event)
    state_changes_fn = _resolve_state_changes_fn(recorder)
    chunks = _day_chunks(start_utc, end_utc)
    series: dict[str, list[tuple[datetime, float]]] = {
        key: [] for key, _entity_id, _attribute in bindings
    }
    total_rows = 0
    # HA applies LIMIT to the main statement BEFORE unioning the start-state
    # row, so a fetch with limit N can materialise N + 1 rows. Budget the
    # limit as the remaining rows and treat hitting it as possible
    # truncation: at most MAX_HISTORY_ROWS + 1 rows are ever materialised.
    # Query per distinct entity (forecast_1h/forecast_2h share one entity):
    # each fetched row is extracted once per key bound to that entity.
    entity_groups: dict[str, list[tuple[str, str | None]]] = {}
    for bound_key, bound_entity, bound_attribute in bindings:
        entity_groups.setdefault(bound_entity, []).append((bound_key, bound_attribute))
    for entity_id, key_attrs in entity_groups.items():
        for chunk_start, chunk_end in chunks:
            _check_cancel(cancel_event)
            remaining = MAX_HISTORY_ROWS - total_rows
            if remaining <= 0:
                # Never pass limit=0: HA treats a falsy limit as unlimited.
                return await _load_statistics(
                    hass,
                    recorder,
                    bindings,
                    start_utc,
                    end_utc,
                    step=step,
                    cancel_event=cancel_event,
                    initial_warnings=("row_limit_fallback_statistics",),
                )
            row_count, points = await _run_executor(
                recorder,
                hass,
                _fetch_state_changes,
                state_changes_fn,
                hass,
                chunk_start,
                chunk_end,
                entity_id,
                key_attrs,
                # Start-time state included; _fetch_state_changes expands
                # the query by 1s on both sides and keeps observed_at <=
                # chunk_end (boundary states and the epsilon seed window).
                True,
                remaining,
            )
            total_rows += row_count
            if row_count >= remaining:
                # The query hit its limit (or the union probe pushed it
                # over): truncation cannot be ruled out, so degrade.
                return await _load_statistics(
                    hass,
                    recorder,
                    bindings,
                    start_utc,
                    end_utc,
                    step=step,
                    cancel_event=cancel_event,
                    initial_warnings=("row_limit_fallback_statistics",),
                )
            for bound_key, observed_at, value in points:
                _append_series_point(series, bound_key, observed_at, value)
            _check_cancel(cancel_event)

    snapshots = await _build_grid(
        hass, series, start_utc, end_utc, step, LoadOrigin.RECORDER, cancel_event
    )
    return LoadResult(
        snapshots=snapshots,
        warnings=(),
        source=LoadOrigin.RECORDER,
    )
