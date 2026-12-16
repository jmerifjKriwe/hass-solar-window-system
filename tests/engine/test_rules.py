"""Tests for tri-state aggregation, debounce and wind stability in rules.py."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.solar_window_system.engine.rules import (
    ConditionState,
    Decision,
    RuleState,
    advance_debounce,
    advance_wind_stability,
    decision_to_tri,
    evaluate_stability_raw,
    tri_and,
    tri_from_bool,
    tri_not,
    tri_or,
    tri_to_decision,
)

NOW = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
T = ConditionState.TRUE
F = ConditionState.FALSE
U = ConditionState.UNKNOWN


def test_kleene_and_truth_table() -> None:
    assert tri_and(T, T) is T
    assert tri_and(T, F) is F
    assert tri_and(F, U) is F
    assert tri_and(U, T) is U
    assert tri_and(U, U) is U
    assert tri_and() is T


def test_kleene_or_truth_table() -> None:
    assert tri_or(F, F) is F
    assert tri_or(F, U) is U
    assert tri_or(T, U) is T
    assert tri_or(U, T) is T
    assert tri_or(U, U) is U
    assert tri_or() is F


def test_tri_not_and_decision_bridges() -> None:
    assert tri_not(T) is F
    assert tri_not(F) is T
    assert tri_not(U) is U
    assert tri_from_bool(True) is T
    assert tri_from_bool(False) is F
    assert tri_to_decision(T) is Decision.ON
    assert tri_to_decision(F) is Decision.OFF
    assert tri_to_decision(U) is Decision.UNKNOWN
    assert decision_to_tri(Decision.ON) is T
    assert decision_to_tri(Decision.OFF) is F
    assert decision_to_tri(Decision.UNKNOWN) is U


def test_debounce_on_delay_from_unconfirmed_state() -> None:
    start = advance_debounce(
        RuleState(), Decision.ON, NOW, timedelta(minutes=3), timedelta(minutes=5)
    )
    assert start.confirmed is None
    assert start.candidate is Decision.ON
    assert start.candidate_since == NOW

    before = advance_debounce(
        start,
        Decision.ON,
        NOW + timedelta(minutes=2, seconds=59),
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    assert before.confirmed is None
    assert before.candidate is Decision.ON

    confirmed = advance_debounce(
        before, Decision.ON, NOW + timedelta(minutes=3), timedelta(minutes=3), timedelta(minutes=5)
    )
    assert confirmed.confirmed is Decision.ON
    assert confirmed.confirmed_since == NOW + timedelta(minutes=3)
    assert confirmed.candidate is None
    assert confirmed.candidate_since is None


def test_debounce_off_delay_keeps_confirmed_until_elapsed() -> None:
    on_state = RuleState(
        confirmed=Decision.ON,
        confirmed_since=NOW,
        candidate=None,
        candidate_since=None,
    )
    candidate = advance_debounce(
        on_state,
        Decision.OFF,
        NOW + timedelta(minutes=1),
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    assert candidate.confirmed is Decision.ON
    assert candidate.candidate is Decision.OFF

    almost = advance_debounce(
        candidate,
        Decision.OFF,
        NOW + timedelta(minutes=1 + 4, seconds=59),
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    assert almost.confirmed is Decision.ON

    off_state = advance_debounce(
        almost,
        Decision.OFF,
        NOW + timedelta(minutes=6),
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    assert off_state.confirmed is Decision.OFF
    assert off_state.confirmed_since == NOW + timedelta(minutes=6)
    assert off_state.candidate is None


def test_debounce_unknown_clears_candidate_and_holds_confirmed() -> None:
    confirmed = RuleState(confirmed=Decision.ON, confirmed_since=NOW)
    candidate = advance_debounce(
        confirmed,
        Decision.OFF,
        NOW + timedelta(minutes=1),
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    assert candidate.candidate is Decision.OFF

    held = advance_debounce(
        candidate,
        Decision.UNKNOWN,
        NOW + timedelta(minutes=2),
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    assert held.confirmed is Decision.ON
    assert held.confirmed_since == NOW
    assert held.candidate is None
    assert held.candidate_since is None


def test_debounce_flap_does_not_confirm_and_zero_delay_confirms_immediately() -> None:
    state = advance_debounce(
        RuleState(), Decision.ON, NOW, timedelta(minutes=3), timedelta(minutes=5)
    )
    flap = advance_debounce(
        state, Decision.OFF, NOW + timedelta(minutes=1), timedelta(minutes=3), timedelta(minutes=5)
    )
    reset = advance_debounce(
        flap, Decision.ON, NOW + timedelta(minutes=2), timedelta(minutes=3), timedelta(minutes=5)
    )
    assert reset.confirmed is None
    assert reset.candidate is Decision.ON
    assert reset.candidate_since == NOW + timedelta(minutes=2)

    immediate = advance_debounce(RuleState(), Decision.ON, NOW, timedelta(0), timedelta(0))
    assert immediate.confirmed is Decision.ON
    assert immediate.confirmed_since == NOW


def test_debounce_across_dst_uses_absolute_utc_elapsed_time() -> None:
    berlin = ZoneInfo("Europe/Berlin")
    before_jump = datetime(2026, 3, 29, 1, 58, tzinfo=berlin)
    after_jump_two_minutes_later = datetime(2026, 3, 29, 3, 0, tzinfo=berlin)
    after_jump_three_minutes_later = datetime(2026, 3, 29, 3, 1, tzinfo=berlin)

    candidate = advance_debounce(
        RuleState(),
        Decision.ON,
        before_jump,
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    still_candidate = advance_debounce(
        candidate,
        Decision.ON,
        after_jump_two_minutes_later,
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    assert still_candidate.confirmed is None
    assert still_candidate.candidate_since == before_jump

    confirmed = advance_debounce(
        still_candidate,
        Decision.ON,
        after_jump_three_minutes_later,
        timedelta(minutes=3),
        timedelta(minutes=5),
    )
    assert confirmed.confirmed is Decision.ON


def test_debounce_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError):
        advance_debounce(
            RuleState(),
            Decision.ON,
            datetime(2026, 6, 21, 11, 30),
            timedelta(minutes=3),
            timedelta(minutes=5),
        )


def test_wind_stability_requires_full_delay_and_resets_on_false_or_unknown() -> None:
    delay = timedelta(minutes=10)
    since, stable = advance_wind_stability(T, None, False, NOW, delay)
    assert since == NOW
    assert stable is False

    same_since, still_unstable = advance_wind_stability(
        T, since, stable, NOW + timedelta(minutes=9), delay
    )
    assert same_since == NOW
    assert still_unstable is False

    _, now_stable = advance_wind_stability(
        T, since, still_unstable, NOW + timedelta(minutes=10), delay
    )
    assert now_stable is True

    reset_false = advance_wind_stability(F, since, now_stable, NOW + timedelta(minutes=11), delay)
    assert reset_false == (None, False)

    reset_unknown = advance_wind_stability(U, since, now_stable, NOW + timedelta(minutes=11), delay)
    assert reset_unknown == (None, False)


def test_wind_stability_zero_delay_is_immediately_stable() -> None:
    since, stable = advance_wind_stability(T, None, False, NOW, timedelta(0))
    assert since == NOW
    assert stable is True


def _stability(**overrides: object) -> ConditionState:
    values: dict[str, object] = {
        "wind_kmh": 10.0,
        "gust_kmh": 20.0,
        "forecast_1h": 18.0,
        "forecast_2h": 17.0,
        "outdoor": 20.0,
        "weather_warning": False,
        "wind_min_kmh": 8.0,
        "gust_max_kmh": 45.0,
    }
    values.update(overrides)
    state, _ = evaluate_stability_raw(**values)  # type: ignore[arg-type]
    return state


def test_stability_raw_condition() -> None:
    assert _stability() is T
    assert _stability(wind_kmh=5.0) is F
    assert _stability(gust_kmh=50.0) is F
    assert _stability(weather_warning=True) is F
    assert _stability(weather_warning=None) is U
    assert _stability(wind_kmh=None) is U
    assert _stability(forecast_1h=None, forecast_2h=None) is U
    assert _stability(forecast_1h=22.0, forecast_2h=23.0) is F
    # Second forecast term alone can make forecast_falls true even without outdoor.
    assert _stability(outdoor=None, forecast_1h=22.0, forecast_2h=21.0) is T


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module:
                roots.add(module.split(".")[0])
            elif node.level:
                # `from . import thermal` has no module; the aliases are modules.
                roots.update(alias.name.split(".")[0] for alias in node.names)
    return roots


def test_imported_roots_sees_relative_module_imports(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text("from . import thermal\nfrom .model import Surface\n", encoding="utf-8")

    roots = _imported_roots(source)

    assert "thermal" in roots
    assert "Surface" not in roots


def test_rules_and_engine_do_not_import_thermal_model() -> None:
    engine_dir = (
        Path(__file__).resolve().parents[2] / "custom_components" / "solar_window_system" / "engine"
    )
    for name in ("rules.py", "engine.py"):
        assert "thermal" not in _imported_roots(engine_dir / name), name
