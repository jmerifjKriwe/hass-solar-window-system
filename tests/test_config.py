"""Pure tests for config.py: entry-data parsing, validation, round-trip."""

from __future__ import annotations

import copy
import json
from datetime import timedelta
from pathlib import Path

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
        "kinderschutz": False,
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
        latitude_deg=50.29123,
        longitude_deg=8.87123,
        timezone_name="Europe/Berlin",
        elevation_m=123.0,
    )
    assert site.elevation_m == 123.0
    assert parsed.snapshot_config.site.elevation_m == 123.0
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
    assert parsed.engine_config.site.elevation_m == 100.0
    assert parsed.snapshot_config.site.elevation_m == 100.0
    assert parsed.elevation_m == 100.0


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
        (lambda d: d["site"].update(elevation_m=-501.0), "site.elevation_m"),
        (lambda d: d["site"].update(elevation_m=9001.0), "site.elevation_m"),
        (lambda d: d["site"].update(elevation_m=float("nan")), "elevation_m"),
        (lambda d: d["site"].update(elevation_m=float("inf")), "elevation_m"),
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


def test_kinderschutz_serializes_new_key_and_accepts_schutzraum_alias() -> None:
    data = make_entry_data()
    window = data["windows"][0]
    window.pop("kinderschutz", None)
    window.pop("schutzraum", None)
    window["kinderschutz"] = True
    parsed = parse_entry_data(data)
    assert parsed.engine_config.windows[0].kinderschutz is True
    out = entry_data(parsed.name, parsed)
    assert out["windows"][0]["kinderschutz"] is True
    assert "schutzraum" not in out["windows"][0]

    legacy = make_entry_data()
    legacy_window = legacy["windows"][0]
    legacy_window.pop("kinderschutz", None)
    legacy_window.pop("schutzraum", None)
    legacy_window["schutzraum"] = True
    parsed_legacy = parse_entry_data(legacy)
    assert parsed_legacy.engine_config.windows[0].kinderschutz is True
    out_legacy = entry_data(parsed_legacy.name, parsed_legacy)
    assert out_legacy["windows"][0]["kinderschutz"] is True
    assert "schutzraum" not in out_legacy["windows"][0]


@pytest.mark.parametrize(
    ("new_value", "old_value", "expected"),
    [
        (False, True, False),
        (True, False, True),
        (True, True, True),
        (False, False, False),
    ],
)
def test_kinderschutz_takes_precedence_over_schutzraum_alias(
    new_value: bool, old_value: bool, expected: bool
) -> None:
    data = make_entry_data()
    window = data["windows"][0]
    window["kinderschutz"] = new_value
    window["schutzraum"] = old_value
    parsed = parse_entry_data(data)
    assert parsed.engine_config.windows[0].kinderschutz is expected
    out = entry_data(parsed.name, parsed)
    assert out["windows"][0]["kinderschutz"] is expected
    assert "schutzraum" not in out["windows"][0]


def test_schutzraum_alias_rejects_non_boolean() -> None:
    data = make_entry_data()
    window = data["windows"][0]
    window.pop("kinderschutz", None)
    window.pop("schutzraum", None)
    window["schutzraum"] = "yes"
    with pytest.raises(ConfigError, match="schutzraum"):
        parse_entry_data(data)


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


# --- Layered configuration: defaults -> rooms -> windows (Task A) -----------

LAYERED_FIELDS = (
    "schwelle_poa_an",
    "schwelle_poa_diffus",
    "schwelle_poa_c",
    "temp_innen_a",
    "temp_innen_b",
    "temp_innen_c",
    "temp_aussen_a",
    "temp_aussen_b",
    "temp_aussen_c",
    "temp_prognose_c",
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def make_layered_entry_data() -> dict:
    data = make_entry_data()
    data["defaults"] = {
        "schwelle_poa_an": 300.0,
        "schwelle_poa_diffus": 110.0,
        "temp_innen_a": 23.0,
        "temp_aussen_a": 14.0,
        "indoor_entity_id": "sensor.indoor_default",
    }
    data["rooms"] = [
        {
            "id": "wohnzimmer",
            "name": "Wohnzimmer",
            "indoor_entity_id": "sensor.indoor_room",
            "overrides": {
                "schwelle_poa_an": 320.0,
                "schwelle_poa_c": 260.0,
                "temp_innen_a": 24.0,
            },
        }
    ]
    window = data["windows"][0]
    window["room_id"] = "wohnzimmer"
    for key in ("schwelle_poa_an", "schwelle_poa_c", "temp_innen_a", "temp_aussen_a"):
        del window[key]
    data["indoor_entity_ids"] = {}
    return data


def test_backward_compat_current_flat_entry_parses_as_before() -> None:
    raw = json.loads((FIXTURES / "acceptance_windows.json").read_text(encoding="utf-8"))
    parsed = parse_entry_data(raw["entry_data"])
    assert parsed.defaults == {}
    assert parsed.rooms == ()
    assert parsed.indoor_entity_ids == {}
    for window_id in parsed.window_ids:
        assert parsed.origins[window_id] == dict.fromkeys(LAYERED_FIELDS, "window")
        assert parsed.effective_indoor[window_id] is None
        assert parsed.indoor_origins[window_id] is None
    assert parsed.snapshot_config.indoor_entity_ids == {}

    reparsed = parse_entry_data(entry_data(parsed.name, parsed))
    assert reparsed.engine_config == parsed.engine_config
    assert reparsed.snapshot_config.indoor_entity_ids == {}
    assert reparsed.origins == parsed.origins
    assert reparsed.effective_indoor == parsed.effective_indoor


def test_backward_compat_flat_entry_origins_and_indoor() -> None:
    parsed = parse_entry_data(make_entry_data())
    assert parsed.defaults == {}
    assert parsed.rooms == ()
    assert parsed.origins["w1"] == dict.fromkeys(LAYERED_FIELDS, "window")
    assert parsed.indoor_entity_ids == {"w1": "sensor.indoor_w1"}
    assert parsed.effective_indoor == {"w1": "sensor.indoor_w1"}
    assert parsed.indoor_origins == {"w1": "window"}
    assert parsed.snapshot_config.indoor_entity_ids == {"w1": "sensor.indoor_w1"}


def test_layered_precedence_window_room_default_and_origins() -> None:
    parsed = parse_entry_data(make_layered_entry_data())
    window = parsed.engine_config.windows[0]
    # room override wins over defaults
    assert window.schwelle_poa_an == 320.0
    assert window.schwelle_poa_c == 260.0
    assert window.temp_innen_a == 24.0
    # defaults fill a field absent from both window and room
    assert window.temp_aussen_a == 14.0
    # window field wins over defaults (diffus is explicit 100 in the window)
    assert window.schwelle_poa_diffus == 100.0

    origins = parsed.origins["w1"]
    assert origins["schwelle_poa_an"] == "room"
    assert origins["schwelle_poa_c"] == "room"
    assert origins["temp_innen_a"] == "room"
    assert origins["temp_aussen_a"] == "default"
    assert origins["schwelle_poa_diffus"] == "window"
    assert set(origins) == set(LAYERED_FIELDS)

    assert parsed.effective_indoor == {"w1": "sensor.indoor_room"}
    assert parsed.indoor_origins == {"w1": "room"}
    assert parsed.snapshot_config.indoor_entity_ids == {"w1": "sensor.indoor_room"}
    assert parsed.defaults["schwelle_poa_an"] == 300.0
    assert parsed.rooms[0].id == "wohnzimmer"
    assert parsed.rooms[0].overrides["schwelle_poa_an"] == 320.0


def test_window_override_wins_over_room_override_for_same_field() -> None:
    data = make_layered_entry_data()
    data["windows"][0]["schwelle_poa_an"] = 340.0
    parsed = parse_entry_data(data)
    # The window field beats the room override for the same layered field;
    # untouched fields still resolve from the room.
    assert parsed.engine_config.windows[0].schwelle_poa_an == 340.0
    assert parsed.origins["w1"]["schwelle_poa_an"] == "window"
    assert parsed.origins["w1"]["temp_innen_a"] == "room"
    reparsed = parse_entry_data(entry_data(parsed.name, parsed))
    assert reparsed.engine_config.windows[0].schwelle_poa_an == 340.0
    assert reparsed.origins == parsed.origins


def test_layered_round_trip_preserves_raw_form_and_origins() -> None:
    parsed = parse_entry_data(make_layered_entry_data())
    out = entry_data(parsed.name, parsed)
    window = out["windows"][0]
    assert window["room_id"] == "wohnzimmer"
    assert "schwelle_poa_an" not in window
    assert "schwelle_poa_c" not in window
    assert "temp_innen_a" not in window
    assert "temp_aussen_a" not in window
    assert out["defaults"]["schwelle_poa_an"] == 300.0
    assert out["rooms"][0]["overrides"]["schwelle_poa_an"] == 320.0
    assert out["indoor_entity_ids"] == {}

    reparsed = parse_entry_data(out)
    assert reparsed.engine_config == parsed.engine_config
    assert reparsed.snapshot_config.indoor_entity_ids == parsed.snapshot_config.indoor_entity_ids
    assert reparsed.defaults == parsed.defaults
    assert reparsed.rooms == parsed.rooms
    assert reparsed.indoor_entity_ids == parsed.indoor_entity_ids
    assert reparsed.origins == parsed.origins
    assert reparsed.effective_indoor == parsed.effective_indoor
    assert reparsed.indoor_origins == parsed.indoor_origins


def test_indoor_precedence_window_room_default() -> None:
    data = make_entry_data()
    data["windows"] = [
        make_window_dict("w_window", room_id="r1"),
        make_window_dict("w_room", room_id="r2"),
        make_window_dict("w_default"),
    ]
    data["rooms"] = [
        {"id": "r1", "name": "Room 1", "indoor_entity_id": "sensor.indoor_r1"},
        {"id": "r2", "name": "Room 2", "indoor_entity_id": "sensor.indoor_r2"},
    ]
    data["defaults"] = {"indoor_entity_id": "sensor.indoor_default"}
    data["indoor_entity_ids"] = {"w_window": "sensor.indoor_window"}
    parsed = parse_entry_data(data)
    assert parsed.effective_indoor == {
        "w_window": "sensor.indoor_window",
        "w_room": "sensor.indoor_r2",
        "w_default": "sensor.indoor_default",
    }
    assert parsed.indoor_origins == {
        "w_window": "window",
        "w_room": "room",
        "w_default": "default",
    }
    assert parsed.snapshot_config.indoor_entity_ids == dict(parsed.effective_indoor)


def test_indoor_missing_everywhere_leaves_no_entry() -> None:
    data = make_entry_data()
    data["windows"] = [
        make_window_dict("w_room", room_id="r1"),
        make_window_dict("w_none"),
    ]
    data["rooms"] = [
        {"id": "r1", "name": "Room 1", "indoor_entity_id": None},
    ]
    data["defaults"] = {"schwelle_poa_an": 300.0}
    data["indoor_entity_ids"] = {}
    parsed = parse_entry_data(data)
    assert parsed.effective_indoor == {"w_room": None, "w_none": None}
    assert parsed.indoor_origins == {"w_room": None, "w_none": None}
    assert parsed.snapshot_config.indoor_entity_ids == {}


def test_defaults_indoor_null_is_treated_as_absent() -> None:
    data = make_entry_data()
    data["defaults"] = {"indoor_entity_id": None}
    data["indoor_entity_ids"] = {}
    parsed = parse_entry_data(data)
    assert parsed.defaults == {}
    assert parsed.effective_indoor == {"w1": None}
    assert parsed.indoor_origins == {"w1": None}
    # Same null semantics as a room, which already accepted null.
    assert "defaults" not in entry_data(parsed.name, parsed)


def test_missing_layered_field_everywhere_names_field_and_window() -> None:
    data = make_entry_data()
    del data["windows"][0]["temp_innen_b"]
    with pytest.raises(ConfigError) as exc:
        parse_entry_data(data)
    message = str(exc.value)
    assert "temp_innen_b" in message
    assert "w1" in message


def test_window_unknown_room_id_rejected() -> None:
    data = make_entry_data()
    data["windows"][0]["room_id"] = "missing_room"
    with pytest.raises(ConfigError, match="room_id"):
        parse_entry_data(data)
    with pytest.raises(ConfigError, match="missing_room"):
        parse_entry_data(data)


def test_room_ids_unique_valid_and_capped() -> None:
    data = make_entry_data()
    data["rooms"] = [
        {"id": "r1", "name": "Room 1"},
        {"id": "r1", "name": "Room 1 again"},
    ]
    with pytest.raises(ConfigError, match="duplicate room id"):
        parse_entry_data(data)
    with pytest.raises(ConfigError, match=r"rooms\[1\]\.id"):
        parse_entry_data(data)

    for bad_id in ("", " ", "-bad", "has space", "a/b"):
        data = make_entry_data()
        data["rooms"] = [{"id": bad_id, "name": "Room"}]
        with pytest.raises(ConfigError, match="rooms\\[0\\]\\.id"):
            parse_entry_data(data)

    data = make_entry_data()
    data["rooms"] = [{"id": f"r{i}", "name": f"Room {i}"} for i in range(65)]
    with pytest.raises(ConfigError, match="rooms.*64"):
        parse_entry_data(data)


@pytest.mark.parametrize(
    ("mutator", "match"),
    [
        (lambda d: d.update(defaults=[]), "defaults"),
        (lambda d: d.update(defaults={"unknown_field": 1}), "unknown_field"),
        (lambda d: d.update(defaults={"kinderschutz": True}), "kinderschutz"),
        (lambda d: d.update(defaults={"schutzraum": True}), "schutzraum"),
        (lambda d: d.update(defaults={"start_hour": 8}), "start_hour"),
        (
            lambda d: d.update(defaults={"schwelle_poa_an": -1.0}),
            "defaults\\.schwelle_poa_an",
        ),
        (
            lambda d: d.update(defaults={"temp_innen_a": "warm"}),
            "defaults\\.temp_innen_a",
        ),
        (
            lambda d: d.update(defaults={"indoor_entity_id": "nodot"}),
            "defaults\\.indoor_entity_id",
        ),
        (lambda d: d.update(rooms="r1"), "rooms"),
        (lambda d: d.update(rooms=["r1"]), "rooms\\[0\\]"),
        (
            lambda d: d.update(rooms=[{"id": "r1", "name": ""}]),
            "rooms\\[0\\]\\.name",
        ),
        (
            lambda d: d.update(rooms=[{"id": "r1", "name": "Room", "extra": 1}]),
            "rooms\\[0\\]",
        ),
        (
            lambda d: d.update(rooms=[{"id": "r1", "name": "Room", "overrides": {"bogus": 1}}]),
            "bogus",
        ),
        (
            lambda d: d.update(
                rooms=[
                    {
                        "id": "r1",
                        "name": "Room",
                        "overrides": {"schwelle_poa_an": -1.0},
                    }
                ]
            ),
            "rooms\\[0\\]\\.overrides\\.schwelle_poa_an",
        ),
        (
            lambda d: d.update(rooms=[{"id": "r1", "name": "Room", "indoor_entity_id": "nodot"}]),
            "rooms\\[0\\]\\.indoor_entity_id",
        ),
    ],
)
def test_defaults_and_room_validation_errors(mutator, match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        parse_entry_data(_mutated(mutator))


def test_window_minimal_uses_defaults_name_fallback_and_window_only_fields() -> None:
    data = make_entry_data()
    data["defaults"] = {
        "schwelle_poa_an": 310.0,
        "schwelle_poa_diffus": 120.0,
        "schwelle_poa_c": 255.0,
        "temp_innen_a": 21.0,
        "temp_innen_b": 22.0,
        "temp_innen_c": 23.0,
        "temp_aussen_a": 11.0,
        "temp_aussen_b": 12.0,
        "temp_aussen_c": 13.0,
        "temp_prognose_c": 27.0,
    }
    geometry = data["windows"][0]["geometry"]
    data["windows"] = [{"window_id": "w1", "geometry": geometry}]
    data.pop("indoor_entity_ids", None)
    parsed = parse_entry_data(data)
    window = parsed.engine_config.windows[0]
    assert window.name == "w1"
    assert window.schwelle_poa_an == 310.0
    assert window.temp_prognose_c == 27.0
    # kinderschutz/start_hour stay window-only with their existing optional defaults
    assert window.kinderschutz is False
    assert window.start_hour == 9
    assert parsed.origins["w1"] == dict.fromkeys(LAYERED_FIELDS, "default")
    assert parsed.effective_indoor == {"w1": None}
    assert parsed.snapshot_config.indoor_entity_ids == {}


def test_parsed_layer_maps_are_bounded_at_window_and_room_caps() -> None:
    from custom_components.solar_window_system.config import MAX_ROOMS, MAX_WINDOWS

    data = make_entry_data()
    data["rooms"] = [{"id": f"r{i}", "name": f"Room {i}"} for i in range(MAX_ROOMS)]
    data["windows"] = [
        make_window_dict(f"w{i}", room_id=f"r{i % MAX_ROOMS}") for i in range(MAX_WINDOWS)
    ]
    data["indoor_entity_ids"] = {}
    parsed = parse_entry_data(data)
    # get_config returns exactly these maps: one origins row per window with
    # one entry per layered field, bounded by the parser caps.
    assert len(parsed.origins) == MAX_WINDOWS
    assert all(len(origins) == len(LAYERED_FIELDS) for origins in parsed.origins.values())
    assert len(parsed.effective_indoor) == MAX_WINDOWS
    assert len(parsed.indoor_origins) == MAX_WINDOWS
    assert len(parsed.rooms) == MAX_ROOMS


def test_engine_defaults_follow_system_config_field_defaults() -> None:
    from dataclasses import fields

    from custom_components.solar_window_system.engine.engine import SystemConfig

    parsed = parse_entry_data(
        {"name": "Defaults", "site": {"latitude_deg": 50.0, "longitude_deg": 8.0}}
    )
    expected = {
        spec.name: spec.default
        for spec in fields(SystemConfig)
        if spec.name not in ("site", "windows")
    }
    assert expected  # guard: the dataclass actually exposes engine defaults
    for name, value in expected.items():
        assert getattr(parsed.engine_config, name) == value, name
