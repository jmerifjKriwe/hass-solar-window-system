"""Blueprint contract: a real automation on the shading sensor (hass fixture).

Pinned HA restore semantics (discovered by running this test): when a
restored entity is first added while a state-trigger automation is already
armed, HA 2026.12 DOES fire `to: on` - the first state write is a
transition from the absent (None) previous state, and the state trigger
matches it. This test pins that behavior and does not try to suppress
restore semantics in the entity. Shadow-mode safety therefore rests on
the live blueprint automation referencing the old `beschattung_*` entity
ids, never the new `solar_*` ids created here: restore can fire an
automation bound to the new ids, but nothing live is bound to them.
"""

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
from homeassistant.helpers.entity_platform import EntityPlatform  # noqa: E402
from homeassistant.helpers.restore_state import RestoreEntity  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402
from pytest_homeassistant.common import MockConfigEntry  # noqa: E402

SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
ENTRY_ID = "test_entry_1"
WINDOW_ID = "eg_atelier_sued"
DAY = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
SHADING_ID = f"binary_sensor.solar_{WINDOW_ID}_shading"
HELPER_ID = "input_boolean.contract_helper"
AUTOMATION_ID = "automation.solar_blueprint_contract"
ON = Decision.ON
OFF = Decision.OFF


def make_config() -> SystemConfig:
    window = WindowConfig(
        window_id=WINDOW_ID,
        name="Atelier Süd",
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


def synthetic_result(decisions: dict[RuleKind, Decision]) -> StepResult:
    rules_state: dict[tuple[str, RuleKind], RuleState] = {}
    rule_results: dict[RuleKind, RuleResult] = {}
    for kind in RuleKind:
        decision = decisions.get(kind, OFF)
        rule_state = RuleState(confirmed=decision, confirmed_since=DAY)
        rules_state[(WINDOW_ID, kind)] = rule_state
        rule_results[kind] = RuleResult(
            window_id=WINDOW_ID,
            kind=kind,
            decision=decision,
            raw_decision=decision,
            trace=Reason(code="test", text_key="reason.test", mode=None),
            load=None,
            rule_state=rule_state,
        )
    windows = {
        WINDOW_ID: WindowResult(window_id=WINDOW_ID, rules=rule_results, modes=(), load=None)
    }
    return StepResult(
        evaluated_at=DAY,
        policy=Policy.LIVE,
        engine_state=EngineState(rules=rules_state, last_eval_at=DAY),
        windows=windows,
        not_live_equivalent=False,
        resolution_limited=False,
    )


async def test_automation_restore_and_confirmed_transitions(hass, monkeypatch) -> None:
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

    assert await async_setup_component(
        hass,
        "input_boolean",
        {"input_boolean": {"contract_helper": {"name": "Contract helper"}}},
    )
    # Blueprint-equivalent triggers on the shading recommendation sensor.
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "id": "solar_blueprint_contract",
                    "alias": "Solar blueprint contract",
                    "trigger": [
                        {
                            "platform": "state",
                            "entity_id": SHADING_ID,
                            "to": "on",
                            "id": "shading_started",
                        },
                        {
                            "platform": "state",
                            "entity_id": SHADING_ID,
                            "to": "off",
                            "id": "shading_ended",
                        },
                    ],
                    "action": [
                        {
                            "choose": [
                                {
                                    "conditions": "{{ trigger.id == 'shading_started' }}",
                                    "sequence": [
                                        {
                                            "action": "input_boolean.turn_on",
                                            "target": {"entity_id": HELPER_ID},
                                        }
                                    ],
                                },
                                {
                                    "conditions": "{{ trigger.id == 'shading_ended' }}",
                                    "sequence": [
                                        {
                                            "action": "input_boolean.turn_off",
                                            "target": {"entity_id": HELPER_ID},
                                        }
                                    ],
                                },
                            ]
                        }
                    ],
                }
            ]
        },
    )
    await hass.async_block_till_done()
    assert hass.states.get(HELPER_ID).state == "off"
    assert hass.states.get(AUTOMATION_ID) is not None

    async def fake_async_get_last_state(self):
        unique_id = getattr(self, "unique_id", None) or ""
        if unique_id.endswith(f"_{RuleKind.SHADING.value}_recommendation"):
            return State(self.entity_id, "on")
        return None

    monkeypatch.setattr(RestoreEntity, "async_get_last_state", fake_async_get_last_state)

    from custom_components.solar_window_system import binary_sensor

    platform = EntityPlatform(
        hass=hass,
        logger=logging.getLogger("test.binary_sensor"),
        domain="binary_sensor",
        platform_name=DOMAIN,
        platform=binary_sensor,
        scan_interval=timedelta(seconds=120),
        entity_namespace=None,
    )
    assert await platform.async_setup_entry(entry)
    await hass.async_block_till_done()

    assert runtime.confirmed(WINDOW_ID, RuleKind.SHADING) is ON
    assert hass.states.get(SHADING_ID).state == "on"
    # PINNED HA RESTORE SEMANTICS (observed): HA fires the `to: on`
    # trigger on the restored entity's first state write (previous state
    # absent), so the helper was turned on by the restore add itself.
    assert hass.states.get(HELPER_ID).state == "on"

    # Reset the observable helper and capture trigger baselines.
    await hass.services.async_call(
        "input_boolean", "turn_off", {"entity_id": HELPER_ID}, blocking=True
    )
    await hass.async_block_till_done()
    shading_before = hass.states.get(SHADING_ID)
    last_triggered_before = hass.states.get(AUTOMATION_ID).attributes.get("last_triggered")

    # Negative: coordinator step at daytime with no input bindings at all.
    # Snapshot readings are missing, raw decisions UNKNOWN, confirmed ON is
    # held; the automation must not fire and the entity must not change.
    result = await coordinator.async_step(now=DAY)
    coordinator.async_set_updated_data(result)
    await hass.async_block_till_done()
    assert runtime.last_raw_unknown is True
    assert hass.states.get(SHADING_ID).state == "on"
    assert hass.states.get(SHADING_ID).last_changed == shading_before.last_changed
    assert hass.states.get(HELPER_ID).state == "off"
    assert hass.states.get(AUTOMATION_ID).attributes.get("last_triggered") == (
        last_triggered_before
    )

    # Positive control: a legitimate confirmed OFF transition, then ON.
    off_result = synthetic_result({})
    runtime.apply_result(off_result)
    coordinator.async_set_updated_data(off_result)
    await hass.async_block_till_done()
    assert hass.states.get(SHADING_ID).state == "off"
    assert hass.states.get(HELPER_ID).state == "off"

    on_result = synthetic_result({RuleKind.SHADING: ON})
    runtime.apply_result(on_result)
    coordinator.async_set_updated_data(on_result)
    await hass.async_block_till_done()
    assert hass.states.get(SHADING_ID).state == "on"
    assert hass.states.get(HELPER_ID).state == "on"
    assert hass.states.get(AUTOMATION_ID).attributes.get("last_triggered") is not None
