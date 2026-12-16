"""Versioned entry-data shape: parsing, validation and serialization.

This module is the single mapping between the JSON-safe entry-data dict
stored on the config entry (and exchanged with the panel as a draft) and
the engine dataclasses. It is pure Python (no Home Assistant imports) so it
runs under a bare interpreter.

Entry-data shape (schema v1, extending the flat format with layers)::

    {
      "name": str,
      "site": {"latitude_deg": float, "longitude_deg": float,
               "elevation_m": float, "timezone_name": str},
      "engine": {SystemConfig fields; every timedelta as a number of
                 seconds (int when integral, otherwise float)},
      "defaults": {layered field: value, "indoor_entity_id": entity_id},
      "rooms": [{"id": slug, "name": str,
                 "indoor_entity_id": entity_id | null,
                 "overrides": {layered field: value}}],
      "windows": [WindowConfig dicts with a nested "geometry" dict and
                  optional "room_id"; layered fields may be omitted],
      "entity_ids": {key: str | [entity_id, attribute | None]},
      "indoor_entity_ids": {window_id: entity_id},
      "thermal": {room_key: ThermalCalibration.to_dict()},
      "revision": int >= 0,
    }

Layered configuration (precedence window > room > defaults):

- Layered fields are the ten per-window numeric rule values:
  schwelle_poa_an/diffus/c and temp_innen_a/b/c, temp_aussen_a/b/c,
  temp_prognose_c. A window may omit any of them; the effective value is
  the window field when present, else the window's room override (when
  room_id is set), else the top-level default. Missing everywhere is a
  ConfigError naming the field and the window.
- kinderschutz and start_hour stay window-only (not accepted in defaults
  or room overrides): they are optional at the window with the existing
  engine defaults (False, and start_hour derived from the window's
  azimuth), and keeping them unlayered preserves flat-format entries
  that omit them. The legacy JSON key "schutzraum" is accepted as a parse
  alias only when "kinderschutz" is absent (kinderschutz wins when both
  are present); serialization always writes "kinderschutz". window_id,
  name and geometry are window-level too; name falls back to window_id
  when omitted.
- defaults and room overrides accept only those ten layered fields;
  defaults additionally accepts indoor_entity_id. Each layered value is
  validated with WindowConfig's own range/finiteness checks, wrapped
  with the field path.
- Rooms have unique slug ids (same rules as window ids), a non-empty
  name, and an optional indoor_entity_id (validated like other entity
  bindings).
- Effective indoor entity per window: indoor_entity_ids[window_id]
  (window override) else room.indoor_entity_id else
  defaults.indoor_entity_id; none anywhere yields no entry for the
  window (SnapshotConfig.indoor_entity_ids omits it, preserving the
  existing UNKNOWN behavior). The raw window-level indoor map is kept
  separately so round-trips do not turn inherited bindings into window
  overrides.
- ParsedConfig keeps the raw layered form (defaults, rooms, explicit
  window fields, window room_ids, raw indoor_entity_ids) and derives
  origins[window_id][field] = "window" | "room" | "default" plus
  effective_indoor[window_id] and indoor_origins[window_id]
  ("window" | "room" | "default" | None). Origins are derived output,
  never persisted: entry_data writes the raw layered form back so
  parse -> entry_data -> parse is stable. A flat entry (no defaults or
  rooms, every window field present) parses exactly as before and
  yields all-"window" origins.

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
from dataclasses import dataclass, field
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
MAX_ROOMS = 64

__all__ = [
    "MAX_ENTITY_BINDINGS",
    "MAX_ROOMS",
    "MAX_WINDOWS",
    "ConfigError",
    "ParsedConfig",
    "RoomConfig",
    "entry_data",
    "initial_entry_data",
    "parse_entry_data",
]

DEFAULT_NAME = "Solar Window System"

_TOP_LEVEL_KEYS = frozenset(
    {
        "name",
        "site",
        "engine",
        "defaults",
        "rooms",
        "windows",
        "entity_ids",
        "indoor_entity_ids",
        "thermal",
        "revision",
    }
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
        "room_id",
        "kinderschutz",
        # Legacy parse alias for kinderschutz; never serialized.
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
# Layered rule fields (window > room > defaults). kinderschutz/start_hour are
# deliberately window-only; see the module docstring.
_LAYERED_WINDOW_FIELDS = _WINDOW_THRESHOLD_FIELDS + _WINDOW_TEMP_FIELDS
_ROOM_KEYS = frozenset({"id", "name", "indoor_entity_id", "overrides"})
_DEFAULT_KEYS = frozenset(_LAYERED_WINDOW_FIELDS) | {"indoor_entity_id"}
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
class RoomConfig:
    """Validated room layer: identity, indoor binding and layered overrides."""

    id: str
    name: str
    indoor_entity_id: str | None = None
    overrides: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "indoor_entity_id": self.indoor_entity_id,
            "overrides": dict(self.overrides),
        }


@dataclass(frozen=True, slots=True)
class ParsedConfig:
    """Validated entry data as engine/snapshot dataclasses plus metadata.

    The engine/snapshot dataclasses carry effective (resolved) values. The
    remaining fields preserve the raw layered form for round-tripping and
    expose derived origins/effective indoor bindings for the panel.
    """

    engine_config: SystemConfig
    snapshot_config: SnapshotConfig
    thermal: dict[str, ThermalCalibration]
    revision: int
    name: str
    elevation_m: float = 0.0
    defaults: dict[str, Any] = field(default_factory=dict)
    rooms: tuple[RoomConfig, ...] = ()
    indoor_entity_ids: dict[str, str] | None = None
    window_fields: dict[str, dict[str, float]] | None = None
    window_room_ids: dict[str, str | None] = field(default_factory=dict)
    origins: dict[str, dict[str, str]] = field(default_factory=dict)
    effective_indoor: dict[str, str | None] = field(default_factory=dict)
    indoor_origins: dict[str, str | None] = field(default_factory=dict)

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


def _room_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _WINDOW_ID_RE.match(value):
        _fail(field, f"must be a non-empty room id ([A-Za-z0-9_-]), got {value!r}")
    return value


_LAYERED_VALIDATION_GEOMETRY = WindowGeometry(
    window_id="layered",
    azimuth_deg=180.0,
    tilt_deg=90.0,
    width_m=1.0,
    height_m=1.0,
)
_LAYERED_VALIDATION_BASELINE: dict[str, float] = dict.fromkeys(_LAYERED_WINDOW_FIELDS, 1.0)


def _layered_value(key: str, raw: Any, field: str) -> float:
    """Validate one layered value using WindowConfig's own range checks."""
    value = _number(raw, field)
    candidate: dict[str, Any] = {
        "window_id": "layered",
        "name": "layered",
        "geometry": _LAYERED_VALIDATION_GEOMETRY,
        "kinderschutz": False,
        "start_hour": 9,
    }
    candidate.update(_LAYERED_VALIDATION_BASELINE)
    candidate[key] = value
    try:
        WindowConfig(**candidate)
    except ValueError as err:
        _fail(field, str(err))
    return value


def _build_site(
    *, latitude_deg: float, longitude_deg: float, timezone_name: str, elevation_m: float
) -> SiteConfig:
    try:
        return SiteConfig(
            latitude_deg=latitude_deg,
            longitude_deg=longitude_deg,
            timezone_name=timezone_name,
            elevation_m=elevation_m,
        )
    except ValueError as err:
        _fail("site.elevation_m", str(err))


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
        _build_site(
            latitude_deg=latitude,
            longitude_deg=longitude,
            timezone_name=timezone_name,
            elevation_m=elevation,
        ),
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


def _parse_defaults(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    defaults = _ensure_mapping(raw, "defaults")
    _reject_unknown(defaults, _DEFAULT_KEYS, "defaults")
    parsed: dict[str, Any] = {}
    for key, value in defaults.items():
        if key == "indoor_entity_id":
            parsed[key] = _entity_id(value, "defaults.indoor_entity_id")
        else:
            parsed[key] = _layered_value(key, value, f"defaults.{key}")
    return parsed


def _parse_rooms(raw: Any) -> tuple[RoomConfig, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        _fail("rooms", f"must be a list, got {type(raw).__name__}")
    if len(raw) > MAX_ROOMS:
        _fail("rooms", f"must contain at most {MAX_ROOMS} rooms, got {len(raw)}")
    rooms: list[RoomConfig] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        field = f"rooms[{index}]"
        room = _ensure_mapping(item, field)
        _reject_unknown(room, _ROOM_KEYS, field)
        if "id" not in room:
            _fail(f"{field}.id", "is required")
        room_id = _room_id(room["id"], f"{field}.id")
        if room_id in seen:
            _fail("rooms", f"duplicate room id {room_id!r}")
        seen.add(room_id)
        name = room.get("name")
        if not isinstance(name, str) or not name.strip():
            _fail(f"{field}.name", f"must be a non-empty string, got {name!r}")
        indoor_raw = room.get("indoor_entity_id")
        indoor = (
            _entity_id(indoor_raw, f"{field}.indoor_entity_id") if indoor_raw is not None else None
        )
        overrides_raw = room.get("overrides")
        overrides: dict[str, float] = {}
        if overrides_raw is not None:
            overrides_map = _ensure_mapping(overrides_raw, f"{field}.overrides")
            _reject_unknown(overrides_map, frozenset(_LAYERED_WINDOW_FIELDS), f"{field}.overrides")
            for key, value in overrides_map.items():
                overrides[key] = _layered_value(key, value, f"{field}.overrides.{key}")
        rooms.append(
            RoomConfig(
                id=room_id,
                name=name.strip(),
                indoor_entity_id=indoor,
                overrides=overrides,
            )
        )
    return tuple(rooms)


def _parse_window(
    raw: Any,
    index: int,
    defaults: Mapping[str, Any],
    rooms_by_id: Mapping[str, RoomConfig],
) -> tuple[WindowConfig, dict[str, float], dict[str, str], str | None]:
    field = f"windows[{index}]"
    window = _ensure_mapping(raw, field)
    _reject_unknown(window, _WINDOW_KEYS, field)
    window_id = _window_id(window.get("window_id"), f"{field}.window_id")

    room_id_raw = window.get("room_id")
    if room_id_raw is None:
        room_id: str | None = None
    elif not isinstance(room_id_raw, str) or not room_id_raw:
        _fail(
            f"{field}.room_id",
            f"must be a non-empty room id string or null, got {room_id_raw!r}",
        )
    elif room_id_raw not in rooms_by_id:
        _fail(
            f"{field}.room_id",
            f"unknown room_id {room_id_raw!r} (no such room in rooms)",
        )
    else:
        room_id = room_id_raw
    room = rooms_by_id.get(room_id) if room_id is not None else None

    name_raw = window.get("name")
    if name_raw is None:
        name = window_id
    elif not isinstance(name_raw, str) or not name_raw.strip():
        _fail(f"{field}.name", f"must be a non-empty string, got {name_raw!r}")
    else:
        name = name_raw
    geometry = _parse_geometry(window.get("geometry"), window_id, field)

    numbers: dict[str, float] = {}
    explicit: dict[str, float] = {}
    origins: dict[str, str] = {}
    for key in _LAYERED_WINDOW_FIELDS:
        if key in window:
            value = _layered_value(key, window[key], f"{field}.{key}")
            explicit[key] = value
            origin = "window"
        elif room is not None and key in room.overrides:
            value = room.overrides[key]
            origin = "room"
        elif key in defaults:
            value = float(defaults[key])
            origin = "default"
        else:
            _fail(
                f"{field}.{key}",
                f"missing and no room/default provides it (window_id {window_id!r})",
            )
        numbers[key] = value
        origins[key] = origin

    if "kinderschutz" in window:
        kinderschutz = _bool_value(window["kinderschutz"], f"{field}.kinderschutz")
    elif "schutzraum" in window:
        kinderschutz = _bool_value(window["schutzraum"], f"{field}.schutzraum")
    else:
        kinderschutz = False
    start_hour_raw = window.get("start_hour")
    if start_hour_raw is None:
        start_hour: int | None = None
    elif isinstance(start_hour_raw, bool) or not isinstance(start_hour_raw, int):
        _fail(f"{field}.start_hour", f"must be an integer in 0..23 or null, got {start_hour_raw!r}")
    else:
        start_hour = start_hour_raw

    try:
        window_config = WindowConfig(
            window_id=window_id,
            name=name,
            geometry=geometry,
            kinderschutz=kinderschutz,
            start_hour=start_hour,
            **numbers,
        )
    except ValueError as err:
        raise ConfigError(f"{field}: {err}") from err
    return window_config, explicit, origins, room_id


def _parse_windows(
    raw: Any,
    defaults: Mapping[str, Any],
    rooms_by_id: Mapping[str, RoomConfig],
) -> tuple[
    tuple[WindowConfig, ...],
    dict[str, dict[str, str]],
    dict[str, dict[str, float]],
    dict[str, str | None],
]:
    if raw is None:
        return (), {}, {}, {}
    if not isinstance(raw, (list, tuple)):
        _fail("windows", f"must be a list, got {type(raw).__name__}")
    if len(raw) > MAX_WINDOWS:
        _fail("windows", f"must contain at most {MAX_WINDOWS} windows, got {len(raw)}")
    windows: list[WindowConfig] = []
    origins: dict[str, dict[str, str]] = {}
    window_fields: dict[str, dict[str, float]] = {}
    window_room_ids: dict[str, str | None] = {}
    seen: set[str] = set()
    for index, item in enumerate(raw):
        window, explicit, window_origins, room_id = _parse_window(
            item, index, defaults, rooms_by_id
        )
        if window.window_id in seen:
            _fail("windows", f"duplicate window_id {window.window_id!r}")
        seen.add(window.window_id)
        windows.append(window)
        origins[window.window_id] = window_origins
        window_fields[window.window_id] = explicit
        window_room_ids[window.window_id] = room_id
    return tuple(windows), origins, window_fields, window_room_ids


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
    defaults = _parse_defaults(data.get("defaults"))
    rooms = _parse_rooms(data.get("rooms"))
    rooms_by_id = {room.id: room for room in rooms}
    windows, origins, window_fields, window_room_ids = _parse_windows(
        data.get("windows"), defaults, rooms_by_id
    )
    engine_config = _parse_engine(data.get("engine"), site, windows)
    entity_ids = _parse_entity_ids(data.get("entity_ids"))
    indoor_entity_ids = _parse_indoor_entity_ids(
        data.get("indoor_entity_ids"), frozenset(w.window_id for w in windows)
    )

    effective_indoor: dict[str, str | None] = {}
    indoor_origins: dict[str, str | None] = {}
    snapshot_indoor: dict[str, str] = {}
    for window in windows:
        window_id = window.window_id
        effective: str | None
        indoor_origin: str | None
        if window_id in indoor_entity_ids:
            effective = indoor_entity_ids[window_id]
            indoor_origin = "window"
        else:
            room_id = window_room_ids.get(window_id)
            room = rooms_by_id.get(room_id) if room_id is not None else None
            if room is not None and room.indoor_entity_id is not None:
                effective = room.indoor_entity_id
                indoor_origin = "room"
            elif "indoor_entity_id" in defaults:
                effective = defaults["indoor_entity_id"]
                indoor_origin = "default"
            else:
                effective = None
                indoor_origin = None
        effective_indoor[window_id] = effective
        indoor_origins[window_id] = indoor_origin
        if effective is not None:
            snapshot_indoor[window_id] = effective

    snapshot_config = SnapshotConfig(
        entity_ids=entity_ids,
        indoor_entity_ids=snapshot_indoor,
        site=site,
    )
    return ParsedConfig(
        engine_config=engine_config,
        snapshot_config=snapshot_config,
        thermal=_parse_thermal(data.get("thermal")),
        revision=_parse_revision(data),
        name=name.strip(),
        elevation_m=elevation_m,
        defaults=defaults,
        rooms=rooms,
        indoor_entity_ids=indoor_entity_ids,
        window_fields=window_fields,
        window_room_ids=window_room_ids,
        origins=origins,
        effective_indoor=effective_indoor,
        indoor_origins=indoor_origins,
    )


def _window_to_dict(
    window: WindowConfig,
    explicit_fields: Mapping[str, float] | None,
    room_id: str | None,
) -> dict[str, Any]:
    geometry = window.geometry
    data: dict[str, Any] = {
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
    }
    if room_id is not None:
        data["room_id"] = room_id
    if explicit_fields is None:
        for field_name in _LAYERED_WINDOW_FIELDS:
            data[field_name] = float(getattr(window, field_name))
    else:
        for field_name in _LAYERED_WINDOW_FIELDS:
            if field_name in explicit_fields:
                data[field_name] = float(explicit_fields[field_name])
    data["kinderschutz"] = bool(window.kinderschutz)
    data["start_hour"] = window.start_hour
    return data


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

    windows: list[dict[str, Any]] = []
    for window in config.windows:
        if parsed.window_fields is None or window.window_id not in parsed.window_fields:
            explicit_fields: Mapping[str, float] | None = None
        else:
            explicit_fields = parsed.window_fields[window.window_id]
        windows.append(
            _window_to_dict(
                window,
                explicit_fields,
                parsed.window_room_ids.get(window.window_id),
            )
        )

    raw_indoor = (
        parsed.indoor_entity_ids
        if parsed.indoor_entity_ids is not None
        else dict(parsed.snapshot_config.indoor_entity_ids)
    )
    data: dict[str, Any] = {
        "name": name,
        "site": {
            "latitude_deg": float(site.latitude_deg),
            "longitude_deg": float(site.longitude_deg),
            "elevation_m": float(parsed.elevation_m),
            "timezone_name": site.timezone_name,
        },
        "engine": engine,
    }
    if parsed.defaults:
        data["defaults"] = dict(parsed.defaults)
    if parsed.rooms:
        data["rooms"] = [room.to_dict() for room in parsed.rooms]
    data["windows"] = windows
    data["entity_ids"] = entity_ids
    data["indoor_entity_ids"] = dict(raw_indoor)
    data["thermal"] = {key: calibration.to_dict() for key, calibration in parsed.thermal.items()}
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
    elevation = _number(elevation_m, "site.elevation_m")
    site = _build_site(
        latitude_deg=float(latitude_deg),
        longitude_deg=float(longitude_deg),
        timezone_name=timezone_name,
        elevation_m=elevation,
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
        elevation_m=elevation,
    )
    data = entry_data(name, parsed)
    parse_entry_data(data)  # validate site ranges / timezone before returning
    return data
