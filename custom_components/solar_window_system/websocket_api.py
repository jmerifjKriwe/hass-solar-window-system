"""WebSocket API for the Solar Window System panel.

All commands live under the solar_window_system/ prefix, take an
entry_id, and require an admin user. Drafts are stored per
(entry_id, user_id) in the hass.data entry store; applying a draft is a
compare-and-swap on the config revision and replaces the live config
without a reload (structural window changes report reload_required and
expect an explicit reload_integration call).

Domain failures are returned as result payloads with an "error" key
(entry_not_found, invalid_config, revision_conflict, unsupported_source,
too_large, no_draft) rather than raised, so the panel can render them.
"""

from __future__ import annotations

import copy
import logging
import math
import threading
from collections.abc import Mapping
from dataclasses import replace as _dc_replace
from datetime import UTC, datetime
from typing import Any

import probatio
from homeassistant.components.websocket_api import (
    ActiveConnection,
    async_register_command,
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .config import DEFAULT_NAME, ConfigError, ParsedConfig, entry_data, parse_entry_data
from .const import DOMAIN
from .engine.engine import Policy, StepResult, evaluate
from .engine.model import Reading, SensorSpec, Snapshot, Source, resolve
from .engine.rules import RuleKind
from .engine.simulation import (
    SimulationRun,
    adapted_config,
    diff_runs,
    median_spacing,
    run_series,
    smallest_debounce_delay,
)
from .runtime import DecisionRuntime
from .snapshot import DEFAULT_SPECS, INDOOR_TEMP_TEMPLATE_KEY

_LOGGER = logging.getLogger(__name__)

_REGISTERED_KEY = "_websocket_registered"
MAX_SNAPSHOTS = 5000
_CHUNK_SIZE = 200


class _SimulationCancelledError(Exception):
    """Raised inside the executor job when the cancel event is set."""


def _cmd(name: str) -> str:
    return f"{DOMAIN}/{name}"


def _store(hass: HomeAssistant, entry_id: str) -> dict[str, Any] | None:
    domain_data = hass.data.get(DOMAIN)
    if not isinstance(domain_data, dict):
        return None
    store = domain_data.get(entry_id)
    return store if isinstance(store, dict) else None


def _user_id(connection: ActiveConnection) -> str:
    user = getattr(connection, "user", None)
    user_id = getattr(user, "id", None)
    return str(user_id) if user_id else "anonymous"


def _drafts(store: dict[str, Any]) -> dict[str, Any]:
    drafts = store.setdefault("drafts", {})
    return drafts if isinstance(drafts, dict) else {}


def _current_parsed(store: dict[str, Any]) -> ParsedConfig:
    parsed = store.get("parsed")
    if isinstance(parsed, ParsedConfig):
        return parsed
    runtime: DecisionRuntime = store["runtime"]
    return ParsedConfig(
        engine_config=store["config"],
        snapshot_config=store["snapshot_config"],
        thermal=dict(store.get("thermal", {})),
        revision=runtime.config_revision,
        name=str(store.get("name", DEFAULT_NAME)),
        elevation_m=float(store.get("elevation_m", 0.0)),
    )


def _entry_not_found(entry_id: str) -> dict[str, Any]:
    return {"error": "entry_not_found", "entry_id": entry_id}


def _json_number(value: Any) -> Any:
    """Finite JSON-safe number/bool passthrough; anything else becomes None."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    return None


def _serialize_load(load: Any) -> dict[str, Any] | None:
    if load is None:
        return None
    return {
        "beam_wm2": _json_number(load.beam_wm2),
        "diffuse_wm2": _json_number(load.diffuse_wm2),
        "total_wm2": _json_number(load.total_wm2),
        "total_w": _json_number(load.total_w),
        "visible": bool(load.visible),
        "shading_factor": _json_number(load.shading_factor),
        "effective_area_m2": _json_number(load.effective_area_m2),
    }


def _serialize_conditions(conditions: Any) -> list[dict[str, Any]]:
    return [
        {
            "key": condition.key,
            "state": condition.state.value,
            "value": _json_number(condition.value),
            "threshold": _json_number(condition.threshold),
        }
        for condition in conditions
    ]


def serialize_step_result(result: StepResult) -> dict[str, Any]:
    """Bounded JSON-safe StepResult (no raw traces beyond reason/conditions)."""
    windows: dict[str, Any] = {}
    for window_id, window_result in result.windows.items():
        rules: dict[str, Any] = {}
        for kind, rule_result in window_result.rules.items():
            trace = rule_result.trace
            rules[kind.value] = {
                "decision": rule_result.decision.value,
                "raw_decision": rule_result.raw_decision.value,
                "mode": trace.mode,
                "reason": trace.code,
                "reason_text_key": trace.text_key,
                "conditions": _serialize_conditions(trace.conditions),
                "load": _serialize_load(rule_result.load),
            }
        windows[window_id] = {
            "load": _serialize_load(window_result.load),
            "rules": rules,
            "modes": [
                {
                    "mode": mode.mode,
                    "code": mode.code,
                    "state": mode.state.value,
                    "conditions": _serialize_conditions(mode.conditions),
                }
                for mode in window_result.modes
            ],
        }
    return {
        "taken_at": result.evaluated_at.isoformat(),
        "policy": result.policy.value,
        "not_live_equivalent": result.not_live_equivalent,
        "resolution_limited": result.resolution_limited,
        "windows": windows,
    }


@require_admin
@websocket_command(
    {probatio.Required("type"): _cmd("get_state"), probatio.Required("entry_id"): str}
)
@async_response
async def handle_get_state(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return revision, confirmed map and the last serialized result."""
    entry_id = msg["entry_id"]
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], _entry_not_found(entry_id))
        return
    runtime: DecisionRuntime = store["runtime"]
    coordinator = store.get("coordinator")
    windows: dict[str, dict[str, str | None]] = {}
    for window in runtime.config.windows:
        confirmed_map: dict[str, str | None] = {}
        for kind in RuleKind:
            decision = runtime.confirmed(window.window_id, kind)
            confirmed_map[kind.value] = decision.value if decision is not None else None
        windows[window.window_id] = confirmed_map
    last_result = getattr(coordinator, "last_result", None) if coordinator else None
    connection.send_result(
        msg["id"],
        {
            "entry_id": entry_id,
            "revision": runtime.config_revision,
            "last_raw_unknown": runtime.last_raw_unknown,
            "restore_complete": runtime.restore_complete,
            "windows": windows,
            "last_result": serialize_step_result(last_result) if last_result else None,
        },
    )


@require_admin
@websocket_command(
    {probatio.Required("type"): _cmd("get_config"), probatio.Required("entry_id"): str}
)
@async_response
async def handle_get_config(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the active config (draft shape) plus this user draft, if any."""
    entry_id = msg["entry_id"]
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], _entry_not_found(entry_id))
        return
    runtime: DecisionRuntime = store["runtime"]
    parsed = _current_parsed(store)
    draft = _drafts(store).get(_user_id(connection))
    connection.send_result(
        msg["id"],
        {
            "entry_id": entry_id,
            "revision": runtime.config_revision,
            "config": entry_data(parsed.name, parsed, include_revision=False),
            "draft": copy.deepcopy(draft) if draft is not None else None,
        },
    )


@require_admin
@websocket_command(
    {
        probatio.Required("type"): _cmd("save_draft"),
        probatio.Required("entry_id"): str,
        probatio.Required("draft"): dict,
    }
)
@async_response
async def handle_save_draft(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Validate and store the caller draft for this entry (per user)."""
    entry_id = msg["entry_id"]
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], {"saved": False, **_entry_not_found(entry_id)})
        return
    try:
        parsed_draft = parse_entry_data(msg["draft"])
    except ConfigError as err:
        connection.send_result(
            msg["id"], {"saved": False, "error": "invalid_config", "message": str(err)}
        )
        return
    _drafts(store)[_user_id(connection)] = entry_data(
        parsed_draft.name, parsed_draft, include_revision=False
    )
    runtime: DecisionRuntime = store["runtime"]
    connection.send_result(msg["id"], {"saved": True, "revision": runtime.config_revision})


@require_admin
@websocket_command(
    {probatio.Required("type"): _cmd("discard_draft"), probatio.Required("entry_id"): str}
)
@async_response
async def handle_discard_draft(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Drop the caller draft for this entry."""
    entry_id = msg["entry_id"]
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], {"discarded": False, **_entry_not_found(entry_id)})
        return
    existed = _drafts(store).pop(_user_id(connection), None) is not None
    connection.send_result(msg["id"], {"discarded": existed})


@require_admin
@websocket_command(
    {
        probatio.Required("type"): _cmd("preview_current"),
        probatio.Required("entry_id"): str,
        probatio.Optional("draft"): dict,
    }
)
@async_response
async def handle_preview_current(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Evaluate the draft on a deep copy of the live state (pure, no writes).

    The snapshot is built with a cloned builder carrying the DRAFT
    bindings/specs/site and a copy of the live seen-set, so the live
    builder is never touched and draft repoints take effect.
    """
    entry_id = msg["entry_id"]
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], _entry_not_found(entry_id))
        return
    draft_raw = msg.get("draft")
    if not isinstance(draft_raw, Mapping):
        draft_raw = _drafts(store).get(_user_id(connection))
    if not isinstance(draft_raw, Mapping):
        parsed = _current_parsed(store)
        draft_raw = entry_data(parsed.name, parsed, include_revision=False)
    try:
        parsed_draft = parse_entry_data(draft_raw)
    except ConfigError as err:
        connection.send_result(msg["id"], {"error": "invalid_config", "message": str(err)})
        return
    runtime: DecisionRuntime = store["runtime"]
    coordinator = store["coordinator"]
    builder = getattr(coordinator, "builder", None) or coordinator.snapshot_builder
    preview_builder = builder.clone_for_config(parsed_draft.snapshot_config)
    now = dt_util.utcnow()
    snapshot = preview_builder.build(now)
    result = evaluate(
        snapshot,
        parsed_draft.engine_config,
        copy.deepcopy(runtime.state),
        now,
        Policy.LIVE,
    )
    connection.send_result(
        msg["id"],
        {
            "entry_id": entry_id,
            "taken_at": result.evaluated_at.isoformat(),
            "result": serialize_step_result(result),
        },
    )


@require_admin
@websocket_command(
    {
        probatio.Required("type"): _cmd("apply_draft"),
        probatio.Required("entry_id"): str,
        probatio.Required("expected_revision"): int,
        probatio.Optional("draft"): dict,
    }
)
@async_response
async def handle_apply_draft(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """CAS-apply a draft: persist first, then replace live without reload.

    expected_revision must equal the runtime revision; a mismatch returns a
    revision_conflict result (not an exception). The entry is persisted
    FIRST; a synchronous replace block (no await) then swaps the live
    runtime/coordinator/store and bumps the runtime revision last, so on
    success the update listener sees equal revisions and ignores our own
    write. If persisting fails, the live config is untouched
    (persist_failed). If the live replace still raises after persistence,
    the result says persisted_ahead (entry revision > runtime revision)
    and the update listener's ahead-revision reload converges the entry.
    """
    entry_id = msg["entry_id"]
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], {"applied": False, **_entry_not_found(entry_id)})
        return
    runtime: DecisionRuntime = store["runtime"]
    current_revision = runtime.config_revision

    entry_obj = hass.config_entries.async_get_entry(entry_id)
    if entry_obj is None:
        connection.send_result(msg["id"], {"applied": False, **_entry_not_found(entry_id)})
        return

    expected = msg.get("expected_revision")
    if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
        connection.send_result(
            msg["id"],
            {"applied": False, "error": "invalid_revision", "current_revision": current_revision},
        )
        return
    if expected != current_revision:
        connection.send_result(
            msg["id"],
            {
                "applied": False,
                "error": "revision_conflict",
                "current_revision": current_revision,
            },
        )
        return

    draft_raw = msg.get("draft")
    if not isinstance(draft_raw, Mapping):
        draft_raw = _drafts(store).get(_user_id(connection))
    if not isinstance(draft_raw, Mapping):
        connection.send_result(
            msg["id"],
            {"applied": False, "error": "no_draft", "current_revision": current_revision},
        )
        return

    try:
        parsed_draft = parse_entry_data(draft_raw)
    except ConfigError as err:
        connection.send_result(
            msg["id"],
            {
                "applied": False,
                "error": "invalid_config",
                "message": str(err),
                "current_revision": current_revision,
            },
        )
        return

    structural = {w.window_id for w in parsed_draft.engine_config.windows} != {
        w.window_id for w in runtime.config.windows
    }
    new_revision = current_revision + 1
    new_parsed = ParsedConfig(
        engine_config=parsed_draft.engine_config,
        snapshot_config=parsed_draft.snapshot_config,
        thermal=parsed_draft.thermal,
        revision=new_revision,
        name=parsed_draft.name,
        elevation_m=parsed_draft.elevation_m,
    )
    new_data = entry_data(new_parsed.name, new_parsed)

    try:
        hass.config_entries.async_update_entry(entry_obj, data=new_data)
    except Exception as err:  # noqa: BLE001 - live config untouched, report failure
        _LOGGER.warning("Solar Window apply could not persist entry %s: %s", entry_id, err)
        connection.send_result(
            msg["id"],
            {
                "applied": False,
                "error": "persist_failed",
                "message": str(err),
                "current_revision": current_revision,
            },
        )
        return

    # Synchronous replace block: no await between persistence and the live
    # swap, so the update listener (fired as a task at persist time) only
    # runs afterwards and sees equal revisions on success.
    try:
        runtime.replace_config(new_parsed.engine_config)
        store["coordinator"].replace_configs(new_parsed.engine_config, new_parsed.snapshot_config)
        store["config"] = new_parsed.engine_config
        store["snapshot_config"] = new_parsed.snapshot_config
        store["parsed"] = new_parsed
        runtime.config_revision = new_revision
    except Exception as err:  # noqa: BLE001 - persisted ahead; listener converges
        _LOGGER.exception(
            "Solar Window apply persisted revision %s but live replace failed for %s",
            new_revision,
            entry_id,
        )
        connection.send_result(
            msg["id"],
            {
                "applied": False,
                "error": "persisted_ahead",
                "message": (
                    f"Entry persisted at revision {new_revision} but the live "
                    f"replace failed ({err}); the update listener will reload "
                    "the integration to converge to the persisted config."
                ),
                "current_revision": runtime.config_revision,
                "persisted_revision": new_revision,
            },
        )
        return
    _drafts(store).pop(_user_id(connection), None)

    connection.send_result(
        msg["id"],
        {"applied": True, "revision": new_revision, "reload_required": structural},
    )


@require_admin
@websocket_command(
    {probatio.Required("type"): _cmd("reload_integration"), probatio.Required("entry_id"): str}
)
@async_response
async def handle_reload_integration(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Reload the entry (meaningful after a structural apply)."""
    entry_id = msg["entry_id"]
    if hass.config_entries.async_get_entry(entry_id) is None:
        connection.send_result(msg["id"], _entry_not_found(entry_id))
        return
    reloaded = await hass.config_entries.async_reload(entry_id)
    connection.send_result(msg["id"], {"reloaded": bool(reloaded)})


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError(f"expected ISO datetime string, got {value!r}")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _spec_for(key: str) -> SensorSpec | None:
    if key in DEFAULT_SPECS:
        return DEFAULT_SPECS[key]
    if key.startswith("indoor_temp:"):
        template = DEFAULT_SPECS[INDOOR_TEMP_TEMPLATE_KEY]
        return SensorSpec(
            key=key,
            unit=template.unit,
            source=template.source,
            max_age=template.max_age,
            min_value=template.min_value,
            max_value=template.max_value,
            clear_sky_max_factor=template.clear_sky_max_factor,
        )
    return None


def _build_snapshots(raw_snapshots: list[Any]) -> tuple[Snapshot, ...]:
    """Resolve manual snapshot dicts through DEFAULT_SPECS into Snapshots."""
    snapshots: list[Snapshot] = []
    for index, raw in enumerate(raw_snapshots):
        if not isinstance(raw, Mapping):
            raise ValueError(f"snapshots[{index}]: must be a mapping")
        taken_at = _parse_dt(raw.get("taken_at"))
        readings_raw = raw.get("readings") or {}
        if not isinstance(readings_raw, Mapping):
            raise ValueError(f"snapshots[{index}].readings: must be a mapping")
        readings = {}
        for key, reading_raw in readings_raw.items():
            spec = _spec_for(str(key))
            if spec is None:
                continue
            if not isinstance(reading_raw, Mapping):
                raise ValueError(f"snapshots[{index}].readings.{key}: must be a mapping")
            raw_value = reading_raw.get("value")
            if isinstance(raw_value, bool):
                raise ValueError(f"snapshots[{index}].readings.{key}.value: must be a number")
            value = None if raw_value is None else float(raw_value)
            source_raw = reading_raw.get("source")
            source = Source(source_raw) if source_raw else spec.source
            observed_raw = reading_raw.get("observed_at")
            observed_at = _parse_dt(observed_raw) if observed_raw else taken_at
            readings[str(key)] = resolve(Reading(value, observed_at, source), spec, taken_at)
        snapshots.append(Snapshot(taken_at=taken_at, readings=readings))
    return tuple(snapshots)


def _run_chunked(snapshots, config, cancel_event: threading.Event) -> SimulationRun:
    """Run a series in 200-snapshot chunks, checking cancellation between chunks."""
    times = [snapshot.taken_at for snapshot in snapshots]
    spacing = median_spacing(times)
    effective = adapted_config(config, spacing)
    smallest = smallest_debounce_delay(config)
    resolution_limited = spacing is not None and smallest is not None and spacing > smallest

    entries: list[tuple[datetime, StepResult]] = []
    state = None
    for start in range(0, len(snapshots), _CHUNK_SIZE):
        if cancel_event.is_set():
            raise _SimulationCancelledError
        chunk = snapshots[start : start + _CHUNK_SIZE]
        run = run_series(chunk, effective, initial_state=state, policy=Policy.REPLAY)
        entries.extend(
            (taken_at, _dc_replace(result, resolution_limited=resolution_limited))
            for taken_at, result in run.entries
        )
        if run.entries:
            state = run.entries[-1][1].engine_state
    return SimulationRun(
        entries=tuple(entries),
        policy=Policy.REPLAY,
        resolution_limited=resolution_limited,
        median_spacing=spacing,
    )


@require_admin
@websocket_command(
    {
        probatio.Required("type"): _cmd("run_simulation"),
        probatio.Required("entry_id"): str,
        probatio.Required("source"): str,
        probatio.Required("job_id"): str,
        probatio.Required("snapshots"): list,
        probatio.Optional("config"): probatio.Any(str, dict),
    }
)
@async_response
async def handle_run_simulation(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Manual-source simulation: active vs draft, both from a fresh state.

    config is "active", "draft" (the caller stored draft) or an inline
    draft dict. Runs in the executor in chunks of 200 with cancellation
    checked between chunks via the per-entry simulation_jobs registry.
    Recorder/archive sources follow in a later task.
    """
    entry_id = msg["entry_id"]
    job_id = str(msg.get("job_id", ""))
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], {**_entry_not_found(entry_id), "job_id": job_id})
        return

    source = msg.get("source")
    if source != "manual":
        connection.send_result(
            msg["id"],
            {"error": "unsupported_source", "source": source, "job_id": job_id, "cancelled": False},
        )
        return

    raw_snapshots = msg.get("snapshots")
    if not isinstance(raw_snapshots, list):
        connection.send_result(msg["id"], {"error": "invalid_snapshots", "job_id": job_id})
        return
    if len(raw_snapshots) > MAX_SNAPSHOTS:
        connection.send_result(msg["id"], {"error": "too_large", "job_id": job_id})
        return

    jobs = store.setdefault("simulation_jobs", {})
    cancel_event = jobs.setdefault(job_id, threading.Event())
    try:
        try:
            snapshots = _build_snapshots(raw_snapshots)
        except (TypeError, ValueError) as err:
            connection.send_result(
                msg["id"], {"error": "invalid_snapshots", "message": str(err), "job_id": job_id}
            )
            return

        runtime: DecisionRuntime = store["runtime"]
        config_choice = msg.get("config", "active")
        if config_choice == "active":
            draft_engine = runtime.config
        else:
            if isinstance(config_choice, Mapping):
                draft_raw: Mapping[str, Any] | None = config_choice
            elif config_choice == "draft":
                draft_raw = _drafts(store).get(_user_id(connection))
            else:
                draft_raw = None
            if not isinstance(draft_raw, Mapping):
                connection.send_result(msg["id"], {"error": "no_draft", "job_id": job_id})
                return
            try:
                draft_engine = parse_entry_data(draft_raw).engine_config
            except ConfigError as err:
                connection.send_result(
                    msg["id"], {"error": "invalid_config", "message": str(err), "job_id": job_id}
                )
                return

        active_engine = runtime.config

        def _run_both():
            before = _run_chunked(snapshots, active_engine, cancel_event)
            after = _run_chunked(snapshots, draft_engine, cancel_event)
            return before, after

        try:
            before_run, after_run = await hass.async_add_executor_job(_run_both)
        except _SimulationCancelledError:
            connection.send_result(msg["id"], {"job_id": job_id, "cancelled": True})
            return

        diff = diff_runs(before_run, after_run)
        connection.send_result(
            msg["id"],
            {
                "job_id": job_id,
                "cancelled": False,
                "not_live_equivalent": True,
                "resolution_limited": bool(
                    before_run.resolution_limited or after_run.resolution_limited
                ),
                "diff": diff.to_dict(),
            },
        )
    finally:
        jobs.pop(job_id, None)


@require_admin
@websocket_command(
    {
        probatio.Required("type"): _cmd("cancel_simulation"),
        probatio.Required("entry_id"): str,
        probatio.Required("job_id"): str,
    }
)
@async_response
async def handle_cancel_simulation(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Set the cancellation event for a running simulation job."""
    entry_id = msg["entry_id"]
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], {"cancelled": False, **_entry_not_found(entry_id)})
        return
    jobs = store.setdefault("simulation_jobs", {})
    event = jobs.get(str(msg.get("job_id", "")))
    if event is None:
        connection.send_result(msg["id"], {"cancelled": False})
        return
    event.set()
    connection.send_result(msg["id"], {"cancelled": True})


_HANDLERS = (
    handle_get_state,
    handle_get_config,
    handle_save_draft,
    handle_discard_draft,
    handle_preview_current,
    handle_apply_draft,
    handle_run_simulation,
    handle_cancel_simulation,
    handle_reload_integration,
)


@callback
def async_register_websocket_api(hass: HomeAssistant) -> None:
    """Register all panel commands once per hass instance."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get(_REGISTERED_KEY):
        return
    for handler in _HANDLERS:
        async_register_command(hass, handler)
    domain_data[_REGISTERED_KEY] = True
