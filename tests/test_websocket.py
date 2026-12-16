"""WebSocket API, integration setup and diagnostics tests (hass fixture)."""

from __future__ import annotations

import asyncio
import copy
import json
import math
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("homeassistant")

from pytest_homeassistant.common import MockConfigEntry, MockUser  # noqa: E402

from custom_components.solar_window_system.config import initial_entry_data  # noqa: E402
from custom_components.solar_window_system.const import DOMAIN  # noqa: E402
from custom_components.solar_window_system.engine.rules import Decision, RuleKind  # noqa: E402

ENTRY_ID = "ws_entry_1"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    return enable_custom_integrations


def make_window_dict(window_id: str = "w1", **overrides) -> dict:
    window = {
        "window_id": window_id,
        "name": f"Window {window_id}",
        "geometry": {
            "window_id": window_id,
            "azimuth_deg": 180.0,
            "tilt_deg": 90.0,
            "width_m": 1.2,
            "height_m": 1.0,
            "frame_width_m": 0.125,
            "shade_depth_m": 0.0,
            "shade_offset_m": 0.0,
        },
        "schwelle_poa_an": 300.0,
        "schwelle_poa_diffus": 1000.0,
        "schwelle_poa_c": 1000.0,
        "temp_innen_a": 22.0,
        "temp_innen_b": 26.0,
        "temp_innen_c": 26.0,
        "temp_aussen_a": 30.0,
        "temp_aussen_b": 35.0,
        "temp_aussen_c": 35.0,
        "temp_prognose_c": 35.0,
        "kinderschutz": False,
        "start_hour": None,
    }
    window.update(overrides)
    return window


def make_data(window_ids=("w1",)) -> dict:
    data = initial_entry_data(
        "Solar Window System",
        latitude_deg=50.29123,
        longitude_deg=8.87123,
        elevation_m=123.0,
        timezone_name="Europe/Berlin",
    )
    data["windows"] = [make_window_dict(wid) for wid in window_ids]
    data["indoor_entity_ids"] = {wid: f"sensor.indoor_{wid}" for wid in window_ids}
    data["thermal"] = {
        "w1": {
            "h_w_per_k": 70.0,
            "c_kwh_per_k": 4.0,
            "rmse_c": 0.5,
            "valid": True,
            "n_samples": 40,
        }
    }
    return data


async def setup_entry(hass, data: dict | None = None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        entry_id=ENTRY_ID,
        title="Solar Window System",
        data=make_data() if data is None else data,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def store_of(hass) -> dict:
    return hass.data[DOMAIN][ENTRY_ID]


async def ws_call(client, payload: dict) -> dict:
    await client.send_json_auto_id(payload)
    return await client.receive_json()


async def ws_result(client, payload: dict) -> dict:
    msg = await ws_call(client, payload)
    assert msg["type"] == "result", msg
    assert msg["success"] is True, msg
    return msg["result"]


def draft_from_config(config: dict) -> dict:
    draft = copy.deepcopy(config)
    draft.pop("revision", None)
    return draft


async def test_setup_entry_contract_first_refresh_and_ws_registration(hass) -> None:
    entry = await setup_entry(hass)
    store = store_of(hass)
    for key in ("runtime", "coordinator", "config", "snapshot_config"):
        assert key in store
    assert store["runtime"].config_revision == 0
    # First refresh ran a step and stored coordinator data.
    assert store["coordinator"].data is not None
    assert store["coordinator"].last_result is not None
    # Platforms forwarded: recommendation + quality entities exist.
    assert hass.states.get("binary_sensor.solar_w1_shading") is not None
    assert hass.states.get("binary_sensor.solar_data_problem") is not None
    assert hass.states.get("sensor.solar_data_status") is not None
    # WebSocket commands registered.
    handlers = hass.data.get("websocket_api", {})
    assert f"{DOMAIN}/get_state" in handlers
    assert f"{DOMAIN}/apply_draft" in handlers
    assert entry.state is not None


async def test_get_config_and_get_state(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()

    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert config_result["revision"] == 0
    assert config_result["config"]["windows"][0]["window_id"] == "w1"
    assert config_result["config"]["site"]["latitude_deg"] == pytest.approx(50.29123)
    assert config_result["draft"] is None

    state_result = await ws_result(client, {"type": f"{DOMAIN}/get_state", "entry_id": ENTRY_ID})
    assert state_result["revision"] == 0
    # Setup ran one step; with all inputs missing the raw decisions are
    # UNKNOWN by day, but the night master rule can make them known OFF -
    # either way a step ran, so the flag is no longer None.
    assert state_result["last_raw_unknown"] is not None
    assert state_result["windows"]["w1"]["shading"] is None
    assert set(state_result["windows"]["w1"]) == {kind.value for kind in RuleKind}


async def test_get_config_unknown_entry(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": "missing_entry"})
    assert result["error"] == "entry_not_found"


async def test_save_and_discard_draft(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["schwelle_poa_an"] = 500.0

    saved = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert saved["saved"] is True

    after = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert after["draft"]["windows"][0]["schwelle_poa_an"] == pytest.approx(500.0)
    assert "revision" not in after["draft"]

    discarded = await ws_result(client, {"type": f"{DOMAIN}/discard_draft", "entry_id": ENTRY_ID})
    assert discarded["discarded"] is True
    after2 = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert after2["draft"] is None


async def test_save_draft_invalid_is_error_result(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["geometry"]["width_m"] = 0.2

    result = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert result["saved"] is False
    assert result["error"] == "invalid_config"
    assert "width_m" in result["message"]


async def _set_zero_states(hass) -> None:
    values = {
        "sensor.weather_station_solar_radiation": ("0.0", {"unit_of_measurement": "W/m\u00b2"}),
        "sensor.weather_station_outdoor_temperature": ("21.5", {"unit_of_measurement": "\u00b0C"}),
        "sensor.weather_station_wind_speed": ("10", {"unit_of_measurement": "km/h"}),
        "sensor.weather_station_wind_gust_speed": ("15", {"unit_of_measurement": "km/h"}),
        "sensor.pirateweather_daytime_high_temperature_0d": (
            "26",
            {"unit_of_measurement": "\u00b0C"},
        ),
        "sensor.pirateweather_daytime_high_temperature_time_0d": ("2026-06-21T13:00:00+00:00", {}),
        "sensor.temperature_forecast_next_hour": (
            "22",
            {"unit_of_measurement": "\u00b0C", "in_2h": 23.5},
        ),
        "binary_sensor.wetter_schlechtes_wetter": ("off", {}),
        "input_boolean.solar_maintenance_mode": ("off", {}),
        "sensor.indoor_w1": ("22.0", {"unit_of_measurement": "\u00b0C"}),
    }
    for entity_id, (state, attributes) in values.items():
        hass.states.async_set(entity_id, state, attributes)
    await hass.async_block_till_done()


async def test_preview_current_is_pure_and_matches_live(hass, hass_ws_client) -> None:
    from copy import deepcopy as _deepcopy

    from custom_components.solar_window_system.engine.engine import Policy, evaluate

    await setup_entry(hass)
    await _set_zero_states(hass)
    store = store_of(hass)
    runtime = store["runtime"]
    coordinator = store["coordinator"]

    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])

    before = _deepcopy(runtime.state)
    seen_before = coordinator.builder.seen

    preview = await ws_result(
        client, {"type": f"{DOMAIN}/preview_current", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert "error" not in preview
    # Clone-based preview: live builder seen-set and runtime state untouched
    # (no pre-build by this test - the states set above are what a live
    # builder build would wrongly add to the seen-set).
    assert coordinator.builder.seen == seen_before
    assert runtime.state == before
    assert runtime.confirmed("w1", RuleKind.SHADING) is None
    # Expected live decision via a throwaway clone, never the live builder.
    clone = coordinator.builder.clone_for_config(coordinator.builder.config)
    now = datetime.now(UTC)
    expected = evaluate(
        clone.build(now),
        store["config"],
        _deepcopy(runtime.state),
        now,
        Policy.LIVE,
    )
    expected_decision = expected.windows["w1"].rules[RuleKind.SHADING].decision.value
    assert coordinator.builder.seen == seen_before
    serialized = preview["result"]
    assert serialized["windows"]["w1"]["rules"]["shading"]["decision"] == expected_decision


async def test_apply_happy_path_no_reload_preserves_surviving_state(
    hass, hass_ws_client, monkeypatch
) -> None:
    await setup_entry(hass)
    store = store_of(hass)
    runtime = store["runtime"]
    runtime.restore("w1", RuleKind.SHADING, Decision.ON, datetime.now(UTC))
    reload_spy = AsyncMock(return_value=True)
    monkeypatch.setattr(hass.config_entries, "async_reload", reload_spy)

    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["schwelle_poa_an"] = 500.0
    await ws_result(client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft})

    applied = await ws_result(
        client,
        {"type": f"{DOMAIN}/apply_draft", "entry_id": ENTRY_ID, "expected_revision": 0},
    )
    await hass.async_block_till_done()
    assert applied == {"applied": True, "revision": 1, "reload_required": False}
    reload_spy.assert_not_called()
    assert store_of(hass)["runtime"] is runtime
    assert runtime.config_revision == 1
    assert runtime.config.windows[0].schwelle_poa_an == pytest.approx(500.0)
    assert runtime.confirmed("w1", RuleKind.SHADING) is Decision.ON
    entry = hass.config_entries.async_get_entry(ENTRY_ID)
    assert entry.data["revision"] == 1
    assert entry.data["windows"][0]["schwelle_poa_an"] == pytest.approx(500.0)
    # Entities were not torn down by a reload.
    assert hass.states.get("binary_sensor.solar_w1_shading") is not None


async def test_apply_cas_conflict_second_apply_fails(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["schwelle_poa_an"] = 500.0

    first = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 0,
            "draft": draft,
        },
    )
    assert first["applied"] is True
    assert first["revision"] == 1

    second = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 0,
            "draft": draft,
        },
    )
    assert second["applied"] is False
    assert second["error"] == "revision_conflict"
    assert second["current_revision"] == 1


async def test_apply_structural_change_requires_reload(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"].append(make_window_dict("w2"))
    draft["indoor_entity_ids"]["w2"] = "sensor.indoor_w2"

    applied = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 0,
            "draft": draft,
        },
    )
    assert applied["applied"] is True
    assert applied["reload_required"] is True
    assert store_of(hass)["runtime"].config_revision == 1


async def test_update_listener_ignores_own_apply_and_reloads_external_edit(
    hass, hass_ws_client
) -> None:
    entry = await setup_entry(hass)
    runtime_before = store_of(hass)["runtime"]
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["schwelle_poa_an"] = 500.0
    applied = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 0,
            "draft": draft,
        },
    )
    assert applied["applied"] is True
    await hass.async_block_till_done()
    assert store_of(hass)["runtime"] is runtime_before

    # External edit (revision ahead of the runtime) triggers a reload.
    hass.config_entries.async_update_entry(entry, data={**dict(entry.data), "revision": 5})
    await hass.async_block_till_done()
    runtime_after = store_of(hass)["runtime"]
    assert runtime_after is not runtime_before
    assert runtime_after.config_revision == 5


async def test_admin_required_for_reads_and_writes(
    hass, hass_ws_client, hass_read_only_access_token
) -> None:
    await setup_entry(hass)
    client = await hass_ws_client(access_token=hass_read_only_access_token)

    # require_admin failures surface as result/success=False/unauthorized.
    msg = await ws_call(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert msg["type"] == "result"
    assert msg["success"] is False
    assert msg["error"]["code"] == "unauthorized"

    msg2 = await ws_call(
        client,
        {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": {}},
    )
    assert msg2["success"] is False
    assert msg2["error"]["code"] == "unauthorized"

    msg3 = await ws_call(
        client,
        {"type": f"{DOMAIN}/apply_draft", "entry_id": ENTRY_ID, "expected_revision": 0},
    )
    assert msg3["success"] is False
    assert msg3["error"]["code"] == "unauthorized"

    # Every remaining command is admin-gated too (reads and writes alike).
    other_payloads = [
        {"type": f"{DOMAIN}/get_state", "entry_id": ENTRY_ID},
        {"type": f"{DOMAIN}/discard_draft", "entry_id": ENTRY_ID},
        {"type": f"{DOMAIN}/preview_current", "entry_id": ENTRY_ID},
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "manual",
            "job_id": "job_admin",
            "snapshots": [],
            "config": "active",
        },
        {"type": f"{DOMAIN}/cancel_simulation", "entry_id": ENTRY_ID, "job_id": "job_admin"},
        {"type": f"{DOMAIN}/reload_integration", "entry_id": ENTRY_ID},
    ]
    for payload in other_payloads:
        denied = await ws_call(client, payload)
        assert denied["success"] is False, payload
        assert denied["error"]["code"] == "unauthorized", payload


def _manual_snapshots() -> list[dict]:
    base = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    snapshots = []
    for offset_hours in (0, 1, 2):
        taken = base + timedelta(hours=offset_hours)

        def reading(value, source, at=taken):
            return {"value": value, "source": source, "observed_at": at.isoformat()}

        snapshots.append(
            {
                "taken_at": taken.isoformat(),
                "readings": {
                    "ghi": reading(800.0, "measured"),
                    "dhi": reading(100.0, "measured"),
                    "temp_outdoor": reading(20.0, "measured"),
                    "wind_kmh": reading(5.0, "measured"),
                    "gust_kmh": reading(10.0, "measured"),
                    "forecast_1h": reading(22.0, "forecast"),
                    "forecast_2h": reading(23.0, "forecast"),
                    "daily_high": reading(25.0, "forecast"),
                    "daily_high_peak_at": reading(taken.timestamp() + 3600.0, "forecast"),
                    "weather_warning": reading(0.0, "external"),
                    "maintenance": reading(0.0, "external"),
                    "indoor_temp:w1": reading(24.0, "measured"),
                },
            }
        )
    return snapshots


async def test_run_simulation_manual_diff(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    for key in ("schwelle_poa_an", "schwelle_poa_diffus", "schwelle_poa_c"):
        draft["windows"][0][key] = 10000.0
    saved = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert saved["saved"] is True

    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "manual",
            "job_id": "job_diff_1",
            "snapshots": _manual_snapshots(),
            "config": "draft",
        },
    )
    assert result["cancelled"] is False
    assert result["not_live_equivalent"] is True
    assert result["artificial"] is True
    assert result["source"] == "manual"
    assert result["points"] == 3
    assert result["runs"]["active"]["w1"]["shading"]["on_hours"] == pytest.approx(1.0)
    assert result["runs"]["draft"]["w1"]["shading"]["on_hours"] == pytest.approx(0.0)
    assert result["source_mix"]["MEASURED"] == 18
    assert result["warnings"] == []
    shading = result["diff"]["w1"]["shading"]
    assert shading["on_seconds_before"] == pytest.approx(3600.0)
    assert shading["on_seconds_after"] == pytest.approx(0.0)
    assert len(shading["intervals"]) == 1
    interval = shading["intervals"][0]
    assert interval["before"] == "on"
    assert interval["after"] == "off"
    assert interval["start"] == "2026-06-21T12:30:00+00:00"
    assert interval["end"] == "2026-06-21T13:30:00+00:00"


def test_run_chunked_stops_between_engine_chunks(monkeypatch) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api
    from custom_components.solar_window_system.config import parse_entry_data
    from custom_components.solar_window_system.engine.model import Snapshot

    config = parse_entry_data(make_data()).engine_config
    base = datetime(2026, 6, 21, 0, 0, tzinfo=UTC)
    snapshots = tuple(
        Snapshot(taken_at=base + timedelta(minutes=15 * index), readings={}) for index in range(201)
    )
    cancel_event = threading.Event()
    chunk_sizes: list[int] = []
    real_run_series = ws_api.run_series

    def run_and_cancel(chunk, *args, **kwargs):
        chunk_sizes.append(len(chunk))
        cancel_event.set()
        return real_run_series(chunk, *args, **kwargs)

    monkeypatch.setattr(ws_api, "run_series", run_and_cancel)
    with pytest.raises(ws_api._SimulationCancelledError):
        ws_api._run_chunked(snapshots, config, cancel_event)
    # First 200-snapshot chunk ran; the cancel check stopped chunk two.
    assert chunk_sizes == [200]


async def test_run_simulation_single_point_unknown_share_is_null(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "manual",
            "job_id": "job_single",
            "snapshots": _manual_snapshots()[:1],
            "config": "active",
        },
    )
    assert result["points"] == 1
    # Zero held duration: the share is undefined, not a count-based 0/1.
    assert result["runs"]["active"]["w1"]["shading"]["unknown_share"] is None


async def test_run_simulation_unsupported_source_and_too_large(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()

    unsupported = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "bogus",
            "job_id": "job_rec",
            "snapshots": [],
            "config": "active",
        },
    )
    assert unsupported["error"] == "unsupported_source"

    too_large = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "manual",
            "job_id": "job_big",
            "snapshots": [{"taken_at": "2026-06-21T11:30:00+00:00", "readings": {}}] * 5001,
            "config": "active",
        },
    )
    assert too_large["error"] == "too_large"


async def test_cancel_simulation_unknown_and_preset_job(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()

    unknown = await ws_result(
        client,
        {"type": f"{DOMAIN}/cancel_simulation", "entry_id": ENTRY_ID, "job_id": "nope"},
    )
    assert unknown == {"cancelled": False}

    preset = threading.Event()
    preset.set()
    store_of(hass).setdefault("simulation_jobs", {})["job_preset"] = preset
    cancelled_run = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "manual",
            "job_id": "job_preset",
            "snapshots": _manual_snapshots(),
            "config": "active",
        },
    )
    assert cancelled_run["cancelled"] is True


def _timed_manual_snapshots(origin_name: str = "recorder", source_override: str | None = None):
    """Wrap _manual_snapshots() Snapshot objects as TimedSnapshots."""
    from custom_components.solar_window_system.history import LoadOrigin, TimedSnapshot
    from custom_components.solar_window_system.websocket_api import _build_snapshots

    raw = _manual_snapshots()
    if source_override is not None:
        raw = copy.deepcopy(raw)
        for snap in raw:
            for reading in snap["readings"].values():
                reading["source"] = source_override
    snapshots = _build_snapshots(raw)
    origin = LoadOrigin(origin_name)
    return tuple(
        TimedSnapshot(at=snap.taken_at, snapshot=snap, origin=origin) for snap in snapshots
    )


async def _save_high_threshold_draft(hass_ws_client) -> None:
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    for key in ("schwelle_poa_an", "schwelle_poa_diffus", "schwelle_poa_c"):
        draft["windows"][0][key] = 10000.0
    saved = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert saved["saved"] is True


async def test_run_simulation_recorder_runs_active_and_draft(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    await _save_high_threshold_draft(hass_ws_client)
    revision_before = store_of(hass)["runtime"].config_revision

    calls = {}

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        calls["snapshot_config"] = snapshot_config
        calls["start"] = start
        calls["end"] = end
        calls["kwargs"] = kwargs
        return LoadResult(
            snapshots=_timed_manual_snapshots("recorder"),
            warnings=("test_warning",),
            source=LoadOrigin.RECORDER,
        )

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    start = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_recorder_1",
            "config_source": "draft",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=3)).isoformat(),
        },
    )
    assert result["cancelled"] is False
    assert result["source"] == "recorder"
    assert result["artificial"] is False
    assert result["not_live_equivalent"] is True
    assert result["warnings"] == ["test_warning"]
    assert result["points"] == 3
    assert result["source_mix"]["MEASURED"] == 18
    assert result["source_mix"]["FORECAST"] == 12
    assert result["source_mix"]["EXTERNAL"] == 6
    assert calls["start"] == start
    assert calls["end"] == start + timedelta(hours=3)
    assert isinstance(calls["kwargs"].get("cancel_event"), threading.Event)
    active_summary = result["runs"]["active"]["w1"]["shading"]
    draft_summary = result["runs"]["draft"]["w1"]["shading"]
    assert active_summary["on_hours"] == pytest.approx(1.0)
    assert draft_summary["on_hours"] == pytest.approx(0.0)
    assert 0.0 <= active_summary["unknown_share"] <= 1.0
    shading_diff = result["diff"]["w1"]["shading"]
    assert shading_diff["on_seconds_before"] == pytest.approx(3600.0)
    assert shading_diff["on_seconds_after"] == pytest.approx(0.0)
    assert len(shading_diff["intervals"]) == 1
    interval = shading_diff["intervals"][0]
    assert interval["before"] == "on"
    assert interval["after"] == "off"
    assert interval["after_reason_text_key"] is not None
    assert str(interval["after_reason_text_key"]).startswith("reason.")
    # Simulation must never apply the draft or bump the revision.
    assert store_of(hass)["runtime"].config_revision == revision_before
    after = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert after["draft"] is not None
    assert after["draft"]["windows"][0]["schwelle_poa_an"] == pytest.approx(10000.0)
    assert after["revision"] == revision_before


async def test_run_simulation_archive_source_active_only(hass, hass_ws_client, monkeypatch) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    calls = {}

    async def fake_load(site, start, end, **kwargs):
        from custom_components.solar_window_system.archive import parse_archive_response

        calls["site"] = site
        calls["start"] = start
        calls["end"] = end
        calls["kwargs"] = kwargs
        payload = {
            "timezone": "UTC",
            "hourly": {
                "time": [
                    "2026-06-21T11:00:00+00:00",
                    "2026-06-21T12:00:00+00:00",
                    "2026-06-21T13:00:00+00:00",
                ],
                "shortwave_radiation": [800.0, 800.0, 800.0],
                "diffuse_radiation": [100.0, 100.0, 100.0],
                "direct_radiation": [700.0, 700.0, 700.0],
                "temperature_2m": [20.0, 20.0, 20.0],
                "wind_speed_10m": [5.0, 5.0, 5.0],
                "wind_gusts_10m": [10.0, 10.0, 10.0],
            },
        }
        return LoadResult(
            snapshots=parse_archive_response(payload),
            warnings=(),
            source=LoadOrigin.ARCHIVE,
        )

    monkeypatch.setattr(ws_api, "load_archive_snapshots", fake_load)
    client = await hass_ws_client()
    start = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "archive",
            "job_id": "job_archive_1",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=3)).isoformat(),
        },
    )
    assert result["cancelled"] is False
    assert result["source"] == "archive"
    assert result["not_live_equivalent"] is True
    assert result["points"] == 3
    assert result["source_mix"]["ARCHIVE"] == 15
    assert result["runs"]["draft"] is None
    assert result["diff"] is None
    # Archive provides no indoor/forecast readings, so shading stays
    # UNKNOWN (never invented): zero ON hours, full UNKNOWN share.
    assert result["runs"]["active"]["w1"]["shading"]["on_hours"] == pytest.approx(0.0)
    assert result["runs"]["active"]["w1"]["shading"]["unknown_share"] == pytest.approx(1.0)
    assert calls["site"].latitude_deg == pytest.approx(50.29123)
    assert isinstance(calls["kwargs"].get("cancel_event"), threading.Event)


async def test_run_simulation_recorder_over_48h_carries_statistics_warning(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    calls = {}

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        calls["start"] = start
        calls["end"] = end
        return LoadResult(
            snapshots=_timed_manual_snapshots("statistics"),
            warnings=("use_statistics",),
            source=LoadOrigin.STATISTICS,
            truncated=True,
        )

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    start = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=30)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_stats_1",
            "start": start.isoformat(),
            "end": end.isoformat(),
        },
    )
    assert calls["start"] == start
    assert calls["end"] == end
    assert "use_statistics" in result["warnings"]
    assert result["load_source"] == "statistics"
    assert result["resolution_limited"] is True
    assert result["cancelled"] is False


async def test_run_simulation_recorder_too_large_cap(hass, hass_ws_client, monkeypatch) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    timed = _timed_manual_snapshots("recorder")

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        return LoadResult(
            snapshots=tuple([timed[0]] * 20_001),
            warnings=(),
            source=LoadOrigin.RECORDER,
        )

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    start = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_big_rec",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=3)).isoformat(),
        },
    )
    assert result["error"] == "too_large"
    assert result["cancelled"] is False


async def test_run_simulation_loader_value_error_is_result(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api

    await setup_entry(hass)

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        raise ValueError("grid too large")

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    start = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_load_err",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=3)).isoformat(),
        },
    )
    assert result["error"] == "load_failed"
    assert "grid too large" in result["message"]
    assert result["cancelled"] is False


async def test_run_simulation_invalid_range_is_result(hass, hass_ws_client, monkeypatch) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api

    await setup_entry(hass)
    called = {}

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        called["yes"] = True
        raise AssertionError("loader must not be called for an inverted range")

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_bad_range",
            "start": "2026-06-22T00:00:00+00:00",
            "end": "2026-06-21T00:00:00+00:00",
        },
    )
    assert result["error"] == "invalid_range"
    assert result["cancelled"] is False
    assert called == {}


async def test_run_simulation_cancel_during_load(hass, hass_ws_client, monkeypatch) -> None:
    import asyncio

    import custom_components.solar_window_system.websocket_api as ws_api
    from custom_components.solar_window_system.history import CancelledLoad

    await setup_entry(hass)
    started = asyncio.Event()
    seen = {}

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        seen["cancel_event"] = kwargs.get("cancel_event")
        started.set()
        event = kwargs.get("cancel_event")
        while event is None or not event.is_set():
            await asyncio.sleep(0.01)
        raise CancelledLoad("cancelled in loader stub")

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    cancel_client = await hass_ws_client()
    start = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    run_task = asyncio.create_task(
        ws_result(
            client,
            {
                "type": f"{DOMAIN}/run_simulation",
                "entry_id": ENTRY_ID,
                "source": "recorder",
                "job_id": "job_cancel_load",
                "start": start.isoformat(),
                "end": (start + timedelta(hours=3)).isoformat(),
            },
        )
    )
    await asyncio.wait_for(started.wait(), timeout=5)
    cancelled = await ws_result(
        cancel_client,
        {"type": f"{DOMAIN}/cancel_simulation", "entry_id": ENTRY_ID, "job_id": "job_cancel_load"},
    )
    assert cancelled == {"cancelled": True}
    result = await asyncio.wait_for(run_task, timeout=5)
    assert result["cancelled"] is True
    assert isinstance(seen.get("cancel_event"), threading.Event)


async def test_run_simulation_recorder_no_draft_when_requested(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api

    await setup_entry(hass)

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        raise AssertionError("loader must not be called without a draft")

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    start = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_no_draft",
            "config_source": "draft",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=3)).isoformat(),
        },
    )
    assert result["error"] == "no_draft"
    assert result["cancelled"] is False


async def test_run_simulation_manual_active_with_stored_draft_no_draft_run_or_diff(
    hass, hass_ws_client
) -> None:
    await setup_entry(hass)
    await _save_high_threshold_draft(hass_ws_client)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "manual",
            "job_id": "job_manual_active",
            "snapshots": _manual_snapshots(),
            "config_source": "active",
        },
    )
    assert result["cancelled"] is False
    assert result["runs"]["draft"] is None
    assert result["diff"] is None
    assert result["runs"]["active"]["w1"]["shading"]["on_hours"] == pytest.approx(1.0)


async def test_run_simulation_manual_draft_runs_both_and_diff(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    await _save_high_threshold_draft(hass_ws_client)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "manual",
            "job_id": "job_manual_draft",
            "snapshots": _manual_snapshots(),
            "config_source": "draft",
        },
    )
    assert result["cancelled"] is False
    assert result["runs"]["active"]["w1"]["shading"]["on_hours"] == pytest.approx(1.0)
    assert result["runs"]["draft"]["w1"]["shading"]["on_hours"] == pytest.approx(0.0)
    assert result["diff"]["w1"]["shading"]["on_seconds_before"] == pytest.approx(3600.0)
    assert result["diff"]["w1"]["shading"]["on_seconds_after"] == pytest.approx(0.0)


async def test_run_simulation_recorder_active_with_stored_draft_no_draft_run_or_diff(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    await _save_high_threshold_draft(hass_ws_client)

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        return LoadResult(
            snapshots=_timed_manual_snapshots("recorder"),
            warnings=(),
            source=LoadOrigin.RECORDER,
        )

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    start = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_recorder_active_draftstored",
            "config_source": "active",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=3)).isoformat(),
        },
    )
    assert result["cancelled"] is False
    assert result["runs"]["draft"] is None
    assert result["diff"] is None
    assert result["runs"]["active"]["w1"]["shading"]["on_hours"] == pytest.approx(1.0)


async def test_get_state_reload_required_flag(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    state_result = await ws_result(client, {"type": f"{DOMAIN}/get_state", "entry_id": ENTRY_ID})
    assert state_result["reload_required"] is False

    # Structural apply in the websocket/API sense is covered by the
    # existing apply tests; here simulate the runtime-side structural
    # swap (config ids diverge from platform-registered ids) and check
    # get_state surfaces it persistently. Re-registering (reload
    # simulation) clears it again.
    runtime = store_of(hass)["runtime"]
    from custom_components.solar_window_system.config import parse_entry_data

    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    extra = copy.deepcopy(draft["windows"][0])
    extra["window_id"] = "w2"
    extra["geometry"]["window_id"] = "w2"
    draft["windows"].append(extra)
    parsed = parse_entry_data(draft)
    runtime.replace_config(parsed.engine_config)

    state_result2 = await ws_result(client, {"type": f"{DOMAIN}/get_state", "entry_id": ENTRY_ID})
    assert state_result2["reload_required"] is True

    runtime.register_window_ids(tuple(w.window_id for w in parsed.engine_config.windows))
    state_result3 = await ws_result(client, {"type": f"{DOMAIN}/get_state", "entry_id": ENTRY_ID})
    assert state_result3["reload_required"] is False


async def test_run_simulation_post_processing_failure_is_run_failed(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api

    await setup_entry(hass)
    seen = {}

    def failing_diff(before, after):
        seen["thread"] = threading.current_thread()
        raise RuntimeError("diff boom")

    monkeypatch.setattr(ws_api, "diff_runs", failing_diff)
    await _save_high_threshold_draft(hass_ws_client)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "manual",
            "job_id": "job_run_failed",
            "snapshots": _manual_snapshots(),
            "config_source": "draft",
        },
    )
    assert result["error"] == "run_failed"
    assert "diff boom" in result["message"]
    assert result["cancelled"] is False
    # Post-processing ran in the executor, not on the event-loop thread.
    assert seen["thread"] is not threading.main_thread()


async def test_run_simulation_cancel_during_post_processing(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    original_summary = ws_api._run_summary

    def cancelling_summary(run):
        jobs = store_of(hass).get("simulation_jobs") or {}
        event = jobs.get("job_cancel_post")
        if event is not None:
            event.set()
        return original_summary(run)

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        return LoadResult(
            snapshots=_timed_manual_snapshots("recorder"),
            warnings=(),
            source=LoadOrigin.RECORDER,
        )

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    monkeypatch.setattr(ws_api, "_run_summary", cancelling_summary)
    client = await hass_ws_client()
    start = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_cancel_post",
            "start": start.isoformat(),
            "end": (start + timedelta(hours=3)).isoformat(),
        },
    )
    # Cancel landed during executor post-processing: the handler must
    # re-check after the await and answer cancelled, never success.
    assert result == {"job_id": "job_cancel_post", "cancelled": True}


async def test_run_simulation_recorder_preflight_too_large(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api

    await setup_entry(hass)
    calls = []

    async def fake_load(hass_arg, snapshot_config, start, end, **kwargs):
        calls.append((start, end))
        raise AssertionError("loader must not be called on oversize preflight")

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_load)
    client = await hass_ws_client()
    start = datetime(2025, 1, 1, tzinfo=UTC)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "recorder",
            "job_id": "job_preflight_rec",
            "start": start.isoformat(),
            "end": (start + timedelta(days=400)).isoformat(),
        },
    )
    assert result["error"] == "too_large"
    assert result["cancelled"] is False
    assert result["estimated_points"] > 20_000
    assert calls == []


async def test_run_simulation_archive_preflight_too_large(
    hass, hass_ws_client, monkeypatch
) -> None:
    import custom_components.solar_window_system.websocket_api as ws_api

    await setup_entry(hass)
    calls = []

    async def fake_load(site, start, end, **kwargs):
        calls.append((start, end))
        raise AssertionError("archive loader must not be called on oversize preflight")

    monkeypatch.setattr(ws_api, "load_archive_snapshots", fake_load)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/run_simulation",
            "entry_id": ENTRY_ID,
            "source": "archive",
            "job_id": "job_preflight_arc",
            "start": "2023-01-01T00:00:00+00:00",
            "end": "2026-01-01T00:00:00+00:00",
        },
    )
    assert result["error"] == "too_large"
    assert result["cancelled"] is False
    assert result["estimated_points"] > 20_000
    assert calls == []


async def test_reload_integration_command(hass, hass_ws_client, monkeypatch) -> None:
    await setup_entry(hass)
    reload_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(hass.config_entries, "async_reload", reload_mock)
    client = await hass_ws_client()
    result = await ws_result(client, {"type": f"{DOMAIN}/reload_integration", "entry_id": ENTRY_ID})
    assert result["reloaded"] is True
    reload_mock.assert_awaited_once_with(ENTRY_ID)


async def test_diagnostics_shape_and_coordinate_rounding(hass) -> None:
    from custom_components.solar_window_system.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await setup_entry(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["domain"] == DOMAIN
    assert diagnostics["revision"] == 0
    assert diagnostics["window_ids"] == ["w1"]
    assert diagnostics["site"]["latitude_deg"] == pytest.approx(50.29)
    assert diagnostics["site"]["longitude_deg"] == pytest.approx(8.87)
    assert diagnostics["site"]["timezone_name"] == "Europe/Berlin"
    assert diagnostics["thermal"]["w1"]["valid"] is True
    assert diagnostics["runtime"]["confirmed"]["w1"]["shading"] is None
    assert "last_raw_unknown" in diagnostics["runtime"]
    encoded = json.dumps(diagnostics)
    assert len(encoded) < 8000
    assert "trace" not in encoded


async def test_preview_current_honors_draft_entity_bindings(
    hass, hass_ws_client, monkeypatch
) -> None:
    # Fixed clear-sky value: the test is about draft bindings, and a real sun
    # position would make GHI 800 plausible in summer but SUSPICIOUS on a
    # winter morning.
    monkeypatch.setattr(
        "custom_components.solar_window_system.snapshot.clear_sky_ghi",
        lambda site, now: 1000.0,
    )
    await setup_entry(hass)
    await _set_zero_states(hass)
    # Live GHI entity becomes unusable; the draft repoints GHI elsewhere.
    hass.states.async_set(
        "sensor.weather_station_solar_radiation",
        "unavailable",
        {"unit_of_measurement": "W/m\u00b2"},
    )
    # A low-but-plausible value keeps the clear-sky check valid in winter.
    hass.states.async_set("sensor.repointed_ghi", "100", {"unit_of_measurement": "W/m\u00b2"})
    await hass.async_block_till_done()
    store = store_of(hass)
    builder = store["coordinator"].builder
    seen_before = builder.seen
    live_ghi_binding = builder.config.entity_ids["ghi"]

    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    active_draft = draft_from_config(config_result["config"])
    repointed_draft = copy.deepcopy(active_draft)
    repointed_draft["entity_ids"]["ghi"] = "sensor.repointed_ghi"

    active_preview = await ws_result(
        client, {"type": f"{DOMAIN}/preview_current", "entry_id": ENTRY_ID, "draft": active_draft}
    )
    repoint_preview = await ws_result(
        client,
        {"type": f"{DOMAIN}/preview_current", "entry_id": ENTRY_ID, "draft": repointed_draft},
    )
    # Live binding has no usable GHI (load unknown); the repointed draft
    # resolves GHI 800 through its own binding (load present).
    assert active_preview["result"]["windows"]["w1"]["load"] is None
    assert repoint_preview["result"]["windows"]["w1"]["load"] is not None
    assert builder.seen == seen_before
    assert builder.config.entity_ids["ghi"] == live_ghi_binding


async def test_apply_entry_write_failure_leaves_live_untouched(
    hass, hass_ws_client, monkeypatch
) -> None:
    from unittest.mock import Mock

    await setup_entry(hass)
    store = store_of(hass)
    runtime = store["runtime"]
    old_config = runtime.config
    old_parsed = store["parsed"]
    monkeypatch.setattr(
        hass.config_entries,
        "async_update_entry",
        Mock(side_effect=RuntimeError("disk boom")),
    )

    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["schwelle_poa_an"] = 500.0

    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 0,
            "draft": draft,
        },
    )
    assert result["applied"] is False
    assert result["error"] == "persist_failed"
    assert result["current_revision"] == 0
    assert runtime.config is old_config
    assert runtime.config_revision == 0
    assert store_of(hass)["config"] is old_config
    assert store_of(hass)["parsed"] is old_parsed
    entry = hass.config_entries.async_get_entry(ENTRY_ID)
    assert entry.data["revision"] == 0


async def test_apply_replace_failure_leaves_entry_ahead_and_converges(
    hass, hass_ws_client, monkeypatch
) -> None:
    from unittest.mock import Mock

    entry = await setup_entry(hass)
    store = store_of(hass)
    runtime_before = store["runtime"]
    monkeypatch.setattr(
        store["coordinator"],
        "replace_configs",
        Mock(side_effect=RuntimeError("replace boom")),
    )

    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["schwelle_poa_an"] = 500.0

    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 0,
            "draft": draft,
        },
    )
    await hass.async_block_till_done()
    assert result["applied"] is False
    assert result["error"] == "persisted_ahead"
    assert result["persisted_revision"] == 1
    assert result["current_revision"] == 0
    assert entry.data["revision"] == 1
    # The ahead-revision update listener reloads and converges to the
    # persisted config.
    new_runtime = store_of(hass)["runtime"]
    assert new_runtime is not runtime_before
    assert new_runtime.config_revision == 1
    assert new_runtime.config.windows[0].schwelle_poa_an == pytest.approx(500.0)


async def test_panel_registered_admin_only_with_versioned_module(hass, hass_ws_client) -> None:
    """async_setup_entry registers the sidebar panel once (Task 11)."""
    from pathlib import Path

    # Bringing up the websocket client also sets up the http component,
    # so hass.http exists when the entry registers its static assets.
    await hass_ws_client()
    await setup_entry(hass)
    domain_data = hass.data[DOMAIN]
    assert domain_data.get("panel_registered") is True

    panels = hass.data.get("frontend_panels", {})
    panel = panels["solar-window-system"]
    assert panel.require_admin is True
    assert panel.show_in_sidebar is True
    assert panel.sidebar_title == "Solar Window System"
    assert panel.sidebar_icon == "mdi:window-maximize"
    assert panel.config["entry_id"] == ENTRY_ID

    manifest_path = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "solar_window_system"
        / "manifest.json"
    )
    version = json.loads(manifest_path.read_text())["version"]
    module_url = panel.config["_panel_custom"]["module_url"]
    assert module_url == f"/solar_window_system_panel/panel.js?v={version}"

    # Static assets are served (cache-disabled) under the panel prefix.
    http = getattr(hass, "http", None)
    assert http is not None
    canonicals = {resource.canonical for resource in http.app.router.resources()}
    assert "/solar_window_system_panel" in canonicals


# --- get_day_chart (Task 12) ---


def _day_series(start, end):
    from datetime import timedelta as _td

    from custom_components.solar_window_system.history import build_grid_snapshots

    series = {
        "ghi": [
            (start, 0.0),
            (start + _td(hours=6), 200.0),
            (start + _td(hours=12), 850.0),
            (start + _td(hours=18), 100.0),
        ],
        "dhi": [(start, 10.0), (start + _td(hours=12), 90.0)],
        "temp_outdoor": [(start, 18.0), (start + _td(hours=12), 26.5)],
        "wind_kmh": [(start, 8.0)],
        "gust_kmh": [(start, 12.0)],
        "indoor_temp:w1": [(start, 22.0), (start + _td(hours=12), 24.0)],
    }
    return build_grid_snapshots(series, start, end, step=_td(hours=6))


def _patch_day_loaders(monkeypatch):
    from custom_components.solar_window_system import websocket_api as ws_api
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    async def fake_history(hass, snapshot_config, start, end, **kwargs):
        return LoadResult(
            snapshots=_day_series(start, end), warnings=(), source=LoadOrigin.RECORDER
        )

    async def fake_archive(site, start, end, **kwargs):
        return LoadResult(snapshots=_day_series(start, end), warnings=(), source=LoadOrigin.ARCHIVE)

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_history, raising=False)
    monkeypatch.setattr(ws_api, "load_archive_snapshots", fake_archive, raising=False)


async def test_get_state_includes_sun(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    result = await ws_result(client, {"type": f"{DOMAIN}/get_state", "entry_id": ENTRY_ID})
    assert "sun" in result
    assert isinstance(result["sun"]["elevation_deg"], float)
    assert isinstance(result["sun"]["azimuth_deg"], float)
    assert -90.0 <= result["sun"]["elevation_deg"] <= 90.0
    assert 0.0 <= result["sun"]["azimuth_deg"] < 360.0


async def test_get_day_chart_recorder(hass, hass_ws_client, monkeypatch) -> None:
    _patch_day_loaders(monkeypatch)
    await setup_entry(hass)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/get_day_chart",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
            "day": "2026-06-01",
            "source": "recorder",
        },
    )
    assert "error" not in result, result
    assert result["window_id"] == "w1"
    assert result["day"] == "2026-06-01"
    assert result["source"] == "recorder"
    assert result["not_live_equivalent"] is True
    assert result["thresholds"]["direct"] == pytest.approx(300.0)
    assert result["thresholds"]["diffus"] == pytest.approx(1000.0)
    assert len(result["points"]) >= 3
    for point in result["points"]:
        taken = datetime.fromisoformat(point["t"])
        assert taken.tzinfo is not None
        assert datetime(2026, 5, 31, 22, tzinfo=UTC) <= taken < datetime(2026, 6, 1, 22, tzinfo=UTC)
        assert point["decision"] in {"on", "off", "unknown"}
        assert point["raw_decision"] in {"on", "off", "unknown"}
        assert isinstance(point["unknown"], bool)
        assert point["unknown"] == (point["decision"] == "unknown")
        assert "ghi" in point and "dhi" in point
        assert "draft_decision" not in point
    handlers = hass.data.get("websocket_api", {})
    assert f"{DOMAIN}/get_day_chart" in handlers


async def test_get_day_chart_archive_and_draft(hass, hass_ws_client, monkeypatch) -> None:
    _patch_day_loaders(monkeypatch)
    await setup_entry(hass)
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["schwelle_poa_an"] = 100.0
    saved = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert saved["saved"] is True

    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/get_day_chart",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
            "day": "2026-06-01",
            "source": "archive",
            "config_source": "draft",
        },
    )
    assert "error" not in result, result
    assert result["source"] == "archive"
    assert result["thresholds"]["direct"] == pytest.approx(300.0)
    assert result["draft_thresholds"]["direct"] == pytest.approx(100.0)
    for point in result["points"]:
        assert point["draft_decision"] in {"on", "off", "unknown"}
        assert isinstance(point["draft_changed"], bool)
        assert point["draft_changed"] == (point["draft_decision"] != point["decision"])


async def test_get_day_chart_errors_are_results(hass, hass_ws_client, monkeypatch) -> None:
    _patch_day_loaders(monkeypatch)
    await setup_entry(hass)
    client = await hass_ws_client()

    unknown_window = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/get_day_chart",
            "entry_id": ENTRY_ID,
            "window_id": "w9",
            "day": "2026-06-01",
            "source": "recorder",
        },
    )
    assert unknown_window["error"] == "unknown_window"

    for bad_day in ("2026-02-30", "01.06.2026", "not-a-day"):
        bad = await ws_result(
            client,
            {
                "type": f"{DOMAIN}/get_day_chart",
                "entry_id": ENTRY_ID,
                "window_id": "w1",
                "day": bad_day,
                "source": "recorder",
            },
        )
        assert bad["error"] == "invalid_day", bad_day

    unsupported = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/get_day_chart",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
            "day": "2026-06-01",
            "source": "manual",
        },
    )
    assert unsupported["error"] == "unsupported_source"

    no_draft = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/get_day_chart",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
            "day": "2026-06-01",
            "source": "recorder",
            "config_source": "draft",
        },
    )
    assert no_draft["error"] == "no_draft"


# --- Layered configuration over WebSocket (Task A) ---


def make_layered_data() -> dict:
    data = make_data(("w1", "w2"))
    data["defaults"] = {
        "schwelle_poa_an": 300.0,
        "temp_innen_a": 22.0,
        "indoor_entity_id": "sensor.indoor_default",
    }
    data["rooms"] = [
        {
            "id": "wohnzimmer",
            "name": "Wohnzimmer",
            "indoor_entity_id": "sensor.indoor_room",
            "overrides": {"schwelle_poa_an": 320.0, "temp_innen_a": 24.0},
        }
    ]
    w1 = data["windows"][0]
    w1["room_id"] = "wohnzimmer"
    del w1["schwelle_poa_an"]
    del w1["temp_innen_a"]
    w2 = data["windows"][1]
    del w2["temp_innen_a"]
    data["indoor_entity_ids"] = {}
    return data


async def test_get_config_exposes_layered_defaults_rooms_origins_and_indoor(
    hass, hass_ws_client
) -> None:
    await setup_entry(hass, make_layered_data())
    client = await hass_ws_client()
    result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})

    assert result["defaults"] == {
        "schwelle_poa_an": 300.0,
        "temp_innen_a": 22.0,
        "indoor_entity_id": "sensor.indoor_default",
    }
    assert result["rooms"] == [
        {
            "id": "wohnzimmer",
            "name": "Wohnzimmer",
            "indoor_entity_id": "sensor.indoor_room",
            "overrides": {"schwelle_poa_an": 320.0, "temp_innen_a": 24.0},
        }
    ]
    assert result["origins"]["w1"]["schwelle_poa_an"] == "room"
    assert result["origins"]["w1"]["temp_innen_a"] == "room"
    assert result["origins"]["w1"]["temp_aussen_a"] == "window"
    assert result["origins"]["w2"]["temp_innen_a"] == "default"
    assert result["effective_indoor"] == {
        "w1": "sensor.indoor_room",
        "w2": "sensor.indoor_default",
    }
    assert result["indoor_origins"] == {"w1": "room", "w2": "default"}

    # The config draft shape keeps the raw layered form (no resolved fields).
    window = result["config"]["windows"][0]
    assert window["room_id"] == "wohnzimmer"
    assert "schwelle_poa_an" not in window
    assert "temp_innen_a" not in window
    assert "temp_innen_a" not in result["config"]["windows"][1]
    assert result["config"]["defaults"]["schwelle_poa_an"] == 300.0
    assert result["config"]["rooms"][0]["overrides"]["schwelle_poa_an"] == 320.0
    assert "origins" not in result["config"]
    assert len(json.dumps(result)) < 50_000


async def test_save_draft_accepts_layered_shape_and_rejects_invalid(hass, hass_ws_client) -> None:
    await setup_entry(hass, make_layered_data())
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["rooms"][0]["overrides"]["schwelle_poa_an"] = 360.0
    draft["defaults"]["temp_aussen_a"] = 12.0

    saved = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert saved["saved"] is True
    after = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    stored = after["draft"]
    assert stored["rooms"][0]["overrides"]["schwelle_poa_an"] == 360.0
    assert stored["defaults"]["temp_aussen_a"] == 12.0
    assert stored["windows"][0]["room_id"] == "wohnzimmer"
    assert "schwelle_poa_an" not in stored["windows"][0]

    bad_override = copy.deepcopy(draft)
    bad_override["rooms"][0]["overrides"]["schwelle_poa_an"] = -5.0
    rejected = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": bad_override}
    )
    assert rejected["saved"] is False
    assert rejected["error"] == "invalid_config"
    assert "schwelle_poa_an" in rejected["message"]

    bad_room_ref = copy.deepcopy(draft)
    bad_room_ref["windows"][0]["room_id"] = "ghost_room"
    rejected_ref = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": bad_room_ref}
    )
    assert rejected_ref["saved"] is False
    assert rejected_ref["error"] == "invalid_config"
    assert "room_id" in rejected_ref["message"]

    bad_default = copy.deepcopy(draft)
    bad_default["defaults"]["nope"] = 1.0
    rejected_default = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": bad_default}
    )
    assert rejected_default["saved"] is False
    assert rejected_default["error"] == "invalid_config"
    assert "nope" in rejected_default["message"]


async def test_draft_responses_include_parsed_layer_metadata(hass, hass_ws_client) -> None:
    from custom_components.solar_window_system.config import parse_entry_data

    await setup_entry(hass, make_layered_data())
    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["rooms"][0]["overrides"]["schwelle_poa_an"] = 360.0
    draft["defaults"]["temp_aussen_a"] = 12.0
    draft["indoor_entity_ids"] = {"w2": "sensor.indoor_window"}
    parsed = parse_entry_data(draft)

    saved = await ws_result(
        client, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert saved["saved"] is True
    assert saved["origins"] == parsed.origins
    assert saved["effective_indoor"] == parsed.effective_indoor
    assert saved["indoor_origins"] == parsed.indoor_origins
    assert saved["origins"]["w1"]["schwelle_poa_an"] == "room"
    assert saved["origins"]["w2"]["temp_innen_a"] == "default"
    assert saved["effective_indoor"]["w2"] == "sensor.indoor_window"
    assert saved["indoor_origins"] == {"w1": "room", "w2": "window"}

    preview = await ws_result(
        client, {"type": f"{DOMAIN}/preview_current", "entry_id": ENTRY_ID, "draft": draft}
    )
    assert "error" not in preview
    assert preview["origins"] == parsed.origins
    assert preview["effective_indoor"] == parsed.effective_indoor
    assert preview["indoor_origins"] == parsed.indoor_origins


async def test_apply_draft_room_and_default_edits_are_non_structural(
    hass, hass_ws_client, monkeypatch
) -> None:
    await setup_entry(hass, make_layered_data())
    store = store_of(hass)
    runtime = store["runtime"]
    reload_spy = AsyncMock(return_value=True)
    monkeypatch.setattr(hass.config_entries, "async_reload", reload_spy)

    client = await hass_ws_client()
    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    draft = draft_from_config(config_result["config"])
    draft["rooms"][0]["overrides"]["schwelle_poa_an"] = 420.0
    draft["defaults"]["temp_innen_a"] = 25.0
    draft["rooms"].append(
        {
            "id": "kueche",
            "name": "Küche",
            "indoor_entity_id": "sensor.indoor_kueche",
            "overrides": {"temp_innen_a": 20.0},
        }
    )

    applied = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 0,
            "draft": draft,
        },
    )
    await hass.async_block_till_done()
    assert applied == {"applied": True, "revision": 1, "reload_required": False}
    reload_spy.assert_not_awaited()
    assert store["runtime"] is runtime
    assert runtime.config_revision == 1
    windows = {window.window_id: window for window in runtime.config.windows}
    assert windows["w1"].schwelle_poa_an == pytest.approx(420.0)
    assert windows["w1"].temp_innen_a == pytest.approx(24.0)
    assert windows["w2"].temp_innen_a == pytest.approx(25.0)

    entry = hass.config_entries.async_get_entry(ENTRY_ID)
    assert entry.data["windows"][0]["room_id"] == "wohnzimmer"
    assert "schwelle_poa_an" not in entry.data["windows"][0]
    assert "temp_innen_a" not in entry.data["windows"][0]
    assert entry.data["rooms"][0]["overrides"]["schwelle_poa_an"] == 420.0
    assert entry.data["defaults"]["temp_innen_a"] == 25.0
    assert [room["id"] for room in entry.data["rooms"]] == ["wohnzimmer", "kueche"]

    after = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert after["origins"]["w1"]["schwelle_poa_an"] == "room"
    assert after["origins"]["w2"]["temp_innen_a"] == "default"
    assert after["effective_indoor"]["w2"] == "sensor.indoor_default"

    # Assigning an existing window to another room changes no window id set:
    # still non-structural, and the effective indoor map follows live.
    second = draft_from_config(after["config"])
    for window in second["windows"]:
        if window["window_id"] == "w2":
            window["room_id"] = "kueche"
    applied2 = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 1,
            "draft": second,
        },
    )
    await hass.async_block_till_done()
    assert applied2 == {"applied": True, "revision": 2, "reload_required": False}
    reload_spy.assert_not_awaited()
    windows_after = {window.window_id: window for window in runtime.config.windows}
    assert windows_after["w2"].temp_innen_a == pytest.approx(20.0)
    assert store["snapshot_config"].indoor_entity_ids["w2"] == "sensor.indoor_kueche"
    after2 = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert after2["origins"]["w2"]["temp_innen_a"] == "room"
    assert after2["effective_indoor"]["w2"] == "sensor.indoor_kueche"
    assert after2["indoor_origins"]["w2"] == "room"


# --- calibrate_thermal (F5) ---


def _thermal_snapshots(
    start: datetime,
    count: int = 50,
    *,
    window_id: str = "w1",
    h_w_per_k: float = 85.0,
    c_kwh_per_k: float = 3.7,
    gain_w_per_wm2: float = 0.5 * 0.95 * 0.75,
):
    """Synthetic 15-min recorder grid following the 1R1C model exactly."""
    from custom_components.solar_window_system.history import build_grid_snapshots

    step = timedelta(minutes=15)
    times = [start + index * step for index in range(count)]
    ghi = []
    outdoor = []
    room = []
    for index in range(count):
        g = max(0.0, 650.0 * math.sin(index / 9.0) + 120.0)
        o = 18.0 + 6.0 * math.sin(index / 14.0)
        ghi.append((times[index], g))
        outdoor.append((times[index], o))
        if index == 0:
            room.append((times[index], 22.0))
        else:
            previous = room[-1][1]
            solar_w = max(0.0, 650.0 * math.sin((index - 1) / 9.0) + 120.0) * gain_w_per_wm2
            factor = (step.total_seconds() / 3600.0) / (c_kwh_per_k * 1000.0)
            room.append(
                (
                    times[index],
                    previous + (solar_w - h_w_per_k * (previous - outdoor[index - 1][1])) * factor,
                )
            )
    series = {
        "ghi": ghi,
        "temp_outdoor": outdoor,
        f"indoor_temp:{window_id}": room,
    }
    return build_grid_snapshots(series, start, times[-1], step=step)


def _patch_thermal_loader(monkeypatch, factory):
    from custom_components.solar_window_system import websocket_api as ws_api

    calls = []

    async def fake_history(hass, snapshot_config, start, end, **kwargs):
        calls.append((snapshot_config, start, end, kwargs))
        return factory(start, end)

    monkeypatch.setattr(ws_api, "load_history_snapshots", fake_history, raising=False)
    return calls


async def test_calibrate_thermal_valid_stores_room_calibration_without_reload(
    hass, hass_ws_client, monkeypatch
) -> None:
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    store = store_of(hass)
    reload_spy = AsyncMock(return_value=True)
    monkeypatch.setattr(hass.config_entries, "async_reload", reload_spy)

    def factory(start, end):
        return LoadResult(
            snapshots=_thermal_snapshots(start, 50),
            warnings=(),
            source=LoadOrigin.RECORDER,
        )

    calls = _patch_thermal_loader(monkeypatch, factory)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )

    assert len(calls) == 1
    _snapshot_config, start, end, kwargs = calls[0]
    assert end - start == timedelta(days=14)
    assert kwargs.get("step") == timedelta(minutes=15)

    assert "error" not in result
    assert result["valid"] is True
    assert result["stored"] is True
    assert result["room_key"] == "w1"
    assert result["h_w_per_k"] == pytest.approx(85.0, abs=1.5)
    assert result["c_kwh_per_k"] == pytest.approx(3.7, abs=0.15)
    assert result["rmse_c"] is not None and result["rmse_c"] <= 1e-5
    assert result["n_samples"] == 49
    assert result["feeds_rules"] is False
    assert "kein Regeleingang" in result["note"]
    assert result["revision"] == 1

    # Persisted entry data, live parsed config and runtime revision all agree.
    entry = hass.config_entries.async_get_entry(ENTRY_ID)
    stored = entry.data["thermal"]["w1"]
    assert stored["valid"] is True
    assert stored["h_w_per_k"] == pytest.approx(result["h_w_per_k"])
    assert stored["c_kwh_per_k"] == pytest.approx(result["c_kwh_per_k"])
    assert stored["n_samples"] == 49
    assert entry.data["revision"] == 1
    assert store["runtime"].config_revision == 1
    assert store["parsed"].thermal["w1"].h_w_per_k == pytest.approx(result["h_w_per_k"])

    config_result = await ws_result(client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert config_result["revision"] == 1
    assert config_result["config"]["thermal"]["w1"]["valid"] is True
    assert config_result["config"]["thermal"]["w1"]["n_samples"] == 49

    await hass.async_block_till_done()
    reload_spy.assert_not_awaited()


async def test_calibrate_thermal_stores_under_window_room_id(
    hass, hass_ws_client, monkeypatch
) -> None:
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    data = make_data()
    data["rooms"] = [{"id": "wohnzimmer", "name": "Wohnzimmer", "indoor_entity_id": None}]
    data["windows"][0]["room_id"] = "wohnzimmer"
    data["thermal"] = {}
    await setup_entry(hass, data)

    def factory(start, end):
        return LoadResult(
            snapshots=_thermal_snapshots(start, 50),
            warnings=(),
            source=LoadOrigin.RECORDER,
        )

    _patch_thermal_loader(monkeypatch, factory)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert result["valid"] is True
    assert result["room_key"] == "wohnzimmer"
    entry = hass.config_entries.async_get_entry(ENTRY_ID)
    assert "wohnzimmer" in entry.data["thermal"]
    assert "w1" not in entry.data["thermal"]


async def test_calibrate_thermal_invalid_does_not_overwrite_existing_store(
    hass, hass_ws_client, monkeypatch
) -> None:
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    entry = await setup_entry(hass)
    before = copy.deepcopy(entry.data["thermal"])
    store = store_of(hass)

    def factory(start, end):
        return LoadResult(
            snapshots=_thermal_snapshots(start, 10),
            warnings=(),
            source=LoadOrigin.RECORDER,
        )

    _patch_thermal_loader(monkeypatch, factory)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
            "days": 3,
        },
    )
    assert result.get("error") is None
    assert result["valid"] is False
    assert result["stored"] is False
    assert result["h_w_per_k"] == pytest.approx(70.0)
    assert result["c_kwh_per_k"] == pytest.approx(4.0)
    assert result["rmse_c"] is None
    assert result["n_samples"] == 9
    assert result["revision"] == 0
    assert result["feeds_rules"] is False
    assert "kein Regeleingang" in result["note"]

    entry_after = hass.config_entries.async_get_entry(ENTRY_ID)
    assert entry_after.data["thermal"] == before
    assert entry_after.data["revision"] == 0
    assert store["runtime"].config_revision == 0


async def test_calibrate_thermal_missing_bindings_and_unknown_window(
    hass, hass_ws_client, monkeypatch
) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    calls = _patch_thermal_loader(
        monkeypatch,
        lambda start, end: (_ for _ in ()).throw(AssertionError("loader must not run")),
    )

    unknown = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "does_not_exist",
        },
    )
    assert unknown["error"] == "unknown_window"
    assert unknown["feeds_rules"] is False

    # Re-create the entry without each binding in turn.
    entry = hass.config_entries.async_get_entry(ENTRY_ID)
    original = copy.deepcopy(dict(entry.data))

    # no_indoor: remove explicit indoor map and ensure no defaults indoor.
    no_indoor = copy.deepcopy(original)
    no_indoor["indoor_entity_ids"] = {}
    if isinstance(no_indoor.get("defaults"), dict):
        no_indoor["defaults"].pop("indoor_entity_id", None)
    hass.config_entries.async_update_entry(entry, data=no_indoor)
    await hass.async_block_till_done()
    # Update the parsed layer directly in case the listener did not reload a
    # same-revision config change.
    from custom_components.solar_window_system.config import parse_entry_data

    store = store_of(hass)
    store["parsed"] = parse_entry_data(no_indoor)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert result["error"] == "no_indoor"

    no_outdoor = copy.deepcopy(original)
    no_outdoor["entity_ids"].pop("temp_outdoor")
    hass.config_entries.async_update_entry(entry, data=no_outdoor)
    store["parsed"] = parse_entry_data(no_outdoor)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert result["error"] == "no_outdoor"

    no_ghi = copy.deepcopy(original)
    no_ghi["entity_ids"].pop("ghi")
    hass.config_entries.async_update_entry(entry, data=no_ghi)
    store["parsed"] = parse_entry_data(no_ghi)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert result["error"] == "no_ghi"
    assert calls == []


async def test_calibrate_thermal_days_bounds_validated(hass, hass_ws_client, monkeypatch) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()
    calls = _patch_thermal_loader(
        monkeypatch,
        lambda start, end: (_ for _ in ()).throw(AssertionError("loader must not run")),
    )
    for days in (0, 31, -1, True, "14", 1.5):
        result = await ws_result(
            client,
            {
                "type": f"{DOMAIN}/calibrate_thermal",
                "entry_id": ENTRY_ID,
                "window_id": "w1",
                "days": days,
            },
        )
        assert result["error"] == "invalid_days", days
        assert result["feeds_rules"] is False
    assert calls == []


async def test_calibrate_thermal_recorder_unavailable_and_not_enough_data(
    hass, hass_ws_client, monkeypatch
) -> None:
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    client = await hass_ws_client()

    async def failing_loader(hass, snapshot_config, start, end, **kwargs):
        raise RuntimeError("recorder offline")

    from custom_components.solar_window_system import websocket_api as ws_api

    monkeypatch.setattr(ws_api, "load_history_snapshots", failing_loader, raising=False)
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert result["error"] == "recorder_unavailable"
    assert result["feeds_rules"] is False

    _patch_thermal_loader(
        monkeypatch,
        lambda start, end: LoadResult(snapshots=(), warnings=(), source=LoadOrigin.RECORDER),
    )
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert result["error"] == "not_enough_data"
    assert result["feeds_rules"] is False


async def test_calibrate_thermal_handles_tuple_ghi_binding(
    hass, hass_ws_client, monkeypatch
) -> None:
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    data = make_data()
    data["entity_ids"]["ghi"] = ["sensor.ghi_source", "irradiance"]
    await setup_entry(hass, data)

    def factory(start, end):
        return LoadResult(
            snapshots=_thermal_snapshots(start, 50),
            warnings=(),
            source=LoadOrigin.RECORDER,
        )

    _patch_thermal_loader(monkeypatch, factory)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert result["valid"] is True
    assert result["stored"] is True


def _thermal_stat_snapshots(
    start: datetime,
    hours: int = 40,
    *,
    window_id: str = "w1",
    h_w_per_k: float = 85.0,
    c_kwh_per_k: float = 3.7,
    gain_w_per_wm2: float = 0.5 * 0.95 * 0.75,
):
    """Statistics-style 15-min grid fed by hourly statistic points (UTC hour)."""
    from custom_components.solar_window_system.history import build_grid_snapshots

    hour_start = start.replace(minute=0, second=0, microsecond=0)
    hour = timedelta(hours=1)
    times = [hour_start + index * hour for index in range(hours)]
    ghi = []
    outdoor = []
    room = []
    factor = (3600.0 / 3600.0) / (c_kwh_per_k * 1000.0)
    for index in range(hours):
        g = max(0.0, 650.0 * math.sin(index / 3.0) + 120.0)
        o = 18.0 + 6.0 * math.sin(index / 4.0)
        ghi.append((times[index], g))
        outdoor.append((times[index], o))
        if index == 0:
            room.append((times[index], 22.0))
        else:
            previous = room[-1][1]
            solar_w = max(0.0, 650.0 * math.sin((index - 1) / 3.0) + 120.0) * gain_w_per_wm2
            room.append(
                (
                    times[index],
                    previous + (solar_w - h_w_per_k * (previous - outdoor[index - 1][1])) * factor,
                )
            )
    series = {"ghi": ghi, "temp_outdoor": outdoor, f"indoor_temp:{window_id}": room}
    end = start + timedelta(days=2)
    return build_grid_snapshots(series, start, end, step=timedelta(minutes=15))


async def test_calibrate_thermal_recovers_across_elapsed_gap(
    hass, hass_ws_client, monkeypatch
) -> None:
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)

    def factory(start, end):
        snapshots = _thermal_snapshots(start, 90)
        # Remove a contiguous 3 h block in the middle: 12 samples at 15 min.
        with_gap = snapshots[:35] + snapshots[47:]
        return LoadResult(snapshots=with_gap, warnings=(), source=LoadOrigin.RECORDER)

    _patch_thermal_loader(monkeypatch, factory)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert "error" not in result
    assert result["valid"] is True
    # 78 retained snapshots split into 2 contiguous runs: 34 + 42 valid pairs.
    assert result["n_samples"] == 76
    assert result["h_w_per_k"] == pytest.approx(85.0, abs=1.5)
    assert result["c_kwh_per_k"] == pytest.approx(3.7, abs=0.15)
    assert result["source"] == "recorder"
    assert result["truncated"] is False
    assert result["resolution_limited"] is False
    assert result["warnings"] == []


async def test_calibrate_thermal_statistics_uses_deduped_hourly_grid(
    hass, hass_ws_client, monkeypatch
) -> None:
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)

    def factory(start, end):
        return LoadResult(
            snapshots=_thermal_stat_snapshots(start, hours=40),
            warnings=("use_statistics",),
            source=LoadOrigin.STATISTICS,
            truncated=True,
        )

    calls = _patch_thermal_loader(monkeypatch, factory)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
            "days": 14,
        },
    )
    assert "error" not in result
    assert result["valid"] is True
    assert result["h_w_per_k"] == pytest.approx(85.0, abs=1.5)
    assert result["c_kwh_per_k"] == pytest.approx(3.7, abs=0.15)
    # Deduplicated hourly statistics grid: 40 hourly samples -> 39 pairs,
    # not the roughly 4x repeated 15-min expansion grid.
    assert result["n_samples"] == 39
    assert result["source"] == "statistics"
    assert result["truncated"] is True
    assert result["resolution_limited"] is True
    assert result["warnings"] == ["use_statistics"]
    assert len(calls) == 1


async def test_calibrate_thermal_missing_statistics_names_the_key(
    hass, hass_ws_client, monkeypatch
) -> None:
    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    await setup_entry(hass)
    from custom_components.solar_window_system.history import build_grid_snapshots

    def factory(start, end):
        snapshots = build_grid_snapshots(
            {"ghi": [(start, 400.0)], "indoor_temp:w1": [(start, 21.0)]},
            start,
            start + timedelta(hours=4),
            step=timedelta(minutes=15),
        )
        return LoadResult(
            snapshots=snapshots,
            warnings=("use_statistics", "no_statistics:temp_outdoor"),
            source=LoadOrigin.STATISTICS,
            truncated=True,
        )

    _patch_thermal_loader(monkeypatch, factory)
    client = await hass_ws_client()
    result = await ws_result(
        client,
        {
            "type": f"{DOMAIN}/calibrate_thermal",
            "entry_id": ENTRY_ID,
            "window_id": "w1",
        },
    )
    assert result["error"] == "not_enough_data"
    assert "no_statistics:temp_outdoor" in result["message"]
    assert result["source"] == "statistics"
    assert result["truncated"] is True
    assert result["resolution_limited"] is True
    assert result["warnings"] == ["use_statistics", "no_statistics:temp_outdoor"]


async def test_calibrate_thermal_conflicts_with_concurrent_draft_apply(
    hass, hass_ws_client, monkeypatch
) -> None:
    import asyncio

    from custom_components.solar_window_system.history import LoadOrigin, LoadResult

    entry = await setup_entry(hass)
    original_thermal = copy.deepcopy(dict(entry.data["thermal"]))
    started = asyncio.Event()
    release = asyncio.Event()

    async def delayed_loader(hass, snapshot_config, start, end, **kwargs):
        started.set()
        await release.wait()
        return LoadResult(
            snapshots=_thermal_snapshots(start, 50),
            warnings=(),
            source=LoadOrigin.RECORDER,
        )

    from custom_components.solar_window_system import websocket_api as ws_api

    monkeypatch.setattr(ws_api, "load_history_snapshots", delayed_loader, raising=False)

    cal_client = await hass_ws_client()
    apply_client = await hass_ws_client()
    cal_task = asyncio.create_task(
        ws_call(
            cal_client,
            {
                "type": f"{DOMAIN}/calibrate_thermal",
                "entry_id": ENTRY_ID,
                "window_id": "w1",
            },
        )
    )
    await asyncio.wait_for(started.wait(), timeout=5)

    config_result = await ws_result(
        apply_client, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID}
    )
    draft = draft_from_config(config_result["config"])
    draft["windows"][0]["schwelle_poa_an"] = 512.0
    draft["thermal"]["w1"] = {
        "h_w_per_k": 91.0,
        "c_kwh_per_k": 4.2,
        "rmse_c": 0.3,
        "valid": True,
        "n_samples": 44,
    }
    await ws_result(
        apply_client,
        {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft},
    )
    applied = await ws_result(
        apply_client,
        {
            "type": f"{DOMAIN}/apply_draft",
            "entry_id": ENTRY_ID,
            "expected_revision": 0,
        },
    )
    assert applied["applied"] is True
    assert applied["revision"] == 1

    release.set()
    cal_msg = await asyncio.wait_for(cal_task, timeout=5)
    assert cal_msg["type"] == "result" and cal_msg["success"] is True
    result = cal_msg["result"]
    assert result["error"] == "revision_conflict"
    assert result["expected_revision"] == 0
    assert result["current_revision"] == 1
    assert result["stored"] is False
    assert result["feeds_rules"] is False

    entry_after = hass.config_entries.async_get_entry(ENTRY_ID)
    store = store_of(hass)
    assert entry_after.data["revision"] == 1
    assert entry_after.data["windows"][0]["schwelle_poa_an"] == pytest.approx(512.0)
    assert entry_after.data["thermal"]["w1"]["h_w_per_k"] == pytest.approx(91.0)
    assert entry_after.data["thermal"]["w1"]["n_samples"] == 44
    assert entry_after.data["thermal"] != original_thermal
    assert store["runtime"].config_revision == 1
    assert store["parsed"].revision == 1
    assert store["parsed"].engine_config.windows[0].schwelle_poa_an == pytest.approx(512.0)
    assert store["parsed"].thermal["w1"].h_w_per_k == pytest.approx(91.0)


async def test_run_simulation_manual_rejects_unknown_keys(hass, hass_ws_client) -> None:
    await setup_entry(hass)
    client = await hass_ws_client()

    async def run(snapshots):
        return await ws_result(
            client,
            {
                "type": f"{DOMAIN}/run_simulation",
                "entry_id": ENTRY_ID,
                "source": "manual",
                "job_id": "job_unknown_keys",
                "snapshots": snapshots,
                "config": "active",
            },
        )

    snapshots = _manual_snapshots()
    snapshots[0]["readings"]["bogus"] = {"value": 1.0}
    result = await run(snapshots)
    assert result["error"] == "invalid_snapshots"
    assert "bogus" in result["message"]

    snapshots = _manual_snapshots()
    snapshots[0]["extra"] = 1
    result = await run(snapshots)
    assert result["error"] == "invalid_snapshots"
    assert "extra" in result["message"]

    snapshots = _manual_snapshots()
    snapshots[0]["readings"]["ghi"]["extra"] = 1
    result = await run(snapshots)
    assert result["error"] == "invalid_snapshots"
    assert "extra" in result["message"]


async def test_chunked_simulation_does_not_re_adapt_per_chunk(hass, monkeypatch) -> None:
    from custom_components.solar_window_system import websocket_api as ws_module
    from custom_components.solar_window_system.engine import simulation as sim_module
    from custom_components.solar_window_system.engine.model import Snapshot

    await setup_entry(hass)
    config = store_of(hass)["config"]

    # 401 snapshots: first two chunks are uniform (15 min, then 60 min), so the
    # full-series median is 37.5 min while the second chunk's own median is
    # 60 min. Re-adapting inside run_series would raise the interval for that
    # chunk and could diverge from the unchunked run.
    start = datetime(2026, 6, 21, tzinfo=UTC)
    times = []
    at = start
    for index in range(401):
        times.append(at)
        at += timedelta(minutes=15 if index < 199 else 60)

    calls = []
    real_adapted = sim_module.adapted_config

    def spy(config_in, spacing):
        calls.append(spacing)
        return real_adapted(config_in, spacing)

    monkeypatch.setattr(sim_module, "adapted_config", spy)
    ws_module._run_chunked(
        tuple(Snapshot(taken_at=taken, readings={}) for taken in times),
        config,
        threading.Event(),
    )
    # The only adaptation is the full-series one in _run_chunked; the chunked
    # run_series calls must not adapt again.
    assert calls == []


async def test_drafts_are_per_user_and_cas_conflicts_across_clients(hass, hass_ws_client) -> None:
    from homeassistant.auth.const import GROUP_ID_ADMIN

    await setup_entry(hass)
    admin_group = await hass.auth.async_get_group(GROUP_ID_ADMIN)
    second = MockUser(name="Second Admin", groups=[admin_group]).add_to_hass(hass)
    refresh = await hass.auth.async_create_refresh_token(second, "https://example.com/app")
    second_token = hass.auth.async_create_access_token(refresh)

    client_a = await hass_ws_client()
    client_b = await hass_ws_client(access_token=second_token)

    config_result = await ws_result(
        client_a, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID}
    )
    draft_a = draft_from_config(config_result["config"])
    draft_a["windows"][0]["schwelle_poa_an"] = 500.0
    await ws_result(
        client_a, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft_a}
    )

    # B neither sees nor overwrites A's draft; each user has their own slot.
    config_b = await ws_result(client_b, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert config_b["draft"] is None
    draft_b = draft_from_config(config_b["config"])
    draft_b["windows"][0]["schwelle_poa_an"] = 600.0
    await ws_result(
        client_b, {"type": f"{DOMAIN}/save_draft", "entry_id": ENTRY_ID, "draft": draft_b}
    )
    config_a = await ws_result(client_a, {"type": f"{DOMAIN}/get_config", "entry_id": ENTRY_ID})
    assert config_a["draft"]["windows"][0]["schwelle_poa_an"] == 500.0

    # Both clients saw revision 0; B applies first and A's CAS apply loses.
    applied_b = await ws_result(
        client_b, {"type": f"{DOMAIN}/apply_draft", "entry_id": ENTRY_ID, "expected_revision": 0}
    )
    assert applied_b["applied"] is True
    conflict_a = await ws_result(
        client_a, {"type": f"{DOMAIN}/apply_draft", "entry_id": ENTRY_ID, "expected_revision": 0}
    )
    assert conflict_a["error"] == "revision_conflict"
    assert conflict_a["current_revision"] == 1


async def test_update_listener_waits_for_apply_event(hass, monkeypatch) -> None:
    from custom_components.solar_window_system import _async_update_listener

    entry = await setup_entry(hass)
    store = store_of(hass)
    runtime = store["runtime"]
    reload_spy = AsyncMock(return_value=True)
    monkeypatch.setattr(hass.config_entries, "async_reload", reload_spy)

    # Own apply still in flight: the listener must wait, then ignore the
    # equal revisions instead of reloading.
    event = asyncio.Event()
    store["own_write_event"] = event
    task = hass.async_create_task(_async_update_listener(hass, entry))
    await asyncio.sleep(0)
    assert not task.done()
    event.set()
    await task
    reload_spy.assert_not_called()

    # Failed live swap: entry revision is ahead, the listener reloads.
    # A fake entry keeps the real registered listener out of this unit test.
    ahead = SimpleNamespace(entry_id=entry.entry_id, data={"revision": runtime.config_revision + 1})
    store["own_write_event"] = asyncio.Event()
    task = hass.async_create_task(_async_update_listener(hass, ahead))
    await asyncio.sleep(0)
    assert not task.done()
    store["own_write_event"].set()
    await task
    reload_spy.assert_called_once_with(entry.entry_id)
