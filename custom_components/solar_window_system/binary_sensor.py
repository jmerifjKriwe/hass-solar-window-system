"""Binary sensor platform: recommendation entities and the data problem.

hass.data contract (prepared by integration setup, Task 7)::

    hass.data[DOMAIN][entry_id] = {
        "runtime": DecisionRuntime,
        "coordinator": SolarCoordinator,
        "config": SystemConfig,
        "snapshot_config": SnapshotConfig,
    }

Each recommendation entity per (window, RuleKind) is a CoordinatorEntity
plus RestoreEntity. On add it restores the last written state into the
runtime (ON/OFF only) or marks its restore-barrier key, then reads its
state exclusively from ``runtime.confirmed``. Recommendation entities
carry no device_class - in particular never "opening" - so automations
referencing window/door semantics do not react to recommendations. The
data problem entity is on unless the last applied result had no UNKNOWN
raw decision.
"""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import SolarCoordinator
from .engine.engine import SystemConfig, WindowConfig
from .engine.rules import Decision, RuleKind
from .runtime import DecisionRuntime

RULE_LABELS: dict[RuleKind, str] = {
    RuleKind.SHADING: "Beschattung",
    RuleKind.CLOSE_WINDOW: "Fenster schließen",
    RuleKind.VENTILATE: "Lüften",
    RuleKind.WIND_COOLING: "Windkühlung",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add recommendation and data-problem entities from hass.data."""
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is None:
        raise RuntimeError(
            f"Solar Window System entry data missing for {entry.entry_id}; "
            "integration setup did not complete"
        )
    runtime: DecisionRuntime = entry_data["runtime"]
    coordinator: SolarCoordinator = entry_data["coordinator"]
    config: SystemConfig = entry_data["config"]

    entities: list[BinarySensorEntity] = [
        RecommendationEntity(coordinator, runtime, entry.entry_id, window, kind)
        for window in config.windows
        for kind in RuleKind
    ]
    entities.append(DataProblemEntity(coordinator, runtime, entry.entry_id))
    runtime.register_window_ids(window.window_id for window in config.windows)
    async_add_entities(entities)


class RecommendationEntity(CoordinatorEntity[SolarCoordinator], RestoreEntity, BinarySensorEntity):
    """One confirmed recommendation; state comes only from the runtime."""

    def __init__(
        self,
        coordinator: SolarCoordinator,
        runtime: DecisionRuntime,
        entry_id: str,
        window: WindowConfig,
        kind: RuleKind,
    ) -> None:
        super().__init__(coordinator)
        self._runtime = runtime
        self._window_id = window.window_id
        self._kind = kind
        self._attr_unique_id = (
            f"solar_window_system_{entry_id}_{window.window_id}_{kind.value}_recommendation"
        )
        self.entity_id = f"binary_sensor.solar_{window.window_id}_{kind.value}"
        self._attr_name = f"{window.name} {RULE_LABELS[kind]}"

    @property
    def is_on(self) -> bool | None:
        decision = self._runtime.confirmed(self._window_id, self._kind)
        # Defensive: only ON/OFF are writable outputs; anything else
        # (UNKNOWN, None) renders as unknown instead of a silent off.
        if decision is Decision.ON:
            return True
        if decision is Decision.OFF:
            return False
        return None

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {"window_id": self._window_id, "rule": self._kind.value}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state in ("on", "off"):
            decision = Decision.ON if last_state.state == "on" else Decision.OFF
            self._runtime.restore(self._window_id, self._kind, decision, at=dt_util.now())
        else:
            self._runtime.mark_restored(self._window_id, self._kind)

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()


class DataProblemEntity(CoordinatorEntity[SolarCoordinator], BinarySensorEntity):
    """Diagnostic binary sensor: on unless the last result was fully known."""

    def __init__(
        self,
        coordinator: SolarCoordinator,
        runtime: DecisionRuntime,
        entry_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._runtime = runtime
        self._attr_unique_id = f"solar_window_system_{entry_id}_data_problem"
        self.entity_id = "binary_sensor.solar_data_problem"
        self._attr_name = "Data problem"
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        return self._runtime.last_raw_unknown is not False

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()
