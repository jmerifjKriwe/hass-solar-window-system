"""Singleton config flow: name, site, elevation and timezone only.

All specialist values (windows, thresholds, entity bindings) live in the
panel draft and are applied over the WebSocket API. The flow creates the
entry with empty windows, the default entity bindings, an empty indoor
map, no thermal calibrations and revision 0 (see config.initial_entry_data).
Defaults come from hass.config.
"""

from __future__ import annotations

import logging
from typing import Any

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .config import ConfigError, initial_entry_data
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def _float_or(value: Any, fallback: float) -> float:
    if value is None or value == "":
        return float(fallback)
    return float(value)


class SolarWindowConfigFlow(ConfigFlow, domain=DOMAIN):
    """One-instance flow (unique_id = DOMAIN, abort when already configured)."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the site form, or create the singleton entry on submit."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            name = str(user_input.get("name") or "Solar Window System")
            try:
                data = initial_entry_data(
                    name,
                    latitude_deg=_float_or(
                        user_input.get("latitude_deg"), self.hass.config.latitude
                    ),
                    longitude_deg=_float_or(
                        user_input.get("longitude_deg"), self.hass.config.longitude
                    ),
                    elevation_m=_float_or(
                        user_input.get("elevation_m"),
                        getattr(self.hass.config, "elevation", 0) or 0,
                    ),
                    timezone_name=str(
                        user_input.get("timezone_name") or self.hass.config.time_zone
                    ),
                )
            except (ConfigError, TypeError, ValueError) as err:
                _LOGGER.warning("Solar Window config flow rejected input: %s", err)
                return self.async_show_form(
                    step_id="user",
                    data_schema=self._schema(),
                    errors={"base": "invalid_config"},
                )
            return self.async_create_entry(title=name, data=data)

        return self.async_show_form(step_id="user", data_schema=self._schema())

    def _schema(self) -> probatio.Schema:
        return probatio.Schema(
            {
                probatio.Required("name", default="Solar Window System"): str,
                probatio.Required("latitude_deg", default=float(self.hass.config.latitude)): float,
                probatio.Required(
                    "longitude_deg", default=float(self.hass.config.longitude)
                ): float,
                probatio.Required(
                    "elevation_m", default=float(getattr(self.hass.config, "elevation", 0) or 0)
                ): float,
                probatio.Required("timezone_name", default=str(self.hass.config.time_zone)): str,
            }
        )
