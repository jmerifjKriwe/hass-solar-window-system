"""Sidebar panel registration: success-only guards, retry, entry mismatch.

Covers fix-round findings I1 for panel.py: guards are set only after
successful registration (static path and panel tracked separately),
a missing hass.http sets no static guard, and a panel registered for
a dead entry_id is removed/re-registered when a recreated singleton
entry sets up.
"""

from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")

from pytest_homeassistant.common import MockConfigEntry  # noqa: E402

from custom_components.solar_window_system.const import DOMAIN  # noqa: E402
from custom_components.solar_window_system.panel import (  # noqa: E402
    PANEL_URL_PATH,
    STATIC_URL_PATH,
    async_register_sidebar_panel,
)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    return enable_custom_integrations


def make_entry(entry_id: str) -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, entry_id=entry_id, data={})


def domain_data(hass) -> dict:
    return hass.data.setdefault(DOMAIN, {})


def panels_of(hass) -> dict:
    return hass.data.get("frontend_panels", {})


class FakeHttp:
    """Stand-in hass.http recording static-path registrations."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list = []

    async def async_register_static_paths(self, configs) -> None:
        self.calls.append(list(configs))
        if self.fail:
            raise RuntimeError("static boom")


async def test_http_absent_sets_no_static_guard_and_retry_registers(hass, monkeypatch) -> None:
    entry = make_entry("entry_a")
    await async_register_sidebar_panel(hass, entry)
    data = domain_data(hass)
    # Panel half registered; static half skipped without a guard.
    assert data.get("panel_registered") is True
    assert not data.get("panel_static_registered")
    assert panels_of(hass)[PANEL_URL_PATH].config["entry_id"] == "entry_a"

    fake_http = FakeHttp()
    monkeypatch.setattr(hass, "http", fake_http, raising=False)
    await async_register_sidebar_panel(hass, entry)
    assert data.get("panel_static_registered") is True
    assert len(fake_http.calls) == 1
    config = fake_http.calls[0][0]
    assert config.url_path == STATIC_URL_PATH
    assert config.cache_headers is False

    # Guarded now: a third setup does not re-register the static path.
    await async_register_sidebar_panel(hass, entry)
    assert len(fake_http.calls) == 1


async def test_static_failure_leaves_guard_unset_and_retry_succeeds(hass, monkeypatch) -> None:
    fake_http = FakeHttp(fail=True)
    monkeypatch.setattr(hass, "http", fake_http, raising=False)
    entry = make_entry("entry_a")
    await async_register_sidebar_panel(hass, entry)
    data = domain_data(hass)
    assert not data.get("panel_static_registered")
    # The panel half is independent and still registered.
    assert data.get("panel_registered") is True

    fake_http.fail = False
    await async_register_sidebar_panel(hass, entry)
    assert data.get("panel_static_registered") is True
    assert len(fake_http.calls) == 2


async def test_panel_failure_leaves_guard_unset_and_retry_succeeds(hass, monkeypatch) -> None:
    from homeassistant.components import panel_custom

    original = panel_custom.async_register_panel

    async def boom(*args, **kwargs):
        raise RuntimeError("panel boom")

    monkeypatch.setattr(panel_custom, "async_register_panel", boom)
    entry = make_entry("entry_a")
    await async_register_sidebar_panel(hass, entry)
    data = domain_data(hass)
    assert not data.get("panel_registered")
    assert PANEL_URL_PATH not in panels_of(hass)

    monkeypatch.setattr(panel_custom, "async_register_panel", original)
    await async_register_sidebar_panel(hass, entry)
    assert data.get("panel_registered") is True
    panel = panels_of(hass)[PANEL_URL_PATH]
    assert panel.config["entry_id"] == "entry_a"
    assert panel.require_admin is True


async def test_entry_mismatch_removes_and_reregisters_with_new_entry_id(hass, monkeypatch) -> None:
    fake_http = FakeHttp()
    monkeypatch.setattr(hass, "http", fake_http, raising=False)

    await async_register_sidebar_panel(hass, make_entry("entry_a"))
    assert panels_of(hass)[PANEL_URL_PATH].config["entry_id"] == "entry_a"
    assert len(fake_http.calls) == 1

    # Singleton deleted/recreated within one run: new entry_id replaces
    # the panel config; the static path registration is kept as-is.
    await async_register_sidebar_panel(hass, make_entry("entry_b"))
    panels = panels_of(hass)
    assert list(panels) == [PANEL_URL_PATH]
    assert panels[PANEL_URL_PATH].config["entry_id"] == "entry_b"
    assert domain_data(hass).get("panel_registered") is True
    assert len(fake_http.calls) == 1

    # Idempotent for the now-current entry.
    await async_register_sidebar_panel(hass, make_entry("entry_b"))
    assert panels_of(hass)[PANEL_URL_PATH].config["entry_id"] == "entry_b"
