"""Periodic coordinator: builds snapshots and evaluates the engine (LIVE)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DEFAULT_EVAL_INTERVAL_S, DOMAIN
from .engine.engine import EngineState, Policy, StepResult, SystemConfig, evaluate
from .snapshot import SnapshotBuilder, SnapshotConfig

_LOGGER = logging.getLogger(__name__)


class SolarCoordinator(DataUpdateCoordinator[StepResult]):
    """Runs one engine step per refresh and owns the engine state for now.

    Entity/runtime ownership moves to DecisionRuntime in a later task; this
    coordinator only resolves inputs, evaluates with Policy.LIVE and stores
    the newest StepResult as ``last_result``.
    """

    def __init__(
        self,
        hass,
        engine_config: SystemConfig,
        snapshot_config: SnapshotConfig,
        update_interval: timedelta = timedelta(seconds=DEFAULT_EVAL_INTERVAL_S),
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=None,
            update_interval=update_interval,
        )
        self.engine_config = engine_config
        self.snapshot_builder = SnapshotBuilder(hass, snapshot_config)
        self._engine_state = EngineState()
        self.last_result: StepResult | None = None

    @property
    def engine_state(self) -> EngineState:
        return self._engine_state

    async def async_step(self, now: datetime | None = None) -> StepResult:
        """Build a snapshot, evaluate it LIVE and store the new state."""
        effective_now = now if now is not None else datetime.now(UTC)
        snapshot = self.snapshot_builder.build(effective_now)
        result = evaluate(
            snapshot,
            self.engine_config,
            self._engine_state,
            effective_now,
            Policy.LIVE,
        )
        self._engine_state = result.engine_state
        self.last_result = result
        return result

    async def _async_update_data(self) -> StepResult:
        try:
            return await self.async_step()
        except Exception as err:
            _LOGGER.exception("Solar window evaluation step failed")
            raise UpdateFailed(f"Solar window evaluation failed: {err}") from err
