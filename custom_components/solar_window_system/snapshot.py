"""Input inventory resolution: raw Home Assistant states -> resolved Snapshot.

The builder reads only raw states via ``hass.states.get(entity_id)`` and
applies the per-signal :class:`SensorSpec` bounds through
:func:`custom_components.solar_window_system.engine.model.resolve`. It
contains no rule logic and never imports the engine evaluation or rules
modules; the single physics-adjacent helper is the clear-sky GHI formula
used for the ghi plausibility check.

Start freshness: a reading key counts as seen only after a state whose
``last_reported`` (or ``last_updated``) lies strictly after the builder's
start instant has been observed. Until then the key resolves as MISSING
regardless of its value or age, so restored/pre-start states are never
silently accepted.

Persistent-helper exemption: keys in ``_PERSISTENT_HELPER_KEYS`` (currently
only maintenance, an input_boolean-style helper that reports only on
toggle) are exempt from the seen gate and carry ``max_age=None``. Their
readable on/off state is authoritative and counts as the observation even
when its timestamp predates builder start, so a restart never blocks the
system until the next toggle. A missing, unavailable or non-binary helper
state still resolves MISSING (never a silent off). weather_warning is not
exempt: it is fed by a periodic integration and keeps the seen gate plus
its 6h bound.

Clear-sky altitude correction: the Kasten-Young relative air mass is scaled
by a simple standard-atmosphere pressure ratio `p / 1013.25` with
`p = 1013.25 * exp(-elevation_m / 8434.5)` (sea-level pressure 1013.25 hPa,
scale height 8434.5 m). This is only a density correction for the plausibility
bound; it makes no refraction or radiative-transfer claims.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from .engine.irradiance import clear_sky_ghi as irradiance_clear_sky_ghi
from .engine.model import (
    INDOOR_TEMP_KEY_PREFIX,
    KEY_DAILY_HIGH,
    KEY_DAILY_HIGH_PEAK_AT,
    KEY_DHI,
    KEY_FORECAST_1H,
    KEY_FORECAST_2H,
    KEY_GHI,
    KEY_GUST_KMH,
    KEY_MAINTENANCE,
    KEY_TEMP_OUTDOOR,
    KEY_WEATHER_WARNING,
    KEY_WIND_KMH,
    Reading,
    SensorSpec,
    SiteConfig,
    Snapshot,
    Source,
    indoor_temp_key,
    resolve,
)
from .engine.solar import sun_position

__all__ = [
    "DEFAULT_SPECS",
    "INDOOR_TEMP_TEMPLATE_KEY",
    "SnapshotBuilder",
    "SnapshotConfig",
    "clear_sky_ghi",
]

INDOOR_TEMP_TEMPLATE_KEY = "indoor_temp:*"

_MIN_15 = timedelta(minutes=15)

DEFAULT_SPECS: dict[str, SensorSpec] = {
    KEY_GHI: SensorSpec(
        key=KEY_GHI,
        unit="W/m²",
        source=Source.MEASURED,
        max_age=_MIN_15,
        min_value=0.0,
        max_value=1400.0,
        clear_sky_max_factor=1.3,
    ),
    KEY_DHI: SensorSpec(
        key=KEY_DHI,
        unit="W/m²",
        source=Source.MEASURED,
        max_age=_MIN_15,
        min_value=0.0,
        max_value=1400.0,
        clear_sky_max_factor=1.3,
    ),
    KEY_TEMP_OUTDOOR: SensorSpec(
        key=KEY_TEMP_OUTDOOR,
        unit="°C",
        source=Source.MEASURED,
        max_age=_MIN_15,
        min_value=-40.0,
        max_value=70.0,
    ),
    KEY_WIND_KMH: SensorSpec(
        key=KEY_WIND_KMH,
        unit="km/h",
        source=Source.MEASURED,
        max_age=_MIN_15,
        min_value=0.0,
        max_value=250.0,
    ),
    KEY_GUST_KMH: SensorSpec(
        key=KEY_GUST_KMH,
        unit="km/h",
        source=Source.MEASURED,
        max_age=_MIN_15,
        min_value=0.0,
        max_value=250.0,
    ),
    KEY_FORECAST_1H: SensorSpec(
        key=KEY_FORECAST_1H,
        unit="°C",
        source=Source.FORECAST,
        max_age=timedelta(hours=3),
        min_value=-40.0,
        max_value=45.0,
    ),
    KEY_FORECAST_2H: SensorSpec(
        key=KEY_FORECAST_2H,
        unit="°C",
        source=Source.FORECAST,
        max_age=timedelta(hours=3),
        min_value=-40.0,
        max_value=45.0,
    ),
    KEY_DAILY_HIGH: SensorSpec(
        key=KEY_DAILY_HIGH,
        unit="°C",
        source=Source.FORECAST,
        max_age=timedelta(hours=3),
        min_value=-40.0,
        max_value=50.0,
    ),
    KEY_DAILY_HIGH_PEAK_AT: SensorSpec(
        key=KEY_DAILY_HIGH_PEAK_AT,
        unit="s",
        source=Source.FORECAST,
        max_age=timedelta(hours=3),
        min_value=0.0,
        max_value=4102444800.0,
    ),
    KEY_WEATHER_WARNING: SensorSpec(
        key=KEY_WEATHER_WARNING,
        unit="",
        source=Source.EXTERNAL,
        max_age=timedelta(hours=6),
        min_value=0.0,
        max_value=1.0,
    ),
    KEY_MAINTENANCE: SensorSpec(
        key=KEY_MAINTENANCE,
        unit="",
        source=Source.EXTERNAL,
        # Persistent helper (see _PERSISTENT_HELPER_KEYS): no staleness bound.
        max_age=None,
        min_value=0.0,
        max_value=1.0,
    ),
    INDOOR_TEMP_TEMPLATE_KEY: SensorSpec(
        key=INDOOR_TEMP_TEMPLATE_KEY,
        unit="°C",
        source=Source.MEASURED,
        max_age=timedelta(minutes=30),
        min_value=-40.0,
        max_value=70.0,
    ),
}

_BINARY_KEYS = frozenset({KEY_WEATHER_WARNING, KEY_MAINTENANCE})
# Persistent EXTERNAL helpers: readable state counts as the observation and
# is exempt from start freshness (default spec max_age=None). Narrow by
# design - periodic integrations such as weather_warning stay gated.
_PERSISTENT_HELPER_KEYS = frozenset({KEY_MAINTENANCE})
_WIND_KEYS = frozenset({KEY_WIND_KMH, KEY_GUST_KMH})
_RADIATION_KEYS = frozenset({KEY_GHI, KEY_DHI})
_TEMPERATURE_KEYS = frozenset({KEY_TEMP_OUTDOOR, KEY_FORECAST_1H, KEY_FORECAST_2H, KEY_DAILY_HIGH})
_PEAK_AT_KEY = KEY_DAILY_HIGH_PEAK_AT


@dataclass(frozen=True, slots=True)
class SnapshotConfig:
    """Bindings and specs for one snapshot builder.

    ``entity_ids`` maps a reading key to an entity_id or an
    ``(entity_id, attribute)`` tuple; a tuple attribute of ``None`` reads the
    entity state. ``indoor_entity_ids`` maps a window_id to its indoor
    temperature entity. ``specs`` overrides ``DEFAULT_SPECS`` per key (the
    ``indoor_temp:*`` template key applies to every window, an exact
    ``indoor_temp:<window_id>`` key wins for that window). ``started_at``
    anchors start freshness; naive datetimes are interpreted as UTC.
    """

    entity_ids: Mapping[str, str | tuple[str, str | None]]
    indoor_entity_ids: Mapping[str, str]
    site: SiteConfig
    specs: Mapping[str, SensorSpec] | None = None
    started_at: datetime | None = None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def clear_sky_ghi(site: SiteConfig, now: datetime) -> float | None:
    """Clear-sky GHI in W/m2 for the site at ``now``.

    Thin site-aware wrapper around the single formula implementation in
    :func:`custom_components.solar_window_system.engine.irradiance.clear_sky_ghi`
    (Kasten-Young relative air mass, standard-atmosphere pressure correction
    for ``site.elevation_m``, no refraction claims). Returns ``None`` below 3
    degrees elevation, where no clear-sky plausibility verdict is meaningful.
    """
    sun = sun_position(site, _as_utc(now))
    return irradiance_clear_sky_ghi(sun.elevation_deg, elevation_m=site.elevation_m)


def _is_temperature_key(key: str) -> bool:
    return key in _TEMPERATURE_KEYS or key.startswith("indoor_temp:")


def _converted_value(key: str, value: float, unit: object) -> float | None:
    """Convert a parsed value into the spec unit; ``None`` means unusable."""
    if key in _WIND_KEYS:
        if unit is None or unit == "" or unit == "km/h":
            return value
        if unit == "m/s":
            return value * 3.6
        return None
    if key in _RADIATION_KEYS:
        if unit is None or unit == "" or unit == "W/m²":
            return value
        if unit == "kW/m²":
            return value * 1000.0
        return None
    if _is_temperature_key(key):
        if unit is None or unit == "" or unit == "°C":
            return value
        if unit == "°F":
            return (value - 32.0) * 5.0 / 9.0
        return None
    return value


def _parse_peak_at(raw: object) -> float | None:
    """Parse an epoch number or ISO-8601 datetime string into epoch seconds."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _as_utc(parsed).timestamp()


class SnapshotBuilder:
    """Builds engine Snapshots from raw Home Assistant states.

    Depends only on ``hass.states.get(entity_id)`` returning objects with
    ``.state``, ``.attributes`` and ``.last_reported``/``.last_updated``.
    """

    def __init__(self, hass, config: SnapshotConfig) -> None:
        self._hass = hass
        self._validate_bindings(config.entity_ids, config.specs)
        self._config = config
        if config.started_at is None:
            self._started_at = datetime.now(UTC)
        else:
            self._started_at = _as_utc(config.started_at)
        self._seen: set[str] = set()

    @staticmethod
    def _validate_bindings(
        entity_ids: Mapping[str, str | tuple[str, str | None]],
        specs: Mapping[str, SensorSpec] | None,
    ) -> None:
        """Reject bound reading keys that have no spec (constructor error).

        A binding without a spec would otherwise get an invented, silently
        permissive default; fail loudly instead. ``indoor_temp:*`` keys are
        always covered by the indoor template spec, custom keys by passing
        their spec in ``specs``.
        """
        known = set(DEFAULT_SPECS) | set(specs or {})
        unknown = sorted(
            key
            for key in entity_ids
            if key not in known and not key.startswith(INDOOR_TEMP_KEY_PREFIX)
        )
        if unknown:
            raise ValueError(
                f"no sensor spec for bound reading key(s) {unknown!r}; "
                "use a known key or provide specs"
            )

    @property
    def started_at(self) -> datetime:
        return self._started_at

    @property
    def config(self) -> SnapshotConfig:
        """The builder's current bindings/specs/site configuration."""
        return self._config

    @property
    def seen(self) -> frozenset[str]:
        """Reading keys observed since start (start-freshness seen-set)."""
        return frozenset(self._seen)

    def clone_for_config(self, config: SnapshotConfig) -> SnapshotBuilder:
        """Clone sharing hass and started_at, with a COPY of the seen-set.

        The clone resolves through ``config`` (draft bindings/specs/site
        for a preview); seen additions during its builds never touch this
        builder, so a preview cannot bypass the live freshness gate. The
        clone inherits this builder's started_at (the passed config's
        started_at is ignored) and a copy of its seen-set.
        """
        cloned = SnapshotBuilder(self._hass, config)
        cloned._started_at = self._started_at
        cloned._seen = set(self._seen)
        return cloned

    def update_bindings(
        self,
        entity_ids: Mapping[str, str | tuple[str, str | None]],
        indoor_entity_ids: Mapping[str, str],
        specs: Mapping[str, SensorSpec] | None = None,
        *,
        site: SiteConfig | None = None,
    ) -> None:
        """Swap entity bindings (and optionally specs/site) in place.

        ``specs=None`` keeps the current custom specs; pass ``{}`` to fall
        back to the default specs. Passing ``site`` replaces the site used
        for the clear-sky check. Start freshness is untouched:
        ``started_at`` and the seen-set are preserved, so a key resolved
        before the swap stays seen for its new entity.
        """
        effective_specs = self._config.specs if specs is None else specs
        self._validate_bindings(entity_ids, effective_specs)
        updates: dict[str, object] = {
            "entity_ids": dict(entity_ids),
            "indoor_entity_ids": dict(indoor_entity_ids),
        }
        if specs is not None:
            updates["specs"] = dict(specs)
        if site is not None:
            updates["site"] = site
        self._config = replace(self._config, **updates)

    def build(self, now: datetime) -> Snapshot:
        """Resolve all configured readings at ``now`` into a Snapshot."""
        now_utc = _as_utc(now)
        radiation_clear = None
        if any(key in self._config.entity_ids for key in _RADIATION_KEYS):
            radiation_clear = clear_sky_ghi(self._config.site, now_utc)

        readings = {}
        for key, binding in self._config.entity_ids.items():
            readings[key] = self._resolve_key(key, binding, now_utc, radiation_clear)
        for window_id, entity_id in self._config.indoor_entity_ids.items():
            key = indoor_temp_key(window_id)
            readings[key] = self._resolve_key(key, entity_id, now_utc, None)
        return Snapshot(taken_at=now_utc, readings=readings)

    def _spec_for(self, key: str) -> SensorSpec:
        custom = self._config.specs or {}
        if key in custom:
            return custom[key]
        if key.startswith("indoor_temp:"):
            template = custom.get(INDOOR_TEMP_TEMPLATE_KEY, DEFAULT_SPECS[INDOOR_TEMP_TEMPLATE_KEY])
            return SensorSpec(
                key=key,
                unit=template.unit,
                source=template.source,
                max_age=template.max_age,
                min_value=template.min_value,
                max_value=template.max_value,
                clear_sky_max_factor=template.clear_sky_max_factor,
            )
        if key in DEFAULT_SPECS:
            return DEFAULT_SPECS[key]
        # Unreachable through build(): __init__/update_bindings validate
        # every bound key against DEFAULT_SPECS plus the custom specs.
        raise KeyError(f"no sensor spec for reading key {key!r}")

    def _resolve_key(
        self,
        key: str,
        binding: str | tuple[str, str | None],
        now: datetime,
        ghi_clear: float | None,
    ):
        spec = self._spec_for(key)
        clear_sky = ghi_clear if key in _RADIATION_KEYS else None

        if isinstance(binding, tuple):
            entity_id, attribute = binding
        else:
            entity_id, attribute = binding, None

        state = self._hass.states.get(entity_id)
        if state is None:
            return resolve(Reading(None, None, spec.source), spec, now, clear_sky)

        observed_at = self._observed_at(state)
        if key in _PERSISTENT_HELPER_KEYS:
            # Persistent helper: a readable state is the observation, even
            # when its timestamp predates builder start. A state without any
            # timestamp is observed now; extraction below still yields None
            # (MISSING) for absent/unavailable/non-binary states.
            if observed_at is None:
                observed_at = now
        else:
            if observed_at is not None and observed_at > self._started_at:
                self._seen.add(key)
            if key not in self._seen:
                return resolve(Reading(None, observed_at, spec.source), spec, now, clear_sky)

        value = self._extract_value(key, state, attribute)
        return resolve(Reading(value, observed_at, spec.source), spec, now, clear_sky)

    @staticmethod
    def _observed_at(state) -> datetime | None:
        reported = getattr(state, "last_reported", None)
        if reported is not None:
            return _as_utc(reported)
        updated = getattr(state, "last_updated", None)
        if updated is not None:
            return _as_utc(updated)
        return None

    @staticmethod
    def _extract_value(key: str, state, attribute: str | None) -> float | None:
        if key in _BINARY_KEYS:
            if attribute is None:
                raw = state.state
            else:
                attributes = getattr(state, "attributes", None) or {}
                if attribute not in attributes:
                    return None
                raw = attributes[attribute]
            if raw == "on" or raw is True:
                return 1.0
            if raw == "off" or raw is False:
                return 0.0
            if isinstance(raw, (int, float)):
                return float(raw)
            return None

        if attribute is not None:
            attributes = getattr(state, "attributes", None) or {}
            if attribute not in attributes:
                return None
            raw = attributes[attribute]
        else:
            raw = state.state

        if key == _PEAK_AT_KEY:
            return _parse_peak_at(raw)
        if isinstance(raw, bool):
            return None
        try:
            value = float(raw)
        except TypeError, ValueError:
            return None
        attributes = getattr(state, "attributes", None) or {}
        return _converted_value(key, value, attributes.get("unit_of_measurement"))
