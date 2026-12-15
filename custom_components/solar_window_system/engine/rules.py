"""Legacy rule chain, mandatory inputs, debounce and tri-state aggregation.

Pure standard library, no I/O and no clock other than the supplied `now`.

Tri-state semantics: mode conditions use Kleene three-valued AND/OR
(FALSE dominates AND, TRUE dominates OR, otherwise UNKNOWN). A missing
mandatory input makes that mode UNKNOWN, never FALSE; switched-off modes
(scenario_b, scenario_c, thermal_protection, wind_cooling) are FALSE. Night
(sun elevation < 5 degrees) is handled by the engine as a master rule that
forces every raw output OFF.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from .window import WindowLoad

# Spec constants from the legacy rule table.
NIGHT_ELEVATION_DEG = 5.0
FORECAST_FALL_TOLERANCE_C = 0.5
SOLAR_LOAD_LOW_POA_WM2 = 150.0
SOLAR_LOAD_LOW_SUN_ELEVATION_DEG = 12.0
EVENING_FORECAST_HOUR = 18
WIND_OPPORTUNITY_EVENING_HOUR = 17
WIND_OPPORTUNITY_SUN_ELEVATION_DEG = 20.0
SOLAR_DIRECT_MIN_CLEARNESS = 0.35
SOLAR_DIRECT_SECONDARY_FACTOR = 0.6

MODE_CODES = (
    "maintenance",
    "weather_warning",
    "wind_cooling",
    "cooling_release",
    "solar_direct",
    "diffuse_heat",
    "heatday_solar",
    "thermal_barrier",
)


class Decision(StrEnum):
    """External recommendation state; UNKNOWN holds the confirmed state."""

    ON = "on"
    OFF = "off"
    UNKNOWN = "unknown"


class RuleKind(StrEnum):
    """Independently debounced recommendation channels."""

    SHADING = "shading"
    CLOSE_WINDOW = "close_window"
    VENTILATE = "ventilate"
    WIND_COOLING = "wind_cooling"


class ConditionState(StrEnum):
    """Kleene three-valued condition result."""

    TRUE = "TRUE"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class ConditionResult:
    key: str
    state: ConditionState
    value: float | bool | None = None
    threshold: float | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Reason:
    code: str
    text_key: str
    mode: int | None
    conditions: tuple[ConditionResult, ...] = ()


@dataclass(frozen=True, slots=True)
class ModeResult:
    mode: int
    code: str
    state: ConditionState
    conditions: tuple[ConditionResult, ...] = ()


@dataclass(frozen=True, slots=True)
class RuleState:
    confirmed: Decision | None = None
    confirmed_since: datetime | None = None
    candidate: Decision | None = None
    candidate_since: datetime | None = None


@dataclass(frozen=True, slots=True)
class RuleSettings:
    threshold_direct: float = 0.0
    threshold_diffuse: float = 0.0
    threshold_c: float = 0.0
    ziel_a: float = 0.0
    ziel_b: float = 0.0
    ziel_c: float = 0.0
    temp_aussen_a: float = 0.0
    temp_aussen_b: float = 0.0
    temp_aussen_c: float = 0.0
    temp_prognose_c: float = 0.0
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
    start_hour: int = 9


@dataclass(frozen=True, slots=True)
class WindowSituation:
    window_id: str
    local_hour: int
    now_timestamp: float
    sun_elevation_deg: float
    load: WindowLoad | None
    kt: float | None
    indoor: float | None
    outdoor: float | None
    wind_kmh: float | None
    gust_kmh: float | None
    forecast_1h: float | None
    forecast_2h: float | None
    daily_high: float | None
    daily_high_peak_at: float | None
    weather_warning: bool | None
    maintenance: bool | None
    wind_stable: bool
    unavailable: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RawRuleEvaluation:
    modes: tuple[ModeResult, ...]
    raw_decisions: Mapping[RuleKind, Decision]
    raw_reasons: Mapping[RuleKind, Reason]


# ---------------------------------------------------------------------------
# Kleene tri-state logic and bridging to Decision


def tri_and(*states: ConditionState) -> ConditionState:
    if any(state is ConditionState.FALSE for state in states):
        return ConditionState.FALSE
    if any(state is ConditionState.UNKNOWN for state in states):
        return ConditionState.UNKNOWN
    return ConditionState.TRUE


def tri_or(*states: ConditionState) -> ConditionState:
    if any(state is ConditionState.TRUE for state in states):
        return ConditionState.TRUE
    if any(state is ConditionState.UNKNOWN for state in states):
        return ConditionState.UNKNOWN
    return ConditionState.FALSE


def tri_not(state: ConditionState) -> ConditionState:
    if state is ConditionState.TRUE:
        return ConditionState.FALSE
    if state is ConditionState.FALSE:
        return ConditionState.TRUE
    return ConditionState.UNKNOWN


def tri_from_bool(value: bool) -> ConditionState:
    return ConditionState.TRUE if value else ConditionState.FALSE


def tri_to_decision(state: ConditionState) -> Decision:
    if state is ConditionState.TRUE:
        return Decision.ON
    if state is ConditionState.FALSE:
        return Decision.OFF
    return Decision.UNKNOWN


def decision_to_tri(decision: Decision) -> ConditionState:
    if decision is Decision.ON:
        return ConditionState.TRUE
    if decision is Decision.OFF:
        return ConditionState.FALSE
    return ConditionState.UNKNOWN


# ---------------------------------------------------------------------------
# Time helpers: all durations use absolute UTC instants (DST safe)


def _require_aware(value: datetime, name: str = "datetime") -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(UTC)


def _elapsed(later: datetime, earlier: datetime) -> timedelta:
    return _require_aware(later) - _require_aware(earlier)


def advance_debounce(
    state: RuleState,
    raw: Decision,
    now: datetime,
    delay_on: timedelta,
    delay_off: timedelta,
) -> RuleState:
    """Advance one rule's debounce state without mutating the input state."""
    _require_aware(now, "now")
    if raw is Decision.UNKNOWN:
        return RuleState(confirmed=state.confirmed, confirmed_since=state.confirmed_since)
    if state.confirmed is raw:
        return RuleState(confirmed=state.confirmed, confirmed_since=state.confirmed_since)

    if state.candidate is raw and state.candidate_since is not None:
        candidate_since = state.candidate_since
        if _elapsed(now, candidate_since) < timedelta(0):
            candidate_since = now
    else:
        candidate_since = now

    delay = delay_on if raw is Decision.ON else delay_off
    if _elapsed(now, candidate_since) >= delay:
        return RuleState(confirmed=raw, confirmed_since=now)
    return RuleState(
        confirmed=state.confirmed,
        confirmed_since=state.confirmed_since,
        candidate=raw,
        candidate_since=candidate_since,
    )


def advance_wind_stability(
    raw: ConditionState,
    wind_stable_since: datetime | None,
    wind_stable: bool,
    now: datetime,
    delay: timedelta,
) -> tuple[datetime | None, bool]:
    """Advance the global 10-minute wind stability timer."""
    _require_aware(now, "now")
    if raw is not ConditionState.TRUE:
        return None, False
    since = wind_stable_since if wind_stable_since is not None else now
    elapsed = _elapsed(now, since)
    if elapsed < timedelta(0):
        since = now
        elapsed = timedelta(0)
    return since, elapsed >= delay


# ---------------------------------------------------------------------------
# Condition builders


def _missing(situation: WindowSituation, key: str) -> str:
    return situation.unavailable.get(key, "unavailable")


def _gt(
    key: str,
    value: float | None,
    threshold: float,
    reason: str,
) -> ConditionResult:
    if value is None:
        return ConditionResult(key=key, state=ConditionState.UNKNOWN, reason=reason)
    return ConditionResult(
        key=key,
        state=tri_from_bool(value > threshold),
        value=value,
        threshold=threshold,
    )


def _lt(
    key: str,
    value: float | None,
    threshold: float,
    reason: str,
) -> ConditionResult:
    if value is None:
        return ConditionResult(key=key, state=ConditionState.UNKNOWN, reason=reason)
    return ConditionResult(
        key=key,
        state=tri_from_bool(value < threshold),
        value=value,
        threshold=threshold,
    )


def _indoor_valid(situation: WindowSituation) -> ConditionResult:
    if situation.indoor is None:
        return ConditionResult(
            key="indoor_valid",
            state=ConditionState.UNKNOWN,
            reason=_missing(situation, "indoor"),
        )
    return ConditionResult(
        key="indoor_valid",
        state=ConditionState.TRUE,
        value=situation.indoor,
    )


def _forecast_falls(
    forecast_1h: float | None,
    forecast_2h: float | None,
    outdoor: float | None,
    unavailable: Mapping[str, str],
) -> tuple[ConditionState, tuple[ConditionResult, ...]]:
    reason_1h = unavailable.get("forecast_1h", "unavailable")
    reason_2h = unavailable.get("forecast_2h", "unavailable")
    reason_outdoor = unavailable.get("outdoor", "unavailable")

    if forecast_1h is None or outdoor is None:
        term1 = ConditionResult(
            key="forecast_falls_1h",
            state=ConditionState.UNKNOWN,
            value=forecast_1h,
            threshold=None if outdoor is None else outdoor - FORECAST_FALL_TOLERANCE_C,
            reason=reason_1h if forecast_1h is None else reason_outdoor,
        )
    else:
        threshold1 = outdoor - FORECAST_FALL_TOLERANCE_C
        term1 = ConditionResult(
            key="forecast_falls_1h",
            state=tri_from_bool(forecast_1h < threshold1),
            value=forecast_1h,
            threshold=threshold1,
        )

    if forecast_2h is None or forecast_1h is None:
        term2 = ConditionResult(
            key="forecast_falls_2h",
            state=ConditionState.UNKNOWN,
            value=forecast_2h,
            threshold=None if forecast_1h is None else forecast_1h - FORECAST_FALL_TOLERANCE_C,
            reason=reason_2h if forecast_2h is None else reason_1h,
        )
    else:
        threshold2 = forecast_1h - FORECAST_FALL_TOLERANCE_C
        term2 = ConditionResult(
            key="forecast_falls_2h",
            state=tri_from_bool(forecast_2h < threshold2),
            value=forecast_2h,
            threshold=threshold2,
        )

    state = tri_or(term1.state, term2.state)
    return state, (term1, term2, ConditionResult(key="forecast_falls", state=state))


def _not_warning_condition(
    weather_warning: bool | None, unavailable: Mapping[str, str]
) -> ConditionResult:
    if weather_warning is None:
        return ConditionResult(
            key="weather_warning_off",
            state=ConditionState.UNKNOWN,
            reason=unavailable.get("weather_warning", "unavailable"),
        )
    return ConditionResult(
        key="weather_warning_off",
        state=tri_from_bool(not weather_warning),
        value=1.0 if weather_warning else 0.0,
        reason="warning_active" if weather_warning else None,
    )


def evaluate_stability_raw(
    *,
    wind_kmh: float | None,
    gust_kmh: float | None,
    forecast_1h: float | None,
    forecast_2h: float | None,
    outdoor: float | None,
    weather_warning: bool | None,
    wind_min_kmh: float,
    gust_max_kmh: float,
    unavailable: Mapping[str, str] | None = None,
) -> tuple[ConditionState, tuple[ConditionResult, ...]]:
    """Evaluate the raw (pre-delay) wind cooling stability condition."""
    reasons: Mapping[str, str] = unavailable or {}

    if wind_kmh is None:
        wind_cond = ConditionResult(
            key="wind_ok",
            state=ConditionState.UNKNOWN,
            threshold=wind_min_kmh,
            reason=reasons.get("wind", "unavailable"),
        )
    else:
        wind_cond = ConditionResult(
            key="wind_ok",
            state=tri_from_bool(wind_kmh >= wind_min_kmh),
            value=wind_kmh,
            threshold=wind_min_kmh,
        )

    if gust_kmh is None:
        gust_cond = ConditionResult(
            key="gust_ok",
            state=ConditionState.UNKNOWN,
            threshold=gust_max_kmh,
            reason=reasons.get("gust", "unavailable"),
        )
    else:
        gust_cond = ConditionResult(
            key="gust_ok",
            state=tri_from_bool(gust_kmh <= gust_max_kmh),
            value=gust_kmh,
            threshold=gust_max_kmh,
        )

    falls_state, falls_conditions = _forecast_falls(forecast_1h, forecast_2h, outdoor, reasons)
    warning_cond = _not_warning_condition(weather_warning, reasons)
    state = tri_and(wind_cond.state, gust_cond.state, falls_state, warning_cond.state)
    conditions = (
        wind_cond,
        gust_cond,
        *falls_conditions,
        warning_cond,
        ConditionResult(key="wind_cooling_stable_raw", state=state),
    )
    return state, conditions


def _solar_load_low(
    situation: WindowSituation, settings: RuleSettings
) -> tuple[ConditionState, tuple[ConditionResult, ...]]:
    poa_total = situation.load.total_wm2 if situation.load is not None else None
    poa_low = _lt(
        "poa_total_below_150",
        poa_total,
        SOLAR_LOAD_LOW_POA_WM2,
        _missing(situation, "ghi"),
    )
    sun_low = _lt(
        "sun_elevation_below_12",
        situation.sun_elevation_deg,
        SOLAR_LOAD_LOW_SUN_ELEVATION_DEG,
        "unavailable",
    )
    hour_state = tri_from_bool(situation.local_hour >= EVENING_FORECAST_HOUR)
    hour_cond = ConditionResult(
        key="evening_hour",
        state=hour_state,
        value=float(situation.local_hour),
        threshold=float(EVENING_FORECAST_HOUR),
    )
    falls_state, falls_conditions = _forecast_falls(
        situation.forecast_1h, situation.forecast_2h, situation.outdoor, situation.unavailable
    )
    evening_state = tri_and(hour_state, falls_state)
    evening_cond = ConditionResult(key="evening_forecast_falls", state=evening_state)
    state = tri_or(poa_low.state, sun_low.state, evening_state)
    conditions = (
        poa_low,
        sun_low,
        hour_cond,
        *falls_conditions,
        evening_cond,
        ConditionResult(key="solar_load_low", state=state),
    )
    return state, conditions


def _forecast_bald_passend(
    situation: WindowSituation, settings: RuleSettings
) -> tuple[ConditionState, tuple[ConditionResult, ...]]:
    indoor_valid = _indoor_valid(situation)
    indoor = situation.indoor

    if situation.forecast_1h is None or indoor is None:
        fc1 = ConditionResult(
            key="forecast_1h_soon_enough",
            state=ConditionState.UNKNOWN,
            value=situation.forecast_1h,
            threshold=None if indoor is None else indoor + settings.wind_temp_tol,
            reason=(
                _missing(situation, "forecast_1h")
                if situation.forecast_1h is None
                else _missing(situation, "indoor")
            ),
        )
    else:
        threshold1 = indoor + settings.wind_temp_tol
        fc1 = ConditionResult(
            key="forecast_1h_soon_enough",
            state=tri_from_bool(situation.forecast_1h <= threshold1),
            value=situation.forecast_1h,
            threshold=threshold1,
        )

    if situation.forecast_2h is None or indoor is None:
        fc2 = ConditionResult(
            key="forecast_2h_soon_enough",
            state=ConditionState.UNKNOWN,
            value=situation.forecast_2h,
            threshold=indoor,
            reason=(
                _missing(situation, "forecast_2h")
                if situation.forecast_2h is None
                else _missing(situation, "indoor")
            ),
        )
    else:
        fc2 = ConditionResult(
            key="forecast_2h_soon_enough",
            state=tri_from_bool(situation.forecast_2h <= indoor),
            value=situation.forecast_2h,
            threshold=indoor,
        )

    state = tri_and(indoor_valid.state, tri_or(fc1.state, fc2.state))
    conditions = (
        indoor_valid,
        fc1,
        fc2,
        ConditionResult(key="forecast_soon_suitable", state=state),
    )
    return state, conditions


def _wind_time_condition(
    situation: WindowSituation,
) -> tuple[ConditionState, tuple[ConditionResult, ...]]:
    hour_state = tri_from_bool(situation.local_hour >= WIND_OPPORTUNITY_EVENING_HOUR)
    hour_cond = ConditionResult(
        key="evening_hour_17",
        state=hour_state,
        value=float(situation.local_hour),
        threshold=float(WIND_OPPORTUNITY_EVENING_HOUR),
    )

    peak = situation.daily_high_peak_at
    if peak is None:
        peak_cond = ConditionResult(
            key="peak_passed",
            state=ConditionState.UNKNOWN,
            threshold=situation.now_timestamp,
            reason=_missing(situation, "daily_high_peak_at"),
        )
    else:
        peak_passed = peak > 0.0 and peak < situation.now_timestamp
        peak_cond = ConditionResult(
            key="peak_passed",
            state=tri_from_bool(peak_passed),
            value=peak,
            threshold=situation.now_timestamp,
            reason=None if peak > 0.0 else "no_peak_timestamp",
        )

    sun_state = tri_from_bool(situation.sun_elevation_deg < WIND_OPPORTUNITY_SUN_ELEVATION_DEG)
    sun_cond = ConditionResult(
        key="sun_below_20",
        state=sun_state,
        value=situation.sun_elevation_deg,
        threshold=WIND_OPPORTUNITY_SUN_ELEVATION_DEG,
    )

    state = tri_or(hour_state, peak_cond.state, sun_state)
    conditions = (
        hour_cond,
        peak_cond,
        sun_cond,
        ConditionResult(key="evening_or_peak_or_low_sun", state=state),
    )
    return state, conditions


def _cooling_release(
    situation: WindowSituation, settings: RuleSettings
) -> tuple[ConditionState, tuple[ConditionResult, ...]]:
    indoor_valid = _indoor_valid(situation)
    falls_state, falls_conditions = _forecast_falls(
        situation.forecast_1h, situation.forecast_2h, situation.outdoor, situation.unavailable
    )

    if situation.indoor is None:
        outdoor_cooler = ConditionResult(
            key="outdoor_below_indoor_minus_hysterese",
            state=ConditionState.UNKNOWN,
            value=situation.outdoor,
            reason=_missing(situation, "indoor"),
        )
    else:
        threshold = situation.indoor - settings.hysterese
        outdoor_cooler = _lt(
            "outdoor_below_indoor_minus_hysterese",
            situation.outdoor,
            threshold,
            _missing(situation, "outdoor"),
        )

    poa_total = situation.load.total_wm2 if situation.load is not None else None
    poa_below = _lt(
        "poa_total_below_cooling_release",
        poa_total,
        settings.cooling_release_threshold,
        _missing(situation, "ghi"),
    )
    state = tri_and(
        indoor_valid.state,
        falls_state,
        outdoor_cooler.state,
        poa_below.state,
    )
    conditions = (
        indoor_valid,
        *falls_conditions,
        outdoor_cooler,
        poa_below,
        ConditionResult(key="cooling_release", state=state),
    )
    return state, conditions


def _wind_opportunity(
    situation: WindowSituation, settings: RuleSettings
) -> tuple[ConditionState, ConditionState, tuple[ConditionResult, ...]]:
    if not settings.wind_cooling:
        disabled = ConditionResult(
            key="wind_cooling_enabled", state=ConditionState.FALSE, reason="disabled"
        )
        return ConditionState.FALSE, ConditionState.FALSE, (disabled,)

    raw_state, raw_conditions = evaluate_stability_raw(
        wind_kmh=situation.wind_kmh,
        gust_kmh=situation.gust_kmh,
        forecast_1h=situation.forecast_1h,
        forecast_2h=situation.forecast_2h,
        outdoor=situation.outdoor,
        weather_warning=situation.weather_warning,
        wind_min_kmh=settings.wind_min_kmh,
        gust_max_kmh=settings.gust_max_kmh,
        unavailable=situation.unavailable,
    )
    conditions: list[ConditionResult] = list(raw_conditions)
    if raw_state is ConditionState.UNKNOWN:
        conditions.append(
            ConditionResult(
                key="wind_cooling_stable",
                state=ConditionState.UNKNOWN,
                reason="stability_raw_unknown",
            )
        )
        return ConditionState.UNKNOWN, raw_state, tuple(conditions)
    if raw_state is ConditionState.FALSE:
        conditions.append(
            ConditionResult(
                key="wind_cooling_stable",
                state=ConditionState.FALSE,
                reason="stability_raw_false",
            )
        )
        return ConditionState.FALSE, raw_state, tuple(conditions)
    if not situation.wind_stable:
        conditions.append(
            ConditionResult(
                key="wind_cooling_stable",
                state=ConditionState.FALSE,
                reason="not_yet_stable",
            )
        )
        return ConditionState.FALSE, raw_state, tuple(conditions)

    conditions.append(ConditionResult(key="wind_cooling_stable", state=ConditionState.TRUE))
    solar_state, solar_conditions = _solar_load_low(situation, settings)
    soon_state, soon_conditions = _forecast_bald_passend(situation, settings)
    time_state, time_conditions = _wind_time_condition(situation)
    conditions.extend(solar_conditions)
    conditions.extend(soon_conditions)
    conditions.extend(time_conditions)
    state = tri_and(solar_state, soon_state, time_state)
    conditions.append(ConditionResult(key="wind_cooling_opportunity", state=state))
    return state, raw_state, tuple(conditions)


# ---------------------------------------------------------------------------
# Individual modes 0..7


def _mode0(situation: WindowSituation) -> ModeResult:
    if situation.maintenance is None:
        cond = ConditionResult(
            key="maintenance",
            state=ConditionState.UNKNOWN,
            reason=_missing(situation, "maintenance"),
        )
    else:
        cond = ConditionResult(
            key="maintenance",
            state=tri_from_bool(situation.maintenance),
            value=1.0 if situation.maintenance else 0.0,
        )
    return ModeResult(mode=0, code="maintenance", state=cond.state, conditions=(cond,))


def _mode1(situation: WindowSituation) -> ModeResult:
    if situation.weather_warning is None:
        cond = ConditionResult(
            key="weather_warning",
            state=ConditionState.UNKNOWN,
            reason=_missing(situation, "weather_warning"),
        )
    else:
        cond = ConditionResult(
            key="weather_warning",
            state=tri_from_bool(situation.weather_warning),
            value=1.0 if situation.weather_warning else 0.0,
        )
    return ModeResult(mode=1, code="weather_warning", state=cond.state, conditions=(cond,))


def _mode2(situation: WindowSituation, settings: RuleSettings) -> ModeResult:
    state, raw_state, conditions = _wind_opportunity(situation, settings)
    if settings.wind_cooling and raw_state is ConditionState.TRUE and situation.wind_stable:
        mandatory_missing = (
            situation.indoor is None
            or situation.outdoor is None
            or situation.wind_kmh is None
            or situation.gust_kmh is None
            or situation.weather_warning is None
            or situation.forecast_1h is None
            or situation.forecast_2h is None
            or situation.load is None
            or situation.load.total_wm2 is None
        )
        if mandatory_missing:
            state = ConditionState.UNKNOWN
            conditions = (
                *conditions,
                ConditionResult(
                    key="mandatory_inputs_complete",
                    state=ConditionState.UNKNOWN,
                    reason="mandatory_input_missing",
                ),
            )
    return ModeResult(mode=2, code="wind_cooling", state=state, conditions=conditions)


def _mode3(situation: WindowSituation, settings: RuleSettings) -> ModeResult:
    state, conditions = _cooling_release(situation, settings)
    load_ok = situation.load is not None and situation.load.total_wm2 is not None
    mandatory_missing = (
        situation.indoor is None
        or situation.forecast_1h is None
        or situation.forecast_2h is None
        or situation.outdoor is None
        or not load_ok
    )
    if mandatory_missing:
        state = ConditionState.UNKNOWN
    return ModeResult(mode=3, code="cooling_release", state=state, conditions=conditions)


def _mode4(situation: WindowSituation, settings: RuleSettings) -> ModeResult:
    load = situation.load
    ghi_reason = _missing(situation, "ghi")

    if load is None:
        visible_cond = ConditionResult(
            key="visible", state=ConditionState.UNKNOWN, reason=ghi_reason
        )
        kt_cond = ConditionResult(
            key="clearness_index",
            state=ConditionState.UNKNOWN,
            value=situation.kt,
            reason=ghi_reason,
        )
    else:
        visible = load.visible and load.shading_factor > 0.0
        visible_cond = ConditionResult(
            key="visible",
            state=tri_from_bool(visible),
            value=load.shading_factor,
            reason=None if visible else ("not_visible" if not load.visible else "fully_shaded"),
        )
        if situation.kt is None:
            kt_cond = ConditionResult(
                key="clearness_index",
                state=ConditionState.UNKNOWN,
                reason="clearness_index_unavailable",
            )
        else:
            kt_cond = ConditionResult(
                key="clearness_index",
                state=tri_from_bool(situation.kt > SOLAR_DIRECT_MIN_CLEARNESS),
                value=situation.kt,
                threshold=SOLAR_DIRECT_MIN_CLEARNESS,
            )

    if load is None or load.beam_wm2 is None:
        direct_cond = ConditionResult(
            key="poa_direct_above_threshold",
            state=ConditionState.UNKNOWN,
            threshold=settings.threshold_direct,
            reason=ghi_reason,
        )
        secondary_direct_cond = ConditionResult(
            key="poa_direct_above_60pct_threshold",
            state=ConditionState.UNKNOWN,
            threshold=SOLAR_DIRECT_SECONDARY_FACTOR * settings.threshold_direct,
            reason=ghi_reason,
        )
    else:
        secondary_threshold = SOLAR_DIRECT_SECONDARY_FACTOR * settings.threshold_direct
        direct_cond = ConditionResult(
            key="poa_direct_above_threshold",
            state=tri_from_bool(load.beam_wm2 > settings.threshold_direct),
            value=load.beam_wm2,
            threshold=settings.threshold_direct,
        )
        secondary_direct_cond = ConditionResult(
            key="poa_direct_above_60pct_threshold",
            state=tri_from_bool(load.beam_wm2 > secondary_threshold),
            value=load.beam_wm2,
            threshold=secondary_threshold,
        )

    if load is None or load.total_wm2 is None:
        total_cond = ConditionResult(
            key="poa_total_above_threshold",
            state=ConditionState.UNKNOWN,
            threshold=settings.threshold_direct,
            reason=ghi_reason,
        )
    else:
        total_cond = ConditionResult(
            key="poa_total_above_threshold",
            state=tri_from_bool(load.total_wm2 > settings.threshold_direct),
            value=load.total_wm2,
            threshold=settings.threshold_direct,
        )

    secondary_branch = tri_and(total_cond.state, secondary_direct_cond.state)
    branch_state = tri_or(direct_cond.state, secondary_branch)
    solar_load_state = tri_and(visible_cond.state, kt_cond.state, branch_state)

    threshold_a = settings.ziel_a - settings.preheat_margin
    indoor_cond = _gt(
        "indoor_above_ziel_a_preheat",
        situation.indoor,
        threshold_a,
        _missing(situation, "indoor"),
    )
    outdoor_cond = _gt(
        "outdoor_above_aussen_a",
        situation.outdoor,
        settings.temp_aussen_a,
        _missing(situation, "outdoor"),
    )
    thermal_state = tri_or(indoor_cond.state, outdoor_cond.state)

    cr_state, cr_conditions = _cooling_release(situation, settings)
    not_cr_state = tri_not(cr_state)

    conditions = (
        visible_cond,
        kt_cond,
        direct_cond,
        total_cond,
        secondary_direct_cond,
        ConditionResult(key="poa_branch", state=branch_state),
        ConditionResult(key="solar_direct_load", state=solar_load_state),
        indoor_cond,
        outdoor_cond,
        ConditionResult(key="thermal_criterion", state=thermal_state),
        *cr_conditions,
        ConditionResult(key="not_cooling_release", state=not_cr_state),
    )
    state = tri_and(solar_load_state, thermal_state, not_cr_state)
    load_missing = (
        load is None or load.total_wm2 is None or load.beam_wm2 is None or situation.kt is None
    )
    if load_missing or thermal_state is ConditionState.UNKNOWN:
        state = ConditionState.UNKNOWN
    return ModeResult(mode=4, code="solar_direct", state=state, conditions=conditions)


def _mode5(situation: WindowSituation, settings: RuleSettings) -> ModeResult:
    if not settings.scenario_b:
        return ModeResult(
            mode=5,
            code="diffuse_heat",
            state=ConditionState.FALSE,
            conditions=(
                ConditionResult(
                    key="scenario_b_enabled",
                    state=ConditionState.FALSE,
                    reason="disabled",
                ),
            ),
        )
    load = situation.load
    if load is None:
        diffuse_cond = ConditionResult(
            key="diffuse_above_threshold",
            state=ConditionState.UNKNOWN,
            threshold=settings.threshold_diffuse,
            reason=_missing(situation, "ghi"),
        )
    else:
        diffuse_cond = ConditionResult(
            key="diffuse_above_threshold",
            state=tri_from_bool(load.diffuse_wm2 > settings.threshold_diffuse),
            value=load.diffuse_wm2,
            threshold=settings.threshold_diffuse,
        )
    indoor_cond = _gt(
        "indoor_above_ziel_b",
        situation.indoor,
        settings.ziel_b,
        _missing(situation, "indoor"),
    )
    outdoor_cond = _gt(
        "outdoor_above_aussen_b",
        situation.outdoor,
        settings.temp_aussen_b,
        _missing(situation, "outdoor"),
    )
    cr_state, cr_conditions = _cooling_release(situation, settings)
    not_cr_state = tri_not(cr_state)
    state = tri_and(
        diffuse_cond.state,
        indoor_cond.state,
        outdoor_cond.state,
        not_cr_state,
    )
    mandatory_missing = load is None or situation.indoor is None or situation.outdoor is None
    if mandatory_missing:
        state = ConditionState.UNKNOWN
    conditions = (
        diffuse_cond,
        indoor_cond,
        outdoor_cond,
        *cr_conditions,
        ConditionResult(key="not_cooling_release", state=not_cr_state),
    )
    return ModeResult(mode=5, code="diffuse_heat", state=state, conditions=conditions)


def _mode6(situation: WindowSituation, settings: RuleSettings) -> ModeResult:
    if not settings.scenario_c:
        return ModeResult(
            mode=6,
            code="heatday_solar",
            state=ConditionState.FALSE,
            conditions=(
                ConditionResult(
                    key="scenario_c_enabled",
                    state=ConditionState.FALSE,
                    reason="disabled",
                ),
            ),
        )
    load = situation.load
    if load is None or load.total_wm2 is None:
        poa_cond = ConditionResult(
            key="poa_total_above_threshold_c",
            state=ConditionState.UNKNOWN,
            threshold=settings.threshold_c,
            reason=_missing(situation, "ghi"),
        )
    else:
        poa_cond = ConditionResult(
            key="poa_total_above_threshold_c",
            state=tri_from_bool(load.total_wm2 > settings.threshold_c),
            value=load.total_wm2,
            threshold=settings.threshold_c,
        )

    if situation.outdoor is None or situation.daily_high is None:
        reason = (
            _missing(situation, "outdoor")
            if situation.outdoor is None
            else _missing(situation, "daily_high")
        )
        relevant_cond = ConditionResult(
            key="relevant_temp_above_prognose_c",
            state=ConditionState.UNKNOWN,
            threshold=settings.temp_prognose_c,
            reason=reason,
        )
    else:
        relevant_temp = max(situation.outdoor, situation.daily_high)
        relevant_cond = ConditionResult(
            key="relevant_temp_above_prognose_c",
            state=tri_from_bool(relevant_temp > settings.temp_prognose_c),
            value=relevant_temp,
            threshold=settings.temp_prognose_c,
        )

    indoor_cond = _gt(
        "indoor_above_ziel_c",
        situation.indoor,
        settings.ziel_c,
        _missing(situation, "indoor"),
    )
    outdoor_cond = _gt(
        "outdoor_above_aussen_c",
        situation.outdoor,
        settings.temp_aussen_c,
        _missing(situation, "outdoor"),
    )
    hour_cond = ConditionResult(
        key="hour_at_or_after_start_hour",
        state=tri_from_bool(situation.local_hour >= settings.start_hour),
        value=float(situation.local_hour),
        threshold=float(settings.start_hour),
    )
    cr_state, cr_conditions = _cooling_release(situation, settings)
    not_cr_state = tri_not(cr_state)
    state = tri_and(
        relevant_cond.state,
        indoor_cond.state,
        outdoor_cond.state,
        hour_cond.state,
        poa_cond.state,
        not_cr_state,
    )
    mandatory_missing = (
        load is None
        or load.total_wm2 is None
        or situation.daily_high is None
        or situation.indoor is None
        or situation.outdoor is None
    )
    if mandatory_missing:
        state = ConditionState.UNKNOWN
    conditions = (
        relevant_cond,
        indoor_cond,
        outdoor_cond,
        hour_cond,
        poa_cond,
        *cr_conditions,
        ConditionResult(key="not_cooling_release", state=not_cr_state),
    )
    return ModeResult(mode=6, code="heatday_solar", state=state, conditions=conditions)


def _mode7(situation: WindowSituation, settings: RuleSettings) -> ModeResult:
    if not settings.thermal_protection:
        return ModeResult(
            mode=7,
            code="thermal_barrier",
            state=ConditionState.FALSE,
            conditions=(
                ConditionResult(
                    key="thermal_protection_enabled",
                    state=ConditionState.FALSE,
                    reason="disabled",
                ),
            ),
        )
    daily_high_cond = _gt(
        "daily_high_above_thermal_threshold",
        situation.daily_high,
        settings.thermal_forecast_threshold,
        _missing(situation, "daily_high"),
    )
    if situation.indoor is None:
        outdoor_cmp = ConditionResult(
            key="outdoor_above_indoor_plus_hysterese",
            state=ConditionState.UNKNOWN,
            value=situation.outdoor,
            reason=_missing(situation, "indoor"),
        )
    else:
        outdoor_cmp = _gt(
            "outdoor_above_indoor_plus_hysterese",
            situation.outdoor,
            situation.indoor + settings.hysterese,
            _missing(situation, "outdoor"),
        )
    indoor_min_cond = _gt(
        "indoor_above_thermal_min",
        situation.indoor,
        settings.thermal_indoor_min,
        _missing(situation, "indoor"),
    )
    cr_state, cr_conditions = _cooling_release(situation, settings)
    not_cr_state = tri_not(cr_state)
    wind_opp_state, _, _ = _wind_opportunity(situation, settings)
    not_wind_opp_state = tri_not(wind_opp_state)
    state = tri_and(
        daily_high_cond.state,
        outdoor_cmp.state,
        indoor_min_cond.state,
        not_cr_state,
        not_wind_opp_state,
    )
    mandatory_missing = (
        situation.daily_high is None or situation.outdoor is None or situation.indoor is None
    )
    if mandatory_missing:
        state = ConditionState.UNKNOWN
    conditions = (
        daily_high_cond,
        outdoor_cmp,
        indoor_min_cond,
        *cr_conditions,
        ConditionResult(key="not_cooling_release", state=not_cr_state),
        ConditionResult(key="wind_cooling_opportunity", state=wind_opp_state),
        ConditionResult(key="not_wind_cooling_opportunity", state=not_wind_opp_state),
    )
    return ModeResult(mode=7, code="thermal_barrier", state=state, conditions=conditions)


# ---------------------------------------------------------------------------
# Close-window formula and raw aggregation


def _close_window_raw(
    situation: WindowSituation,
    settings: RuleSettings,
    modes: tuple[ModeResult, ...],
) -> tuple[ConditionState, tuple[ConditionResult, ...], int | None]:
    m2, m3, m4, m5, m6, m7 = modes[2], modes[3], modes[4], modes[5], modes[6], modes[7]

    if situation.maintenance is None:
        not_maint_state = ConditionState.UNKNOWN
        not_maint = ConditionResult(
            key="not_maintenance",
            state=not_maint_state,
            reason=_missing(situation, "maintenance"),
        )
    else:
        not_maint_state = tri_from_bool(not situation.maintenance)
        not_maint = ConditionResult(key="not_maintenance", state=not_maint_state)
    if situation.weather_warning is None:
        not_warning_state = ConditionState.UNKNOWN
        not_warning = ConditionResult(
            key="not_weather_warning",
            state=not_warning_state,
            reason=_missing(situation, "weather_warning"),
        )
    else:
        not_warning_state = tri_from_bool(not situation.weather_warning)
        not_warning = ConditionResult(key="not_weather_warning", state=not_warning_state)

    ventilation_state = tri_or(m2.state, m3.state)
    not_ventilation_state = tri_not(ventilation_state)
    not_ventilation = ConditionResult(
        key="not_ventilation_recommended", state=not_ventilation_state
    )

    indoor_valid_state = (
        ConditionState.TRUE if situation.indoor is not None else ConditionState.UNKNOWN
    )
    indoor_valid = ConditionResult(
        key="indoor_valid",
        state=indoor_valid_state,
        value=situation.indoor,
        reason=None if situation.indoor is not None else _missing(situation, "indoor"),
    )
    if situation.indoor is None:
        outdoor_cmp = ConditionResult(
            key="outdoor_above_indoor_plus_hysterese",
            state=ConditionState.UNKNOWN,
            value=situation.outdoor,
            reason=_missing(situation, "indoor"),
        )
    else:
        threshold = situation.indoor + settings.hysterese
        if situation.outdoor is None:
            outdoor_cmp = ConditionResult(
                key="outdoor_above_indoor_plus_hysterese",
                state=ConditionState.UNKNOWN,
                threshold=threshold,
                reason=_missing(situation, "outdoor"),
            )
        else:
            outdoor_cmp = ConditionResult(
                key="outdoor_above_indoor_plus_hysterese",
                state=tri_from_bool(situation.outdoor > threshold),
                value=situation.outdoor,
                threshold=threshold,
            )

    protections_state = tri_or(m4.state, m5.state, m6.state)
    protection_branch = tri_and(indoor_valid_state, outdoor_cmp.state, protections_state)
    inner_state = tri_or(m7.state, protection_branch)
    state = tri_and(not_maint_state, not_warning_state, not_ventilation_state, inner_state)

    conditions = (
        not_maint,
        not_warning,
        not_ventilation,
        indoor_valid,
        outdoor_cmp,
        ConditionResult(key="thermal_barrier_protection", state=m7.state, reason=m7.code),
        ConditionResult(key="side_protections", state=protections_state),
        ConditionResult(key="protection_branch", state=protection_branch),
        ConditionResult(key="close_window_formula", state=state),
    )
    winner: int | None = None
    if state is ConditionState.TRUE:
        if m7.state is ConditionState.TRUE:
            winner = 7
        else:
            for mode_result in (m4, m5, m6):
                if mode_result.state is ConditionState.TRUE:
                    winner = mode_result.mode
                    break
    return state, conditions, winner


def _aggregate_for_early_gate(
    modes: tuple[ModeResult, ...],
) -> tuple[Decision, Reason] | None:
    m0, m1 = modes[0], modes[1]
    if m0.state is ConditionState.TRUE or m1.state is ConditionState.TRUE:
        if m0.state is ConditionState.TRUE:
            reason = Reason(
                code="maintenance",
                text_key="reason.maintenance",
                mode=0,
                conditions=m0.conditions,
            )
        else:
            reason = Reason(
                code="weather_warning",
                text_key="reason.weather_warning",
                mode=1,
                conditions=m1.conditions,
            )
        return Decision.OFF, reason
    if m0.state is ConditionState.UNKNOWN or m1.state is ConditionState.UNKNOWN:
        if m0.state is ConditionState.UNKNOWN:
            reason = Reason(
                code="maintenance",
                text_key="reason.maintenance",
                mode=0,
                conditions=m0.conditions,
            )
        else:
            reason = Reason(
                code="weather_warning",
                text_key="reason.weather_warning",
                mode=1,
                conditions=m1.conditions,
            )
        return Decision.UNKNOWN, reason
    return None


def evaluate_raw_rules(situation: WindowSituation, settings: RuleSettings) -> RawRuleEvaluation:
    """Evaluate modes 0..7 and derive raw (pre-debounce) decisions."""
    modes = (
        _mode0(situation),
        _mode1(situation),
        _mode2(situation, settings),
        _mode3(situation, settings),
        _mode4(situation, settings),
        _mode5(situation, settings),
        _mode6(situation, settings),
        _mode7(situation, settings),
    )
    early = _aggregate_for_early_gate(modes)
    if early is not None:
        decision, reason = early
        return RawRuleEvaluation(
            modes=modes,
            raw_decisions=dict.fromkeys(RuleKind, decision),
            raw_reasons=dict.fromkeys(RuleKind, reason),
        )

    m2, m3, m4, m5, m6, m7 = modes[2], modes[3], modes[4], modes[5], modes[6], modes[7]
    raw_decisions: dict[RuleKind, Decision] = {}
    raw_reasons: dict[RuleKind, Reason] = {}

    # Mode 2 -> WIND_COOLING channel.
    raw_decisions[RuleKind.WIND_COOLING] = tri_to_decision(m2.state)
    raw_reasons[RuleKind.WIND_COOLING] = Reason(
        code="wind_cooling",
        text_key="reason.wind_cooling",
        mode=2,
        conditions=m2.conditions,
    )

    # Mode 2 OR mode 3 -> VENTILATE.
    ventilation_state = tri_or(m2.state, m3.state)
    raw_decisions[RuleKind.VENTILATE] = tri_to_decision(ventilation_state)
    if m2.state is ConditionState.TRUE:
        vent_reason = Reason(
            code="wind_cooling",
            text_key="reason.wind_cooling",
            mode=2,
            conditions=m2.conditions,
        )
    elif m3.state is ConditionState.TRUE:
        vent_reason = Reason(
            code="cooling_release",
            text_key="reason.cooling_release",
            mode=3,
            conditions=m3.conditions,
        )
    elif m2.state is ConditionState.UNKNOWN:
        vent_reason = Reason(
            code="wind_cooling",
            text_key="reason.wind_cooling",
            mode=2,
            conditions=m2.conditions,
        )
    elif m3.state is ConditionState.UNKNOWN:
        vent_reason = Reason(
            code="cooling_release",
            text_key="reason.cooling_release",
            mode=3,
            conditions=m3.conditions,
        )
    else:
        vent_reason = Reason(
            code="none",
            text_key="reason.none",
            mode=None,
            conditions=(*m2.conditions, *m3.conditions),
        )
    raw_reasons[RuleKind.VENTILATE] = vent_reason

    # Shading aggregation.
    if m2.state is ConditionState.TRUE:
        shading_state = ConditionState.FALSE
        shading_reason = Reason(
            code="wind_cooling",
            text_key="reason.wind_cooling",
            mode=2,
            conditions=m2.conditions,
        )
    elif m3.state is ConditionState.TRUE:
        shading_state = ConditionState.FALSE
        shading_reason = Reason(
            code="cooling_release",
            text_key="reason.cooling_release",
            mode=3,
            conditions=m3.conditions,
        )
    else:
        true_shading = next(
            (mode for mode in (m4, m5, m6, m7) if mode.state is ConditionState.TRUE),
            None,
        )
        if true_shading is not None:
            shading_state = ConditionState.TRUE
            shading_reason = Reason(
                code=true_shading.code,
                text_key=f"reason.{true_shading.code}",
                mode=true_shading.mode,
                conditions=true_shading.conditions,
            )
        else:
            unknown_mode = next(
                (mode for mode in (m2, m3, m4, m5, m6, m7) if mode.state is ConditionState.UNKNOWN),
                None,
            )
            if unknown_mode is not None:
                shading_state = ConditionState.UNKNOWN
                shading_reason = Reason(
                    code=unknown_mode.code,
                    text_key=f"reason.{unknown_mode.code}",
                    mode=unknown_mode.mode,
                    conditions=unknown_mode.conditions,
                )
            else:
                shading_state = ConditionState.FALSE
                shading_reason = Reason(
                    code="none",
                    text_key="reason.none",
                    mode=None,
                    conditions=tuple(
                        condition
                        for mode in (m2, m3, m4, m5, m6, m7)
                        for condition in mode.conditions
                    ),
                )
    raw_decisions[RuleKind.SHADING] = tri_to_decision(shading_state)
    raw_reasons[RuleKind.SHADING] = shading_reason

    close_state, close_conditions, close_winner = _close_window_raw(situation, settings, modes)
    raw_decisions[RuleKind.CLOSE_WINDOW] = tri_to_decision(close_state)
    raw_reasons[RuleKind.CLOSE_WINDOW] = Reason(
        code="close_window",
        text_key="reason.close_window",
        mode=close_winner,
        conditions=close_conditions,
    )

    return RawRuleEvaluation(
        modes=modes,
        raw_decisions=raw_decisions,
        raw_reasons=raw_reasons,
    )
