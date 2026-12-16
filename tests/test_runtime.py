"""Pure tests for DecisionRuntime: confirmed ownership, restore barrier, UNKNOWN."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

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
from custom_components.solar_window_system.engine.rules import (
    Decision,
    Reason,
    RuleKind,
    RuleState,
)
from custom_components.solar_window_system.engine.window import WindowGeometry
from custom_components.solar_window_system.runtime import DecisionRuntime, OutputChange

SITE = SiteConfig(latitude_deg=50.29, longitude_deg=8.87, timezone_name="Europe/Berlin")
DAY = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)
NIGHT = datetime(2026, 6, 21, 22, 0, tzinfo=UTC)
ON = Decision.ON
OFF = Decision.OFF
UNKNOWN = Decision.UNKNOWN


def make_window(window_id: str = "w1") -> WindowConfig:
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
        schwelle_poa_an=300.0,
        schwelle_poa_diffus=1000.0,
        schwelle_poa_c=1000.0,
        temp_innen_a=22.0,
        temp_innen_b=26.0,
        temp_innen_c=26.0,
        temp_aussen_a=30.0,
        temp_aussen_b=35.0,
        temp_aussen_c=35.0,
        temp_prognose_c=35.0,
    )


def make_config(*window_ids: str) -> SystemConfig:
    return SystemConfig(
        site=SITE,
        windows=tuple(make_window(wid) for wid in (window_ids or ("w1",))),
    )


def synthetic_result(
    config: SystemConfig,
    decisions: dict[tuple[str, RuleKind], Decision],
    *,
    raw: dict[tuple[str, RuleKind], Decision] | None = None,
    at: datetime = DAY,
) -> StepResult:
    raw = raw or {}
    rules_state: dict[tuple[str, RuleKind], RuleState] = {}
    windows: dict[str, WindowResult] = {}
    for window in config.windows:
        rule_results: dict[RuleKind, RuleResult] = {}
        for kind in RuleKind:
            key = (window.window_id, kind)
            decision = decisions.get(key, OFF)
            raw_decision = raw.get(key, UNKNOWN if decision is UNKNOWN else decision)
            confirmed = None if decision is UNKNOWN else decision
            rule_state = RuleState(
                confirmed=confirmed,
                confirmed_since=at if confirmed is not None else None,
            )
            rules_state[key] = rule_state
            rule_results[kind] = RuleResult(
                window_id=window.window_id,
                kind=kind,
                decision=decision,
                raw_decision=raw_decision,
                trace=Reason(code="test", text_key="reason.test", mode=None),
                load=None,
                rule_state=rule_state,
            )
        windows[window.window_id] = WindowResult(
            window_id=window.window_id, rules=rule_results, modes=(), load=None
        )
    state = EngineState(rules=rules_state, last_eval_at=at)
    return StepResult(
        evaluated_at=at,
        policy=Policy.LIVE,
        engine_state=state,
        windows=windows,
        not_live_equivalent=False,
        resolution_limited=False,
    )


def make_snapshot(
    now: datetime,
    *,
    values: dict[str, float] | None = None,
    drop: tuple[str, ...] = (),
) -> Snapshot:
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
    for wid in ("w1", "w2"):
        readings[indoor_temp_key(wid)] = ResolvedReading(
            value=20.0, quality=Quality.OK, source=Source.MEASURED, observed_at=now
        )
    for key, value in (values or {}).items():
        readings[key] = ResolvedReading(
            value=float(value), quality=Quality.OK, source=source_for(key), observed_at=now
        )
    for key in drop:
        readings.pop(key, None)
    return Snapshot(taken_at=now, readings=readings)


def shading_on_snapshot(now: datetime) -> Snapshot:
    return make_snapshot(now, values={indoor_temp_key("w1"): 24.0})


def shading_off_snapshot(now: datetime) -> Snapshot:
    return make_snapshot(
        now,
        values={indoor_temp_key("w1"): 15.0, KEY_TEMP_OUTDOOR: 15.0},
    )


def evaluate_step(runtime, config, snapshot, at):
    result = evaluate(snapshot, config, runtime.state, at, Policy.LIVE)
    changes = runtime.apply_result(result)
    return changes, result


def establish_shading_on(runtime, config, start):
    changes = ()
    for offset in (0, 2, 4):
        at = start + timedelta(minutes=offset)
        changes, _result = evaluate_step(runtime, config, shading_on_snapshot(at), at)
    assert runtime.confirmed("w1", RuleKind.SHADING) is ON
    assert OutputChange("w1", RuleKind.SHADING, ON) in changes
    return start + timedelta(minutes=4)


def test_apply_emits_on_first_confirmation_and_only_on_change() -> None:
    config = make_config()
    runtime = DecisionRuntime(config)
    assert runtime.last_raw_unknown is None
    assert runtime.confirmed("w1", RuleKind.SHADING) is None

    first = synthetic_result(config, {})
    changes = runtime.apply_result(first)
    assert set(changes) == {OutputChange("w1", kind, OFF) for kind in RuleKind}
    assert runtime.state is first.engine_state
    assert runtime.confirmed("w1", RuleKind.SHADING) is OFF
    assert runtime.confirmed_since("w1", RuleKind.SHADING) == DAY
    assert runtime.last_raw_unknown is False

    assert runtime.apply_result(synthetic_result(config, {})) == ()

    turned_on = synthetic_result(config, {("w1", RuleKind.SHADING): ON})
    assert runtime.apply_result(turned_on) == (OutputChange("w1", RuleKind.SHADING, ON),)
    assert runtime.apply_result(turned_on) == ()


def test_apply_unknown_never_emitted_and_last_written_held() -> None:
    config = make_config()
    runtime = DecisionRuntime(config)

    fresh_unknown = synthetic_result(config, {("w1", kind): UNKNOWN for kind in RuleKind})
    assert runtime.apply_result(fresh_unknown) == ()
    assert runtime.confirmed("w1", RuleKind.SHADING) is None

    on_result = synthetic_result(config, {("w1", RuleKind.SHADING): ON})
    assert OutputChange("w1", RuleKind.SHADING, ON) in runtime.apply_result(on_result)

    unknown_result = synthetic_result(config, {("w1", RuleKind.SHADING): UNKNOWN})
    changes = runtime.apply_result(unknown_result)
    assert all(change.decision is not UNKNOWN for change in changes)
    assert ("w1", RuleKind.SHADING) not in {(c.window_id, c.kind) for c in changes}
    assert runtime.apply_result(on_result) == ()


def test_restore_equal_decision_emits_no_change_on_apply() -> None:
    config = make_config()
    runtime = DecisionRuntime(config)
    runtime.restore("w1", RuleKind.SHADING, ON, DAY)
    runtime.restore("w1", RuleKind.CLOSE_WINDOW, OFF, DAY)

    result = synthetic_result(
        config,
        {("w1", RuleKind.SHADING): ON, ("w1", RuleKind.CLOSE_WINDOW): OFF},
    )
    changes = runtime.apply_result(result)
    assert set(changes) == {
        OutputChange("w1", RuleKind.VENTILATE, OFF),
        OutputChange("w1", RuleKind.WIND_COOLING, OFF),
    }


def test_restore_sets_confirmed_clears_candidate_and_rejects_unknown() -> None:
    config = make_config()
    runtime = DecisionRuntime(config)
    changes, _result = evaluate_step(runtime, config, shading_on_snapshot(DAY), DAY)
    candidate = runtime.state.rule_state("w1", RuleKind.SHADING)
    assert candidate.confirmed is None
    assert candidate.candidate is ON
    assert changes == ()

    restored_at = DAY + timedelta(minutes=1)
    runtime.restore("w1", RuleKind.SHADING, OFF, restored_at)
    state = runtime.state.rule_state("w1", RuleKind.SHADING)
    assert state.confirmed is OFF
    assert state.confirmed_since == restored_at
    assert state.candidate is None
    assert state.candidate_since is None
    assert runtime.confirmed("w1", RuleKind.SHADING) is OFF
    assert runtime.confirmed_since("w1", RuleKind.SHADING) == restored_at

    with pytest.raises(ValueError):
        runtime.restore("w1", RuleKind.SHADING, UNKNOWN, restored_at)


def test_restore_barrier_completes_only_after_all_expected_keys() -> None:
    # Sync wrapper with asyncio.run so this pure test also runs under a bare
    # interpreter without pytest-asyncio.
    async def _run() -> None:
        config = make_config("w1", "w2")
        runtime = DecisionRuntime(config)
        keys = [(window.window_id, kind) for window in config.windows for kind in RuleKind]
        assert len(keys) == 8

        assert await runtime.wait_restored(0.02) is False
        for key in keys[:-1]:
            runtime.mark_restored(*key)
        assert await runtime.wait_restored(0.02) is False
        assert runtime.confirmed(*keys[0]) is None

        runtime.restore(keys[-1][0], keys[-1][1], ON, DAY)
        assert await runtime.wait_restored(1.0) is True
        assert await runtime.wait_restored(0.0) is True

    asyncio.run(_run())


def test_last_raw_unknown_tracking() -> None:
    config = make_config()
    runtime = DecisionRuntime(config)
    assert runtime.last_raw_unknown is None

    unknowns = synthetic_result(config, {}, raw={("w1", RuleKind.VENTILATE): UNKNOWN})
    runtime.apply_result(unknowns)
    assert runtime.last_raw_unknown is True

    runtime.apply_result(synthetic_result(config, {}))
    assert runtime.last_raw_unknown is False


def test_unknown_snapshot_never_emits_and_leaves_confirmed_none() -> None:
    config = make_config()
    runtime = DecisionRuntime(config)
    snapshot = make_snapshot(DAY, drop=(KEY_MAINTENANCE,))
    changes, result = evaluate_step(runtime, config, snapshot, DAY)
    assert all(
        rule.raw_decision is UNKNOWN
        for window in result.windows.values()
        for rule in window.rules.values()
    )
    assert changes == ()
    assert runtime.confirmed("w1", RuleKind.SHADING) is None
    assert runtime.last_raw_unknown is True


def test_night_off_after_debounce_via_evaluate_and_runtime() -> None:
    config = make_config()
    runtime = DecisionRuntime(config)
    establish_shading_on(runtime, config, DAY)

    for offset in (0, 2, 4):
        at = NIGHT + timedelta(minutes=offset)
        changes, result = evaluate_step(runtime, config, Snapshot(taken_at=at, readings={}), at)
        assert result.windows["w1"].rules[RuleKind.SHADING].raw_decision is OFF
        assert runtime.confirmed("w1", RuleKind.SHADING) is ON
        assert ("w1", RuleKind.SHADING) not in {(c.window_id, c.kind) for c in changes}

    at = NIGHT + timedelta(minutes=6)
    changes, _result = evaluate_step(runtime, config, Snapshot(taken_at=at, readings={}), at)
    assert OutputChange("w1", RuleKind.SHADING, OFF) in changes
    assert runtime.confirmed("w1", RuleKind.SHADING) is OFF
    assert runtime.last_raw_unknown is False


def test_return_from_unknown_requires_new_stability() -> None:
    config = make_config()
    runtime = DecisionRuntime(config)
    last_on_at = establish_shading_on(runtime, config, DAY)

    for offset in (6, 8, 10):
        at = DAY + timedelta(minutes=offset)
        changes, _ = evaluate_step(runtime, config, shading_off_snapshot(at), at)
        assert runtime.confirmed("w1", RuleKind.SHADING) is ON
        assert ("w1", RuleKind.SHADING) not in {(c.window_id, c.kind) for c in changes}

    unknown_at = last_on_at + timedelta(minutes=8)
    changes, _ = evaluate_step(
        runtime,
        config,
        make_snapshot(unknown_at, drop=(KEY_MAINTENANCE,)),
        unknown_at,
    )
    assert changes == ()
    assert runtime.confirmed("w1", RuleKind.SHADING) is ON
    assert runtime.last_raw_unknown is True

    for offset in (14, 16, 18):
        at = DAY + timedelta(minutes=offset)
        changes, _ = evaluate_step(runtime, config, shading_off_snapshot(at), at)
        assert runtime.confirmed("w1", RuleKind.SHADING) is ON
        assert ("w1", RuleKind.SHADING) not in {(c.window_id, c.kind) for c in changes}

    at = DAY + timedelta(minutes=20)
    changes, _ = evaluate_step(runtime, config, shading_off_snapshot(at), at)
    assert OutputChange("w1", RuleKind.SHADING, OFF) in changes
    assert runtime.confirmed("w1", RuleKind.SHADING) is OFF
    assert runtime.last_raw_unknown is False


def test_replace_config_preserves_surviving_state_and_last_written() -> None:
    config = make_config("w1", "w2")
    runtime = DecisionRuntime(config)
    assert runtime.config_revision == 0

    # w1 SHADING confirmed ON (last_written ON), w2 VENTILATE raw UNKNOWN.
    runtime.apply_result(
        synthetic_result(
            config,
            {("w1", RuleKind.SHADING): ON, ("w2", RuleKind.VENTILATE): ON},
            raw={("w2", RuleKind.WIND_COOLING): UNKNOWN},
        )
    )
    assert runtime.last_raw_unknown is True
    assert runtime.restore_complete is False

    new_config = make_config("w1", "w3")
    runtime.replace_config(new_config, revision=7)

    assert runtime.config is new_config
    assert runtime.config_revision == 7
    # Surviving channel state preserved, removed dropped, new channel fresh.
    assert runtime.confirmed("w1", RuleKind.SHADING) is ON
    assert runtime.confirmed_since("w1", RuleKind.SHADING) == DAY
    assert ("w2", RuleKind.SHADING) not in runtime.state.rules
    assert runtime.confirmed("w3", RuleKind.SHADING) is None
    # Live-apply semantics: barrier complete, last_raw_unknown kept.
    assert runtime.restore_complete is True
    assert runtime.last_raw_unknown is True

    # last_written preserved for the surviving channel: re-applying ON for
    # w1 SHADING emits no change, while fresh w3 channels do.
    changes = runtime.apply_result(synthetic_result(new_config, {("w1", RuleKind.SHADING): ON}))
    assert ("w1", RuleKind.SHADING) not in {(c.window_id, c.kind) for c in changes}
    assert ("w3", RuleKind.SHADING) in {(c.window_id, c.kind) for c in changes}

    # replace_config without a revision keeps the current revision.
    runtime.replace_config(new_config)
    assert runtime.config_revision == 7


def test_replace_config_drops_removed_last_written() -> None:
    config = make_config("w1", "w2")
    runtime = DecisionRuntime(config, revision=3)
    assert runtime.config_revision == 3
    runtime.apply_result(synthetic_result(config, {("w2", RuleKind.SHADING): ON}))

    runtime.replace_config(make_config("w1"))
    assert ("w2", RuleKind.SHADING) not in runtime.state.rules

    # Re-adding w2 starts fresh: its ON is emitted as a new change.
    readded = make_config("w1", "w2")
    runtime.replace_config(readded)
    changes = runtime.apply_result(synthetic_result(readded, {("w2", RuleKind.SHADING): ON}))
    assert OutputChange("w2", RuleKind.SHADING, ON) in changes


def test_reload_required_tracks_registered_window_ids() -> None:
    config = make_config("w1")
    runtime = DecisionRuntime(config)
    # Before platform registration the registered set is empty.
    assert runtime.reload_required is True
    assert runtime.registered_window_ids == frozenset()

    runtime.register_window_ids(("w1",))
    assert runtime.reload_required is False
    assert runtime.registered_window_ids == frozenset({"w1"})

    # Structural add via replace_config without re-registration: required.
    runtime.replace_config(make_config("w1", "w2"))
    assert runtime.reload_required is True

    # Simulating reload / re-registration of the new platform set clears it.
    runtime.register_window_ids(("w1", "w2"))
    assert runtime.reload_required is False

    # Removal is structural too.
    runtime.replace_config(make_config("w1"))
    assert runtime.reload_required is True
    runtime.register_window("w2")  # adding a stale id also mismatches
    assert runtime.reload_required is True
    runtime.register_window_ids(("w1",))
    assert runtime.reload_required is False


def test_replace_config_barrier_complete_is_awaitable() -> None:
    # Sync wrapper with asyncio.run so this pure test also runs under a bare
    # interpreter without pytest-asyncio (same pattern as the barrier test).
    async def _run() -> None:
        runtime = DecisionRuntime(make_config("w1", "w2"))
        assert await runtime.wait_restored(0.02) is False
        runtime.replace_config(make_config("w1"))
        assert await runtime.wait_restored(0.5) is True

    asyncio.run(_run())


def test_restore_and_barrier_reject_keys_outside_config() -> None:
    runtime = DecisionRuntime(make_config())
    with pytest.raises(ValueError, match="not part of the current config"):
        runtime.restore("ghost", RuleKind.SHADING, ON, DAY)
    with pytest.raises(ValueError, match="not part of the current config"):
        runtime.mark_restored("ghost", RuleKind.SHADING)
    assert runtime.state.rules == {}

    runtime.replace_config(make_config("w2"))
    with pytest.raises(ValueError, match="not part of the current config"):
        runtime.restore("w1", RuleKind.SHADING, ON, DAY)
