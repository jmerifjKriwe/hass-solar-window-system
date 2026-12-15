"""Periodic coordinator: builds snapshots and evaluates the engine (LIVE).

The coordinator does not own engine state: a :class:`DecisionRuntime` is
the sole owner. Entities restore their confirmed decisions into the
runtime during platform setup; ``async_step`` waits for that restore
barrier (bounded by ``restore_timeout_s``) before the first evaluation so
a restored ON is never rewritten by a premature OFF.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DEFAULT_EVAL_INTERVAL_S, DOMAIN
from .engine.engine import EngineState, Policy, StepResult, SystemConfig, evaluate
from .runtime import DecisionRuntime
from .snapshot import SnapshotBuilder, SnapshotConfig

_LOGGER = logging.getLogger(__name__)


class SolarCoordinator(DataUpdateCoordinator[StepResult]):
    """Runs one engine step per refresh on top of the DecisionRuntime."""

    def __init__(
        self,
        hass,
        engine_config: SystemConfig,
        snapshot_config: SnapshotConfig,
        runtime: DecisionRuntime | None = None,
        update_interval: timedelta = timedelta(seconds=DEFAULT_EVAL_INTERVAL_S),
        restore_timeout_s: float = 10.0,
        config_entry=None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=config_entry,
            update_interval=update_interval,
        )
        self.engine_config = engine_config
        self.snapshot_builder = SnapshotBuilder(hass, snapshot_config)
        self.runtime = runtime if runtime is not None else DecisionRuntime(engine_config)
        self.restore_timeout_s = restore_timeout_s
        self.last_result: StepResult | None = None

    @property
    def builder(self) -> SnapshotBuilder:
        """Alias for ``snapshot_builder``."""
        return self.snapshot_builder

    def replace_configs(self, engine_config: SystemConfig, snapshot_config: SnapshotConfig) -> None:
        """Swap engine config and snapshot bindings live (no reload).

        Also follows the new ``eval_interval`` for the poll interval. The
        builder binding swap preserves its start freshness (started_at and
        seen-set); a ``snapshot_config`` without custom specs resets the
        builder specs to the defaults. The runtime is *not* touched here -
        the apply path calls ``runtime.replace_config`` separately so
        surviving RuleState/last-written tracking is preserved there.
        """
        # Builder swap first (itself compute-then-assign); only then assign
        # the coordinator fields, so a failure before assignment leaves
        # the old live config intact (apply atomicity).
        new_specs = snapshot_config.specs if snapshot_config.specs is not None else {}
        self.snapshot_builder.update_bindings(
            snapshot_config.entity_ids,
            snapshot_config.indoor_entity_ids,
            specs=new_specs,
            site=snapshot_config.site,
        )
        self.engine_config = engine_config
        self.update_interval = engine_config.eval_interval

    @property
    def engine_state(self) -> EngineState:
        """Delegates to the runtime, the sole EngineState owner."""
        return self.runtime.state

    @property
    def state(self) -> EngineState:
        """Alias for :attr:`engine_state` (delegates to the runtime)."""
        return self.runtime.state

    async def async_step(self, now: datetime | None = None) -> StepResult:
        """Build a snapshot, evaluate it LIVE and store the new state."""
        if not self.runtime.restore_complete:
            restored = await self.runtime.wait_restored(self.restore_timeout_s)
            if not restored:
                _LOGGER.warning(
                    "Solar Window restore barrier timed out after %s s; "
                    "proceeding with evaluation without restored state",
                    self.restore_timeout_s,
                )
        effective_now = now if now is not None else datetime.now(UTC)
        snapshot = self.snapshot_builder.build(effective_now)
        result = evaluate(
            snapshot,
            self.engine_config,
            self.runtime.state,
            effective_now,
            Policy.LIVE,
        )
        self.runtime.apply_result(result)
        self.last_result = result
        return result

    async def _async_update_data(self) -> StepResult:
        try:
            return await self.async_step()
        except Exception as err:
            _LOGGER.exception("Solar window evaluation step failed")
            raise UpdateFailed(f"Solar window evaluation failed: {err}") from err
