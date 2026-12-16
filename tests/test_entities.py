"""Entity platform tests: setup contract, restore, quality entities (hass fixture)."""

# ruff: noqa: I001
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("homeassistant")

from custom_components.solar_window_system.const import DOMAIN  # noqa: E402
from custom_components.solar_window_system.coordinator import SolarCoordinator  # noqa: E402
from custom_components.solar_window_system.engine.engine import (  # noqa: E402
    EngineState,
    Policy,
    RuleResult,
    StepResult,
    SystemConfig,
    WindowConfig,
    WindowResult,
)
from custom_components.solar_window_system.engine.model import SiteConfig  # noqa: E402
from custom_components.solar_window_system.engine.rules import (  # noqa: E402
    Decision,
    Reason,
    RuleKind,
    RuleState,
)
from custom_components.solar_window_system.engine.window import WindowGeometry  # noqa: E402
from custom_components.solar_window_system.runtime import DecisionRuntime  # noqa: E402
from custom_components.solar_window_system.snapshot import SnapshotConfig  # noqa: E402
from homeassistant.core import State  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from homeassistant.helpers.entity_platform import EntityPlatform  # noqa: E402
from homeassistant.helpers.restore_state import RestoreEntity  # noqa: E402
from pytest_homeassistant.common import MockConfigEntry  # noqa: E402

SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
ENTRY_ID = "test_entry_1"
WINDOW_ID = "eg_atelier_sued"
WINDOW_NAME = "Atelier Süd"
NOW = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
ON = Decision.ON
OFF = Decision.OFF
UNKNOWN = Decision.UNKNOWN


def make_config() -> SystemConfig:
    window = WindowConfig(
        window_id=WINDOW_ID,
        name=WINDOW_NAME,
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


def synthetic_result(
    decisions: dict[RuleKind, Decision],
    *,
    raw: dict[RuleKind, Decision] | None = None,
) -> StepResult:
    raw = raw or {}
    rules_state: dict[tuple[str, RuleKind], RuleState] = {}
    rule_results: dict[RuleKind, RuleResult] = {}
    for kind in RuleKind:
        decision = decisions.get(kind, OFF)
        raw_decision = raw.get(kind, decision)
        confirmed = None if decision is UNKNOWN else decision
        rule_state = RuleState(
            confirmed=confirmed,
            confirmed_since=NOW if confirmed is not None else None,
        )
        rules_state[(WINDOW_ID, kind)] = rule_state
        rule_results[kind] = RuleResult(
            window_id=WINDOW_ID,
            kind=kind,
            decision=decision,
            raw_decision=raw_decision,
            trace=Reason(code="test", text_key="reason.test", mode=None),
            load=None,
            rule_state=rule_state,
        )
    windows = {
        WINDOW_ID: WindowResult(window_id=WINDOW_ID, rules=rule_results, modes=(), load=None)
    }
    return StepResult(
        evaluated_at=NOW,
        policy=Policy.LIVE,
        engine_state=EngineState(rules=rules_state, last_eval_at=NOW),
        windows=windows,
        not_live_equivalent=False,
        resolution_limited=False,
    )


def prepare(hass):
    config = make_config()
    runtime = DecisionRuntime(config)
    snapshot_config = SnapshotConfig(
        entity_ids={},
        indoor_entity_ids={WINDOW_ID: "sensor.indoor_unused"},
        site=SITE,
        started_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    coordinator = SolarCoordinator(
        hass, config, snapshot_config, runtime=runtime, restore_timeout_s=0.0
    )
    # hass.data contract owned by Task 7 setup; tests prepare it directly.
    hass.data[DOMAIN] = {
        ENTRY_ID: {
            "runtime": runtime,
            "coordinator": coordinator,
            "config": config,
            "snapshot_config": snapshot_config,
        }
    }
    entry = MockConfigEntry(domain=DOMAIN, entry_id=ENTRY_ID, title="Solar Window")
    entry.add_to_hass(hass)
    return config, runtime, coordinator, entry


async def setup_platforms(hass, entry):
    from custom_components.solar_window_system import binary_sensor, sensor

    platforms = {}
    for domain, module in (("binary_sensor", binary_sensor), ("sensor", sensor)):
        platform = EntityPlatform(
            hass=hass,
            logger=logging.getLogger(f"test.{domain}"),
            domain=domain,
            platform_name=DOMAIN,
            platform=module,
            scan_interval=timedelta(seconds=120),
            entity_namespace=None,
        )
        assert await platform.async_setup_entry(entry)
        platforms[domain] = platform
    await hass.async_block_till_done()
    return platforms


def recommendation_entity_id(kind: RuleKind) -> str:
    return f"binary_sensor.solar_{WINDOW_ID}_{kind.value}"


async def test_platform_setup_adds_expected_entities_initially_unknown(hass) -> None:
    _config, runtime, _coordinator, entry = prepare(hass)
    await setup_platforms(hass, entry)

    expected_ids = {recommendation_entity_id(kind) for kind in RuleKind} | {
        "binary_sensor.solar_data_problem",
        "sensor.solar_data_status",
    }
    for entity_id in expected_ids:
        assert hass.states.get(entity_id) is not None, entity_id

    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, ENTRY_ID)
    expected_unique = {
        f"solar_window_system_{ENTRY_ID}_{WINDOW_ID}_{kind.value}_recommendation"
        for kind in RuleKind
    } | {
        f"solar_window_system_{ENTRY_ID}_data_problem",
        f"solar_window_system_{ENTRY_ID}_data_status",
    }
    assert {reg.unique_id for reg in entries} == expected_unique
    assert {reg.entity_id for reg in entries} == expected_ids

    labels = {
        RuleKind.SHADING: "Beschattung",
        RuleKind.CLOSE_WINDOW: "Fenster schließen",
        RuleKind.VENTILATE: "Lüften",
        RuleKind.WIND_COOLING: "Windkühlung",
    }
    for kind in RuleKind:
        state = hass.states.get(recommendation_entity_id(kind))
        assert state.state == "unknown"
        assert state.attributes["window_id"] == WINDOW_ID
        assert state.attributes["rule"] == kind.value
        assert state.attributes["friendly_name"] == f"{WINDOW_NAME} {labels[kind]}"
        # Recommendations must never look like a window opening sensor.
        assert state.attributes.get("device_class") != "opening"
        assert runtime.confirmed(WINDOW_ID, kind) is None

    # Quality entities before any evaluation ran.
    problem = hass.states.get("binary_sensor.solar_data_problem")
    assert problem.state == "on"
    assert problem.attributes.get("device_class") != "opening"
    status = hass.states.get("sensor.solar_data_status")
    assert status.state == "unknown"
    assert status.attributes["device_class"] == "enum"
    assert status.attributes["options"] == ["ok", "degraded", "unknown"]


async def test_restored_on_state_is_applied_at_entity_add(hass, monkeypatch) -> None:
    _config, runtime, _coordinator, entry = prepare(hass)

    async def fake_async_get_last_state(self):
        unique_id = getattr(self, "unique_id", None) or ""
        if unique_id.endswith(f"_{RuleKind.SHADING.value}_recommendation"):
            return State(self.entity_id, "on")
        return None

    monkeypatch.setattr(RestoreEntity, "async_get_last_state", fake_async_get_last_state)

    before = datetime.now(UTC) - timedelta(seconds=5)
    await setup_platforms(hass, entry)

    assert runtime.confirmed(WINDOW_ID, RuleKind.SHADING) is ON
    confirmed_since = runtime.confirmed_since(WINDOW_ID, RuleKind.SHADING)
    assert confirmed_since is not None
    assert confirmed_since >= before
    shading = hass.states.get(recommendation_entity_id(RuleKind.SHADING))
    assert shading.state == "on"

    # Non-restored rules were marked restored without a confirmed state,
    # so the barrier is complete and they stay unknown.
    assert await runtime.wait_restored(0.0) is True
    for kind in RuleKind:
        if kind is not RuleKind.SHADING:
            assert runtime.confirmed(WINDOW_ID, kind) is None
            assert hass.states.get(recommendation_entity_id(kind)).state == "unknown"


async def test_quality_entities_reflect_last_raw_unknown(hass) -> None:
    _config, runtime, coordinator, entry = prepare(hass)
    await setup_platforms(hass, entry)

    shading_id = recommendation_entity_id(RuleKind.SHADING)
    assert hass.states.get("binary_sensor.solar_data_problem").state == "on"
    assert hass.states.get("sensor.solar_data_status").state == "unknown"

    # Confirmed shading ON with all raw decisions known: quality ok.
    known = synthetic_result({RuleKind.SHADING: ON})
    runtime.apply_result(known)
    coordinator.async_set_updated_data(known)
    await hass.async_block_till_done()
    assert runtime.last_raw_unknown is False
    assert hass.states.get(shading_id).state == "on"
    assert hass.states.get("binary_sensor.solar_data_problem").state == "off"
    assert hass.states.get("sensor.solar_data_status").state == "ok"

    shading_last_changed = hass.states.get(shading_id).last_changed

    # Raw UNKNOWN (confirmed held ON): quality degraded, recommendation and
    # its last_changed untouched - a quality warning changes no recommendation.
    degraded = synthetic_result(
        {RuleKind.SHADING: ON},
        raw={RuleKind.SHADING: UNKNOWN},
    )
    runtime.apply_result(degraded)
    coordinator.async_set_updated_data(degraded)
    await hass.async_block_till_done()
    assert runtime.last_raw_unknown is True
    assert hass.states.get("binary_sensor.solar_data_problem").state == "on"
    assert hass.states.get("sensor.solar_data_status").state == "degraded"
    shading_after = hass.states.get(shading_id)
    assert shading_after.state == "on"
    assert shading_after.last_changed == shading_last_changed


async def test_platform_setup_without_entry_store_raises_clear_error(hass) -> None:
    from custom_components.solar_window_system import binary_sensor

    entry = MockConfigEntry(domain=DOMAIN, entry_id="missing_entry")
    entry.add_to_hass(hass)
    with pytest.raises(RuntimeError, match="entry data missing for missing_entry"):
        await binary_sensor.async_setup_entry(hass, entry, lambda *args: None)


async def test_recommendation_never_renders_unknown_as_off(hass, monkeypatch) -> None:
    _config, runtime, _coordinator, entry = prepare(hass)
    platforms = await setup_platforms(hass, entry)
    entity = platforms["binary_sensor"].entities[recommendation_entity_id(RuleKind.SHADING)]
    assert entity.is_on is None

    runtime.restore(WINDOW_ID, RuleKind.SHADING, ON, NOW)
    assert entity.is_on is True

    # Defensive branch: UNKNOWN can never be a written output, but if it ever
    # reached the entity it must render unknown, never a silent off.
    monkeypatch.setattr(runtime, "confirmed", lambda *args: UNKNOWN)
    assert entity.is_on is None
