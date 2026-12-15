"""Admin sidebar panel registration for the Solar Window System.

Verified against the installed Home Assistant 2026.12.2 sources in
.venv (the brief's assumptions checked, one corrected):

* ``panel_custom.async_register_panel`` is a coroutine with signature
  ``async_register_panel(hass, frontend_url_path, webcomponent_name,
  sidebar_title=None, sidebar_icon=None, js_url=None, module_url=None,
  embed_iframe=False, trust_external=False, config=None,
  require_admin=False, config_panel_domain=None, handle_safe_area=False)``.
  It copies ``config``, injects its ``_panel_custom`` block, and
  delegates to ``frontend.async_register_built_in_panel`` (a callback
  that stores a ``Panel`` in ``hass.data[DATA_PANELS]`` and fires
  EVENT_PANELS_UPDATED; it raises ValueError when the url_path is
  already owned). ``show_in_sidebar`` is not a parameter of
  ``async_register_panel``; the delegated call leaves the Panel
  default ``show_in_sidebar=True``, which is what we need. The panel
  config dict is handed to the webcomponent by the frontend as its
  ``config`` property.
* Static assets: ``hass.http.async_register_static_paths`` takes
  ``StaticPathConfig`` dataclasses from
  ``homeassistant.components.http`` with fields ``url_path``, ``path``
  and ``cache_headers`` (default True). The brief's
  ``should_cache=False`` does not exist in 2026.12.2; the correct
  cache-disabling mechanism is ``cache_headers=False``, which serves
  via plain ``web.StaticResource`` without cache headers. We use it
  together with the ``?v=<manifest version>`` module query.

Registration guards (``panel_static_registered`` and
``panel_registered`` in ``hass.data[DOMAIN]``) are tracked separately
and set ONLY after the corresponding registration succeeded, so a
missing ``hass.http``, a failing static registration or a failing
panel registration is retried on the next setup. If the already
registered panel carries a different entry_id (the singleton entry
was deleted and recreated within one run), the panel is removed via
``frontend.async_remove_panel`` and re-registered with the current
entry_id, keeping the already-registered static path. On entry
unload the panel intentionally stays registered (no unload hook runs
it down): it is a process-global singleton and static paths cannot
be cleanly unregistered; with no live entry the panel renders the
backend's ``entry_not_found`` result instead of crashing, and the
next setup of a recreated entry fixes the config via the mismatch
path above.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

PANEL_URL_PATH = "solar-window-system"
STATIC_URL_PATH = "/solar_window_system_panel"
WEB_COMPONENT_NAME = "solar-window-system-panel"


def _manifest_version() -> str:
    """Read the integration version from manifest.json next to this file."""
    try:
        manifest = json.loads((Path(__file__).parent / "manifest.json").read_text())
    except OSError, ValueError:
        _LOGGER.warning("Solar Window System manifest unreadable; panel assets unversioned")
        return "0"
    version = manifest.get("version")
    return str(version) if version else "0"


async def async_register_sidebar_panel(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Register static assets and the admin sidebar panel.

    Each half is guarded separately and its guard is set only after
    that registration succeeded, so failures retry on the next
    setup. A registered panel pointing at a different entry_id is
    removed and re-registered with the current entry.
    """
    domain_data: dict = hass.data.setdefault(DOMAIN, {})

    from homeassistant.components import frontend, panel_custom
    from homeassistant.components.http import StaticPathConfig

    frontend_dir = Path(__file__).parent / "frontend"

    if not domain_data.get("panel_static_registered"):
        http = getattr(hass, "http", None)
        if http is None:
            _LOGGER.warning(
                "Solar Window System: hass.http unavailable, static panel assets "
                "not registered (retry on next setup)"
            )
        else:
            try:
                await http.async_register_static_paths(
                    [
                        StaticPathConfig(
                            url_path=STATIC_URL_PATH,
                            path=str(frontend_dir),
                            cache_headers=False,
                        )
                    ]
                )
            except Exception:  # noqa: BLE001 - panel must not take setup down
                _LOGGER.exception(
                    "Solar Window System: static panel asset registration failed "
                    "(retry on next setup)"
                )
            else:
                domain_data["panel_static_registered"] = True

    panels = hass.data.get(frontend.DATA_PANELS, {})
    existing = panels.get(PANEL_URL_PATH) if isinstance(panels, dict) else None
    if existing is not None:
        existing_entry_id = (existing.config or {}).get("entry_id")
        if existing_entry_id == entry.entry_id:
            domain_data["panel_registered"] = True
            return
        frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
        domain_data.pop("panel_registered", None)
    elif domain_data.get("panel_registered"):
        domain_data.pop("panel_registered", None)

    try:
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name=WEB_COMPONENT_NAME,
            sidebar_title="Solar Window System",
            sidebar_icon="mdi:window-maximize",
            module_url=f"{STATIC_URL_PATH}/panel.js?v={_manifest_version()}",
            config={"entry_id": entry.entry_id},
            require_admin=True,
        )
    except Exception:  # noqa: BLE001 - guard stays unset so setup retries
        _LOGGER.exception("Solar Window System: sidebar panel registration failed")
        return
    domain_data["panel_registered"] = True
