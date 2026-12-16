"""Series evaluation and run comparison for the pure-Python engine.

run_series threads one EngineState across a snapshot series (each step now is
snapshot.taken_at) starting fresh unless an initial state is supplied.
Because evaluate resets debounce candidates when the gap since the last
evaluation exceeds 3 * eval_interval, a coarsely sampled series (e.g. hourly
recorder data with a 2-minute live eval_interval) would otherwise restart
every candidate at every step. run_series therefore adapts a copy of the
config: when the median snapshot spacing exceeds config.eval_interval, the
copy's eval_interval is raised to that spacing. resolution_limited records
whether the median spacing exceeds the smallest non-zero debounce delay
among the four rules (delays shorter than the sampling grid cannot be
resolved faithfully).

diff_runs compares two runs per (window, rule): ON-seconds before/after plus
the changed intervals. Durations use entry timestamps - entry i holds until
entry i+1 and the last entry contributes no duration. Changed intervals are
maximal stretches with a constant (before, after) decision pair, capped at
500 per key (truncated flags the cap). Pure standard library, no HA imports.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from .engine import EngineState, Policy, StepResult, SystemConfig, evaluate
from .model import Snapshot
from .rules import Decision, RuleKind

__all__ = [
    "MAX_INTERVALS_PER_KEY",
    "RuleDiff",
    "SimulationDiff",
    "SimulationRun",
    "adapted_config",
    "diff_runs",
    "median_spacing",
    "run_series",
]

MAX_INTERVALS_PER_KEY = 500

_DEBOUNCE_FIELDS = (
    "debounce_shading_on",
    "debounce_shading_off",
    "debounce_close_window_on",
    "debounce_close_window_off",
    "debounce_ventilate_on",
    "debounce_ventilate_off",
    "debounce_wind_cooling_on",
    "debounce_wind_cooling_off",
)


def median_spacing(times: Sequence[datetime]) -> timedelta | None:
    """Median gap between consecutive timestamps, or None for < 2 entries."""
    if len(times) < 2:
        return None
    gaps = sorted(later - earlier for earlier, later in zip(times, times[1:], strict=False))
    middle = len(gaps) // 2
    if len(gaps) % 2:
        median = gaps[middle]
    else:
        median = (gaps[middle - 1] + gaps[middle]) / 2
    return median if median > timedelta(0) else None


def smallest_debounce_delay(config: SystemConfig) -> timedelta | None:
    """Smallest non-zero debounce delay among the four rules, or None."""
    delays = [getattr(config, name) for name in _DEBOUNCE_FIELDS]
    nonzero = [delay for delay in delays if delay > timedelta(0)]
    return min(nonzero) if nonzero else None


def adapted_config(config: SystemConfig, spacing: timedelta | None) -> SystemConfig:
    """Copy of config with eval_interval raised to spacing if larger."""
    if spacing is not None and spacing > config.eval_interval:
        return replace(config, eval_interval=spacing)
    return config


@dataclass(frozen=True, slots=True)
class SimulationRun:
    """One evaluated series: (taken_at, StepResult) per snapshot."""

    entries: tuple[tuple[datetime, StepResult], ...] = ()
    policy: Policy = Policy.REPLAY
    resolution_limited: bool = False
    median_spacing: timedelta | None = None

    @property
    def not_live_equivalent(self) -> bool:
        """True unless this run was evaluated with the LIVE policy."""
        return Policy(self.policy) is not Policy.LIVE

    @property
    def final_state(self) -> EngineState:
        """Engine state after the last entry (fresh state for an empty run)."""
        if not self.entries:
            return EngineState()
        return self.entries[-1][1].engine_state


@dataclass(frozen=True, slots=True)
class RuleDiff:
    """ON-seconds and changed intervals for one (window, rule) channel."""

    window_id: str
    rule: RuleKind
    on_seconds_before: float = 0.0
    on_seconds_after: float = 0.0
    intervals: tuple[tuple[datetime, datetime, Decision | None, Decision | None], ...] = ()
    truncated: bool = False

    @property
    def kind(self) -> RuleKind:
        """Alias for rule (the engine RuleKind name)."""
        return self.rule

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-safe representation (ISO timestamps, decision values)."""
        return {
            "window_id": self.window_id,
            "rule": self.rule.value,
            "on_seconds_before": self.on_seconds_before,
            "on_seconds_after": self.on_seconds_after,
            "intervals": [
                {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "before": before.value if before is not None else None,
                    "after": after.value if after is not None else None,
                }
                for start, end, before, after in self.intervals
            ],
            "truncated": self.truncated,
        }


@dataclass(frozen=True, slots=True)
class SimulationDiff:
    """Per-(window, rule) comparison of two runs."""

    rules: tuple[RuleDiff, ...] = ()

    def get(self, window_id: str, rule: RuleKind) -> RuleDiff:
        """RuleDiff for one channel (zero diff when the channel is unknown)."""
        for rule_diff in self.rules:
            if rule_diff.window_id == window_id and rule_diff.rule is rule:
                return rule_diff
        return RuleDiff(window_id=window_id, rule=rule)

    @property
    def by_key(self) -> dict[tuple[str, RuleKind], RuleDiff]:
        return {(rule_diff.window_id, rule_diff.rule): rule_diff for rule_diff in self.rules}

    def to_dict(self) -> dict[str, dict[str, object]]:
        """Return a JSON-safe nested {window_id: {rule: diff}} mapping."""
        nested: dict[str, dict[str, object]] = {}
        for rule_diff in self.rules:
            nested.setdefault(rule_diff.window_id, {})[rule_diff.rule.value] = rule_diff.to_dict()
        return nested


def run_series(
    snapshots: Iterable[Snapshot],
    config: SystemConfig,
    initial_state: EngineState | None = None,
    policy: Policy = Policy.REPLAY,
    *,
    adapt_interval: bool = True,
) -> SimulationRun:
    """Evaluate snapshots in order, threading the engine state.

    Each step uses snapshot.taken_at as now. When adapt_interval is true
    (default) the config is copied with its eval_interval adapted to the
    median snapshot spacing when that spacing is larger (see module
    docstring); the caller config is never mutated. adapt_interval=False
    keeps config.eval_interval as given - chunked callers that already
    adapted on the full series must not re-adapt per chunk, which could
    diverge from an unchunked run. not_live_equivalent follows policy
    (REPLAY runs are not live-equivalent).
    """
    policy = Policy(policy)
    series = tuple(snapshots)
    times = [snapshot.taken_at for snapshot in series]
    spacing = median_spacing(times)
    effective_config = adapted_config(config, spacing) if adapt_interval else config
    smallest = smallest_debounce_delay(config)
    resolution_limited = spacing is not None and smallest is not None and spacing > smallest

    state = initial_state if initial_state is not None else EngineState()
    entries: list[tuple[datetime, StepResult]] = []
    for snapshot in series:
        result = evaluate(snapshot, effective_config, state, snapshot.taken_at, policy)
        if result.resolution_limited != resolution_limited:
            result = replace(result, resolution_limited=resolution_limited)
        entries.append((snapshot.taken_at, result))
        state = result.engine_state
    return SimulationRun(
        entries=tuple(entries),
        policy=policy,
        resolution_limited=resolution_limited,
        median_spacing=spacing,
    )


def _decisions_by_key(
    run: SimulationRun,
) -> dict[tuple[str, RuleKind], tuple[tuple[datetime, ...], tuple[Decision, ...]]]:
    """Per (window, rule): parallel entry-time and decision tuples."""
    collected: dict[tuple[str, RuleKind], tuple[list[datetime], list[Decision]]] = {}
    for taken_at, result in run.entries:
        for window_id, window_result in result.windows.items():
            for kind, rule_result in window_result.rules.items():
                times, decisions = collected.setdefault((window_id, kind), ([], []))
                times.append(taken_at)
                decisions.append(rule_result.decision)
    return {key: (tuple(times), tuple(decisions)) for key, (times, decisions) in collected.items()}


def _decision_at(
    series: tuple[tuple[datetime, ...], tuple[Decision, ...]] | None, at: datetime
) -> Decision | None:
    """Decision holding at at (last entry at or before it), else None."""
    if series is None:
        return None
    times, decisions = series
    index = bisect.bisect_right(times, at) - 1
    if index < 0:
        return None
    return decisions[index]


def diff_runs(before: SimulationRun, after: SimulationRun) -> SimulationDiff:
    """Compare two runs per (window, rule) channel.

    Entry i of a run holds its decision until the next entry; the last entry
    contributes no duration. ON-seconds sum the held durations of ON
    decisions. Changed intervals are maximal stretches where the held
    (before, after) pair is constant and unequal, capped at
    MAX_INTERVALS_PER_KEY per key with truncated set when capped. Channels
    present in only one run compare against None.
    """
    before_by_key = _decisions_by_key(before)
    after_by_key = _decisions_by_key(after)
    timestamps = sorted(
        {taken_at for taken_at, _ in before.entries} | {taken_at for taken_at, _ in after.entries}
    )

    rule_diffs: list[RuleDiff] = []
    for key in sorted(before_by_key.keys() | after_by_key.keys()):
        window_id, kind = key
        before_series = before_by_key.get(key)
        after_series = after_by_key.get(key)
        on_before = 0.0
        on_after = 0.0
        intervals: list[tuple[datetime, datetime, Decision | None, Decision | None]] = []
        current: tuple[datetime, Decision | None, Decision | None] | None = None

        for index, at in enumerate(timestamps):
            before_decision = _decision_at(before_series, at)
            after_decision = _decision_at(after_series, at)
            if index + 1 < len(timestamps):
                duration = (timestamps[index + 1] - at).total_seconds()
            else:
                duration = 0.0
            if before_decision is Decision.ON:
                on_before += duration
            if after_decision is Decision.ON:
                on_after += duration

            if before_decision != after_decision:
                if current is None:
                    current = (at, before_decision, after_decision)
                elif current[1] != before_decision or current[2] != after_decision:
                    intervals.append((current[0], at, current[1], current[2]))
                    current = (at, before_decision, after_decision)
            elif current is not None:
                intervals.append((current[0], at, current[1], current[2]))
                current = None

        if current is not None and timestamps:
            intervals.append((current[0], timestamps[-1], current[1], current[2]))

        truncated = len(intervals) > MAX_INTERVALS_PER_KEY
        rule_diffs.append(
            RuleDiff(
                window_id=window_id,
                rule=kind,
                on_seconds_before=on_before,
                on_seconds_after=on_after,
                intervals=tuple(intervals[:MAX_INTERVALS_PER_KEY]),
                truncated=truncated,
            )
        )
    return SimulationDiff(rules=tuple(rule_diffs))
