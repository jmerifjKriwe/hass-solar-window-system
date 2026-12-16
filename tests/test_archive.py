"""Archive replay tests: parser midpoint semantics, fetch URL, engine policy."""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.solar_window_system.archive import (
    ARCHIVE_URL,
    ArchiveLoadError,
    load_archive_snapshots,
    parse_archive_response,
)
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
    Source,
)
from custom_components.solar_window_system.engine.rules import ConditionState, Decision, RuleKind
from custom_components.solar_window_system.engine.window import WindowGeometry
from custom_components.solar_window_system.history import CancelledLoad, LoadOrigin

FIXTURE = Path(__file__).parent / "fixtures" / "archive_reference.json"
HOT_FIXTURE = Path(__file__).parent / "fixtures" / "archive_2026-06-27.json"
ARCHIVE_DERIVED_KEYS = (
    KEY_FORECAST_1H,
    KEY_FORECAST_2H,
    KEY_DAILY_HIGH,
    KEY_DAILY_HIGH_PEAK_AT,
)
SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
BASE = datetime(2026, 6, 21, 0, 0, tzinfo=UTC)


def load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_archive_parser_midpoint_source_and_none_handling() -> None:
    snaps = parse_archive_response(load_fixture())
    assert [s.at for s in snaps] == [
        datetime(2026, 6, 21, 10, 30, tzinfo=UTC),
        datetime(2026, 6, 21, 11, 30, tzinfo=UTC),
        datetime(2026, 6, 21, 12, 30, tzinfo=UTC),
    ]
    assert all(s.origin is LoadOrigin.ARCHIVE for s in snaps)

    first = snaps[0].snapshot.readings
    assert first[KEY_GHI].value == pytest.approx(800.0)
    assert first[KEY_GHI].source is Source.ARCHIVE
    assert first[KEY_GHI].quality is Quality.OK
    assert first[KEY_GHI].observed_at == datetime(2026, 6, 21, 10, 0, tzinfo=UTC)
    assert first[KEY_DHI].value == pytest.approx(100.0)
    assert first[KEY_TEMP_OUTDOOR].value == pytest.approx(25.0)
    # km/h pass-through: request asks the API for kmh, values are not converted.
    assert first[KEY_WIND_KMH].value == pytest.approx(12.0)
    assert first[KEY_GUST_KMH].value == pytest.approx(20.0)
    for key in (KEY_GHI, KEY_DHI, KEY_TEMP_OUTDOOR, KEY_WIND_KMH, KEY_GUST_KMH):
        assert first[key].source is Source.ARCHIVE
    for key in ARCHIVE_DERIVED_KEYS:
        assert first[key].source is Source.FORECAST

    second = snaps[1].snapshot.readings
    assert second[KEY_GHI].value is None
    assert second[KEY_GHI].quality is Quality.MISSING
    assert second[KEY_GHI].source is Source.ARCHIVE
    assert second[KEY_GUST_KMH].quality is Quality.MISSING

    third = snaps[2].snapshot.readings
    assert third[KEY_TEMP_OUTDOOR].quality is Quality.MISSING
    assert third[KEY_GHI].value == pytest.approx(200.0)


def test_archive_parser_derives_forecasts_and_daily_high_from_same_response() -> None:
    snaps = parse_archive_response(load_fixture())
    stamps = [datetime(2026, 6, 21, hour, 0, tzinfo=UTC) for hour in (10, 11, 12)]

    first = snaps[0].snapshot.readings
    assert first[KEY_FORECAST_1H].value == pytest.approx(26.0)
    assert first[KEY_FORECAST_1H].quality is Quality.OK
    assert first[KEY_FORECAST_1H].source is Source.FORECAST
    assert first[KEY_FORECAST_1H].observed_at == stamps[0]
    # 12:00 temperature is null in the fixture: never invented.
    assert first[KEY_FORECAST_2H].value is None
    assert first[KEY_FORECAST_2H].quality is Quality.MISSING
    assert first[KEY_FORECAST_2H].source is Source.FORECAST
    assert first[KEY_FORECAST_2H].observed_at == stamps[0]
    assert first[KEY_DAILY_HIGH].value == pytest.approx(26.0)
    assert first[KEY_DAILY_HIGH].quality is Quality.OK
    assert first[KEY_DAILY_HIGH].source is Source.FORECAST
    assert first[KEY_DAILY_HIGH].observed_at == stamps[0]
    assert first[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(stamps[1].timestamp())
    assert first[KEY_DAILY_HIGH_PEAK_AT].quality is Quality.OK
    assert first[KEY_DAILY_HIGH_PEAK_AT].source is Source.FORECAST
    assert first[KEY_DAILY_HIGH_PEAK_AT].observed_at == stamps[0]

    second = snaps[1].snapshot.readings
    assert second[KEY_FORECAST_1H].value is None
    assert second[KEY_FORECAST_1H].quality is Quality.MISSING
    assert second[KEY_FORECAST_2H].value is None
    assert second[KEY_DAILY_HIGH].value == pytest.approx(26.0)
    assert second[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(stamps[1].timestamp())

    third = snaps[2].snapshot.readings
    assert third[KEY_FORECAST_1H].value is None
    assert third[KEY_FORECAST_2H].value is None
    # The day is present in the response, so its maximum stays derived.
    assert third[KEY_DAILY_HIGH].value == pytest.approx(26.0)
    assert third[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(stamps[1].timestamp())
    for snapshot in snaps:
        assert not any(key.startswith("indoor_temp:") for key in snapshot.snapshot.readings)


def test_archive_parser_derived_values_match_fixture_hours_and_range_end() -> None:
    payload = json.loads(HOT_FIXTURE.read_text(encoding="utf-8"))
    hourly = payload["hourly"]
    temperatures = [float(v) if v is not None else None for v in hourly["temperature_2m"]]
    snaps = parse_archive_response(payload)
    assert len(snaps) == 24

    for index, timed in enumerate(snaps):
        readings = timed.snapshot.readings
        stamp = datetime.fromisoformat(hourly["time"][index]).replace(tzinfo=UTC)
        assert timed.at == stamp + timedelta(minutes=30)
        for key, offset in ((KEY_FORECAST_1H, 1), (KEY_FORECAST_2H, 2)):
            resolved = readings[key]
            expected = temperatures[index + offset] if index + offset < len(temperatures) else None
            assert resolved.source is Source.FORECAST
            assert resolved.observed_at == stamp
            if expected is None:
                assert resolved.value is None
                assert resolved.quality is Quality.MISSING
            else:
                assert resolved.value == pytest.approx(expected)
                assert resolved.quality is Quality.OK
        assert readings[KEY_DAILY_HIGH].value == pytest.approx(37.6)
        assert readings[KEY_DAILY_HIGH].quality is Quality.OK
        # First occurrence wins on the 12:00/13:00 tie.
        peak = datetime(2026, 6, 27, 12, 0, tzinfo=UTC)
        assert readings[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(peak.timestamp())
        assert readings[KEY_DAILY_HIGH].source is Source.FORECAST
        assert readings[KEY_DAILY_HIGH_PEAK_AT].source is Source.FORECAST
        assert readings[KEY_DAILY_HIGH].observed_at == stamp
        assert readings[KEY_DAILY_HIGH_PEAK_AT].observed_at == stamp
        assert not any(key.startswith("indoor_temp:") for key in readings)
    assert payload["metadata"]["daily_max_temperature_c"] == pytest.approx(37.6)

    last = snaps[-1].snapshot.readings
    assert last[KEY_FORECAST_1H].quality is Quality.MISSING
    assert last[KEY_FORECAST_2H].quality is Quality.MISSING
    second_last = snaps[-2].snapshot.readings
    assert second_last[KEY_FORECAST_1H].quality is Quality.OK
    assert second_last[KEY_FORECAST_2H].quality is Quality.MISSING


def test_archive_parser_daily_high_uses_site_local_day_boundary() -> None:
    payload = {
        "timezone": "UTC",
        "hourly": {
            "time": [
                "2026-06-21T21:00",
                "2026-06-21T22:00",
                "2026-06-21T23:00",
            ],
            "temperature_2m": [30.0, 31.0, 20.0],
        },
    }
    snaps = parse_archive_response(payload, site_tz="Europe/Berlin")
    assert len(snaps) == 3
    assert [snap.at for snap in snaps] == [
        datetime(2026, 6, 21, 21, 30, tzinfo=UTC),
        datetime(2026, 6, 21, 22, 30, tzinfo=UTC),
        datetime(2026, 6, 21, 23, 30, tzinfo=UTC),
    ]

    first_stamp = datetime(2026, 6, 21, 21, 0, tzinfo=UTC)
    first = snaps[0].snapshot.readings
    # 21:00 UTC is 23:00 local on 2026-06-21: the only hour of that local day
    # present in the response, so its maximum is 30 C - not the UTC-day max 31.
    assert first[KEY_DAILY_HIGH].value == pytest.approx(30.0)
    assert first[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(first_stamp.timestamp())
    # Forecast offsets stay UTC: +1 h and +2 h from the same UTC stamps.
    assert first[KEY_FORECAST_1H].value == pytest.approx(31.0)
    assert first[KEY_FORECAST_1H].observed_at == first_stamp
    assert first[KEY_FORECAST_2H].value == pytest.approx(20.0)
    assert first[KEY_FORECAST_2H].observed_at == first_stamp

    second_stamp = datetime(2026, 6, 21, 22, 0, tzinfo=UTC)
    second = snaps[1].snapshot.readings
    # 22:00 UTC is 00:00 local on 2026-06-22: the next site-local day owns
    # {31, 20}; its max is 31 at 22:00 UTC (not 30 from the previous local day).
    assert second[KEY_DAILY_HIGH].value == pytest.approx(31.0)
    assert second[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(second_stamp.timestamp())
    third = snaps[2].snapshot.readings
    assert third[KEY_DAILY_HIGH].value == pytest.approx(31.0)
    assert third[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(second_stamp.timestamp())


def test_archive_parser_has_no_invented_readings_and_no_trailing_day() -> None:
    snaps = parse_archive_response(load_fixture())
    allowed = {
        KEY_GHI,
        KEY_DHI,
        KEY_TEMP_OUTDOOR,
        KEY_WIND_KMH,
        KEY_GUST_KMH,
        *ARCHIVE_DERIVED_KEYS,
    }
    for snap in snaps:
        # No indoor/warning/maintenance, no direct_radiation key.
        assert set(snap.snapshot.readings) == allowed
        assert not any(key.startswith("indoor_temp:") for key in snap.snapshot.readings)
    # "Today" / following day absent from the response is a gap: nothing invented.
    assert snaps[-1].at == datetime(2026, 6, 21, 12, 30, tzinfo=UTC)


class _StubResponse:
    def __init__(self, payload, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def json(self):
        return self._payload


class StubSession:
    """aiohttp-style session stub: get() returns an async context manager."""

    def __init__(self, responder, on_response=None) -> None:
        self.calls: list[tuple[str, dict]] = []
        self._responder = responder
        self._on_response = on_response

    def get(self, url, params=None, **kwargs):
        params = dict(params or {})
        self.calls.append((url, params))
        payload, status = self._responder(params, len(self.calls))
        if self._on_response is not None:
            self._on_response()
        return _StubResponse(payload, status)


def _hour_payload(day_iso: str, ghi: float = 500.0) -> dict:
    return {
        "timezone": "UTC",
        "hourly": {
            "time": [f"{day_iso}T10:00"],
            "shortwave_radiation": [ghi],
            "diffuse_radiation": [100.0],
            "direct_radiation": [400.0],
            "temperature_2m": [25.0],
            "wind_speed_10m": [12.0],
            "wind_gusts_10m": [20.0],
        },
    }


def test_archive_fetch_url_params_and_shortwave_variable() -> None:
    session = StubSession(lambda params, _n: (_hour_payload(params["start_date"]), 200))
    start = datetime(2026, 6, 21, 0, 0, tzinfo=UTC)
    end = datetime(2026, 6, 21, 23, 0, tzinfo=UTC)
    result = asyncio.run(load_archive_snapshots(SITE, start, end, session=session))

    assert len(session.calls) == 1
    url, params = session.calls[0]
    assert url == ARCHIVE_URL == "https://archive-api.open-meteo.com/v1/archive"
    assert params["latitude"] == pytest.approx(50.29)
    assert params["longitude"] == pytest.approx(8.87)
    assert params["start_date"] == "2026-06-21"
    assert params["end_date"] == "2026-06-21"
    assert params["timezone"] == "UTC"
    assert params["wind_speed_unit"] == "kmh"
    assert params["wind_gust_unit"] == "kmh"
    hourly = params["hourly"]
    assert "shortwave_radiation" in hourly.split(",")
    assert hourly == (
        "shortwave_radiation,diffuse_radiation,direct_radiation,"
        "temperature_2m,wind_speed_10m,wind_gusts_10m"
    )

    assert result.source is LoadOrigin.ARCHIVE
    assert result.not_live_equivalent is True
    assert result.warnings == ("archive_derived_forecast", "archive_derived_daily_high")
    assert [s.at for s in result.snapshots] == [datetime(2026, 6, 21, 10, 30, tzinfo=UTC)]
    assert result.snapshots[0].snapshot.readings[KEY_GHI].source is Source.ARCHIVE


def test_archive_fetch_reports_derived_warnings_with_fixture_payload() -> None:
    session = StubSession(lambda _params, _n: (load_fixture(), 200))
    start = datetime(2026, 6, 21, 10, 30, tzinfo=UTC)
    end = datetime(2026, 6, 21, 12, 30, tzinfo=UTC)
    result = asyncio.run(load_archive_snapshots(SITE, start, end, session=session))
    assert result.warnings == ("archive_derived_forecast", "archive_derived_daily_high")
    assert len(result.snapshots) == 3
    assert result.snapshots[0].snapshot.readings[KEY_FORECAST_1H].value == pytest.approx(26.0)
    assert all(
        not any(key.startswith("indoor_temp:") for key in timed.snapshot.readings)
        for timed in result.snapshots
    )


def test_archive_fetch_buckets_daily_high_in_site_timezone() -> None:
    payload = {
        "timezone": "GMT",
        "hourly": {
            "time": [
                "2026-06-21T21:00",
                "2026-06-21T22:00",
                "2026-06-21T23:00",
            ],
            "temperature_2m": [30.0, 31.0, 20.0],
        },
    }
    session = StubSession(lambda _params, _n: (payload, 200))
    start = datetime(2026, 6, 21, 21, 30, tzinfo=UTC)
    end = datetime(2026, 6, 21, 23, 30, tzinfo=UTC)
    result = asyncio.run(load_archive_snapshots(SITE, start, end, session=session))
    assert len(result.snapshots) == 3
    assert SITE.timezone_name == "Europe/Berlin"

    first = result.snapshots[0].snapshot.readings
    assert first[KEY_FORECAST_1H].value == pytest.approx(31.0)
    assert first[KEY_FORECAST_1H].observed_at == datetime(2026, 6, 21, 21, 0, tzinfo=UTC)
    assert first[KEY_DAILY_HIGH].value == pytest.approx(30.0)
    assert first[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(
        datetime(2026, 6, 21, 21, 0, tzinfo=UTC).timestamp()
    )
    second = result.snapshots[1].snapshot.readings
    assert second[KEY_DAILY_HIGH].value == pytest.approx(31.0)
    assert second[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(
        datetime(2026, 6, 21, 22, 0, tzinfo=UTC).timestamp()
    )


def _boundary_chunk_payload(start_date: str, end_date: str) -> dict:
    cursor = date.fromisoformat(start_date)
    last = date.fromisoformat(end_date)
    times: list[str] = []
    temperatures: list[float] = []
    while cursor <= last:
        for hour in range(24):
            iso = f"{cursor.isoformat()}T{hour:02d}:00"
            times.append(iso)
            if iso == "2026-01-31T23:00":
                temperatures.append(35.0)
            elif iso == "2026-02-01T00:00":
                temperatures.append(12.0)
            elif iso == "2026-02-01T12:00":
                temperatures.append(20.0)
            else:
                temperatures.append(10.0)
        cursor += timedelta(days=1)
    count = len(times)
    return {
        "timezone": "UTC",
        "hourly": {
            "time": times,
            "shortwave_radiation": [0.0] * count,
            "diffuse_radiation": [0.0] * count,
            "direct_radiation": [0.0] * count,
            "temperature_2m": temperatures,
            "wind_speed_10m": [5.0] * count,
            "wind_gusts_10m": [10.0] * count,
        },
    }


def test_archive_fetch_merges_chunks_for_site_local_day_and_boundary_forecasts() -> None:
    def responder(params, _n):
        return _boundary_chunk_payload(params["start_date"], params["end_date"]), 200

    session = StubSession(responder)
    start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 2, 5, 23, 0, tzinfo=UTC)
    result = asyncio.run(load_archive_snapshots(SITE, start, end, session=session))

    assert len(session.calls) == 2
    first_params = session.calls[0][1]
    second_params = session.calls[1][1]
    assert (first_params["start_date"], first_params["end_date"]) == ("2026-01-01", "2026-01-31")
    assert (second_params["start_date"], second_params["end_date"]) == ("2026-02-01", "2026-02-05")

    by_at = {timed.at: timed.snapshot.readings for timed in result.snapshots}
    assert len(by_at) == len(result.snapshots)
    peak_epoch = datetime(2026, 1, 31, 23, 0, tzinfo=UTC).timestamp()

    # Europe/Berlin local day 2026-02-01 spans 23:00 UTC (31.01.) through
    # 22:00 UTC (01.02.). Its maximum (35 C at 23:00 UTC) is in chunk 1 while
    # the other hours are in chunk 2; every local-day snapshot must see 35 C.
    for at in (
        datetime(2026, 1, 31, 23, 30, tzinfo=UTC),
        datetime(2026, 2, 1, 12, 30, tzinfo=UTC),
        datetime(2026, 2, 1, 22, 30, tzinfo=UTC),
    ):
        readings = by_at[at]
        assert readings[KEY_DAILY_HIGH].value == pytest.approx(35.0)
        assert readings[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(peak_epoch)

    # Forecast look-ahead crosses the chunk boundary (UTC offsets stay absolute).
    before_boundary_stamp = datetime(2026, 1, 31, 22, 0, tzinfo=UTC)
    before_boundary = by_at[datetime(2026, 1, 31, 22, 30, tzinfo=UTC)]
    assert before_boundary[KEY_FORECAST_1H].value == pytest.approx(35.0)
    assert before_boundary[KEY_FORECAST_1H].observed_at == before_boundary_stamp
    assert before_boundary[KEY_FORECAST_2H].value == pytest.approx(12.0)
    assert before_boundary[KEY_FORECAST_2H].observed_at == before_boundary_stamp

    boundary_stamp = datetime(2026, 1, 31, 23, 0, tzinfo=UTC)
    boundary = by_at[datetime(2026, 1, 31, 23, 30, tzinfo=UTC)]
    assert boundary[KEY_FORECAST_1H].value == pytest.approx(12.0)
    assert boundary[KEY_FORECAST_1H].observed_at == boundary_stamp
    assert boundary[KEY_FORECAST_2H].value == pytest.approx(10.0)
    assert boundary[KEY_FORECAST_2H].observed_at == boundary_stamp


def test_archive_fetch_chunks_by_31_days_and_gap_after_last_day() -> None:
    def responder(params, _n):
        return _hour_payload(params["start_date"]), 200

    session = StubSession(responder)
    start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 2, 10, 0, 0, tzinfo=UTC)
    result = asyncio.run(load_archive_snapshots(SITE, start, end, session=session))

    assert len(session.calls) == 2
    first_params = session.calls[0][1]
    second_params = session.calls[1][1]
    assert (first_params["start_date"], first_params["end_date"]) == ("2026-01-01", "2026-01-31")
    assert (second_params["start_date"], second_params["end_date"]) == ("2026-02-01", "2026-02-10")
    # Only the two returned days produce snapshots; the rest stays a gap.
    assert [s.at for s in result.snapshots] == [
        datetime(2026, 1, 1, 10, 30, tzinfo=UTC),
        datetime(2026, 2, 1, 10, 30, tzinfo=UTC),
    ]


def test_archive_fetch_cancel_between_chunks_raises() -> None:
    cancel_event = threading.Event()
    session = StubSession(
        lambda params, _n: (_hour_payload(params["start_date"]), 200),
        on_response=cancel_event.set,
    )
    with pytest.raises(CancelledLoad):
        asyncio.run(
            load_archive_snapshots(
                SITE,
                datetime(2026, 1, 1, tzinfo=UTC),
                datetime(2026, 3, 1, tzinfo=UTC),
                session=session,
                cancel_event=cancel_event,
            )
        )
    assert len(session.calls) == 1


def test_archive_fetch_http_error_raises_typed_error() -> None:
    session = StubSession(lambda _params, _n: ({"error": True, "reason": "bad"}, 400))
    with pytest.raises(ArchiveLoadError, match="400"):
        asyncio.run(load_archive_snapshots(SITE, BASE, BASE + timedelta(days=1), session=session))


class _AwaitableResponse:
    """Response returned by awaiting session.get() (no async context manager)."""

    def __init__(self, payload, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    async def json(self):
        return self._payload


class AwaitableStubSession:
    def __init__(self, payload, status: int = 200) -> None:
        self._payload = payload
        self._status = status
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, params=None, **kwargs):
        self.calls.append((url, dict(params or {})))
        response = _AwaitableResponse(self._payload, self._status)

        async def _coro():
            return response

        return _coro()


class _InvalidJsonResponse:
    status = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def json(self):
        raise json.JSONDecodeError("Expecting value", "not-json", 0)


class InvalidJsonSession:
    def get(self, url, params=None, **kwargs):
        return _InvalidJsonResponse()


class _ExplodingJsonResponse:
    status = 503

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def json(self):
        raise AssertionError("json() must not be called on HTTP error status")


class ExplodingJsonSession:
    def get(self, url, params=None, **kwargs):
        return _ExplodingJsonResponse()


class TransportErrorSession:
    def get(self, url, params=None, **kwargs):
        import aiohttp

        raise aiohttp.ClientError("transport boom")


def test_archive_fetch_awaitable_response_parses() -> None:
    session = AwaitableStubSession(_hour_payload("2026-06-21"))
    start = datetime(2026, 6, 21, 0, 0, tzinfo=UTC)
    end = datetime(2026, 6, 21, 23, 0, tzinfo=UTC)
    result = asyncio.run(load_archive_snapshots(SITE, start, end, session=session))
    assert [s.at for s in result.snapshots] == [datetime(2026, 6, 21, 10, 30, tzinfo=UTC)]


def test_archive_fetch_context_manager_response_parses() -> None:
    # Existing StubSession returns an async context manager; ensure the
    # production (aiohttp _RequestContextManager) protocol is preferred.
    session = StubSession(lambda params, _n: (_hour_payload(params["start_date"]), 200))
    start = datetime(2026, 6, 21, 0, 0, tzinfo=UTC)
    end = datetime(2026, 6, 21, 23, 0, tzinfo=UTC)
    result = asyncio.run(load_archive_snapshots(SITE, start, end, session=session))
    assert [s.at for s in result.snapshots] == [datetime(2026, 6, 21, 10, 30, tzinfo=UTC)]


def test_archive_fetch_http_error_checked_before_json_parsing() -> None:
    with pytest.raises(ArchiveLoadError, match="503"):
        asyncio.run(
            load_archive_snapshots(
                SITE, BASE, BASE + timedelta(days=1), session=ExplodingJsonSession()
            )
        )


def test_archive_fetch_invalid_json_wrapped_as_archive_error() -> None:
    with pytest.raises(ArchiveLoadError):
        asyncio.run(
            load_archive_snapshots(
                SITE, BASE, BASE + timedelta(days=1), session=InvalidJsonSession()
            )
        )


def test_archive_fetch_transport_client_error_wrapped_as_archive_error() -> None:
    pytest.importorskip("aiohttp")
    with pytest.raises(ArchiveLoadError, match="transport boom"):
        asyncio.run(
            load_archive_snapshots(
                SITE, BASE, BASE + timedelta(days=1), session=TransportErrorSession()
            )
        )


def test_archive_preflight_rejects_oversize_without_http() -> None:
    session = StubSession(lambda _params, _n: (_hour_payload("2023-01-01"), 200))
    with pytest.raises(ValueError, match="point"):
        asyncio.run(
            load_archive_snapshots(
                SITE,
                datetime(2023, 1, 1, tzinfo=UTC),
                datetime(2026, 1, 1, tzinfo=UTC),
                session=session,
            )
        )
    assert session.calls == []


# --- Engine-level policy -----------------------------------------------------


def make_window() -> WindowConfig:
    return WindowConfig(
        window_id="w1",
        name="Test window",
        geometry=WindowGeometry(
            window_id="w1",
            azimuth_deg=180.0,
            tilt_deg=90.0,
            width_m=1.2,
            height_m=1.0,
            frame_width_m=0.125,
        ),
        schwelle_poa_an=300.0,
        schwelle_poa_diffus=1000.0,
        schwelle_poa_c=1000.0,
        temp_innen_a=22.0,
        temp_innen_b=26.0,
        temp_innen_c=26.0,
        temp_aussen_a=20.0,
        temp_aussen_b=35.0,
        temp_aussen_c=35.0,
        temp_prognose_c=35.0,
        kinderschutz=False,
        start_hour=None,
    )


def make_config() -> SystemConfig:
    return SystemConfig(site=SITE, windows=(make_window(),))


def _mode(result, mode: int):
    return next(m for m in result.windows["w1"].modes if m.mode == mode)


def test_archive_snapshot_shades_in_replay_but_not_live() -> None:
    snaps = parse_archive_response(load_fixture())
    archive_snapshot = snaps[0].snapshot
    config = make_config()

    replay = evaluate(archive_snapshot, config, None, archive_snapshot.taken_at, Policy.REPLAY)
    live = evaluate(archive_snapshot, config, None, archive_snapshot.taken_at, Policy.LIVE)

    assert replay.not_live_equivalent is True
    assert live.not_live_equivalent is False
    # Archive radiation drives the load and mode 4 in REPLAY only.
    assert replay.windows["w1"].load is not None
    assert _mode(replay, 4).state is ConditionState.TRUE
    assert live.windows["w1"].load is None
    assert _mode(live, 4).state is ConditionState.UNKNOWN

    # Pure archive snapshot has no maintenance/warning readings (never invented),
    # so the early gate keeps final decisions UNKNOWN even though mode 4 is TRUE.
    assert replay.windows["w1"].rules[RuleKind.SHADING].raw_decision is Decision.UNKNOWN

    # With caller-supplied EXTERNAL gates (off), the same archive snapshot
    # actually shades in REPLAY and still cannot in LIVE.
    readings = dict(archive_snapshot.readings)
    for key in (KEY_MAINTENANCE, KEY_WEATHER_WARNING):
        readings[key] = ResolvedReading(
            value=0.0,
            quality=Quality.OK,
            source=Source.EXTERNAL,
            observed_at=archive_snapshot.taken_at,
        )
    gated = replace(archive_snapshot, readings=readings)
    replay_gated = evaluate(gated, config, None, gated.taken_at, Policy.REPLAY)
    live_gated = evaluate(gated, config, None, gated.taken_at, Policy.LIVE)
    assert replay_gated.windows["w1"].rules[RuleKind.SHADING].raw_decision is Decision.ON
    assert live_gated.windows["w1"].rules[RuleKind.SHADING].raw_decision is not Decision.ON


def test_archive_missing_indoor_keeps_dependent_modes_unknown() -> None:
    snaps = parse_archive_response(load_fixture())
    archive_snapshot = snaps[0].snapshot
    assert "indoor_temp:w1" not in archive_snapshot.readings

    result = evaluate(
        archive_snapshot, make_config(), None, archive_snapshot.taken_at, Policy.REPLAY
    )

    for mode in (2, 3, 5, 6, 7):
        assert _mode(result, mode).state is ConditionState.UNKNOWN, mode
    # Ventilation/close-window channels depend on those modes: never ON/OFF
    # from invented indoor data.
    assert result.windows["w1"].rules[RuleKind.VENTILATE].raw_decision is Decision.UNKNOWN
    assert result.windows["w1"].rules[RuleKind.CLOSE_WINDOW].raw_decision is Decision.UNKNOWN
    assert result.windows["w1"].rules[RuleKind.WIND_COOLING].raw_decision is Decision.UNKNOWN


def test_archive_derived_forecast_evaluates_forecast_conditions_but_indoor_stays_unknown() -> None:
    payload = json.loads(HOT_FIXTURE.read_text(encoding="utf-8"))
    snapshots = parse_archive_response(payload)
    snapshot = snapshots[10].snapshot
    assert snapshot.taken_at == datetime(2026, 6, 27, 10, 30, tzinfo=UTC)
    assert not any(key.startswith("indoor_temp:") for key in snapshot.readings)

    result = evaluate(snapshot, make_config(), None, snapshot.taken_at, Policy.REPLAY)
    modes = {mode.mode: mode for mode in result.windows["w1"].modes}

    def condition(mode_number: int, key: str):
        return next(c for c in modes[mode_number].conditions if c.key == key)

    # Previously UNKNOWN because the archive carried no forecast/daily-high.
    assert condition(6, "relevant_temp_above_prognose_c").state is ConditionState.TRUE
    assert condition(7, "daily_high_above_thermal_threshold").state is ConditionState.TRUE
    assert condition(3, "forecast_falls").state is ConditionState.FALSE
    # Modes still remain UNKNOWN because real indoor temperature is missing (O4).
    assert condition(6, "indoor_above_ziel_c").state is ConditionState.UNKNOWN
    assert modes[6].state is ConditionState.UNKNOWN
    assert modes[7].state is ConditionState.UNKNOWN
