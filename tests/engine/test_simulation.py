"""Pure tests for engine.simulation: series threading, spacing adaptation, diff."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from custom_components.solar_window_system.engine.engine import (
    EngineState,
    Policy,
    RuleResult,
    StepResult,
    SystemConfig,
    WindowConfig,
    WindowResult,
    evaluate,
)
from custom_components.solar_window_system.engine.model import (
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
    indoor_temp_key,
)
from custom_components.solar_window_system.engine.rules import Decision, Reason, RuleKind, RuleState
from custom_components.solar_window_system.engine.simulation import (
    SimulationRun,
    diff_runs,
    run_series,
)
from custom_components.solar_window_system.engine.window import WindowGeometry

SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
DAY = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
ON = Decision.ON
OFF = Decision.OFF
UNKNOWN = Decision.UNKNOWN


def make_window(window_id: str = "w1", **overrides) -> WindowConfig:
    return WindowConfig(
        window_id=window_id,
        name=f"Window {window_id}",
        geometry=WindowGeometry(
            window_id=window_id,
            azimuth_deg=180.0,
            width_m=1.2,
            height_m=1.0,
            frame_width_m=0.125,
        ),
        schwelle_poa_an=overrides.pop("schwelle_poa_an", 300.0),
        schwelle_poa_diffus=1000.0,
        schwelle_poa_c=1000.0,
        temp_innen_a=22.0,
        temp_innen_b=26.0,
        temp_innen_c=26.0,
        temp_aussen_a=30.0,
        temp_aussen_b=35.0,
        temp_aussen_c=35.0,
        temp_prognose_c=35.0,
        **overrides,
    )


def make_config(**overrides) -> SystemConfig:
    return SystemConfig(site=SITE, windows=(make_window("w1"),), **overrides)


def make_snapshot(now: datetime, *, indoor: float = 24.0) -> Snapshot:
    defaults: dict[str, float] = {
        KEY_GHI: 800.0,
        KEY_DHI: 100.0,
        KEY_TEMP_OUTDOOR: 20.0,
        KEY_WIND_KMH: 5.0,
        KEY_GUST_KMH: 10.0,
        KEY_FORECAST_1H: 22.0,
        KEY_FORECAST_2H: 23.0,
        KEY_DAILY_HIGH: 25.0,
        KEY_DAILY_HIGH_PEAK_AT: now.timestamp() + 3600.0,
        KEY_WEATHER_WARNING: 0.0,
        KEY_MAINTENANCE: 0.0,
    }

    def source_for(key: str) -> Source:
        if key in (KEY_FORECAST_1H, KEY_FORECAST_2H, KEY_DAILY_HIGH, KEY_DAILY_HIGH_PEAK_AT):
            return Source.FORECAST
        if key in (KEY_WEATHER_WARNING, KEY_MAINTENANCE):
            return Source.EXTERNAL
        return Source.MEASURED

    readings: dict[str, ResolvedReading] = {
        key: ResolvedReading(
            value=value, quality=Quality.OK, source=source_for(key), observed_at=now
        )
        for key, value in defaults.items()
    }
    readings[indoor_temp_key("w1")] = ResolvedReading(
        value=indoor, quality=Quality.OK, source=Source.MEASURED, observed_at=now
    )
    return Snapshot(taken_at=now, readings=readings)


def hourly_series(count: int) -> tuple[Snapshot, ...]:
    return tuple(make_snapshot(DAY + timedelta(hours=i)) for i in range(count))


def synthetic_run(times, decisions: dict[RuleKind, list[Decision]]) -> SimulationRun:
    """Build a SimulationRun with hand-picked per-entry decisions (no evaluate)."""
    entries = []
    for index, at in enumerate(times):
        rules_state: dict[tuple[str, RuleKind], RuleState] = {}
        rule_results: dict[RuleKind, RuleResult] = {}
        for kind in RuleKind:
            decision = decisions[kind][index]
            state = RuleState(
                confirmed=None if decision is UNKNOWN else decision,
                confirmed_since=at if decision is not UNKNOWN else None,
            )
            rules_state[("w1", kind)] = state
            rule_results[kind] = RuleResult(
                window_id="w1",
                kind=kind,
                decision=decision,
                raw_decision=decision,
                trace=Reason(code="test", text_key="reason.test", mode=None),
                load=None,
                rule_state=state,
            )
        result = StepResult(
            evaluated_at=at,
            policy=Policy.REPLAY,
            engine_state=EngineState(rules=rules_state, last_eval_at=at),
            windows={"w1": WindowResult(window_id="w1", rules=rule_results, modes=(), load=None)},
            not_live_equivalent=True,
            resolution_limited=False,
        )
        entries.append((at, result))
    return SimulationRun(entries=tuple(entries), policy=Policy.REPLAY)


def test_run_series_threads_state_and_marks_replay_not_live_equivalent() -> None:
    config = make_config()
    snapshots = hourly_series(3)
    run = run_series(snapshots, config)

    assert tuple(at for at, _ in run.entries) == tuple(s.taken_at for s in snapshots)
    assert run.policy is Policy.REPLAY
    assert run.not_live_equivalent is True
    assert all(result.not_live_equivalent is True for _, result in run.entries)
    # Threading: the state of step N is the input state of step N+1, so the
    # decisions equal a manually threaded evaluation with the adapted
    # (hourly) eval interval run_series computes internally.
    manual_state = EngineState()
    manual_results = []
    adapted = replace(config, eval_interval=timedelta(hours=1))
    for snapshot in snapshots:
        result = evaluate(snapshot, adapted, manual_state, snapshot.taken_at, Policy.REPLAY)
        manual_results.append(result)
        manual_state = result.engine_state
    assert [r.windows["w1"].rules[RuleKind.SHADING].decision for _, r in run.entries] == [
        r.windows["w1"].rules[RuleKind.SHADING].decision for r in manual_results
    ]


def test_run_series_hourly_spacing_does_not_reset_debounce_candidate() -> None:
    # eval_interval is 120 s, debounce_shading_on is 3 min. Without adaptation
    # an hourly step is a "jump" (> 3 * eval_interval) and the candidate would
    # restart at every step, never confirming. With adaptation to the hourly
    # series spacing the candidate survives and confirms at the second entry.
    config = make_config()
    assert config.eval_interval == timedelta(seconds=120)
    run = run_series(hourly_series(3), config)

    decisions = [r.windows["w1"].rules[RuleKind.SHADING].decision for _, r in run.entries]
    assert decisions[0] is UNKNOWN  # candidate started, 3 min debounce pending
    assert decisions[1] is ON  # candidate kept across the hourly jump
    assert decisions[2] is ON
    assert run.resolution_limited is True


def test_resolution_limited_for_fine_series_is_false() -> None:
    config = make_config()
    snapshots = tuple(make_snapshot(DAY + timedelta(minutes=2 * i)) for i in range(3))
    run = run_series(snapshots, config)
    assert run.resolution_limited is False
    assert all(result.resolution_limited is False for _, result in run.entries)


def test_resolution_limited_without_nonzero_debounce_is_false() -> None:
    zero = timedelta(0)
    config = make_config(
        debounce_shading_on=zero,
        debounce_shading_off=zero,
        debounce_close_window_on=zero,
        debounce_close_window_off=zero,
        debounce_ventilate_on=zero,
        debounce_ventilate_off=zero,
        debounce_wind_cooling_on=zero,
        debounce_wind_cooling_off=zero,
    )
    run = run_series(hourly_series(3), config)
    assert run.resolution_limited is False


def test_run_series_live_policy_is_live_equivalent() -> None:
    run = run_series(hourly_series(2), make_config(), policy=Policy.LIVE)
    assert run.not_live_equivalent is False
    assert all(result.not_live_equivalent is False for _, result in run.entries)


def test_run_series_empty_and_single() -> None:
    empty = run_series((), make_config())
    assert empty.entries == ()
    assert empty.resolution_limited is False

    single = run_series(hourly_series(1), make_config())
    assert len(single.entries) == 1
    assert single.resolution_limited is False

    diff = diff_runs(empty, empty)
    for rule_diff in diff.rules:
        assert rule_diff.on_seconds_before == 0.0
        assert rule_diff.on_seconds_after == 0.0
        assert rule_diff.intervals == ()


def test_diff_runs_hand_computed_durations_and_intervals() -> None:
    times = tuple(DAY + timedelta(seconds=600 * i) for i in range(4))
    others = {kind: [OFF] * 4 for kind in RuleKind if kind is not RuleKind.SHADING}
    before = synthetic_run(times, {RuleKind.SHADING: [ON, ON, OFF, ON], **others})
    after = synthetic_run(times, {RuleKind.SHADING: [OFF, ON, ON, ON], **others})

    diff = diff_runs(before, after)
    shading = diff.get("w1", RuleKind.SHADING)
    # Durations: entry i covers [t_i, t_{i+1}); the last entry covers nothing.
    # before ON at t0,t1 -> 600+600; after ON at t1,t2,t3 -> 600+600+0.
    assert shading.on_seconds_before == 1200.0
    assert shading.on_seconds_after == 1200.0
    assert shading.intervals == (
        (times[0], times[1], ON, OFF),
        (times[2], times[3], OFF, ON),
    )
    assert shading.truncated is False

    ventilate = diff.get("w1", RuleKind.VENTILATE)
    assert ventilate.on_seconds_before == 0.0
    assert ventilate.on_seconds_after == 0.0
    assert ventilate.intervals == ()


def test_diff_runs_caps_intervals_at_500_with_truncated_flag() -> None:
    count = 503
    times = tuple(DAY + timedelta(seconds=60 * i) for i in range(count))
    before_decisions = [ON if i % 2 == 0 else OFF for i in range(count)]
    after_decisions = [OFF if d is ON else ON for d in before_decisions]
    others = {kind: [OFF] * count for kind in RuleKind if kind is not RuleKind.SHADING}
    before = synthetic_run(times, {RuleKind.SHADING: before_decisions, **others})
    after = synthetic_run(times, {RuleKind.SHADING: after_decisions, **others})

    shading = diff_runs(before, after).get("w1", RuleKind.SHADING)
    assert len(shading.intervals) == 500
    assert shading.truncated is True


def test_run_series_and_diff_are_deterministic() -> None:
    config = make_config()
    snapshots = hourly_series(3)
    first = run_series(snapshots, config)
    second = run_series(snapshots, config)
    assert first.entries == second.entries
    assert first.resolution_limited == second.resolution_limited

    other = run_series(snapshots, make_config())
    assert diff_runs(first, other) == diff_runs(first, second)


def test_run_series_respects_initial_state() -> None:
    config = make_config()
    # A pre-confirmed ON state at DAY with a raw-OFF snapshot hourly later:
    # debounce_off for shading is 5 min, adapted hourly spacing keeps the
    # candidate, so it confirms OFF at the second snapshot.
    now = DAY
    confirmed = RuleState(confirmed=ON, confirmed_since=now - timedelta(minutes=30))
    initial = EngineState(
        rules={("w1", RuleKind.SHADING): confirmed},
        last_eval_at=now - timedelta(hours=1),
    )
    snapshots = (
        make_snapshot(now, indoor=15.0),
        make_snapshot(now + timedelta(hours=1), indoor=15.0),
    )
    # indoor 15 with the outdoor default (20) may still be raw OFF via night/
    # modes; we only assert threading: the first entry keeps the confirmed ON
    # (candidate pending or raw UNKNOWN holds) rather than starting fresh.
    run = run_series(snapshots, config, initial_state=initial)
    first_state = run.entries[0][1].engine_state.rule_state("w1", RuleKind.SHADING)
    # Fresh start would have confirmed=None; the threaded start retains ON.
    assert first_state.confirmed is ON


def test_run_series_without_adaptation_keeps_config_eval_interval() -> None:
    # Pre-adapted chunked callers pass adapt_interval=False: hourly steps stay
    # jumps against the 120 s interval, so the candidate restarts every step.
    config = make_config()
    run = run_series(hourly_series(3), config, adapt_interval=False)

    decisions = [r.windows["w1"].rules[RuleKind.SHADING].decision for _, r in run.entries]
    assert decisions == [UNKNOWN, UNKNOWN, UNKNOWN]
    assert run.resolution_limited is True
