"""Tests for SolarCoordinator using the pytest-homeassistant hass fixture."""

# ruff: noqa: I001
# importorskip must run before the Home Assistant imports below (bare
# system python has no homeassistant package and skips this module).

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

pytest.importorskip("homeassistant")

from custom_components.solar_window_system.const import (  # noqa: E402
    DEFAULT_ENTITY_IDS,
    DEFAULT_EVAL_INTERVAL_S,
    DOMAIN,
)
from custom_components.solar_window_system.coordinator import (  # noqa: E402
    SolarCoordinator,
)
from custom_components.solar_window_system.engine.engine import (  # noqa: E402
    StepResult,
    SystemConfig,
    WindowConfig,
)
from custom_components.solar_window_system.engine.model import SiteConfig  # noqa: E402
from custom_components.solar_window_system.engine.window import WindowGeometry  # noqa: E402
from custom_components.solar_window_system.engine.rules import RuleKind  # noqa: E402
from custom_components.solar_window_system.runtime import DecisionRuntime  # noqa: E402
from custom_components.solar_window_system.snapshot import SnapshotConfig  # noqa: E402
from homeassistant.helpers.update_coordinator import UpdateFailed  # noqa: E402

SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
WINDOW_ID = "w1"


def make_engine_config() -> SystemConfig:
    window = WindowConfig(
        window_id=WINDOW_ID,
        name="Test window",
        geometry=WindowGeometry(
            window_id=WINDOW_ID,
            azimuth_deg=180.0,
            width_m=1.2,
            height_m=1.0,
            frame_width_m=0.125,
        ),
        schwelle_poa_an=300.0,
        schwelle_poa_diffus=100.0,
        schwelle_poa_c=250.0,
        temp_innen_a=22.0,
        temp_innen_b=22.0,
        temp_innen_c=22.0,
        temp_aussen_a=15.0,
        temp_aussen_b=15.0,
        temp_aussen_c=15.0,
        temp_prognose_c=28.0,
    )
    return SystemConfig(site=SITE, windows=(window,))


def mark_all_restored(runtime: DecisionRuntime) -> None:
    for kind in RuleKind:
        runtime.mark_restored(WINDOW_ID, kind)


def make_snapshot_config() -> SnapshotConfig:
    started_at = datetime.now(UTC) - timedelta(minutes=5)
    return SnapshotConfig(
        entity_ids=dict(DEFAULT_ENTITY_IDS),
        indoor_entity_ids={WINDOW_ID: "sensor.indoor_w1"},
        site=SITE,
        started_at=started_at,
    )


def make_coordinator(
    hass, *, runtime: DecisionRuntime | None = None, restore_timeout_s: float = 10.0
) -> SolarCoordinator:
    coordinator = SolarCoordinator(
        hass,
        make_engine_config(),
        make_snapshot_config(),
        runtime=runtime,
        restore_timeout_s=restore_timeout_s,
    )
    # Entities normally complete the restore barrier during platform setup;
    # these step tests mark it explicitly so steps do not wait for it.
    mark_all_restored(coordinator.runtime)
    return coordinator


async def set_all_states(hass) -> None:
    values = {
        "sensor.weather_station_solar_radiation": ("0.0", {"unit_of_measurement": "W/m²"}),
        "sensor.weather_station_outdoor_temperature": ("21.5", {"unit_of_measurement": "°C"}),
        "sensor.weather_station_wind_speed": ("10", {"unit_of_measurement": "km/h"}),
        "sensor.weather_station_wind_gust_speed": ("15", {"unit_of_measurement": "km/h"}),
        "sensor.pirateweather_daytime_high_temperature_0d": (
            "26",
            {"unit_of_measurement": "°C"},
        ),
        "sensor.pirateweather_daytime_high_temperature_time_0d": (
            "2026-06-21T13:00:00+00:00",
            {},
        ),
        "sensor.temperature_forecast_next_hour": (
            "22",
            {"unit_of_measurement": "°C", "in_1h": 22.0, "in_2h": 23.5},
        ),
        "binary_sensor.wetter_schlechtes_wetter": ("off", {}),
        "input_boolean.solar_maintenance_mode": ("off", {}),
        "sensor.indoor_w1": ("22.0", {"unit_of_measurement": "°C"}),
    }
    for entity_id, (state, attributes) in values.items():
        hass.states.async_set(entity_id, state, attributes)


async def test_coordinator_step_stores_state_and_returns_result(hass) -> None:
    coordinator = make_coordinator(hass)
    assert coordinator.last_result is None
    assert coordinator.update_interval == timedelta(seconds=DEFAULT_EVAL_INTERVAL_S)
    assert coordinator.name == DOMAIN

    await set_all_states(hass)

    result = await coordinator.async_step()

    assert isinstance(result, StepResult)
    assert coordinator.last_result is result
    assert WINDOW_ID in result.windows
    assert result.engine_state.last_eval_at == result.evaluated_at
    assert abs((datetime.now(UTC) - result.evaluated_at).total_seconds()) < 60

    second = await coordinator.async_step()
    assert coordinator.last_result is second
    assert second.engine_state.last_eval_at == second.evaluated_at
    assert second.evaluated_at >= result.evaluated_at


async def test_coordinator_update_data_wraps_step(hass) -> None:
    coordinator = make_coordinator(hass)
    await set_all_states(hass)

    result = await coordinator._async_update_data()

    assert isinstance(result, StepResult)
    assert coordinator.last_result is result


async def test_coordinator_update_data_raises_update_failed_on_error(hass, monkeypatch) -> None:
    coordinator = make_coordinator(hass)
    monkeypatch.setattr(
        coordinator.snapshot_builder,
        "build",
        Mock(side_effect=RuntimeError("boom")),
    )

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


async def test_coordinator_creates_runtime_when_none(hass) -> None:
    coordinator = make_coordinator(hass)
    assert isinstance(coordinator.runtime, DecisionRuntime)
    assert coordinator.engine_state is coordinator.runtime.state


async def test_coordinator_uses_supplied_runtime(hass) -> None:
    runtime = DecisionRuntime(make_engine_config())
    coordinator = make_coordinator(hass, runtime=runtime)
    assert coordinator.runtime is runtime


async def test_coordinator_step_waits_for_restore_barrier(hass) -> None:
    waiting_runtime = DecisionRuntime(make_engine_config())
    waiting = SolarCoordinator(
        hass,
        make_engine_config(),
        make_snapshot_config(),
        runtime=waiting_runtime,
        restore_timeout_s=5.0,
    )
    await set_all_states(hass)

    task = asyncio.create_task(waiting.async_step())
    await asyncio.sleep(0.05)
    assert not task.done()
    mark_all_restored(waiting_runtime)
    result = await asyncio.wait_for(task, timeout=2.0)
    assert isinstance(result, StepResult)
    assert waiting.last_result is result


async def test_coordinator_step_proceeds_after_restore_timeout(hass) -> None:
    waiting_runtime = DecisionRuntime(make_engine_config())
    coordinator = SolarCoordinator(
        hass,
        make_engine_config(),
        make_snapshot_config(),
        runtime=waiting_runtime,
        restore_timeout_s=0.0,
    )
    await set_all_states(hass)
    result = await coordinator.async_step()
    assert isinstance(result, StepResult)
    assert coordinator.last_result is result


async def test_coordinator_step_logs_warning_on_restore_timeout(hass, caplog) -> None:
    import logging

    waiting_runtime = DecisionRuntime(make_engine_config())
    coordinator = SolarCoordinator(
        hass,
        make_engine_config(),
        make_snapshot_config(),
        runtime=waiting_runtime,
        restore_timeout_s=0.0,
    )
    await set_all_states(hass)
    with caplog.at_level(
        logging.WARNING, logger="custom_components.solar_window_system.coordinator"
    ):
        result = await coordinator.async_step()
    assert coordinator.last_result is result
    assert any(
        "restore" in record.getMessage().lower() and "timed out" in record.getMessage().lower()
        for record in caplog.records
    )


async def test_coordinator_accepts_config_entry(hass) -> None:
    from pytest_homeassistant.common import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, entry_id="coord_entry_1")
    entry.add_to_hass(hass)
    coordinator = SolarCoordinator(
        hass,
        make_engine_config(),
        make_snapshot_config(),
        config_entry=entry,
    )
    assert coordinator.config_entry is entry


async def test_coordinator_builder_property_and_replace_configs(hass) -> None:
    from dataclasses import replace as _dc_replace

    coordinator = make_coordinator(hass)
    assert coordinator.builder is coordinator.snapshot_builder
    started_before = coordinator.builder.started_at

    old_window = coordinator.engine_config.windows[0]
    new_window = _dc_replace(old_window, schwelle_poa_an=500.0)
    new_engine = _dc_replace(coordinator.engine_config, windows=(new_window,))
    new_snapshot = SnapshotConfig(
        entity_ids={"ghi": "sensor.changed_ghi"},
        indoor_entity_ids={WINDOW_ID: "sensor.indoor_changed"},
        site=SITE,
        started_at=datetime.now(UTC) + timedelta(hours=1),
    )
    coordinator.replace_configs(new_engine, new_snapshot)

    assert coordinator.engine_config is new_engine
    # Builder bindings swapped without resetting start freshness.
    assert coordinator.builder.config.entity_ids == {"ghi": "sensor.changed_ghi"}
    assert coordinator.builder.config.indoor_entity_ids == {WINDOW_ID: "sensor.indoor_changed"}
    assert coordinator.builder.started_at == started_before
    # replace_configs alone does not touch the runtime (apply calls both).
    assert coordinator.runtime.config is not new_engine


async def test_coordinator_step_normalizes_naive_now(hass) -> None:
    """A naive now is one instant: UTC, matching the builder's normalization."""
    coordinator = make_coordinator(hass)
    await set_all_states(hass)
    aware = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)

    result = await coordinator.async_step(aware.replace(tzinfo=None))

    assert result.evaluated_at == aware
    assert result.engine_state.last_eval_at == aware


async def test_coordinator_rejects_runtime_with_other_config(hass) -> None:
    runtime = DecisionRuntime(SystemConfig(site=SITE, windows=()))
    with pytest.raises(ValueError, match="runtime config"):
        SolarCoordinator(
            hass,
            make_engine_config(),
            make_snapshot_config(),
            runtime=runtime,
        )
