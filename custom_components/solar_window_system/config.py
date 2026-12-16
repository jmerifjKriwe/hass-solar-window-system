"""Versioned entry-data shape: parsing, validation and serialization.

This module is the single mapping between the JSON-safe entry-data dict
stored on the config entry (and exchanged with the panel as a draft) and
the engine dataclasses. It is pure Python (no Home Assistant imports) so it
runs under a bare interpreter.

Entry-data shape (schema v1)::

    {
      "name": str,
      "site": {"latitude_deg": float, "longitude_deg": float,
               "elevation_m": float, "timezone_name": str},
      "engine": {SystemConfig fields; every timedelta as a number of
                 seconds (int when integral, otherwise float)},
      "windows": [WindowConfig dicts with a nested "geometry" dict],
      "entity_ids": {key: str | [entity_id, attribute | None]},
      "indoor_entity_ids": {window_id: entity_id},
      "thermal": {room_key: ThermalCalibration.to_dict()},
      "revision": int >= 0,
    }

Public helpers (the only supported mapping surface):

- parse_entry_data(data) -> ParsedConfig: validate and build dataclasses.
  A missing "revision" defaults to 0 so drafts (which omit it) parse the
  same way; a present revision must be an int >= 0.
- entry_data(name, parsed, *, revision=None, include_revision=True) -> dict:
  serialize a ParsedConfig back to entry-data shape. Drafts are stored with
  include_revision=False; applying a draft writes revision=current+1.
- initial_entry_data(name, *, latitude_deg, ...) -> dict: the config-flow
  starting point (empty windows, default entity bindings, revision 0).

All validation failures raise ConfigError (a ValueError) whose message
names the offending field path, e.g. "windows[0].geometry.width_m: ...".
Geometry/range validation itself is reused from the engine dataclasses.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, NoReturn
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .const import DEFAULT_ENTITY_IDS
from .engine.engine import SystemConfig, WindowConfig
from .engine.model import SiteConfig
from .engine.thermal import ThermalCalibration
from .engine.window import WindowGeometry
from .snapshot import SnapshotConfig

MAX_WINDOWS = 512
MAX_ENTITY_BINDINGS = 512

__all__ = [
    "MAX_ENTITY_BINDINGS",
    "MAX_WINDOWS",
    "ConfigError",
    "ParsedConfig",
    "entry_data",
    "initial_entry_data",
    "parse_entry_data",
]

DEFAULT_NAME = "Solar Window System"

_TOP_LEVEL_KEYS = frozenset(
    {"name", "site", "engine", "windows", "entity_ids", "indoor_entity_ids", "thermal", "revision"}
)
_SITE_KEYS = frozenset({"latitude_deg", "longitude_deg", "elevation_m", "timezone_name"})

_ENGINE_FLOAT_FIELDS = (
    "preset_factor",
    "sensitivity",
    "children_factor",
    "temp_offset",
    "hysterese",
    "preheat_margin",
    "cooling_release_threshold",
    "thermal_forecast_threshold",
    "thermal_indoor_min",
    "wind_min_kmh",
    "gust_max_kmh",
    "wind_temp_tol",
)
_ENGINE_BOOL_FIELDS = ("scenario_b", "scenario_c", "thermal_protection", "wind_cooling")
_ENGINE_TIMEDELTA_FIELDS = (
    "eval_interval",
    "debounce_shading_on",
    "debounce_shading_off",
    "debounce_close_window_on",
    "debounce_close_window_off",
    "debounce_ventilate_on",
    "debounce_ventilate_off",
    "debounce_wind_cooling_on",
    "debounce_wind_cooling_off",
    "wind_stable_delay",
)
_ENGINE_DEFAULTS: dict[str, Any] = {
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
    "eval_interval": timedelta(seconds=120),
    "debounce_shading_on": timedelta(minutes=3),
    "debounce_shading_off": timedelta(minutes=5),
    "debounce_close_window_on": timedelta(minutes=10),
    "debounce_close_window_off": timedelta(minutes=5),
    "debounce_ventilate_on": timedelta(minutes=5),
    "debounce_ventilate_off": timedelta(minutes=5),
    "debounce_wind_cooling_on": timedelta(minutes=5),
    "debounce_wind_cooling_off": timedelta(minutes=5),
    "wind_stable_delay": timedelta(minutes=10),
}

_WINDOW_KEYS = frozenset(
    {
        "window_id",
        "name",
        "geometry",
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
        "schutzraum",
        "start_hour",
    }
)
_WINDOW_THRESHOLD_FIELDS = ("schwelle_poa_an", "schwelle_poa_diffus", "schwelle_poa_c")
_WINDOW_TEMP_FIELDS = (
    "temp_innen_a",
    "temp_innen_b",
    "temp_innen_c",
    "temp_aussen_a",
    "temp_aussen_b",
    "temp_aussen_c",
    "temp_prognose_c",
)
_GEOMETRY_KEYS = frozenset(
    {
        "window_id",
        "azimuth_deg",
        "tilt_deg",
        "width_m",
        "height_m",
        "frame_width_m",
        "shade_depth_m",
        "shade_offset_m",
    }
)

_WINDOW_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class ConfigError(ValueError):
    """Entry/draft data failed validation; the message names the field."""


@dataclass(frozen=True, slots=True)
class ParsedConfig:
    """Validated entry data as engine/snapshot dataclasses plus metadata."""

    engine_config: SystemConfig
    snapshot_config: SnapshotConfig
    thermal: dict[str, ThermalCalibration]
    revision: int
    name: str
    elevation_m: float = 0.0

    @property
    def site(self) -> SiteConfig:
        return self.engine_config.site

    @property
    def window_ids(self) -> tuple[str, ...]:
        return tuple(window.window_id for window in self.engine_config.windows)


def _fail(field: str, message: str) -> NoReturn:
    raise ConfigError(f"{field}: {message}")


def _ensure_mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(field, f"must be a mapping, got {type(value).__name__}")
    return value


def _reject_unknown(mapping: Mapping[str, Any], allowed: frozenset[str], field: str) -> None:
    for key in mapping:
        if key not in allowed:
            _fail(field, f"unknown field {key!r}")


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(field, f"must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        _fail(field, f"must be finite, got {value!r}")
    return number


def _required_number(mapping: Mapping[str, Any], key: str, field: str) -> float:
    if key not in mapping:
        _fail(field, "is required")
    return _number(mapping[key], field)


def _bool_value(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        _fail(field, f"must be a boolean, got {value!r}")
    return value


def _timedelta_seconds(value: Any, field: str) -> timedelta:
    return timedelta(seconds=_number(value, field))


def _seconds(value: timedelta) -> int | float:
    seconds = value.total_seconds()
    return int(seconds) if seconds == int(seconds) else seconds


def _entity_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        _fail(field, f"must be an entity_id string, got {value!r}")
    if any(char.isspace() for char in value):
        _fail(field, f"must be an entity_id string without whitespace, got {value!r}")
    parts = value.split(".")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        _fail(field, f"must be an entity_id of the form domain.object_id, got {value!r}")
    return value


def _window_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _WINDOW_ID_RE.match(value):
        _fail(field, f"must be a non-empty window_id ([A-Za-z0-9_-]), got {value!r}")
    return value


def _parse_site(raw: Any) -> tuple[SiteConfig, float]:
    if raw is None:
        _fail("site", "is required")
    site = _ensure_mapping(raw, "site")
    _reject_unknown(site, _SITE_KEYS, "site")

    latitude = _required_number(site, "latitude_deg", "site.latitude_deg")
    if not -90.0 <= latitude <= 90.0:
        _fail("site.latitude_deg", f"must be in [-90, 90], got {latitude!r}")
    longitude = _required_number(site, "longitude_deg", "site.longitude_deg")
    if not -180.0 <= longitude <= 180.0:
        _fail("site.longitude_deg", f"must be in [-180, 180], got {longitude!r}")
    elevation = _number(site["elevation_m"], "site.elevation_m") if "elevation_m" in site else 0.0

    timezone_name = site.get("timezone_name", "UTC")
    if not isinstance(timezone_name, str) or not timezone_name.strip():
        _fail("site.timezone_name", f"must be a non-empty time zone name, got {timezone_name!r}")
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError, ValueError:
        _fail("site.timezone_name", f"unknown time zone {timezone_name!r}")

    return (
        SiteConfig(latitude_deg=latitude, longitude_deg=longitude, timezone_name=timezone_name),
        elevation,
    )


def _parse_engine(raw: Any, site: SiteConfig, windows: tuple[WindowConfig, ...]) -> SystemConfig:
    engine: Mapping[str, Any] = {}
    if raw is not None:
        engine = _ensure_mapping(raw, "engine")
        allowed = frozenset(_ENGINE_DEFAULTS)
        _reject_unknown(engine, allowed, "engine")

    kwargs: dict[str, Any] = {"site": site, "windows": windows}
    for name in _ENGINE_FLOAT_FIELDS:
        kwargs[name] = (
            _number(engine[name], f"engine.{name}") if name in engine else _ENGINE_DEFAULTS[name]
        )
    for name in _ENGINE_BOOL_FIELDS:
        kwargs[name] = (
            _bool_value(engine[name], f"engine.{name}")
            if name in engine
            else _ENGINE_DEFAULTS[name]
        )
    for name in _ENGINE_TIMEDELTA_FIELDS:
        kwargs[name] = (
            _timedelta_seconds(engine[name], f"engine.{name}")
            if name in engine
            else _ENGINE_DEFAULTS[name]
        )
    try:
        return SystemConfig(**kwargs)
    except ValueError as err:
        raise ConfigError(f"engine: {err}") from err


def _parse_geometry(raw: Any, window_id: str, field: str) -> WindowGeometry:
    if raw is None:
        _fail(f"{field}.geometry", "is required")
    geometry = _ensure_mapping(raw, f"{field}.geometry")
    _reject_unknown(geometry, _GEOMETRY_KEYS, f"{field}.geometry")
    if "window_id" in geometry and geometry["window_id"] != window_id:
        _fail(
            f"{field}.geometry.window_id",
            f"must match window_id {window_id!r}, got {geometry['window_id']!r}",
        )
    try:
        return WindowGeometry(
            window_id=window_id,
            azimuth_deg=_required_number(geometry, "azimuth_deg", f"{field}.geometry.azimuth_deg"),
            tilt_deg=_number(geometry["tilt_deg"], f"{field}.geometry.tilt_deg")
            if "tilt_deg" in geometry
            else 90.0,
            width_m=_required_number(geometry, "width_m", f"{field}.geometry.width_m"),
            height_m=_required_number(geometry, "height_m", f"{field}.geometry.height_m"),
            frame_width_m=_number(geometry["frame_width_m"], f"{field}.geometry.frame_width_m")
            if "frame_width_m" in geometry
            else 0.125,
            shade_depth_m=_number(geometry["shade_depth_m"], f"{field}.geometry.shade_depth_m")
            if "shade_depth_m" in geometry
            else 0.0,
            shade_offset_m=_number(geometry["shade_offset_m"], f"{field}.geometry.shade_offset_m")
            if "shade_offset_m" in geometry
            else 0.0,
        )
    except ValueError as err:
        if isinstance(err, ConfigError):
            raise
        raise ConfigError(f"{field}.geometry: {err}") from err


def _parse_window(raw: Any, index: int) -> WindowConfig:
    field = f"windows[{index}]"
    window = _ensure_mapping(raw, field)
    _reject_unknown(window, _WINDOW_KEYS, field)
    window_id = _window_id(window.get("window_id"), f"{field}.window_id")
    name = window.get("name")
    if not isinstance(name, str) or not name.strip():
        _fail(f"{field}.name", f"must be a non-empty string, got {name!r}")
    geometry = _parse_geometry(window.get("geometry"), window_id, field)

    numbers: dict[str, float] = {}
    for key in _WINDOW_THRESHOLD_FIELDS + _WINDOW_TEMP_FIELDS:
        numbers[key] = _required_number(window, key, f"{field}.{key}")

    schutzraum = (
        _bool_value(window["schutzraum"], f"{field}.schutzraum")
        if "schutzraum" in window
        else False
    )
    start_hour_raw = window.get("start_hour")
    if start_hour_raw is None:
        start_hour: int | None = None
    elif isinstance(start_hour_raw, bool) or not isinstance(start_hour_raw, int):
        _fail(f"{field}.start_hour", f"must be an integer in 0..23 or null, got {start_hour_raw!r}")
    else:
        start_hour = start_hour_raw

    try:
        return WindowConfig(
            window_id=window_id,
            name=name,
            geometry=geometry,
            schutzraum=schutzraum,
            start_hour=start_hour,
            **numbers,
        )
    except ValueError as err:
        raise ConfigError(f"{field}: {err}") from err


def _parse_windows(raw: Any) -> tuple[WindowConfig, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        _fail("windows", f"must be a list, got {type(raw).__name__}")
    if len(raw) > MAX_WINDOWS:
        _fail("windows", f"must contain at most {MAX_WINDOWS} windows, got {len(raw)}")
    windows: list[WindowConfig] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        window = _parse_window(item, index)
        if window.window_id in seen:
            _fail("windows", f"duplicate window_id {window.window_id!r}")
        seen.add(window.window_id)
        windows.append(window)
    return tuple(windows)


def _parse_entity_ids(raw: Any) -> dict[str, str | tuple[str, str | None]]:
    if raw is None:
        return dict(DEFAULT_ENTITY_IDS)
    entity_ids = _ensure_mapping(raw, "entity_ids")
    if len(entity_ids) > MAX_ENTITY_BINDINGS:
        _fail(
            "entity_ids",
            f"must contain at most {MAX_ENTITY_BINDINGS} bindings, got {len(entity_ids)}",
        )
    parsed: dict[str, str | tuple[str, str | None]] = {}
    for key, value in entity_ids.items():
        if not isinstance(key, str) or not key:
            _fail("entity_ids", f"keys must be non-empty strings, got {key!r}")
        field = f"entity_ids.{key}"
        if isinstance(value, str):
            parsed[key] = _entity_id(value, field)
        elif isinstance(value, (list, tuple)):
            if len(value) != 2:
                _fail(field, "must be an entity_id string or [entity_id, attribute|null]")
            entity = _entity_id(value[0], field)
            attribute = value[1]
            if attribute is not None and (not isinstance(attribute, str) or not attribute):
                _fail(field, f"attribute must be a non-empty string or null, got {attribute!r}")
            parsed[key] = (entity, attribute)
        else:
            _fail(field, "must be an entity_id string or [entity_id, attribute|null]")
    return parsed


def _parse_indoor_entity_ids(raw: Any, window_ids: frozenset[str]) -> dict[str, str]:
    if raw is None:
        return {}
    indoor = _ensure_mapping(raw, "indoor_entity_ids")
    if len(indoor) > MAX_ENTITY_BINDINGS:
        _fail(
            "indoor_entity_ids",
            f"must contain at most {MAX_ENTITY_BINDINGS} bindings, got {len(indoor)}",
        )
    parsed: dict[str, str] = {}
    for key, value in indoor.items():
        if not isinstance(key, str) or not key:
            _fail("indoor_entity_ids", f"keys must be non-empty window_ids, got {key!r}")
        if key not in window_ids:
            _fail("indoor_entity_ids", f"unknown window_id {key!r} (no such window in windows)")
        parsed[key] = _entity_id(value, f"indoor_entity_ids.{key}")
    return parsed


def _parse_thermal(raw: Any) -> dict[str, ThermalCalibration]:
    if raw is None:
        return {}
    thermal = _ensure_mapping(raw, "thermal")
    parsed: dict[str, ThermalCalibration] = {}
    for key, value in thermal.items():
        if not isinstance(key, str) or not key:
            _fail("thermal", f"keys must be non-empty strings, got {key!r}")
        try:
            parsed[key] = ThermalCalibration.from_dict(value)  # type: ignore[arg-type]
        except ValueError as err:
            raise ConfigError(f"thermal.{key}: {err}") from err
    return parsed


def _parse_revision(raw: Mapping[str, Any]) -> int:
    if "revision" not in raw:
        return 0
    revision = raw["revision"]
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        _fail("revision", f"must be an integer >= 0, got {revision!r}")
    return revision


def parse_entry_data(data: Mapping[str, Any]) -> ParsedConfig:
    """Validate entry/draft data and build the dataclasses (see module docstring)."""
    if not isinstance(data, Mapping):
        raise ConfigError(f"entry data: must be a mapping, got {type(data).__name__}")
    _reject_unknown(data, _TOP_LEVEL_KEYS, "entry data")

    name = data.get("name", DEFAULT_NAME)
    if not isinstance(name, str) or not name.strip():
        _fail("name", f"must be a non-empty string, got {name!r}")

    site, elevation_m = _parse_site(data.get("site"))
    windows = _parse_windows(data.get("windows"))
    engine_config = _parse_engine(data.get("engine"), site, windows)
    entity_ids = _parse_entity_ids(data.get("entity_ids"))
    indoor_entity_ids = _parse_indoor_entity_ids(
        data.get("indoor_entity_ids"), frozenset(w.window_id for w in windows)
    )
    snapshot_config = SnapshotConfig(
        entity_ids=entity_ids,
        indoor_entity_ids=indoor_entity_ids,
        site=site,
    )
    return ParsedConfig(
        engine_config=engine_config,
        snapshot_config=snapshot_config,
        thermal=_parse_thermal(data.get("thermal")),
        revision=_parse_revision(data),
        name=name.strip(),
        elevation_m=elevation_m,
    )


def _window_to_dict(window: WindowConfig) -> dict[str, Any]:
    geometry = window.geometry
    return {
        "window_id": window.window_id,
        "name": window.name,
        "geometry": {
            "window_id": geometry.window_id,
            "azimuth_deg": float(geometry.azimuth_deg),
            "tilt_deg": float(geometry.tilt_deg),
            "width_m": float(geometry.width_m),
            "height_m": float(geometry.height_m),
            "frame_width_m": float(geometry.frame_width_m),
            "shade_depth_m": float(geometry.shade_depth_m),
            "shade_offset_m": float(geometry.shade_offset_m),
        },
        "schwelle_poa_an": float(window.schwelle_poa_an),
        "schwelle_poa_diffus": float(window.schwelle_poa_diffus),
        "schwelle_poa_c": float(window.schwelle_poa_c),
        "temp_innen_a": float(window.temp_innen_a),
        "temp_innen_b": float(window.temp_innen_b),
        "temp_innen_c": float(window.temp_innen_c),
        "temp_aussen_a": float(window.temp_aussen_a),
        "temp_aussen_b": float(window.temp_aussen_b),
        "temp_aussen_c": float(window.temp_aussen_c),
        "temp_prognose_c": float(window.temp_prognose_c),
        "schutzraum": bool(window.schutzraum),
        "start_hour": window.start_hour,
    }


def entry_data(
    name: str,
    parsed: ParsedConfig,
    *,
    revision: int | None = None,
    include_revision: bool = True,
) -> dict[str, Any]:
    """Serialize a ParsedConfig to entry-data shape (see module docstring).

    ``revision`` overrides the written revision (used for CAS applies);
    ``include_revision=False`` produces the draft shape stored per user.
    """
    config = parsed.engine_config
    site = config.site
    engine: dict[str, Any] = {}
    for field_name in _ENGINE_FLOAT_FIELDS:
        engine[field_name] = float(getattr(config, field_name))
    for field_name in _ENGINE_BOOL_FIELDS:
        engine[field_name] = bool(getattr(config, field_name))
    for field_name in _ENGINE_TIMEDELTA_FIELDS:
        engine[field_name] = _seconds(getattr(config, field_name))

    entity_ids: dict[str, Any] = {}
    for key, value in parsed.snapshot_config.entity_ids.items():
        entity_ids[key] = list(value) if isinstance(value, tuple) else value

    data: dict[str, Any] = {
        "name": name,
        "site": {
            "latitude_deg": float(site.latitude_deg),
            "longitude_deg": float(site.longitude_deg),
            "elevation_m": float(parsed.elevation_m),
            "timezone_name": site.timezone_name,
        },
        "engine": engine,
        "windows": [_window_to_dict(window) for window in config.windows],
        "entity_ids": entity_ids,
        "indoor_entity_ids": dict(parsed.snapshot_config.indoor_entity_ids),
        "thermal": {key: calibration.to_dict() for key, calibration in parsed.thermal.items()},
    }
    if include_revision:
        data["revision"] = parsed.revision if revision is None else revision
    return data


def initial_entry_data(
    name: str,
    *,
    latitude_deg: float,
    longitude_deg: float,
    elevation_m: float = 0.0,
    timezone_name: str = "UTC",
) -> dict[str, Any]:
    """Build and validate the config-flow starting entry data (revision 0)."""
    site = SiteConfig(
        latitude_deg=float(latitude_deg),
        longitude_deg=float(longitude_deg),
        timezone_name=timezone_name,
    )
    parsed = ParsedConfig(
        engine_config=SystemConfig(site=site, windows=()),
        snapshot_config=SnapshotConfig(
            entity_ids=dict(DEFAULT_ENTITY_IDS),
            indoor_entity_ids={},
            site=site,
        ),
        thermal={},
        revision=0,
        name=name,
        elevation_m=float(elevation_m),
    )
    data = entry_data(name, parsed)
    parse_entry_data(data)  # validate site ranges / timezone before returning
    return data
