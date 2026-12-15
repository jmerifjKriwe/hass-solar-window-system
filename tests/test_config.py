"""Pure tests for config.py: entry-data parsing, validation, round-trip."""

from __future__ import annotations

import copy
from datetime import timedelta

import pytest

from custom_components.solar_window_system.config import (
    ConfigError,
    ParsedConfig,
    entry_data,
    initial_entry_data,
    parse_entry_data,
)
from custom_components.solar_window_system.const import DEFAULT_ENTITY_IDS
from custom_components.solar_window_system.engine.model import SiteConfig
from custom_components.solar_window_system.engine.thermal import ThermalCalibration


def make_window_dict(window_id: str = "w1", **overrides) -> dict:
    window = {
        "window_id": window_id,
        "name": f"Window {window_id}",
        "geometry": {
            "window_id": window_id,
            "azimuth_deg": 180.0,
            "tilt_deg": 90.0,
            "width_m": 1.2,
            "height_m": 1.0,
            "frame_width_m": 0.125,
            "shade_depth_m": 0.0,
            "shade_offset_m": 0.0,
        },
        "schwelle_poa_an": 300.0,
        "schwelle_poa_diffus": 100.0,
        "schwelle_poa_c": 250.0,
        "temp_innen_a": 22.0,
        "temp_innen_b": 22.0,
        "temp_innen_c": 22.0,
        "temp_aussen_a": 15.0,
        "temp_aussen_b": 15.0,
        "temp_aussen_c": 15.0,
        "temp_prognose_c": 28.0,
        "schutzraum": False,
        "start_hour": None,
    }
    window.update(overrides)
    return window


def make_entry_data(**overrides) -> dict:
    data = {
        "name": "Solar Window System",
        "site": {
            "latitude_deg": 50.29123,
            "longitude_deg": 8.87123,
            "elevation_m": 123.0,
            "timezone_name": "Europe/Berlin",
        },
        "engine": {
            "preset_factor": 1.0,
            "sensitivity": 1.0,
            "children_factor": 0.8,
            "temp_offset": 0.0,
            "hysterese": 1.0,
            "preheat_margin": 1.0,
            "cooling_release_threshold": 350.0,
            "thermal_forecast_threshold": 28.0,
            "thermal_indoor_min": 21.5,
            "wind_min_kmh": 8.0,
            "gust_max_kmh": 45.0,
            "wind_temp_tol": 0.5,
            "scenario_b": True,
            "scenario_c": True,
            "thermal_protection": True,
            "wind_cooling": True,
            "eval_interval": 120,
            "debounce_shading_on": 180,
            "debounce_shading_off": 300,
            "debounce_close_window_on": 600,
            "debounce_close_window_off": 300,
            "debounce_ventilate_on": 300,
            "debounce_ventilate_off": 300,
            "debounce_wind_cooling_on": 300,
            "debounce_wind_cooling_off": 300,
            "wind_stable_delay": 600,
        },
        "windows": [make_window_dict()],
        "entity_ids": {
            "ghi": "sensor.weather_station_solar_radiation",
            "forecast_2h": ["sensor.temperature_forecast_next_hour", "in_2h"],
        },
        "indoor_entity_ids": {"w1": "sensor.indoor_w1"},
        "thermal": {
            "w1": {
                "h_w_per_k": 70.0,
                "c_kwh_per_k": 4.0,
                "rmse_c": 0.5,
                "valid": True,
                "n_samples": 40,
            }
        },
        "revision": 3,
    }
    data.update(overrides)
    return data


def test_config_error_is_value_error() -> None:
    assert issubclass(ConfigError, ValueError)


def test_parse_entry_data_full_shape() -> None:
    parsed = parse_entry_data(make_entry_data())
    assert isinstance(parsed, ParsedConfig)
    assert parsed.name == "Solar Window System"
    assert parsed.revision == 3
    site = parsed.engine_config.site
    assert site == SiteConfig(
        latitude_deg=50.29123, longitude_deg=8.87123, timezone_name="Europe/Berlin"
    )
    assert parsed.elevation_m == 123.0
    assert parsed.site is site

    window = parsed.engine_config.windows[0]
    assert window.window_id == "w1"
    assert window.geometry.azimuth_deg == 180.0
    assert window.geometry.width_m == 1.2
    assert window.schwelle_poa_an == 300.0
    assert window.start_hour == 9  # resolved from azimuth default by the dataclass

    assert parsed.engine_config.eval_interval == timedelta(seconds=120)
    assert parsed.engine_config.debounce_shading_on == timedelta(minutes=3)
    assert parsed.engine_config.debounce_close_window_on == timedelta(minutes=10)

    assert parsed.snapshot_config.entity_ids["ghi"] == "sensor.weather_station_solar_radiation"
    assert parsed.snapshot_config.entity_ids["forecast_2h"] == (
        "sensor.temperature_forecast_next_hour",
        "in_2h",
    )
    assert parsed.snapshot_config.indoor_entity_ids == {"w1": "sensor.indoor_w1"}
    assert parsed.snapshot_config.site == site

    thermal = parsed.thermal["w1"]
    assert isinstance(thermal, ThermalCalibration)
    assert thermal.h_w_per_k == 70.0
    assert thermal.valid is True


def test_entry_data_round_trip_is_stable() -> None:
    parsed = parse_entry_data(make_entry_data())
    data = entry_data(parsed.name, parsed)
    assert data["revision"] == 3
    assert data["engine"]["debounce_shading_on"] == 180
    assert data["engine"]["eval_interval"] == 120
    assert data["entity_ids"]["forecast_2h"] == ["sensor.temperature_forecast_next_hour", "in_2h"]
    assert data["thermal"]["w1"]["h_w_per_k"] == 70.0
    assert data["site"] == make_entry_data()["site"]

    reparsed = parse_entry_data(data)
    assert reparsed.engine_config == parsed.engine_config
    assert reparsed.snapshot_config.entity_ids == parsed.snapshot_config.entity_ids
    assert reparsed.snapshot_config.indoor_entity_ids == parsed.snapshot_config.indoor_entity_ids
    assert reparsed.thermal == parsed.thermal
    assert reparsed.revision == parsed.revision
    assert reparsed.name == parsed.name
    assert reparsed.elevation_m == parsed.elevation_m


def test_entry_data_without_revision_for_drafts() -> None:
    parsed = parse_entry_data(make_entry_data())
    draft = entry_data(parsed.name, parsed, include_revision=False)
    assert "revision" not in draft
    # A draft parses again (revision defaults to 0 without the key).
    assert parse_entry_data(draft).revision == 0


def test_parse_minimal_site_only_uses_defaults() -> None:
    parsed = parse_entry_data(
        {
            "site": {
                "latitude_deg": 50.0,
                "longitude_deg": 8.0,
                "elevation_m": 0,
                "timezone_name": "UTC",
            }
        }
    )
    assert parsed.name == "Solar Window System"
    assert parsed.revision == 0
    assert parsed.engine_config.windows == ()
    assert dict(parsed.snapshot_config.entity_ids) == dict(DEFAULT_ENTITY_IDS)
    assert parsed.snapshot_config.indoor_entity_ids == {}
    assert parsed.thermal == {}


def test_initial_entry_data_shape() -> None:
    data = initial_entry_data(
        "My System",
        latitude_deg=50.29,
        longitude_deg=8.87,
        elevation_m=100,
        timezone_name="Europe/Berlin",
    )
    assert data["name"] == "My System"
    assert data["revision"] == 0
    assert data["windows"] == []
    assert data["indoor_entity_ids"] == {}
    assert data["thermal"] == {}
    assert data["entity_ids"]["ghi"] == DEFAULT_ENTITY_IDS["ghi"]
    assert data["entity_ids"]["forecast_2h"] == list(DEFAULT_ENTITY_IDS["forecast_2h"])
    assert data["site"]["elevation_m"] == 100
    parsed = parse_entry_data(data)
    assert parsed.engine_config.windows == ()


def _mutated(mutator) -> dict:
    data = copy.deepcopy(make_entry_data())
    mutator(data)
    return data


@pytest.mark.parametrize(
    ("mutator", "match"),
    [
        (lambda d: d["windows"].append(make_window_dict("w1")), "duplicate window_id"),
        (lambda d: d["windows"][0].update(window_id=""), "window_id"),
        (lambda d: d["windows"][0].update(window_id="   "), "window_id"),
        (lambda d: d["windows"][0]["geometry"].update(width_m=0.2), "width_m"),
        (lambda d: d["windows"][0]["geometry"].update(height_m=0.25), "height_m"),
        (lambda d: d["windows"][0]["geometry"].update(frame_width_m=-1.0), "frame_width_m"),
        (lambda d: d["windows"][0].update(schwelle_poa_an=-1.0), "schwelle_poa_an"),
        (lambda d: d["windows"][0].update(temp_innen_a="warm"), "temp_innen_a"),
        (lambda d: d["windows"][0].update(unknown_key=1), "unknown_key"),
        (lambda d: d["windows"][0]["geometry"].update(shade_depth_m=-0.5), "shade_depth_m"),
        (lambda d: d["engine"].update(preset_factor=1.5), "preset_factor"),
        (lambda d: d["engine"].update(sensitivity=3.0), "sensitivity"),
        (lambda d: d["engine"].update(eval_interval=0), "eval_interval"),
        (lambda d: d["engine"].update(debounce_shading_on=-60), "debounce_shading_on"),
        (lambda d: d["engine"].update(scenario_b="yes"), "scenario_b"),
        (lambda d: d["engine"].update(unknown_engine_key=1), "unknown_engine_key"),
        (lambda d: d["site"].update(latitude_deg=91.0), "latitude_deg"),
        (lambda d: d["site"].update(longitude_deg=-181.0), "longitude_deg"),
        (lambda d: d["site"].update(elevation_m="high"), "elevation_m"),
        (lambda d: d["site"].update(timezone_name="Not/AZone"), "timezone_name"),
        (lambda d: d["site"].update(timezone_name=""), "timezone_name"),
        (lambda d: d.update(revision=-1), "revision"),
        (lambda d: d.update(revision=1.5), "revision"),
        (lambda d: d.update(revision=True), "revision"),
        (lambda d: d["entity_ids"].update(ghi=123), "entity_ids.ghi"),
        (lambda d: d["entity_ids"].update(ghi=["sensor.only_one"]), "entity_ids.ghi"),
        (lambda d: d["entity_ids"].update(ghi=["sensor.x", 123]), "entity_ids.ghi"),
        (lambda d: d["entity_ids"].update(ghi="nodothere"), "entity_ids.ghi"),
        (lambda d: d["entity_ids"].update(**{"": "sensor.x"}), "entity_ids"),
        (lambda d: d["indoor_entity_ids"].update(unknown_window="sensor.x"), "indoor_entity_ids"),
        (lambda d: d["indoor_entity_ids"].update(w1="nodot"), "indoor_entity_ids.w1"),
        (lambda d: d["thermal"].update(w1={"h_w_per_k": 70.0}), "thermal.w1"),
        (lambda d: d.update(windows="w1"), "windows"),
        (lambda d: d.update(engine=[]), "engine"),
        (lambda d: d.pop("site"), "site"),
    ],
)
def test_parse_entry_data_validation_errors(mutator, match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        parse_entry_data(_mutated(mutator))


def test_parse_entry_data_rejects_non_mapping() -> None:
    with pytest.raises(ConfigError, match="mapping"):
        parse_entry_data(["not", "a", "mapping"])  # type: ignore[arg-type]


def test_parse_timedelta_seconds_and_fractional() -> None:
    data = make_entry_data()
    data["engine"]["debounce_shading_on"] = 90.5
    parsed = parse_entry_data(data)
    assert parsed.engine_config.debounce_shading_on == timedelta(seconds=90.5)


def test_parse_entry_data_caps_windows_at_512() -> None:
    data = make_entry_data()
    data["windows"] = [make_window_dict(f"w{i}") for i in range(513)]
    with pytest.raises(ConfigError, match="windows.*512"):
        parse_entry_data(data)


def test_parse_entry_data_caps_entity_bindings() -> None:
    data = make_entry_data()
    data["entity_ids"] = {f"key_{i}": "sensor.x" for i in range(513)}
    with pytest.raises(ConfigError, match="entity_ids.*512"):
        parse_entry_data(data)
