"""DecisionRuntime: sole owner of EngineState and confirmed-output tracking.

The runtime holds the current :class:`EngineState`, adopts the state of
every applied :class:`StepResult`, tracks the last decision written per
(window, rule) so only confirmed changes are emitted, and owns the restore
barrier: an :class:`asyncio.Event` that completes only once every
window x rule key has been restored or explicitly marked.

Restore semantics: a restored ON/OFF becomes the confirmed decision with
``confirmed_since`` set to the restore instant and any pending candidate
discarded. UNKNOWN is never written and never emitted as an output change;
a confirmed decision appearing for the first time counts as a change
unless it equals an already restored (last-written) value.

This module is pure with respect to Home Assistant: no HA imports. The
restore barrier and wait use only ``asyncio``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from .engine.engine import EngineState, StepResult, SystemConfig
from .engine.rules import Decision, RuleKind, RuleState

__all__ = ["DecisionRuntime", "OutputChange"]


@dataclass(frozen=True, slots=True)
class OutputChange:
    """One confirmed decision change for a (window, rule) channel."""

    window_id: str
    kind: RuleKind
    decision: Decision


class DecisionRuntime:
    """Owns EngineState, written-output tracking and the restore barrier."""

    def __init__(self, config: SystemConfig, revision: int = 0) -> None:
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValueError(f"revision must be an integer >= 0, got {revision!r}")
        self.config_revision: int = revision
        self._config = config
        self._state = EngineState()
        self._last_written: dict[tuple[str, RuleKind], Decision] = {}
        self._expected: frozenset[tuple[str, RuleKind]] = frozenset(
            (window.window_id, kind) for window in config.windows for kind in RuleKind
        )
        self._restored: set[tuple[str, RuleKind]] = set()
        self._registered_window_ids: set[str] = set()
        self._restore_event = asyncio.Event()
        if not self._expected:
            self._restore_event.set()
        self.last_raw_unknown: bool | None = None

    @property
    def config(self) -> SystemConfig:
        return self._config

    @property
    def registered_window_ids(self) -> frozenset[str]:
        return frozenset(self._registered_window_ids)

    @property
    def reload_required(self) -> bool:
        config_ids = {window.window_id for window in self._config.windows}
        return config_ids != self._registered_window_ids

    def register_window(self, window_id: str) -> None:
        self._registered_window_ids.add(window_id)

    def register_window_ids(self, window_ids: Iterable[str]) -> None:
        self._registered_window_ids = set(window_ids)

    def replace_config(self, new_config: SystemConfig, revision: int | None = None) -> None:
        """Swap the engine config live, preserving surviving channel state.

        RuleState (confirmed/candidate) and last-written tracking are kept
        for (window, kind) keys present in both configs and dropped for
        removed windows; new windows start fresh. The restore barrier is
        marked complete (live-apply semantics: restored state of surviving
        channels is authoritative, new channels need no restore).
        ``last_raw_unknown`` is kept. ``revision``, when given, becomes the
        new ``config_revision``; otherwise the revision is unchanged.
        """
        if revision is not None and (
            isinstance(revision, bool) or not isinstance(revision, int) or revision < 0
        ):
            raise ValueError(f"revision must be an integer >= 0, got {revision!r}")
        new_expected = frozenset(
            (window.window_id, kind) for window in new_config.windows for kind in RuleKind
        )
        # Compute everything first, then assign: a failure while computing
        # leaves the old live config fully intact (apply atomicity).
        surviving_rules = {
            key: rule_state for key, rule_state in self._state.rules.items() if key in new_expected
        }
        new_state = EngineState(
            rules=surviving_rules,
            wind_stable_since=self._state.wind_stable_since,
            wind_stable=self._state.wind_stable,
            last_eval_at=self._state.last_eval_at,
        )
        new_last_written = {
            key: decision for key, decision in self._last_written.items() if key in new_expected
        }
        new_revision = self.config_revision if revision is None else revision
        self._state = new_state
        self._last_written = new_last_written
        self._config = new_config
        self._expected = new_expected
        self._restored = set(new_expected)
        self.config_revision = new_revision
        self._restore_event.set()

    @property
    def state(self) -> EngineState:
        """The current engine state, passed to ``evaluate`` by callers."""
        return self._state

    @property
    def restore_complete(self) -> bool:
        """Whether every expected key has been restored or marked."""
        return self._restore_event.is_set()

    def apply_result(self, result: StepResult) -> tuple[OutputChange, ...]:
        """Adopt ``result.engine_state`` and emit confirmed changes only."""
        self._state = result.engine_state
        changes: list[OutputChange] = []
        any_raw_unknown = False
        for window_id, window_result in result.windows.items():
            for kind, rule_result in window_result.rules.items():
                if rule_result.raw_decision is Decision.UNKNOWN:
                    any_raw_unknown = True
                decision = rule_result.decision
                if decision is Decision.UNKNOWN:
                    continue
                key = (window_id, kind)
                if self._last_written.get(key) != decision:
                    changes.append(OutputChange(window_id, kind, decision))
                    self._last_written[key] = decision
        self.last_raw_unknown = any_raw_unknown
        return tuple(changes)

    def restore(self, window_id: str, kind: RuleKind, decision: Decision, at: datetime) -> None:
        """Set a restored confirmed decision and satisfy its barrier key."""
        if decision not in (Decision.ON, Decision.OFF):
            raise ValueError(f"restore decision must be ON or OFF, got {decision!r}")
        key = (window_id, kind)
        self._require_expected(key)
        rules = dict(self._state.rules)
        rules[key] = RuleState(
            confirmed=decision,
            confirmed_since=at,
            candidate=None,
            candidate_since=None,
        )
        self._state = EngineState(
            rules=rules,
            wind_stable_since=self._state.wind_stable_since,
            wind_stable=self._state.wind_stable,
            last_eval_at=self._state.last_eval_at,
        )
        self._last_written[key] = decision
        self._mark_restored(key)

    def mark_restored(self, window_id: str, kind: RuleKind) -> None:
        """Satisfy one barrier key without setting a confirmed decision."""
        self._mark_restored((window_id, kind))

    def _require_expected(self, key: tuple[str, RuleKind]) -> None:
        """Reject restore/barrier keys outside the current window x rule set.

        A stale entity restoring a removed window would otherwise silently
        extend the barrier set and the engine state beyond the live config.
        """
        if key not in self._expected:
            raise ValueError(
                f"restore key {key!r} is not part of the current config's window x rule set"
            )

    def _mark_restored(self, key: tuple[str, RuleKind]) -> None:
        self._require_expected(key)
        self._restored.add(key)
        if self._expected <= self._restored:
            self._restore_event.set()

    def confirmed(self, window_id: str, kind: RuleKind) -> Decision | None:
        """The confirmed decision for one channel, or None if never set."""
        return self._state.rule_state(window_id, kind).confirmed

    def confirmed_since(self, window_id: str, kind: RuleKind) -> datetime | None:
        """When the current confirmed decision became confirmed, if any."""
        return self._state.rule_state(window_id, kind).confirmed_since

    async def wait_restored(self, timeout_s: float = 10.0) -> bool:
        """Wait for the restore barrier; True if it completed in time."""
        if self._restore_event.is_set():
            return True
        if timeout_s <= 0:
            return False
        try:
            await asyncio.wait_for(self._restore_event.wait(), timeout=timeout_s)
        except TimeoutError:
            return False
        return True
