"""History replay loader tests: grid builder, recorder bounds, stubs (no HA DB)."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.solar_window_system.engine.model import (
    KEY_DAILY_HIGH,
    KEY_DAILY_HIGH_PEAK_AT,
    KEY_FORECAST_1H,
    KEY_FORECAST_2H,
    KEY_GHI,
    KEY_MAINTENANCE,
    KEY_TEMP_OUTDOOR,
    KEY_WEATHER_WARNING,
    KEY_WIND_KMH,
    Quality,
    SiteConfig,
    Source,
    indoor_temp_key,
)
from custom_components.solar_window_system.history import (
    MAX_HISTORY_ROWS,
    REPLAY_SPECS,
    CancelledLoad,
    LoadOrigin,
    _append_series_point,
    build_grid_snapshots,
    load_history_snapshots,
)
from custom_components.solar_window_system.snapshot import DEFAULT_SPECS, SnapshotConfig

BASE = datetime(2026, 6, 21, 0, 0, tzinfo=UTC)
SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")


def test_replay_specs_override_ages_but_keep_sources() -> None:
    for key in (KEY_GHI, "dhi", KEY_TEMP_OUTDOOR, KEY_WIND_KMH, "gust_kmh"):
        spec = REPLAY_SPECS[key]
        assert spec.max_age == timedelta(minutes=65)
        assert spec.source is DEFAULT_SPECS[key].source
        assert spec.min_value == DEFAULT_SPECS[key].min_value
        assert spec.max_value == DEFAULT_SPECS[key].max_value

    indoor = REPLAY_SPECS["indoor_temp:*"]
    assert indoor.max_age == timedelta(hours=3)
    assert indoor.source is DEFAULT_SPECS["indoor_temp:*"].source

    for key in (KEY_FORECAST_1H, KEY_FORECAST_2H, KEY_DAILY_HIGH, KEY_DAILY_HIGH_PEAK_AT):
        assert REPLAY_SPECS[key].max_age == timedelta(hours=3)
        assert REPLAY_SPECS[key].source is DEFAULT_SPECS[key].source

    assert REPLAY_SPECS[KEY_WEATHER_WARNING].max_age is None
    assert REPLAY_SPECS[KEY_WEATHER_WARNING].source is Source.EXTERNAL
    assert REPLAY_SPECS[KEY_MAINTENANCE].max_age is None
    assert REPLAY_SPECS[KEY_GHI].source is Source.MEASURED
    assert REPLAY_SPECS[KEY_FORECAST_1H].source is Source.FORECAST


def test_build_grid_last_known_boundary_and_step_alignment_from_start() -> None:
    start = BASE + timedelta(minutes=7)
    series = {
        KEY_GHI: [
            (BASE + timedelta(minutes=7), 100.0),
            (BASE + timedelta(minutes=22), 200.0),
            (BASE + timedelta(minutes=40), 300.0),
        ]
    }
    snaps = build_grid_snapshots(
        series, start, BASE + timedelta(minutes=52), step=timedelta(minutes=15)
    )
    # Step-aligned from start (10:07 style), not wall-clock quarters.
    assert [s.at for s in snaps] == [
        BASE + timedelta(minutes=7),
        BASE + timedelta(minutes=22),
        BASE + timedelta(minutes=37),
        BASE + timedelta(minutes=52),
    ]
    assert all(s.origin is LoadOrigin.RECORDER for s in snaps)
    # Boundary at exactly t is included (observed_at <= t).
    assert snaps[0].snapshot.readings[KEY_GHI].value == pytest.approx(100.0)
    assert snaps[1].snapshot.readings[KEY_GHI].value == pytest.approx(200.0)
    # Last-known, no interpolation between 22 and 40.
    assert snaps[2].snapshot.readings[KEY_GHI].value == pytest.approx(200.0)
    assert snaps[2].snapshot.readings[KEY_GHI].quality is Quality.OK
    assert snaps[3].snapshot.readings[KEY_GHI].value == pytest.approx(300.0)


def test_build_grid_gaps_missing_and_stale_never_interpolated() -> None:
    series = {
        KEY_GHI: [
            (BASE, 100.0),
            (BASE + timedelta(hours=3), 400.0),
        ]
    }
    snaps = build_grid_snapshots(series, BASE, BASE + timedelta(hours=3), step=timedelta(hours=1))
    by_at = {s.at: s.snapshot.readings[KEY_GHI] for s in snaps}
    assert by_at[BASE].quality is Quality.OK
    # +1h is 60min <= 65min replay bound: still OK with last known value.
    assert by_at[BASE + timedelta(hours=1)].value == pytest.approx(100.0)
    assert by_at[BASE + timedelta(hours=1)].quality is Quality.OK
    # +2h: stale, value preserved, NOT interpolated toward 400.
    stale = by_at[BASE + timedelta(hours=2)]
    assert stale.value == pytest.approx(100.0)
    assert stale.quality is Quality.STALE
    assert by_at[BASE + timedelta(hours=3)].value == pytest.approx(400.0)
    assert by_at[BASE + timedelta(hours=3)].quality is Quality.OK


def test_build_grid_replay_stale_windows_differ_per_key() -> None:
    at0 = BASE
    series = {
        KEY_GHI: [(at0, 500.0)],
        indoor_temp_key("w1"): [(at0, 24.0)],
        KEY_FORECAST_1H: [(at0, 22.0)],
        KEY_WEATHER_WARNING: [(at0, 0.0)],
    }
    snaps = build_grid_snapshots(series, at0, at0 + timedelta(hours=2), step=timedelta(hours=2))
    readings = snaps[-1].snapshot.readings
    assert readings[KEY_GHI].quality is Quality.STALE
    assert readings[indoor_temp_key("w1")].quality is Quality.OK
    assert readings[indoor_temp_key("w1")].source is Source.MEASURED
    assert readings[KEY_FORECAST_1H].quality is Quality.OK
    # weather_warning has max_age=None in replay specs: never stale.
    assert readings[KEY_WEATHER_WARNING].quality is Quality.OK


def test_build_grid_missing_keys_and_empty_series() -> None:
    snaps = build_grid_snapshots(
        {KEY_GHI: [], KEY_TEMP_OUTDOOR: [(BASE + timedelta(hours=5), 20.0)]},
        BASE,
        BASE + timedelta(hours=1),
        step=timedelta(hours=1),
    )
    for snap in snaps:
        ghi = snap.snapshot.readings[KEY_GHI]
        assert ghi.value is None
        assert ghi.quality is Quality.MISSING
        assert ghi.source is Source.MEASURED
        temp = snap.snapshot.readings[KEY_TEMP_OUTDOOR]
        assert temp.value is None
        assert temp.quality is Quality.MISSING


def test_build_grid_rejects_unbounded_grid() -> None:
    with pytest.raises(ValueError, match="grid"):
        build_grid_snapshots({}, BASE, BASE + timedelta(days=3650), step=timedelta(minutes=15))


# --- Recorder loader with stubbed recorder instance -------------------------


@dataclass
class FakeState:
    state: str
    at: datetime
    attributes: dict = field(default_factory=dict)

    @property
    def last_updated(self) -> datetime:
        return self.at

    @property
    def last_reported(self) -> datetime:
        return self.at


def _stat_row(at: datetime, mean: float) -> dict:
    return {"start": at.timestamp(), "mean": mean}


class StubRecorder:
    """Read-only recorder stub: logs every access, unknown attributes fail."""

    def __init__(
        self,
        states_by_entity=None,
        statistics=None,
        on_state_call=None,
        statistics_units=None,
        on_statistics_call=None,
    ) -> None:
        self.other_accesses: list[str] = []
        self.calls: list[tuple] = []
        self.executor_calls: list[str] = []
        self.returned_rows: list[int] = []
        self._states = {k: list(v) for k, v in (states_by_entity or {}).items()}
        self._statistics = statistics or {}
        self._on_state_call = on_state_call
        self._statistics_units = statistics_units or {}
        self._on_statistics_call = on_statistics_call

    def __getattr__(self, name: str):
        self.other_accesses.append(name)
        raise AttributeError(name)

    async def async_add_executor_job(self, target, *args):
        self.executor_calls.append(getattr(target, "__name__", repr(target)))
        return target(*args)

    def state_changes_during_period(
        self,
        hass,
        start_time,
        end_time,
        entity_id=None,
        no_attributes=False,
        descending=False,
        limit=None,
        include_start_time_state=True,
    ):
        self.calls.append(
            ("state_changes", entity_id, start_time, end_time, include_start_time_state, limit)
        )
        if self._on_state_call is not None:
            self._on_state_call(self, entity_id, start_time)
        all_rows = sorted(self._states.get(entity_id, []), key=lambda s: s.at)
        start_row: FakeState | None = None
        if include_start_time_state:
            before = [s for s in all_rows if s.at < start_time]
            if before:
                start_row = before[-1]
        # Mirror real HA (recorder/history/__init__.py): the main query is
        # start < at < end (strict) with LIMIT applied to that statement,
        # and the start-state row (latest at < start) is UNIONed afterwards
        # - so one chunk can return limit + 1 rows.
        main_rows = [
            s for s in all_rows if start_time < s.at and (end_time is None or s.at < end_time)
        ]
        if limit is not None:
            main_rows = main_rows[:limit]
        rows = ([start_row] if start_row is not None else []) + main_rows
        rows.sort(key=lambda s: s.at)
        self.returned_rows.append(len(rows))
        return {entity_id: rows}

    def _convert_statistic_mean(self, statistic_id, mean, units):
        # Mimic HA: stored statistic unit converts to the requested
        # target unit for the unit class only when units requests it.
        if mean is None or not isinstance(units, dict):
            return mean
        stored = self._statistics_units.get(statistic_id)
        if stored == "m/s" and units.get("speed") == "km/h":
            return mean * 3.6
        if stored == "\u00b0F" and units.get("temperature") == "\u00b0C":
            return (mean - 32.0) * 5.0 / 9.0
        return mean

    def statistics_during_period(
        self, hass, start_time, end_time, statistic_ids, period, units, types
    ):
        self.calls.append(
            (
                "statistics",
                set(statistic_ids),
                start_time,
                end_time,
                period,
                dict(units) if isinstance(units, dict) else units,
                set(types),
            )
        )
        if self._on_statistics_call is not None:
            self._on_statistics_call(self, set(statistic_ids), start_time, end_time)
        result = {}
        for statistic_id in statistic_ids:
            rows = [
                {
                    **row,
                    "mean": self._convert_statistic_mean(statistic_id, row.get("mean"), units),
                }
                for row in self._statistics.get(statistic_id, [])
                if start_time.timestamp() <= row["start"] < end_time.timestamp()
            ]
            if rows:
                result[statistic_id] = rows
        return result


class FakeHass:
    def __init__(self) -> None:
        self.data: dict = {}
        self.executor_calls: list[str] = []

    async def async_add_executor_job(self, target, *args):
        self.executor_calls.append(getattr(target, "__name__", repr(target)))
        return target(*args)


def make_snapshot_config() -> SnapshotConfig:
    return SnapshotConfig(
        entity_ids={
            KEY_GHI: "sensor.ghi",
            KEY_TEMP_OUTDOOR: "sensor.temp_outdoor",
            KEY_WIND_KMH: "sensor.wind",
            KEY_FORECAST_1H: "sensor.forecast",
            KEY_FORECAST_2H: ("sensor.forecast", "in_2h"),
            KEY_DAILY_HIGH: "sensor.daily_high",
            KEY_DAILY_HIGH_PEAK_AT: "sensor.peak_at",
            KEY_WEATHER_WARNING: "binary_sensor.warning",
            KEY_MAINTENANCE: "input_boolean.maintenance",
        },
        indoor_entity_ids={"w1": "sensor.indoor_w1"},
        site=SITE,
    )


def _at(minutes: float) -> datetime:
    return BASE + timedelta(minutes=minutes)


def test_recorder_loader_full_resolution_day_chunks_and_extraction() -> None:
    peak_at = datetime(2026, 6, 21, 14, 0, tzinfo=UTC)
    states = {
        "sensor.ghi": [FakeState("100", _at(-5)), FakeState("500", _at(20))],
        "sensor.temp_outdoor": [FakeState("21.5", _at(10), {"unit_of_measurement": "°C"})],
        "sensor.wind": [FakeState("10", _at(10), {"unit_of_measurement": "m/s"})],
        "sensor.forecast": [
            FakeState("21", _at(-5)),
            FakeState("22", _at(5), {"in_2h": 23.5, "unit_of_measurement": "°C"}),
        ],
        "sensor.daily_high": [FakeState("26", _at(5), {"unit_of_measurement": "°C"})],
        "sensor.peak_at": [FakeState("2026-06-21T14:00:00+00:00", _at(5))],
        "binary_sensor.warning": [FakeState("on", _at(5))],
        "input_boolean.maintenance": [FakeState("off", _at(-5))],
        "sensor.indoor_w1": [FakeState("24", _at(5), {"unit_of_measurement": "°C"})],
    }
    recorder = StubRecorder(states)
    hass = FakeHass()
    result = asyncio.run(
        load_history_snapshots(
            hass, make_snapshot_config(), BASE, BASE + timedelta(days=2), recorder_instance=recorder
        )
    )

    assert result.source is LoadOrigin.RECORDER
    assert result.warnings == ()
    assert result.truncated is False
    assert result.not_live_equivalent is True
    assert all(s.origin is LoadOrigin.RECORDER for s in result.snapshots)

    # Day chunking: 48h range over two UTC days, per entity. Queries are
    # expanded by the 1s epsilon on both sides (real recorder main query is
    # strict >start/<end, start-state strict <start); client-side filtering
    # back to the inclusive chunk range happens in the loader.
    state_calls = [c for c in recorder.calls if c[0] == "state_changes"]
    assert len(state_calls) == len(states) * 2
    for _name, _entity, start_time, end_time, _include_start, _limit in state_calls:
        assert end_time - start_time == timedelta(days=1, seconds=2)
    starts = {(c[2], c[4]) for c in state_calls}
    assert (BASE - timedelta(seconds=1), True) in starts
    assert (BASE + timedelta(days=1, seconds=-1), True) in starts

    # Read-only: only read methods logged, recorder executor used for
    # fetches, hass executor used exactly once for the grid build (I1),
    # no unknown/write attribute access on the stub.
    assert {c[0] for c in recorder.calls} == {"state_changes"}
    assert recorder.executor_calls
    assert len(hass.executor_calls) == 1
    assert "build_grid_snapshots" in hass.executor_calls[0]
    assert recorder.other_accesses == []

    by_at = {s.at: s.snapshot.readings for s in result.snapshots}
    at_start = by_at[BASE]
    assert at_start[KEY_GHI].value == pytest.approx(100.0)
    assert at_start[KEY_GHI].quality is Quality.OK
    # forecast_2h attribute absent on the pre-start forecast state -> missing.
    assert at_start[KEY_FORECAST_2H].quality is Quality.MISSING

    at_15 = by_at[_at(15)]
    assert at_15[KEY_TEMP_OUTDOOR].value == pytest.approx(21.5)
    # Wind stored as m/s in recorder attributes converts to km/h.
    assert at_15[KEY_WIND_KMH].value == pytest.approx(36.0)
    assert at_15[KEY_FORECAST_1H].value == pytest.approx(22.0)
    assert at_15[KEY_FORECAST_2H].value == pytest.approx(23.5)
    assert at_15[KEY_FORECAST_2H].source is Source.FORECAST
    assert at_15[KEY_WEATHER_WARNING].value == pytest.approx(1.0)
    assert at_15[KEY_MAINTENANCE].value == pytest.approx(0.0)
    assert at_15[KEY_DAILY_HIGH_PEAK_AT].value == pytest.approx(peak_at.timestamp())
    assert at_15[indoor_temp_key("w1")].value == pytest.approx(24.0)

    at_30 = by_at[_at(30)]
    assert at_30[KEY_GHI].value == pytest.approx(500.0)
    assert at_30[KEY_GHI].source is Source.MEASURED


def test_recorder_loader_over_48h_uses_statistics_directly() -> None:
    statistics = {
        "sensor.ghi": [_stat_row(BASE, 300.0), _stat_row(BASE + timedelta(days=1), 310.0)],
        "sensor.temp_outdoor": [_stat_row(BASE, 20.0)],
        "sensor.forecast": [_stat_row(BASE, 22.0)],
        "sensor.indoor_w1": [_stat_row(BASE, 23.0)],
        # sensor.wind and sensor.daily_high intentionally have no statistics.
    }
    recorder = StubRecorder({}, statistics)
    result = asyncio.run(
        load_history_snapshots(
            FakeHass(),
            make_snapshot_config(),
            BASE,
            BASE + timedelta(days=30),
            step=timedelta(days=1),
            recorder_instance=recorder,
        )
    )

    assert [c[0] for c in recorder.calls] == ["statistics"]
    _name, statistic_ids, _start, _end, period, units, types = recorder.calls[0]
    assert period == "hour"
    assert types == {"mean"}
    assert units == {"speed": "km/h", "temperature": "\u00b0C", "irradiance": "W/m\u00b2"}
    # Binary, attribute-bound and peak-at keys are not statistic candidates.
    assert statistic_ids == {
        "sensor.ghi",
        "sensor.temp_outdoor",
        "sensor.wind",
        "sensor.forecast",
        "sensor.daily_high",
        "sensor.indoor_w1",
    }

    assert result.source is LoadOrigin.STATISTICS
    assert result.truncated is True
    assert "use_statistics" in result.warnings
    assert "no_statistics:wind_kmh" in result.warnings
    assert "no_statistics:daily_high" in result.warnings
    assert "no_statistics:ghi" not in result.warnings
    # Non-candidates (binary, attribute-bound, peak_at) are honestly
    # reported missing too, not silently dropped from the warnings.
    assert "no_statistics:weather_warning" in result.warnings
    assert "no_statistics:maintenance" in result.warnings
    assert "no_statistics:forecast_2h" in result.warnings
    assert "no_statistics:daily_high_peak_at" in result.warnings
    assert recorder.other_accesses == []

    by_at = {s.at: s.snapshot.readings for s in result.snapshots}
    assert by_at[BASE][KEY_GHI].value == pytest.approx(300.0)
    assert by_at[BASE + timedelta(days=1)][KEY_GHI].value == pytest.approx(310.0)
    assert by_at[BASE][KEY_WIND_KMH].quality is Quality.MISSING
    assert result.snapshots[0].origin is LoadOrigin.STATISTICS


def test_recorder_loader_row_limit_falls_back_to_statistics() -> None:
    ghi_states = [FakeState("1", BASE + timedelta(seconds=i)) for i in range(MAX_HISTORY_ROWS + 2)]
    recorder = StubRecorder(
        {"sensor.ghi": ghi_states},
        {"sensor.ghi": [_stat_row(BASE, 42.0)]},
    )
    result = asyncio.run(
        load_history_snapshots(
            FakeHass(),
            make_snapshot_config(),
            BASE,
            BASE + timedelta(days=1),
            step=timedelta(hours=6),
            recorder_instance=recorder,
        )
    )

    assert result.source is LoadOrigin.STATISTICS
    assert result.truncated is True
    assert "row_limit_fallback_statistics" in result.warnings
    # Aborted on the first (ghi) fetch: exactly one full-resolution call.
    assert [c[0] for c in recorder.calls].count("state_changes") == 1
    assert [c[0] for c in recorder.calls].count("statistics") == 1
    assert result.snapshots[0].snapshot.readings[KEY_GHI].value == pytest.approx(42.0)


def test_recorder_loader_row_budget_bounded_by_union_probe_row() -> None:
    # HA applies LIMIT to the main statement before UNIONing the start-state
    # row, so a fetch can return limit + 1 rows. The sentinel must budget for
    # that: total materialised rows stay <= MAX_HISTORY_ROWS + 1 (the probe).
    states = [FakeState("1", BASE - timedelta(seconds=10))]
    states += [FakeState("1", BASE + timedelta(seconds=i)) for i in range(MAX_HISTORY_ROWS + 2)]
    recorder = StubRecorder(
        {"sensor.ghi": states},
        {"sensor.ghi": [_stat_row(BASE, 42.0)]},
    )
    result = asyncio.run(
        load_history_snapshots(
            FakeHass(),
            make_snapshot_config(),
            BASE,
            BASE + timedelta(days=1),
            step=timedelta(hours=6),
            recorder_instance=recorder,
        )
    )

    assert result.source is LoadOrigin.STATISTICS
    assert "row_limit_fallback_statistics" in result.warnings
    assert sum(recorder.returned_rows) <= MAX_HISTORY_ROWS + 1


def test_recorder_loader_keeps_last_known_state_inside_query_epsilon() -> None:
    # A state up to 1 s before the chunk start is the true last-known value,
    # but HA's start-state query (strict < query start) cannot see it. The
    # epsilon-overlap rows must therefore be kept, not filtered back out.
    states = {
        "sensor.ghi": [
            FakeState("10", BASE - timedelta(seconds=10)),
            FakeState("42", BASE - timedelta(seconds=0.5)),
        ]
    }
    recorder = StubRecorder(states)
    result = asyncio.run(
        load_history_snapshots(
            FakeHass(),
            make_snapshot_config(),
            BASE,
            BASE + timedelta(days=1),
            step=timedelta(hours=1),
            recorder_instance=recorder,
        )
    )

    assert result.source is LoadOrigin.RECORDER
    assert result.snapshots[0].at == BASE
    assert result.snapshots[0].snapshot.readings[KEY_GHI].value == pytest.approx(42.0)


def test_recorder_loader_cancel_between_chunks_raises() -> None:
    cancel_event = threading.Event()

    def set_cancel_after_first(_recorder, _entity_id, _start_time) -> None:
        cancel_event.set()

    recorder = StubRecorder(
        {"sensor.ghi": [FakeState("100", BASE)], "sensor.temp_outdoor": [FakeState("20", BASE)]},
        on_state_call=set_cancel_after_first,
    )
    with pytest.raises(CancelledLoad):
        asyncio.run(
            load_history_snapshots(
                FakeHass(),
                make_snapshot_config(),
                BASE,
                BASE + timedelta(days=2),
                cancel_event=cancel_event,
                recorder_instance=recorder,
            )
        )
    state_calls = [c for c in recorder.calls if c[0] == "state_changes"]
    assert len(state_calls) == 1


def test_append_series_point_dedupes_identical_consecutive() -> None:
    series = {KEY_GHI: []}
    _append_series_point(series, KEY_GHI, BASE, 100.0)
    _append_series_point(series, KEY_GHI, BASE, 100.0)
    _append_series_point(series, KEY_GHI, BASE, 200.0)
    _append_series_point(series, KEY_GHI, BASE + timedelta(minutes=1), 200.0)
    _append_series_point(series, KEY_GHI, BASE + timedelta(minutes=1), 200.0)
    assert series[KEY_GHI] == [
        (BASE, 100.0),
        (BASE, 200.0),
        (BASE + timedelta(minutes=1), 200.0),
    ]


def test_recorder_loader_boundary_states_included_exactly_once() -> None:
    # States exactly at the range start, at a UTC-midnight chunk boundary
    # and exactly at the range end. The stub mirrors real HA strict bounds
    # (main: start < at < end; start-state: at < start), so without the
    # loader epsilon overlap these would all be lost.
    states = {
        "sensor.ghi": [
            FakeState("999", BASE - timedelta(hours=1)),
            FakeState("111", BASE),
            FakeState("100", BASE + timedelta(days=1, hours=-1)),
            FakeState("222", BASE + timedelta(days=1)),
            FakeState("200", BASE + timedelta(days=2, hours=-1)),
            FakeState("333", BASE + timedelta(days=2)),
        ]
    }
    recorder = StubRecorder(states)
    result = asyncio.run(
        load_history_snapshots(
            FakeHass(),
            make_snapshot_config(),
            BASE,
            BASE + timedelta(days=2),
            step=timedelta(days=1),
            recorder_instance=recorder,
        )
    )
    by_at = {s.at: s.snapshot.readings[KEY_GHI] for s in result.snapshots}
    assert by_at[BASE].value == pytest.approx(111.0)
    assert by_at[BASE].quality is Quality.OK
    assert by_at[BASE + timedelta(days=1)].value == pytest.approx(222.0)
    assert by_at[BASE + timedelta(days=2)].value == pytest.approx(333.0)
    ghi_calls = [c for c in recorder.calls if c[0] == "state_changes" and c[1] == "sensor.ghi"]
    assert [(c[2], c[3]) for c in ghi_calls] == [
        (BASE - timedelta(seconds=1), BASE + timedelta(days=1, seconds=1)),
        (
            BASE + timedelta(days=1, seconds=-1),
            BASE + timedelta(days=2, seconds=1),
        ),
    ]


def test_recorder_loader_statistics_units_convert_ms_to_kmh() -> None:
    statistics = {
        "sensor.wind": [_stat_row(BASE, 10.0)],
        "sensor.temp_outdoor": [_stat_row(BASE, 77.0)],
    }
    recorder = StubRecorder(
        {},
        statistics,
        statistics_units={"sensor.wind": "m/s", "sensor.temp_outdoor": "°F"},
    )
    result = asyncio.run(
        load_history_snapshots(
            FakeHass(),
            make_snapshot_config(),
            BASE,
            BASE + timedelta(days=30),
            step=timedelta(days=1),
            recorder_instance=recorder,
        )
    )
    stats_calls = [c for c in recorder.calls if c[0] == "statistics"]
    assert len(stats_calls) == 1
    units = stats_calls[0][5]
    assert units["speed"] == "km/h"
    assert units["temperature"] == "°C"
    first = result.snapshots[0].snapshot.readings
    assert first[KEY_WIND_KMH].value == pytest.approx(36.0)
    assert first[KEY_TEMP_OUTDOOR].value == pytest.approx(25.0)


def test_recorder_loader_preflight_rejects_oversized_without_fetches() -> None:
    recorder = StubRecorder({"sensor.ghi": [FakeState("100", BASE)]})
    with pytest.raises(ValueError, match="grid"):
        asyncio.run(
            load_history_snapshots(
                FakeHass(),
                make_snapshot_config(),
                BASE,
                BASE + timedelta(days=3650),
                recorder_instance=recorder,
            )
        )
    assert recorder.calls == []
    assert recorder.executor_calls == []

    recorder2 = StubRecorder({"sensor.ghi": [FakeState("100", BASE)]})
    with pytest.raises(ValueError, match="grid"):
        asyncio.run(
            load_history_snapshots(
                FakeHass(),
                make_snapshot_config(),
                BASE,
                BASE + timedelta(days=2),
                step=timedelta(seconds=1),
                recorder_instance=recorder2,
            )
        )
    assert recorder2.calls == []
    assert recorder2.executor_calls == []


def test_recorder_loader_grid_build_falls_back_inline_without_hass_executor() -> None:
    class NoExecHass:
        data: dict = {}

    recorder = StubRecorder({"sensor.ghi": [FakeState("100", BASE)]})
    result = asyncio.run(
        load_history_snapshots(
            NoExecHass(),
            make_snapshot_config(),
            BASE,
            BASE + timedelta(hours=1),
            recorder_instance=recorder,
        )
    )
    assert result.source is LoadOrigin.RECORDER
    assert len(result.snapshots) == 5


def test_recorder_loader_cancel_during_grid_build() -> None:
    cancel_event = threading.Event()

    class CancellingGridHass(FakeHass):
        async def async_add_executor_job(self, target, *args):
            if "build_grid_snapshots" in repr(target):
                cancel_event.set()
            return await super().async_add_executor_job(target, *args)

    recorder = StubRecorder({"sensor.ghi": [FakeState("100", BASE)]})
    with pytest.raises(CancelledLoad):
        asyncio.run(
            load_history_snapshots(
                CancellingGridHass(),
                make_snapshot_config(),
                BASE,
                BASE + timedelta(hours=1),
                cancel_event=cancel_event,
                recorder_instance=recorder,
            )
        )


def test_statistics_chunks_cancel_between_chunks() -> None:
    cancel_event = threading.Event()
    recorder = StubRecorder(
        {},
        {"sensor.ghi": [_stat_row(BASE, 300.0)]},
        on_statistics_call=lambda *_args: cancel_event.set(),
    )
    with pytest.raises(CancelledLoad):
        asyncio.run(
            load_history_snapshots(
                FakeHass(),
                make_snapshot_config(),
                BASE,
                BASE + timedelta(days=90),
                step=timedelta(days=1),
                cancel_event=cancel_event,
                recorder_instance=recorder,
            )
        )
    stats_calls = [c for c in recorder.calls if c[0] == "statistics"]
    assert len(stats_calls) == 1
    assert stats_calls[0][2] == BASE
    assert stats_calls[0][3] == BASE + timedelta(days=31)
