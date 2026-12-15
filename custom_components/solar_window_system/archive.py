"""Open-Meteo weather archive replay loader (read-only, hourly values).

The archive endpoint ``https://archive-api.open-meteo.com/v1/archive`` is
queried with ``timezone=UTC`` and ``wind_speed_unit=kmh`` /
``wind_gust_unit=kmh`` (parameter names verified against the live API,
which returns km/h gust units for them). Hourly values describe the
interval starting at the returned stamp, so each snapshot is taken at
the interval midpoint (stamp + 30 min) with ``observed_at`` = stamp and
every reading sourced ``Source.ARCHIVE`` - never MEASURED or FORECAST.
Readings are resolved with the replay max_age bounds from
:mod:`.history` (65 min for the weather keys), so a midpoint reading is
fresh at its own taken_at and for 35 more minutes.

The archive deliberately provides no indoor, forecast, daily-high,
weather-warning or maintenance readings (O4): the thermal model never
fills them, affected modes stay UNKNOWN, and hours absent from the
response (including "today", which is not archived yet) simply produce
no snapshot - gaps are never interpolated.

Requests are chunked to at most 31 UTC days each. No HA imports at module
level: when no ``session`` is supplied, the HA aiohttp client session is
obtained lazily via
``homeassistant.helpers.aiohttp_client.async_get_clientsession`` (verified
in the installed HA 2026.12.2), using the supplied ``hass`` or
``homeassistant.core.async_get_hass`` as a fallback.
"""

from __future__ import annotations

import inspect
import threading
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from .engine.model import (
    KEY_DHI,
    KEY_GHI,
    KEY_GUST_KMH,
    KEY_TEMP_OUTDOOR,
    KEY_WIND_KMH,
    Reading,
    Snapshot,
    Source,
    resolve,
)
from .history import REPLAY_SPECS, CancelledLoad, LoadOrigin, LoadResult, TimedSnapshot

__all__ = [
    "ARCHIVE_HOURLY_VARIABLES",
    "ARCHIVE_URL",
    "ArchiveLoadError",
    "load_archive_snapshots",
    "parse_archive_response",
]

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ARCHIVE_HOURLY_VARIABLES = (
    "shortwave_radiation,diffuse_radiation,direct_radiation,"
    "temperature_2m,wind_speed_10m,wind_gusts_10m"
)

# Archive variable -> reading key. direct_radiation is requested (per the
# API surface) but has no reading key: ghi is shortwave_radiation and
# dhi is diffuse_radiation; direct radiation is not fed to the engine.
_VARIABLE_TO_KEY = (
    ("shortwave_radiation", KEY_GHI),
    ("diffuse_radiation", KEY_DHI),
    ("temperature_2m", KEY_TEMP_OUTDOOR),
    ("wind_speed_10m", KEY_WIND_KMH),
    ("wind_gusts_10m", KEY_GUST_KMH),
)

_MIDPOINT = timedelta(minutes=30)
_MAX_CHUNK_DAYS = 31
_MAX_ARCHIVE_POINTS = 20_000


class ArchiveLoadError(Exception):
    """Raised when the archive API returns an HTTP error or bad payload."""


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledLoad("archive load cancelled")


def _payload_tz(payload: Mapping[str, Any], site_tz: Any) -> tzinfo:
    for candidate in (payload.get("timezone"), site_tz):
        if isinstance(candidate, tzinfo):
            return candidate
        if isinstance(candidate, str) and candidate:
            try:
                return ZoneInfo(candidate)
            except Exception:  # noqa: BLE001 - fall through to next candidate
                continue
    return UTC


def _parse_stamp(raw: Any, tz: tzinfo) -> datetime | None:
    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, str):
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(UTC)


def _as_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return float(raw)
    except TypeError, ValueError:
        return None


def parse_archive_response(
    payload: Mapping[str, Any], site_tz: Any = None
) -> tuple[TimedSnapshot, ...]:
    """Parse one Open-Meteo archive payload into midpoint snapshots.

    Pure transformation (no I/O): each hourly stamp becomes a snapshot at
    stamp + 30 min with ``observed_at`` = stamp, readings sourced
    ``Source.ARCHIVE`` and resolved through the replay specs. ``None``
    array values become MISSING readings for that key/hour; hours absent
    from the payload produce no snapshot. Stamps are interpreted in the
    payload ``timezone`` when present (the loader requests UTC), else
    ``site_tz`` (tzinfo or IANA name), else UTC.
    """
    if not isinstance(payload, Mapping):
        raise ArchiveLoadError("archive payload must be a mapping")
    hourly = payload.get("hourly")
    if not isinstance(hourly, Mapping):
        return ()
    times = hourly.get("time")
    if not isinstance(times, Sequence) or isinstance(times, str):
        return ()
    tz = _payload_tz(payload, site_tz)

    snapshots: list[TimedSnapshot] = []
    for index, stamp_raw in enumerate(times):
        stamp = _parse_stamp(stamp_raw, tz)
        if stamp is None:
            continue
        taken_at = stamp + _MIDPOINT
        readings = {}
        for variable, key in _VARIABLE_TO_KEY:
            values = hourly.get(variable)
            raw = None
            if isinstance(values, Sequence) and not isinstance(values, str):
                if index < len(values):
                    raw = values[index]
            reading = Reading(_as_float(raw), stamp, Source.ARCHIVE)
            readings[key] = resolve(reading, REPLAY_SPECS[key], taken_at)
        snapshots.append(
            TimedSnapshot(
                at=taken_at,
                snapshot=Snapshot(taken_at=taken_at, readings=readings),
                origin=LoadOrigin.ARCHIVE,
            )
        )
    return tuple(snapshots)


def _date_chunks(start: datetime, end: datetime) -> list[tuple[str, str]]:
    """UTC date chunks covering [start, end], at most 31 days each."""
    chunks: list[tuple[str, str]] = []
    cursor = start.date()
    last = end.date()
    while cursor <= last:
        chunk_end = min(cursor + timedelta(days=_MAX_CHUNK_DAYS - 1), last)
        chunks.append((cursor.isoformat(), chunk_end.isoformat()))
        cursor = chunk_end + timedelta(days=1)
    return chunks


def _client_error_types() -> tuple[type[BaseException], ...]:
    """aiohttp.ClientError types when aiohttp is importable (bare-safe)."""
    try:
        import aiohttp
    except Exception:  # noqa: BLE001 - bare interpreter without aiohttp
        return ()
    return (aiohttp.ClientError,)


async def _parse_response_json(response: Any) -> Any:
    status = getattr(response, "status", 200)
    try:
        status_code = int(status)
    except TypeError, ValueError:
        status_code = 200
    # Check status BEFORE parsing the body: an error body must not be
    # fed to the JSON parser (and its text is not needed to report it).
    if status_code >= 400:
        raise ArchiveLoadError(f"archive request failed with status {status_code}")
    try:
        return await response.json()
    except ArchiveLoadError:
        raise
    except (*_client_error_types(), ValueError, UnicodeDecodeError) as err:
        raise ArchiveLoadError(
            f"archive response with status {status_code} is not valid JSON: {err}"
        ) from err


async def _fetch_json(session: Any, params: dict[str, Any]) -> Any:
    try:
        get_result = session.get(ARCHIVE_URL, params=params)
    except (*_client_error_types(),) as err:
        raise ArchiveLoadError(f"archive request failed: {err}") from err
    # Real aiohttp session.get() returns an object that is BOTH awaitable
    # and an async context manager; the context-manager protocol must win
    # so the response is entered/released properly. Awaitable-only stubs
    # (no __aenter__) fall back to awaiting.
    try:
        if hasattr(get_result, "__aenter__"):
            async with get_result as response:
                return await _parse_response_json(response)
        if inspect.isawaitable(get_result):
            response = await get_result
            return await _parse_response_json(response)
    except ArchiveLoadError:
        raise
    except (*_client_error_types(),) as err:
        raise ArchiveLoadError(f"archive request failed: {err}") from err
    raise ArchiveLoadError(
        f"archive session.get returned unsupported result {type(get_result).__name__!r}"
    )


def _resolve_session(hass: Any) -> Any:
    if hass is None:
        from homeassistant.core import async_get_hass

        hass = async_get_hass()
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    return async_get_clientsession(hass)


async def load_archive_snapshots(
    site,
    start: datetime,
    end: datetime,
    *,
    session=None,
    hass=None,
    cancel_event: threading.Event | None = None,
) -> LoadResult:
    """Load bounded Open-Meteo archive snapshots for [start, end] (read-only).

    ``site`` supplies latitude/longitude. Requests cover the UTC dates
    around the range in chunks of at most 31 days; returned snapshots
    are filtered to ``start <= taken_at <= end``. ``session`` is an
    aiohttp-style client session; when omitted, the HA client session is
    resolved lazily from ``hass`` (or the current HA instance).
    ``cancel_event`` is checked between chunks and raises
    :class:`~.history.CancelledLoad`. HTTP errors raise
    :class:`ArchiveLoadError`.
    """
    start_utc = _as_utc(start)
    end_utc = _as_utc(end)
    if end_utc < start_utc:
        raise ValueError("end must not be before start")
    # Preflight BEFORE any HTTP work: hourly midpoints give at most
    # range-hours + 1 points inside [start, end].
    estimated_points = (end_utc - start_utc) // timedelta(hours=1) + 1
    if estimated_points > _MAX_ARCHIVE_POINTS:
        raise ValueError(
            f"archive range of ~{estimated_points} hourly points exceeds "
            f"the {_MAX_ARCHIVE_POINTS} point limit"
        )
    if session is None:
        session = _resolve_session(hass)

    snapshots: list[TimedSnapshot] = []
    for start_date, end_date in _date_chunks(start_utc, end_utc):
        _check_cancel(cancel_event)
        params = {
            "latitude": site.latitude_deg,
            "longitude": site.longitude_deg,
            "start_date": start_date,
            "end_date": end_date,
            "hourly": ARCHIVE_HOURLY_VARIABLES,
            "timezone": "UTC",
            "wind_speed_unit": "kmh",
            "wind_gust_unit": "kmh",
        }
        payload = await _fetch_json(session, params)
        _check_cancel(cancel_event)
        for timed in parse_archive_response(payload):
            if start_utc <= timed.at <= end_utc:
                snapshots.append(timed)
        _check_cancel(cancel_event)

    snapshots.sort(key=lambda timed: timed.at)
    return LoadResult(
        snapshots=tuple(snapshots),
        warnings=(),
        source=LoadOrigin.ARCHIVE,
    )
