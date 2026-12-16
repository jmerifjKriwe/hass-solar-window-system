"""Solar Window System integration setup.

async_setup_entry parses the versioned entry data, builds the runtime and
coordinator, stores the hass.data contract consumed by the platforms, the
WebSocket API and diagnostics, forwards the platforms, and performs the
coordinator first refresh (after entities had a chance to restore).
Applying a panel draft normally replaces the live config without reload;
an update listener reloads only when the entry revision moved past the
runtime revision through an external edit (our own applies persist first
and then swap live synchronously with no await in between, so by the
time the listener runs the revisions are equal and our write is ignored;
a failed live swap leaves the entry ahead and this listener converges it).

Home Assistant imports are deferred into the setup functions (and
PLATFORMS uses plain strings, which HA accepts) so importing the package
- and with it the pure engine/config modules - also works under a bare
interpreter without Home Assistant installed, as the engine test suites
require.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from .config import ConfigError, parse_entry_data
from .const import DOMAIN
from .runtime import DecisionRuntime

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["binary_sensor", "sensor"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one Solar Window System entry."""
    from .coordinator import SolarCoordinator
    from .panel import async_register_sidebar_panel
    from .websocket_api import async_register_websocket_api

    try:
        parsed = parse_entry_data(dict(entry.data))
    except ConfigError:
        _LOGGER.exception("Solar Window System entry %s has invalid data", entry.entry_id)
        raise

    runtime = DecisionRuntime(parsed.engine_config, revision=parsed.revision)
    coordinator = SolarCoordinator(
        hass,
        parsed.engine_config,
        parsed.snapshot_config,
        runtime=runtime,
        update_interval=parsed.engine_config.eval_interval,
        config_entry=entry,
    )
    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data[entry.entry_id] = {
        "runtime": runtime,
        "coordinator": coordinator,
        "config": parsed.engine_config,
        "snapshot_config": parsed.snapshot_config,
        "parsed": parsed,
        "drafts": {},
        "simulation_jobs": {},
    }
    async_register_websocket_api(hass)
    await async_register_sidebar_panel(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await hass.async_block_till_done()
    await coordinator.async_config_entry_first_refresh()
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload only for external edits (entry revision ahead of the runtime).

    HA starts listener tasks eagerly inside async_update_entry, i.e. while
    an apply handler is still between persisting the entry and swapping the
    live config. Instead of yielding a fixed number of loop turns, the
    listener waits on the writer's completion event (published in the entry
    store before persisting): once it is set, either the live swap ran (own
    write: revisions equal, ignore) or it failed (entry ahead: reload to
    converge). An external edit has no event and is checked immediately.
    """
    store = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if store is None:
        return
    own_write_event = store.get("own_write_event")
    if isinstance(own_write_event, asyncio.Event) and not own_write_event.is_set():
        await own_write_event.wait()
    runtime: DecisionRuntime = store["runtime"]
    new_revision = entry.data.get("revision", 0)
    if isinstance(new_revision, bool) or not isinstance(new_revision, int):
        new_revision = runtime.config_revision + 1
    if new_revision > runtime.config_revision:
        await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload platforms and drop the hass.data contract for this entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok
