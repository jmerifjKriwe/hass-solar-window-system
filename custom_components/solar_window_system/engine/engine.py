"""Rule evaluation entry point, configuration, state and policies.

Pure standard library, no I/O, no Home Assistant imports and no clock other
than the supplied `now` argument. LIVE and REPLAY call the same `evaluate`
function; only radiation provenance and the `not_live_equivalent` marker
differ.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from .irradiance import clearness_index, poa_irradiance
from .model import (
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
    Quality,
    ResolvedReading,
    SiteConfig,
    Snapshot,
    Source,
    Surface,
    indoor_temp_key,
)
from .rules import (
    NIGHT_ELEVATION_DEG,
    ConditionResult,
    ConditionState,
    Decision,
    ModeResult,
    RawRuleEvaluation,
    Reason,
    RuleKind,
    RuleSettings,
    RuleState,
    WindowSituation,
    advance_debounce,
    advance_wind_stability,
    evaluate_raw_rules,
    evaluate_stability_raw,
)
from .solar import SunPosition, sun_position
from .window import WindowGeometry, WindowLoad, window_load

# Spec constant: glazing g-value is 0.5; frame width defaults to 0.125 m in
# WindowGeometry. Albedo is 0.2 in poa_irradiance. O1 deliberately removes the
# legacy fixed daily-high limit of 25 C from solar_direct.
G_VALUE = 0.5
ALBEDO = 0.2

PRESET_FACTORS = (0.85, 0.90, 1.0, 1.20)
START_HOUR_BY_AZIMUTH = {118.0: 7, 28.0: 8, 208.0: 9, 298.0: 11}
START_HOUR_AZIMUTH_TOLERANCE_DEG = 0.5
DEFAULT_START_HOUR = 9


def _start_hour_for_azimuth(azimuth_deg: float) -> int:
    """Resolve the default start hour by nearest compass bucket.

    Exact float equality is too brittle for configured azimuths: a value like
    118.4 degrees is the same facade as 118.0. The nearest bucket wins within
    `START_HOUR_AZIMUTH_TOLERANCE_DEG`, otherwise the default applies.
    """
    nearest = min(START_HOUR_BY_AZIMUTH, key=lambda candidate: abs(candidate - azimuth_deg))
    if abs(nearest - azimuth_deg) <= START_HOUR_AZIMUTH_TOLERANCE_DEG:
        return START_HOUR_BY_AZIMUTH[nearest]
    return DEFAULT_START_HOUR


class Policy(StrEnum):
    """Evaluation policy: LIVE requires measured radiation, REPLAY allows archive."""

    LIVE = "live"
    REPLAY = "replay"


@dataclass(frozen=True, slots=True)
class WindowConfig:
    window_id: str
    name: str
    geometry: WindowGeometry
    schwelle_poa_an: float
    schwelle_poa_diffus: float
    schwelle_poa_c: float
    temp_innen_a: float
    temp_innen_b: float
    temp_innen_c: float
    temp_aussen_a: float
    temp_aussen_b: float
    temp_aussen_c: float
    temp_prognose_c: float
    kinderschutz: bool = False
    start_hour: int | None = None

    def __post_init__(self) -> None:
        for name in ("schwelle_poa_an", "schwelle_poa_diffus", "schwelle_poa_c"):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be finite and non-negative, got {value!r}")
        for name in (
            "temp_innen_a",
            "temp_innen_b",
            "temp_innen_c",
            "temp_aussen_a",
            "temp_aussen_b",
            "temp_aussen_c",
            "temp_prognose_c",
        ):
            value = float(getattr(self, name))
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite, got {value!r}")
        if self.start_hour is None:
            object.__setattr__(
                self, "start_hour", _start_hour_for_azimuth(float(self.geometry.azimuth_deg))
            )
        else:
            if (
                not isinstance(self.start_hour, int)
                or isinstance(self.start_hour, bool)
                or not 0 <= self.start_hour <= 23
            ):
                raise ValueError(f"start_hour must be an integer in 0..23, got {self.start_hour!r}")


@dataclass(frozen=True, slots=True)
class SystemConfig:
    site: SiteConfig
    windows: tuple[WindowConfig, ...]
    preset_factor: float = 1.0
    sensitivity: float = 1.0
    children_factor: float = 0.8
    temp_offset: float = 0.0
    hysterese: float = 1.0
    preheat_margin: float = 1.0
    cooling_release_threshold: float = 350.0
    thermal_forecast_threshold: float = 28.0
    thermal_indoor_min: float = 21.5
    wind_min_kmh: float = 8.0
    gust_max_kmh: float = 45.0
    wind_temp_tol: float = 0.5
    scenario_b: bool = True
    scenario_c: bool = True
    thermal_protection: bool = True
    wind_cooling: bool = True
    eval_interval: timedelta = timedelta(seconds=120)
    debounce_shading_on: timedelta = timedelta(minutes=3)
    debounce_shading_off: timedelta = timedelta(minutes=5)
    debounce_close_window_on: timedelta = timedelta(minutes=10)
    debounce_close_window_off: timedelta = timedelta(minutes=5)
    debounce_ventilate_on: timedelta = timedelta(minutes=5)
    debounce_ventilate_off: timedelta = timedelta(minutes=5)
    debounce_wind_cooling_on: timedelta = timedelta(minutes=5)
    debounce_wind_cooling_off: timedelta = timedelta(minutes=5)
    wind_stable_delay: timedelta = timedelta(minutes=10)

    def __post_init__(self) -> None:
        if not isinstance(self.windows, tuple):
            object.__setattr__(self, "windows", tuple(self.windows))
        window_ids = [window.window_id for window in self.windows]
        if len(window_ids) != len(set(window_ids)):
            raise ValueError("window_id values must be unique")

        if not math.isfinite(self.preset_factor) or not any(
            math.isclose(self.preset_factor, preset, rel_tol=0.0, abs_tol=1e-9)
            for preset in PRESET_FACTORS
        ):
            raise ValueError(
                f"preset_factor must be one of {PRESET_FACTORS}, got {self.preset_factor!r}"
            )
        _validate_range("sensitivity", self.sensitivity, 0.5, 2.0)
        _validate_range("children_factor", self.children_factor, 0.3, 1.5)
        _validate_range("temp_offset", self.temp_offset, -5.0, 5.0)
        _validate_range("hysterese", self.hysterese, 0.0, 3.0)
        _validate_range("preheat_margin", self.preheat_margin, 0.0, 3.0)
        _validate_range("cooling_release_threshold", self.cooling_release_threshold, 200.0, 600.0)
        _validate_range("thermal_forecast_threshold", self.thermal_forecast_threshold, 24.0, 38.0)
        _validate_range("thermal_indoor_min", self.thermal_indoor_min, 18.0, 28.0)
        for name in ("wind_min_kmh", "gust_max_kmh", "wind_temp_tol"):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be finite and non-negative, got {value!r}")
        if self.eval_interval <= timedelta(0):
            raise ValueError(f"eval_interval must be positive, got {self.eval_interval!r}")
        for name in (
            "debounce_shading_on",
            "debounce_shading_off",
            "debounce_close_window_on",
            "debounce_close_window_off",
            "debounce_ventilate_on",
            "debounce_ventilate_off",
            "debounce_wind_cooling_on",
            "debounce_wind_cooling_off",
            "wind_stable_delay",
        ):
            value = getattr(self, name)
            if value < timedelta(0):
                raise ValueError(f"{name} must be non-negative, got {value!r}")


def _validate_range(name: str, value: float, low: float, high: float) -> None:
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be in [{low}, {high}], got {value!r}")


@dataclass(frozen=True, slots=True)
class RuleResult:
    window_id: str
    kind: RuleKind
    decision: Decision
    raw_decision: Decision
    trace: Reason
    load: WindowLoad | None
    rule_state: RuleState


@dataclass(frozen=True, slots=True)
class WindowResult:
    """Per-window result.

    modes are the pre-night-gate daytime mode evaluations. At night
    the night master rule overrides every raw decision to OFF with a
    night trace; the retained modes document the underlying daytime
    evaluation and must not be read as the published decisions.
    Consumers that count modes (e.g. the acceptance report) rely on
    this retained evaluation, so it is kept rather than suppressed.
    """

    window_id: str
    rules: Mapping[RuleKind, RuleResult]
    modes: tuple[ModeResult, ...]
    load: WindowLoad | None

    @property
    def decisions(self) -> Mapping[RuleKind, Decision]:
        return {kind: result.decision for kind, result in self.rules.items()}

    @property
    def raw_decisions(self) -> Mapping[RuleKind, Decision]:
        return {kind: result.raw_decision for kind, result in self.rules.items()}

    @property
    def traces(self) -> Mapping[RuleKind, Reason]:
        return {kind: result.trace for kind, result in self.rules.items()}


@dataclass(frozen=True, slots=True)
class EngineState:
    rules: Mapping[tuple[str, RuleKind], RuleState] = field(default_factory=dict)
    wind_stable_since: datetime | None = None
    wind_stable: bool = False
    last_eval_at: datetime | None = None

    def rule_state(self, window_id: str, kind: RuleKind) -> RuleState:
        return self.rules.get((window_id, kind), RuleState())


@dataclass(frozen=True, slots=True)
class StepResult:
    evaluated_at: datetime
    policy: Policy
    engine_state: EngineState
    windows: Mapping[str, WindowResult]
    not_live_equivalent: bool
    resolution_limited: bool

    @property
    def decisions(self) -> Mapping[str, Mapping[RuleKind, Decision]]:
        return {window_id: window.decisions for window_id, window in self.windows.items()}

    @property
    def trace(self) -> Mapping[str, Mapping[RuleKind, Reason]]:
        return {window_id: window.traces for window_id, window in self.windows.items()}

    @property
    def loads(self) -> Mapping[str, WindowLoad | None]:
        return {window_id: window.load for window_id, window in self.windows.items()}


def threshold_factor(config: SystemConfig) -> float:
    """Effective multiplier: preset / sensitivity."""
    return config.preset_factor / config.sensitivity


def effective_threshold(base: float, config: SystemConfig, window: WindowConfig) -> float:
    """round(base * preset/sensitivity * children_factor-if-kinderschutz)."""
    kinderschutz_factor = config.children_factor if window.kinderschutz else 1.0
    return float(round(base * threshold_factor(config) * kinderschutz_factor))


def effective_thresholds(config: SystemConfig, window: WindowConfig) -> tuple[float, float, float]:
    return (
        effective_threshold(window.schwelle_poa_an, config, window),
        effective_threshold(window.schwelle_poa_diffus, config, window),
        effective_threshold(window.schwelle_poa_c, config, window),
    )


def _rule_settings(config: SystemConfig, window: WindowConfig) -> RuleSettings:
    threshold_direct, threshold_diffuse, threshold_c = effective_thresholds(config, window)
    start_hour = window.start_hour if window.start_hour is not None else DEFAULT_START_HOUR
    return RuleSettings(
        threshold_direct=threshold_direct,
        threshold_diffuse=threshold_diffuse,
        threshold_c=threshold_c,
        ziel_a=window.temp_innen_a + config.temp_offset,
        ziel_b=window.temp_innen_b + config.temp_offset,
        ziel_c=window.temp_innen_c + config.temp_offset,
        temp_aussen_a=window.temp_aussen_a,
        temp_aussen_b=window.temp_aussen_b,
        temp_aussen_c=window.temp_aussen_c,
        temp_prognose_c=window.temp_prognose_c,
        hysterese=config.hysterese,
        preheat_margin=config.preheat_margin,
        cooling_release_threshold=config.cooling_release_threshold,
        thermal_forecast_threshold=config.thermal_forecast_threshold,
        thermal_indoor_min=config.thermal_indoor_min,
        wind_min_kmh=config.wind_min_kmh,
        gust_max_kmh=config.gust_max_kmh,
        wind_temp_tol=config.wind_temp_tol,
        scenario_b=config.scenario_b,
        scenario_c=config.scenario_c,
        thermal_protection=config.thermal_protection,
        wind_cooling=config.wind_cooling,
        start_hour=start_hour,
    )


_MEASURED_ONLY = frozenset({Source.MEASURED})
_OBSERVED_SOURCES = frozenset({Source.MEASURED, Source.ARCHIVE})
_FORECAST_ONLY = frozenset({Source.FORECAST})
_EXTERNAL_ONLY = frozenset({Source.EXTERNAL})

# Per-signal source provenance (ruling I2). MODEL is inadmissible everywhere
# (O4: the thermal model is never a rule input). FORECAST radiation is never
# usable; archive observations are only accepted in REPLAY for weather/radiation.
_ALLOWED_SOURCES: dict[str, dict[Policy, frozenset[Source]]] = {
    "ghi": {Policy.LIVE: _MEASURED_ONLY, Policy.REPLAY: _OBSERVED_SOURCES},
    "dhi": {Policy.LIVE: _MEASURED_ONLY, Policy.REPLAY: _OBSERVED_SOURCES},
    "outdoor": {Policy.LIVE: _MEASURED_ONLY, Policy.REPLAY: _OBSERVED_SOURCES},
    "wind": {Policy.LIVE: _MEASURED_ONLY, Policy.REPLAY: _OBSERVED_SOURCES},
    "gust": {Policy.LIVE: _MEASURED_ONLY, Policy.REPLAY: _OBSERVED_SOURCES},
    "indoor": {Policy.LIVE: _MEASURED_ONLY, Policy.REPLAY: _MEASURED_ONLY},
    "forecast_1h": {Policy.LIVE: _FORECAST_ONLY, Policy.REPLAY: _FORECAST_ONLY},
    "forecast_2h": {Policy.LIVE: _FORECAST_ONLY, Policy.REPLAY: _FORECAST_ONLY},
    "daily_high": {Policy.LIVE: _FORECAST_ONLY, Policy.REPLAY: _FORECAST_ONLY},
    "daily_high_peak_at": {Policy.LIVE: _FORECAST_ONLY, Policy.REPLAY: _FORECAST_ONLY},
    "weather_warning": {Policy.LIVE: _EXTERNAL_ONLY, Policy.REPLAY: _EXTERNAL_ONLY},
    "maintenance": {Policy.LIVE: _EXTERNAL_ONLY, Policy.REPLAY: _EXTERNAL_ONLY},
}


def _usable_float(
    snapshot: Snapshot,
    key: str,
    allowed_sources: frozenset[Source] | None = None,
) -> tuple[float | None, str | None]:
    """Extract a usable numeric reading or `(None, reason)`."""
    reading: ResolvedReading | None = snapshot.readings.get(key)
    if reading is None:
        return None, "missing"
    if reading.quality is not Quality.OK:
        return None, reading.quality.value
    if reading.value is None:
        return None, "missing"
    if allowed_sources is not None and reading.source not in allowed_sources:
        return None, f"source_{reading.source.value}_not_allowed"
    value = float(reading.value)
    if not math.isfinite(value):
        return None, "invalid"
    return value, None


def _usable_bool(
    snapshot: Snapshot,
    key: str,
    allowed_sources: frozenset[Source] | None = None,
) -> tuple[bool | None, str | None]:
    value, reason = _usable_float(snapshot, key, allowed_sources)
    if value is None:
        return None, reason
    if value == 1.0:
        return True, None
    if value == 0.0:
        return False, None
    return None, "invalid_boolean"


def _debounce_delays(config: SystemConfig, kind: RuleKind) -> tuple[timedelta, timedelta]:
    if kind is RuleKind.SHADING:
        return config.debounce_shading_on, config.debounce_shading_off
    if kind is RuleKind.CLOSE_WINDOW:
        return config.debounce_close_window_on, config.debounce_close_window_off
    if kind is RuleKind.VENTILATE:
        return config.debounce_ventilate_on, config.debounce_ventilate_off
    return config.debounce_wind_cooling_on, config.debounce_wind_cooling_off


def _utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(UTC)


def _compute_load(
    snapshot: Snapshot,
    window: WindowConfig,
    sun: SunPosition,
    ghi: float | None,
    dhi: float | None,
) -> tuple[WindowLoad | None, float | None, str | None]:
    if ghi is None or ghi < 0.0:
        return None, None, None
    try:
        kt = clearness_index(ghi, sun.elevation_deg)
    except ValueError:
        kt = None
    if dhi is not None and (dhi < 0.0 or dhi > ghi):
        # Physically inconsistent diffuse input is unusable, not silently
        # replaced by an Erbs estimate.
        return None, kt, "dhi_exceeds_ghi" if dhi > ghi else "dhi_negative"
    surface = Surface(
        azimuth_deg=window.geometry.azimuth_deg,
        tilt_deg=window.geometry.tilt_deg,
    )
    try:
        poa = poa_irradiance(
            ghi=ghi,
            dhi=dhi,
            sun=sun,
            surface=surface,
            albedo=ALBEDO,
        )
        load = window_load(window.geometry, sun, poa, g_value=G_VALUE)
    except ValueError:
        return None, kt, "load_invalid"
    return load, kt, None


def evaluate(
    snapshot: Snapshot,
    config: SystemConfig,
    state: EngineState | None,
    now: datetime,
    policy: Policy,
) -> StepResult:
    """Evaluate one snapshot for all windows without mutating `state`."""
    policy = Policy(policy)
    now_utc = _utc(now, "now")
    input_state = state if state is not None else EngineState()

    jump = False
    if input_state.last_eval_at is not None:
        last_utc = _utc(input_state.last_eval_at, "last_eval_at")
        delta = now_utc - last_utc
        if delta < timedelta(0) or delta > 3 * config.eval_interval:
            jump = True

    base_rules: dict[tuple[str, RuleKind], RuleState] = {}
    for key, rule_state in input_state.rules.items():
        if jump:
            base_rules[key] = RuleState(
                confirmed=rule_state.confirmed,
                confirmed_since=rule_state.confirmed_since,
            )
        else:
            base_rules[key] = rule_state

    old_wind_since = None if jump else input_state.wind_stable_since
    old_wind_stable = False if jump else input_state.wind_stable

    readings: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    key_map = {
        "ghi": KEY_GHI,
        "dhi": KEY_DHI,
        "outdoor": KEY_TEMP_OUTDOOR,
        "wind": KEY_WIND_KMH,
        "gust": KEY_GUST_KMH,
        "forecast_1h": KEY_FORECAST_1H,
        "forecast_2h": KEY_FORECAST_2H,
        "daily_high": KEY_DAILY_HIGH,
        "daily_high_peak_at": KEY_DAILY_HIGH_PEAK_AT,
    }
    for semantic, key in key_map.items():
        value, reason = _usable_float(snapshot, key, _ALLOWED_SOURCES[semantic][policy])
        readings[semantic] = value
        if reason is not None:
            reasons[semantic] = reason

    for semantic, key in (
        ("weather_warning", KEY_WEATHER_WARNING),
        ("maintenance", KEY_MAINTENANCE),
    ):
        bool_value, reason = _usable_bool(snapshot, key, _ALLOWED_SOURCES[semantic][policy])
        readings[semantic] = None if bool_value is None else (1.0 if bool_value else 0.0)
        if reason is not None:
            reasons[semantic] = reason

    weather_warning = (
        None if readings["weather_warning"] is None else bool(readings["weather_warning"])
    )
    maintenance = None if readings["maintenance"] is None else bool(readings["maintenance"])

    raw_stability, _ = evaluate_stability_raw(
        wind_kmh=readings["wind"],
        gust_kmh=readings["gust"],
        forecast_1h=readings["forecast_1h"],
        forecast_2h=readings["forecast_2h"],
        outdoor=readings["outdoor"],
        weather_warning=weather_warning,
        wind_min_kmh=config.wind_min_kmh,
        gust_max_kmh=config.gust_max_kmh,
        unavailable=reasons,
    )
    new_wind_since, new_wind_stable = advance_wind_stability(
        raw_stability,
        old_wind_since,
        old_wind_stable,
        now,
        config.wind_stable_delay,
    )

    sun = sun_position(config.site, now)
    local_hour = now.astimezone(ZoneInfo(config.site.timezone_name)).hour
    night = sun.elevation_deg < NIGHT_ELEVATION_DEG

    window_results: dict[str, WindowResult] = {}
    new_rules: dict[tuple[str, RuleKind], RuleState] = {}

    for window in config.windows:
        indoor, indoor_reason = _usable_float(
            snapshot,
            indoor_temp_key(window.window_id),
            _ALLOWED_SOURCES["indoor"][policy],
        )
        situation_reasons = dict(reasons)
        if indoor_reason is not None:
            situation_reasons["indoor"] = indoor_reason
        load, kt, load_reason = _compute_load(
            snapshot,
            window,
            sun,
            readings["ghi"],
            readings["dhi"],
        )
        if load_reason is not None and "ghi" not in situation_reasons:
            situation_reasons["ghi"] = load_reason
        situation = WindowSituation(
            window_id=window.window_id,
            local_hour=local_hour,
            now_timestamp=now.timestamp(),
            sun_elevation_deg=sun.elevation_deg,
            load=load,
            kt=kt,
            indoor=indoor,
            outdoor=readings["outdoor"],
            wind_kmh=readings["wind"],
            gust_kmh=readings["gust"],
            forecast_1h=readings["forecast_1h"],
            forecast_2h=readings["forecast_2h"],
            daily_high=readings["daily_high"],
            daily_high_peak_at=readings["daily_high_peak_at"],
            weather_warning=weather_warning,
            maintenance=maintenance,
            wind_stable=new_wind_stable,
            unavailable=situation_reasons,
        )
        settings = _rule_settings(config, window)
        raw_eval: RawRuleEvaluation = evaluate_raw_rules(situation, settings)

        if night:
            night_condition = ConditionResult(
                key="night",
                state=ConditionState.TRUE,
                value=sun.elevation_deg,
                threshold=NIGHT_ELEVATION_DEG,
                reason="sun_below_night_elevation",
            )
            night_reason = Reason(
                code="night",
                text_key="reason.night",
                mode=None,
                conditions=(night_condition,),
            )
            raw_decisions = dict.fromkeys(RuleKind, Decision.OFF)
            raw_reasons = dict.fromkeys(RuleKind, night_reason)
        else:
            raw_decisions = raw_eval.raw_decisions
            raw_reasons = raw_eval.raw_reasons

        rule_results: dict[RuleKind, RuleResult] = {}
        for kind in RuleKind:
            key = (window.window_id, kind)
            old_rule_state = base_rules.get(key, RuleState())
            delay_on, delay_off = _debounce_delays(config, kind)
            new_rule_state = advance_debounce(
                old_rule_state,
                raw_decisions[kind],
                now,
                delay_on,
                delay_off,
            )
            decision = (
                new_rule_state.confirmed
                if new_rule_state.confirmed is not None
                else Decision.UNKNOWN
            )
            new_rules[key] = new_rule_state
            rule_results[kind] = RuleResult(
                window_id=window.window_id,
                kind=kind,
                decision=decision,
                raw_decision=raw_decisions[kind],
                trace=raw_reasons[kind],
                load=load,
                rule_state=new_rule_state,
            )
        window_results[window.window_id] = WindowResult(
            window_id=window.window_id,
            rules=rule_results,
            # Pre-night-gate daytime evaluations (see WindowResult).
            modes=raw_eval.modes,
            load=load,
        )

    new_state = EngineState(
        rules=new_rules,
        wind_stable_since=new_wind_since,
        wind_stable=new_wind_stable,
        last_eval_at=now,
    )
    return StepResult(
        evaluated_at=now,
        policy=policy,
        engine_state=new_state,
        windows=window_results,
        not_live_equivalent=policy is Policy.REPLAY,
        # A single evaluation has no series spacing; run_series() replaces this
        # with the resolution verdict derived from the snapshot spacing.
        resolution_limited=False,
    )
