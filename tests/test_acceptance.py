"""Acceptance replay invariants (Task 9): policy checks over committed fixtures.

No expected shading decisions are pinned here. Every test drives the real
evaluate/run_series over archive fixtures parsed with
parse_archive_response and asserts policy invariants only (no radiation ->
no shading, night off, debounce, cool-day thermal criterion, gaps stay
UNKNOWN/held, REPLAY never LIVE, hourly resolution flag). The calibration
numbers themselves live in docs/ACCEPTANCE.md for owner review.
"""

from __future__ import annotations

import importlib.util
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from custom_components.solar_window_system.archive import (
    ARCHIVE_HOURLY_VARIABLES,
    parse_archive_response,
)
from custom_components.solar_window_system.engine.engine import (
    EngineState,
    Policy,
    evaluate,
)
from custom_components.solar_window_system.engine.model import (
    KEY_GHI,
    KEY_TEMP_OUTDOOR,
    Quality,
    ResolvedReading,
    Source,
    indoor_temp_key,
)
from custom_components.solar_window_system.engine.rules import ConditionState, Decision, RuleKind
from custom_components.solar_window_system.engine.simulation import (
    SimulationRun,
    diff_runs,
    run_series,
)
from custom_components.solar_window_system.engine.solar import sun_position

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures"

_spec = importlib.util.spec_from_file_location(
    "acceptance_report_support",
    REPO_ROOT / "scripts" / "generate_acceptance_report.py",
)
assert _spec is not None and _spec.loader is not None
report_support = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(report_support)

HOT_DATES = report_support.HOT_DATES


def hottest_hot_date() -> str:
    """Hot fixture date with the highest fetched hourly temperature maximum."""
    return max(HOT_DATES, key=lambda date: report_support.daily_maxima(date)[0])


def shading_of(result, window_id: str):
    return result.windows[window_id].rules[RuleKind.SHADING]


def test_reference_windows_fixture_parses_to_six_windows() -> None:
    fixture = json.loads((FIXTURE_DIR / "acceptance_windows.json").read_text(encoding="utf-8"))
    config = report_support.reference_config()

    expected_ids = [
        "eg_wz_sued1",
        "eg_atelier_west",
        "og_buero_ost",
        "eg_wz_nord",
        "og_kind1_sued",
        "og_allrum_west",
    ]
    assert [w["window_id"] for w in fixture["entry_data"]["windows"]] == expected_ids
    assert [w.window_id for w in config.windows] == expected_ids
    assert config.site.latitude_deg == 50.29
    assert config.site.longitude_deg == 8.87
    for window in config.windows:
        assert window.geometry.tilt_deg == 90.0
        assert window.kinderschutz is ("kind" in window.window_id)
    for window_id in expected_ids:
        assert fixture["metadata"]["window_sources"][window_id].startswith("lines ")


def test_archive_fixtures_are_complete_and_offline_reproducible() -> None:
    dates = report_support.fixture_dates()
    assert set(HOT_DATES) <= set(dates)
    cool = report_support.cool_date()
    assert cool in dates
    assert len(dates) == len(HOT_DATES) + 1

    for date in dates:
        payload = report_support.load_fixture_dict(date)
        hourly = payload["hourly"]
        assert len(hourly["time"]) == 24
        assert all(stamp.startswith(date) for stamp in hourly["time"])
        params = payload["metadata"]["fetch_params"]
        assert params["hourly"] == ARCHIVE_HOURLY_VARIABLES
        assert params["timezone"] == "UTC"
        assert params["latitude"] == 50.29
        assert params["longitude"] == 8.87
        assert params["start_date"] == date
        assert params["end_date"] == date

    cool_max_temp, cool_max_ghi = report_support.daily_maxima(cool)
    assert cool_max_temp <= 20.0
    assert cool_max_ghi >= 650.0


def test_no_shading_without_usable_radiation() -> None:
    date = hottest_hot_date()
    config = report_support.reference_config()
    snapshots = report_support.day_snapshots(date)
    midday = max(snapshots, key=lambda s: s.readings[KEY_GHI].value or 0.0)

    def drop_ghi(readings: dict) -> None:
        readings.pop(KEY_GHI)

    def null_ghi(readings: dict) -> None:
        readings[KEY_GHI] = ResolvedReading(
            value=None,
            quality=Quality.MISSING,
            source=Source.ARCHIVE,
            observed_at=midday.taken_at,
        )

    for mutate in (drop_ghi, null_ghi):
        readings = dict(midday.readings)
        mutate(readings)
        result = evaluate(
            replace(midday, readings=readings),
            config,
            EngineState(),
            midday.taken_at,
            Policy.REPLAY,
        )
        for window in config.windows:
            shading = shading_of(result, window.window_id)
            assert shading.raw_decision is not Decision.ON
            assert shading.decision is not Decision.ON

    blind = tuple(
        replace(
            snap,
            readings={
                **snap.readings,
                KEY_GHI: ResolvedReading(
                    value=None,
                    quality=Quality.MISSING,
                    source=Source.ARCHIVE,
                    observed_at=snap.taken_at,
                ),
            },
        )
        for snap in snapshots
    )
    run = run_series(blind, config, policy=Policy.REPLAY)
    for _, step in run.entries:
        for window in config.windows:
            shading = shading_of(step, window.window_id)
            assert shading.raw_decision is not Decision.ON
            assert shading.decision is not Decision.ON


def test_night_off_on_hottest_day() -> None:
    date = hottest_hot_date()
    config = report_support.reference_config()
    run = report_support.run_day(date, config, policy=Policy.REPLAY)

    previous_was_night = False
    for index, (taken_at, step) in enumerate(run.entries):
        is_night = sun_position(config.site, taken_at).elevation_deg < 5.0
        for window in config.windows:
            shading = shading_of(step, window.window_id)
            if is_night:
                assert shading.raw_decision is Decision.OFF
                if previous_was_night or index == 0:
                    # OFF debounce (5 min) has elapsed since the candidate
                    # started (hourly sampling); the very first entry of the
                    # run may still be UNKNOWN before any confirmation.
                    if index > 0:
                        assert shading.decision is Decision.OFF
                    else:
                        assert shading.decision is not Decision.ON
                # The first entry of each night block may still hold the
                # previous confirmed decision while the OFF candidate runs.
        previous_was_night = is_night


def test_debounce_no_flapping_on_hottest_day() -> None:
    date = hottest_hot_date()
    config = report_support.reference_config()
    run = report_support.run_day(date, config, policy=Policy.REPLAY)

    for window in config.windows:
        decisions = [(at, shading_of(step, window.window_id).decision) for at, step in run.entries]
        segments: list[tuple[object, object]] = []
        for at, decision in decisions:
            if segments and segments[-1][1] is decision:
                continue
            segments.append((at, decision))
        for (start, decision), (next_start, _) in zip(segments, segments[1:], strict=False):
            duration = next_start - start  # type: ignore[operator]
            if decision is Decision.ON:
                assert duration >= config.debounce_shading_on
            elif decision is Decision.OFF:
                assert duration >= config.debounce_shading_off
        # An A -> B -> A pattern is only flapping if the middle segment is
        # shorter than B's debounce delay; a full day cycle (OFF -> ON -> OFF
        # over hours) is the expected shape and passes by hours.
        segment_starts = [start for start, _ in segments] + [run.entries[-1][0]]
        for pos in range(1, len(segments) - 1):
            first, middle, third = (
                segments[pos - 1][1],
                segments[pos][1],
                segments[pos + 1][1],
            )
            if first is third and first is not middle:
                middle_duration = segment_starts[pos + 1] - segment_starts[pos]
                required = (
                    config.debounce_shading_on
                    if middle is Decision.ON
                    else config.debounce_shading_off
                )
                assert middle_duration >= required


def test_debounce_on_delay_with_real_archive_snapshot() -> None:
    date = hottest_hot_date()
    config = report_support.reference_config()
    snapshots = report_support.day_snapshots(date)
    run = report_support.run_day(date, config, policy=Policy.REPLAY)

    # Pick a raw-ON snapshot that stays raw-ON for the whole 3-minute probe
    # window (a borderline morning snapshot can flip its clearness condition
    # as the sun rises; that is data, not debounce behaviour).
    candidates = []
    for index, (_, step) in enumerate(run.entries):
        for window in config.windows:
            if shading_of(step, window.window_id).raw_decision is Decision.ON:
                candidates.append((index, window.window_id))
    assert candidates, "hottest day must contain a raw-ON shading snapshot (mode 4)"

    chosen = None
    for index, window_id in candidates:
        snapshot = snapshots[index]
        state = EngineState()
        probe = []
        for offset_minutes in (0, 1, 2, 3):
            now = snapshot.taken_at + timedelta(minutes=offset_minutes)
            step = evaluate(snapshot, config, state, now, Policy.REPLAY)
            state = step.engine_state
            probe.append(shading_of(step, window_id))
        if all(item.raw_decision is Decision.ON for item in probe):
            chosen = probe
            break
    assert chosen is not None
    decision_values = [item.decision for item in chosen]
    assert decision_values[:3] == [Decision.UNKNOWN] * 3
    assert decision_values[3] is Decision.ON


def test_cool_sunny_day_and_cool_synthetic_do_not_shade() -> None:
    config = report_support.reference_config()
    cool = report_support.cool_date()
    run = report_support.run_day(cool, config, policy=Policy.REPLAY)
    for _, step in run.entries:
        for window in config.windows:
            shading = shading_of(step, window.window_id)
            assert shading.raw_decision is not Decision.ON
            assert shading.decision is not Decision.ON

    snapshots = report_support.day_snapshots(hottest_hot_date())
    midday = max(snapshots, key=lambda s: s.readings[KEY_GHI].value or 0.0)
    assert (midday.readings[KEY_GHI].value or 0.0) >= 650.0
    readings = dict(midday.readings)
    readings[KEY_TEMP_OUTDOOR] = ResolvedReading(
        value=15.0,
        quality=Quality.OK,
        source=Source.ARCHIVE,
        observed_at=midday.taken_at,
    )
    result = evaluate(
        replace(midday, readings=readings), config, EngineState(), midday.taken_at, Policy.REPLAY
    )
    for window in config.windows:
        assert shading_of(result, window.window_id).raw_decision is not Decision.ON


def test_removed_hour_gap_is_never_invented() -> None:
    date = hottest_hot_date()
    payload = json.loads(json.dumps(report_support.load_fixture_dict(date)))
    hourly = payload["hourly"]
    ghi_values = [value or 0.0 for value in hourly["shortwave_radiation"]]
    removed_index = ghi_values.index(max(ghi_values))
    removed_taken_at = report_support.parse_day(date)[removed_index].at
    for values in hourly.values():
        del values[removed_index]

    timed = parse_archive_response(payload)
    assert len(timed) == 23
    assert all(entry.at != removed_taken_at for entry in timed)
    config = report_support.reference_config()
    snapshots = report_support.with_external_gates_off(timed)
    run = run_series(snapshots, config, policy=Policy.REPLAY)
    assert len(run.entries) == 23
    assert all(at != removed_taken_at for at, _ in run.entries)
    # Held ON through a later UNKNOWN entry is legitimate; invented ON is
    # not: every ON must trace back to a raw ON at this or a previous entry
    # with no intervening non-ON confirmed decision.
    previous_decisions = {window.window_id: None for window in config.windows}
    for _, step in run.entries:
        for window in config.windows:
            shading = shading_of(step, window.window_id)
            if shading.decision is Decision.ON:
                assert (
                    shading.raw_decision is Decision.ON
                    or previous_decisions[window.window_id] is Decision.ON
                )
            previous_decisions[window.window_id] = shading.decision


def test_missing_ghi_hour_holds_previous_decision() -> None:
    date = hottest_hot_date()
    payload = json.loads(json.dumps(report_support.load_fixture_dict(date)))
    hourly = payload["hourly"]
    ghi_values = [value or 0.0 for value in hourly["shortwave_radiation"]]
    missing_index = ghi_values.index(max(ghi_values))
    hourly["shortwave_radiation"][missing_index] = None

    snapshots = report_support.with_external_gates_off(parse_archive_response(payload))
    config = report_support.reference_config()
    run = run_series(snapshots, config, policy=Policy.REPLAY)

    previous_step = run.entries[missing_index - 1][1]
    missing_step = run.entries[missing_index][1]
    for window in config.windows:
        shading = shading_of(missing_step, window.window_id)
        assert shading.raw_decision is not Decision.ON
        assert shading.decision is shading_of(previous_step, window.window_id).decision


def test_missing_indoor_keeps_modes_unknown_mode4_only() -> None:
    config = report_support.reference_config()
    snapshots = report_support.day_snapshots(hottest_hot_date())
    for snapshot in snapshots:
        result = evaluate(snapshot, config, EngineState(), snapshot.taken_at, Policy.REPLAY)
        for window in config.windows:
            modes = {m.mode: m for m in result.windows[window.window_id].modes}
            for mode in (2, 3, 5, 6, 7):
                assert modes[mode].state is ConditionState.UNKNOWN
            shading = shading_of(result, window.window_id)
            if shading.raw_decision is Decision.ON:
                assert shading.trace.mode == 4


def test_pure_archive_without_gates_never_shades() -> None:
    config = report_support.reference_config()
    timed = report_support.parse_day(hottest_hot_date())
    snapshots = tuple(entry.snapshot for entry in timed)
    run = run_series(snapshots, config, policy=Policy.REPLAY)
    for _, step in run.entries:
        for window in config.windows:
            shading = shading_of(step, window.window_id)
            assert shading.raw_decision is not Decision.ON
            assert shading.decision is not Decision.ON


def test_replay_never_live() -> None:
    config = report_support.reference_config()
    snapshots = report_support.day_snapshots(hottest_hot_date())

    replay = run_series(snapshots, config, policy=Policy.REPLAY)
    live = run_series(snapshots, config, policy=Policy.LIVE)
    assert replay.not_live_equivalent is True
    assert live.not_live_equivalent is False

    saw_replay_on = False
    for _, step in replay.entries:
        for window in config.windows:
            if shading_of(step, window.window_id).decision is Decision.ON:
                saw_replay_on = True
    assert saw_replay_on

    for _, step in live.entries:
        for window in config.windows:
            shading = shading_of(step, window.window_id)
            assert shading.raw_decision is not Decision.ON
            assert shading.decision is not Decision.ON


def test_hourly_series_is_resolution_limited() -> None:
    config = report_support.reference_config()
    run = report_support.run_day(HOT_DATES[0], config, policy=Policy.REPLAY)
    assert run.resolution_limited is True
    assert run.median_spacing == timedelta(hours=1)
    assert run.not_live_equivalent is True
    assert all(step.resolution_limited for _, step in run.entries)


def test_report_reproduces_committed_acceptance_md() -> None:
    committed = (REPO_ROOT / "docs" / "ACCEPTANCE.md").read_text(encoding="utf-8")
    regenerated = report_support.build_report()
    assert regenerated == committed
    for date in report_support.fixture_dates():
        assert date in committed
    assert "not_live_equivalent" in committed
    assert "resolution_limited" in committed
    owner_section = committed.split("Owner-Freigabe", 1)[1]
    assert "- [ ]" in owner_section
    assert "- [x]" not in owner_section.lower()


def _confirmed_on_intervals(run, window_id: str):
    diff = diff_runs(run, SimulationRun(policy=Policy.REPLAY))
    rule_diff = diff.get(window_id, RuleKind.SHADING)
    return [
        (start, end)
        for start, end, before, after in rule_diff.intervals
        if before is Decision.ON and after is None and end > start
    ]


def test_report_renders_shading_intervals_and_raw_columns() -> None:
    report = report_support.build_report()
    assert "Raw-ON (h)" in report
    assert "UNKNOWN (bestätigt)" in report
    assert "Raw-UNKNOWN" in report
    assert "Beschattungsintervalle" in report

    config = report_support.reference_config()
    date = hottest_hot_date()
    run = report_support.run_day(date, config, policy=Policy.REPLAY)
    window_id = config.windows[0].window_id
    intervals = _confirmed_on_intervals(run, window_id)
    assert intervals
    assert f"| {date} | {window_id} |" in report
    for start, end in intervals:
        start_local = start.astimezone(report_support.SITE_TIMEZONE).strftime("%H:%M")
        end_local = end.astimezone(report_support.SITE_TIMEZONE).strftime("%H:%M")
        assert f"{start_local}–{end_local}" in report


def test_report_pins_poa_draft_effect_and_effective_draft() -> None:
    report = report_support.build_report()
    base_config = report_support.reference_config()
    poa_draft = report_support.draft_config(base_config)
    changed_by_poa = []
    for date in report_support.fixture_dates():
        before = report_support.run_day(date, base_config, policy=Policy.REPLAY)
        after = report_support.run_day(date, poa_draft, policy=Policy.REPLAY)
        diff = diff_runs(before, after)
        changed_by_poa.extend(
            (date, rule_diff.window_id, rule_diff.intervals)
            for rule_diff in diff.rules
            if rule_diff.rule is RuleKind.SHADING and rule_diff.intervals
        )
    assert changed_by_poa, "POA draft has a measured effect after forecast derivation"
    # Pinned measured totals (fixtures are committed): the POA draft now has
    # an effect after forecast derivation (6 h new, 0 h removed) - it is not
    # ineffective - and the effective draft changes 2 h. A bare "0,00" match
    # would be near-vacuous, so the full draft lines are pinned.
    assert (
        "- POA-Entwurf x 0,85 (`draft_config`): 6.00 h neu, 0.00 h entfallend "
        "über alle Fixture-Tage (aus `diff_runs`)." in report
    )
    assert (
        f"- {report_support.EFFECTIVE_DRAFT_LABEL}: 2.00 h neu, 0.00 h entfallend "
        "über alle Fixture-Tage (aus `diff_runs`)." in report
    )
    lower = report.lower()
    assert "modus 4" in lower
    assert "kriterien" in lower

    effective_draft = report_support.effective_draft_config(base_config)
    assert effective_draft != base_config
    assert report_support.EFFECTIVE_DRAFT_LABEL in report
    changed_by_effective = []
    for date in report_support.fixture_dates():
        before = report_support.run_day(date, base_config, policy=Policy.REPLAY)
        after = report_support.run_day(date, effective_draft, policy=Policy.REPLAY)
        diff = diff_runs(before, after)
        changed_by_effective.extend(
            (date, rule_diff.window_id, rule_diff.intervals)
            for rule_diff in diff.rules
            if rule_diff.rule is RuleKind.SHADING and rule_diff.intervals
        )
    assert changed_by_effective, "effective draft must change shading intervals"


def test_synthetic_indoor_hysteresis_boundaries_through_evaluate() -> None:
    config = report_support.reference_config()
    snapshot = report_support.day_snapshots(hottest_hot_date())[12]
    window = config.windows[0]
    indoor_key = indoor_temp_key(window.window_id)
    base_readings = dict(snapshot.readings)
    base_readings[indoor_key] = ResolvedReading(
        value=24.0,
        quality=Quality.OK,
        source=Source.MEASURED,
        observed_at=snapshot.taken_at,
    )

    def evaluate_with(outdoor: float, hysterese: float):
        readings = dict(base_readings)
        readings[KEY_TEMP_OUTDOOR] = ResolvedReading(
            value=outdoor,
            quality=Quality.OK,
            source=Source.ARCHIVE,
            observed_at=snapshot.taken_at,
        )
        synthetic = replace(snapshot, readings=readings)
        cfg = replace(config, hysterese=hysterese)
        return evaluate(synthetic, cfg, EngineState(), synthetic.taken_at, Policy.REPLAY)

    def condition_state(result, mode_number: int, key: str) -> ConditionState:
        modes = {mode.mode: mode for mode in result.windows[window.window_id].modes}
        cond = next(c for c in modes[mode_number].conditions if c.key == key)
        return cond.state

    plus = evaluate_with(25.5, 1.0)
    assert condition_state(plus, 7, "outdoor_above_indoor_plus_hysterese") is ConditionState.TRUE
    plus_wide = evaluate_with(25.5, 2.0)
    assert (
        condition_state(plus_wide, 7, "outdoor_above_indoor_plus_hysterese") is ConditionState.FALSE
    )
    minus = evaluate_with(22.5, 1.0)
    assert condition_state(minus, 3, "outdoor_below_indoor_minus_hysterese") is ConditionState.TRUE
    minus_wide = evaluate_with(22.5, 2.0)
    assert (
        condition_state(minus_wide, 3, "outdoor_below_indoor_minus_hysterese")
        is ConditionState.FALSE
    )
