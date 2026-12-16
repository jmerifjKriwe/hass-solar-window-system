"""Sensor platform: the diagnostic data-status sensor.

Reads the same hass.data contract as the binary_sensor platform (see
binary_sensor.py): ``hass.data[DOMAIN][entry_id]`` provides ``runtime``,
``coordinator``, ``config`` and ``snapshot_config``. The sensor mirrors
``runtime.last_raw_unknown``: unknown before the first applied result,
degraded when any raw decision was UNKNOWN, ok when all were known.
"""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import SolarCoordinator
from .runtime import DecisionRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the data-status sensor from hass.data."""
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is None:
        raise RuntimeError(
            f"Solar Window System entry data missing for {entry.entry_id}; "
            "integration setup did not complete"
        )
    runtime: DecisionRuntime = entry_data["runtime"]
    coordinator: SolarCoordinator = entry_data["coordinator"]
    async_add_entities([DataStatusSensor(coordinator, runtime, entry.entry_id)])


class DataStatusSensor(CoordinatorEntity[SolarCoordinator], SensorEntity):
    """Diagnostic enum sensor mirroring runtime.last_raw_unknown."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["ok", "degraded", "unknown"]

    def __init__(
        self,
        coordinator: SolarCoordinator,
        runtime: DecisionRuntime,
        entry_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._runtime = runtime
        self._attr_unique_id = f"solar_window_system_{entry_id}_data_status"
        self.entity_id = "sensor.solar_data_status"
        self._attr_name = "Data status"
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str:
        if self._runtime.last_raw_unknown is None:
            return "unknown"
        if self._runtime.last_raw_unknown:
            return "degraded"
        return "ok"

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()
