"""Diagnostics for the Solar Window System (bounded, no traces or secrets)."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .config import ConfigError, ParsedConfig, parse_entry_data
from .const import DOMAIN
from .engine.rules import RuleKind
from .version import __version__


def _parsed_from_store(store: dict[str, Any]) -> ParsedConfig:
    parsed = store.get("parsed")
    if isinstance(parsed, ParsedConfig):
        return parsed
    runtime = store["runtime"]
    return ParsedConfig(
        engine_config=store["config"],
        snapshot_config=store["snapshot_config"],
        thermal=dict(store.get("thermal", {})),
        revision=runtime.config_revision,
        name=str(store.get("name", "Solar Window System")),
        elevation_m=float(store.get("elevation_m", 0.0)),
    )


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, diagnostics: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Return a bounded diagnostics dict (coordinates rounded to 2 decimals)."""
    store = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    runtime = store.get("runtime") if isinstance(store, dict) else None

    parsed: ParsedConfig | None = None
    if isinstance(store, dict):
        try:
            parsed = _parsed_from_store(store)
        except KeyError, TypeError, ValueError:
            parsed = None
    if parsed is None:
        try:
            parsed = parse_entry_data(dict(entry.data))
        except ConfigError:
            parsed = None

    confirmed: dict[str, Any] = {}
    if runtime is not None:
        for window in runtime.config.windows:
            confirmed[window.window_id] = {
                kind.value: (
                    runtime.confirmed(window.window_id, kind).value
                    if runtime.confirmed(window.window_id, kind) is not None
                    else None
                )
                for kind in RuleKind
            }

    site = parsed.engine_config.site if parsed else None
    revision = (
        runtime.config_revision
        if runtime is not None
        else (parsed.revision if parsed else entry.data.get("revision", 0))
    )
    return {
        "domain": DOMAIN,
        "version": __version__,
        "entry_id": entry.entry_id,
        "name": parsed.name if parsed else entry.title,
        "revision": revision,
        "site": {
            "latitude_deg": round(site.latitude_deg, 2) if site else None,
            "longitude_deg": round(site.longitude_deg, 2) if site else None,
            "elevation_m": float(parsed.elevation_m) if parsed else None,
            "timezone_name": site.timezone_name if site else None,
        },
        "window_ids": [window.window_id for window in parsed.engine_config.windows]
        if parsed
        else [],
        "runtime": {
            "confirmed": confirmed,
            "last_raw_unknown": runtime.last_raw_unknown if runtime else None,
            "restore_complete": runtime.restore_complete if runtime else None,
        },
        "thermal": {key: calibration.to_dict() for key, calibration in parsed.thermal.items()}
        if parsed
        else {},
    }
