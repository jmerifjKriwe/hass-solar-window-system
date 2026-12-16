"""Config-flow tests: singleton, hass.config defaults, created entry shape."""

from __future__ import annotations

import pytest

pytest.importorskip("homeassistant")

from homeassistant.config_entries import SOURCE_USER  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from pytest_homeassistant.common import MockConfigEntry  # noqa: E402

from custom_components.solar_window_system.config import initial_entry_data  # noqa: E402
from custom_components.solar_window_system.const import DEFAULT_ENTITY_IDS, DOMAIN  # noqa: E402


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    return enable_custom_integrations


async def _init_flow(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


async def test_flow_defaults_come_from_hass_config(hass) -> None:
    hass.config.latitude = 50.123456
    hass.config.longitude = 8.654321
    hass.config.elevation = 321
    await hass.config.async_set_time_zone("Europe/Berlin")

    result = await _init_flow(hass)
    assert result["type"] == FlowResultType.FORM

    result2 = await hass.config_entries.flow.async_configure(result["flow_id"], user_input={})
    assert result2["type"] == FlowResultType.CREATE_ENTRY
    entry = result2["result"]
    assert entry.title == "Solar Window System"
    assert entry.data["name"] == "Solar Window System"
    assert entry.data["site"]["latitude_deg"] == pytest.approx(50.123456)
    assert entry.data["site"]["longitude_deg"] == pytest.approx(8.654321)
    assert entry.data["site"]["elevation_m"] == pytest.approx(321)
    assert entry.data["site"]["timezone_name"] == "Europe/Berlin"
    assert entry.data["revision"] == 0
    assert entry.data["windows"] == []
    assert entry.data["indoor_entity_ids"] == {}
    assert entry.data["thermal"] == {}
    assert entry.data["entity_ids"]["forecast_2h"] == list(DEFAULT_ENTITY_IDS["forecast_2h"])
    await hass.async_block_till_done()


async def test_flow_explicit_input_creates_entry(hass) -> None:
    result = await _init_flow(hass)
    assert result["type"] == FlowResultType.FORM

    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={
            "name": "My Windows",
            "latitude_deg": 51.0,
            "longitude_deg": 9.0,
            "elevation_m": 55,
            "timezone_name": "UTC",
        },
    )
    assert result2["type"] == FlowResultType.CREATE_ENTRY
    entry = result2["result"]
    assert entry.data["name"] == "My Windows"
    assert entry.data["site"]["latitude_deg"] == pytest.approx(51.0)
    assert entry.data["site"]["timezone_name"] == "UTC"
    await hass.async_block_till_done()
    # The created entry loads through async_setup_entry (config_flow manager
    # schedules setup); by the time we finish it should be loaded or at
    # least present with the store written by setup.
    assert hass.data[DOMAIN][entry.entry_id]["runtime"].config_revision == 0


async def test_flow_singleton_aborts_when_entry_exists(hass) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        entry_id="existing_entry_1",
        title="Solar Window System",
        data=initial_entry_data(
            "Solar Window System",
            latitude_deg=50.0,
            longitude_deg=8.0,
            elevation_m=0,
            timezone_name="UTC",
        ),
    )
    entry.add_to_hass(hass)

    result = await _init_flow(hass)
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def test_translations_cover_config_flow_fields_without_key_refs() -> None:
    import json
    from pathlib import Path

    root = (
        Path(__file__).parent.parent / "custom_components" / "solar_window_system" / "translations"
    )
    for lang in ("en", "de"):
        raw = (root / f"{lang}.json").read_text(encoding="utf-8")
        assert "[%key:" not in raw
        data = json.loads(raw)
        fields = data["config"]["step"]["user"]["data"]
        assert set(fields) == {
            "name",
            "latitude_deg",
            "longitude_deg",
            "elevation_m",
            "timezone_name",
        }
        assert all(isinstance(v, str) and v for v in fields.values())
        assert data["config"]["error"]["invalid_config"]
        assert data["config"]["abort"]["already_configured"]
