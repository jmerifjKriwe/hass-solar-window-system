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

import asyncio
import bisect
import copy
import logging
import math
import re
import threading
from collections.abc import Mapping
from dataclasses import replace as _dc_replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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

from .archive import load_archive_snapshots
from .config import DEFAULT_NAME, ConfigError, ParsedConfig, entry_data, parse_entry_data
from .const import DOMAIN
from .engine.engine import G_VALUE, Policy, StepResult, effective_thresholds, evaluate
from .engine.model import (
    KEY_DHI,
    KEY_GHI,
    KEY_TEMP_OUTDOOR,
    Quality,
    Reading,
    SensorSpec,
    Snapshot,
    Source,
    indoor_temp_key,
    resolve,
)
from .engine.rules import Decision, RuleKind
from .engine.simulation import (
    MAX_INTERVALS_PER_KEY,
    SimulationRun,
    adapted_config,
    diff_runs,
    median_spacing,
    run_series,
    smallest_debounce_delay,
)
from .engine.solar import sun_position
from .engine.thermal import calibrate_thermal
from .history import CancelledLoad, load_history_snapshots
from .runtime import DecisionRuntime
from .snapshot import DEFAULT_SPECS, INDOOR_TEMP_TEMPLATE_KEY
from .thermal_calibration import (
    DEFAULT_DAYS,
    MAX_DAYS,
    MIN_DAYS,
    O4_NOTE,
    THERMAL_STEP,
    build_thermal_series_timed,
)

_LOGGER = logging.getLogger(__name__)

_REGISTERED_KEY = "_websocket_registered"
MAX_SNAPSHOTS = 5000
MAX_RECORDER_SNAPSHOTS = 20_000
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


def _begin_own_write(store: dict[str, Any]) -> asyncio.Event:
    """Publish the completion event the entry update listener waits on.

    Called synchronously BEFORE persisting: async_update_entry eagerly
    starts the listener, which then waits here instead of on a fixed
    number of loop turns. The writer sets the event after its synchronous
    live-replace/revision block (or on failure), so the listener always
    re-checks revisions against the final state.
    """
    event = asyncio.Event()
    store["own_write_event"] = event
    return event


def _finish_own_write(store: dict[str, Any], event: asyncio.Event) -> None:
    """Release the update listener once the own write reached a final state."""
    event.set()
    store.pop("own_write_event", None)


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


def _parsed_layer_metadata(parsed: ParsedConfig) -> dict[str, Any]:
    """Derived layered metadata of a parsed draft (no second resolver).

    Reuses the origins/effective_indoor/indoor_origins already computed by
    parse_entry_data so draft responses match get_config exactly.
    """
    return {
        "origins": copy.deepcopy(parsed.origins),
        "effective_indoor": dict(parsed.effective_indoor),
        "indoor_origins": dict(parsed.indoor_origins),
    }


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


def _serialize_sun(site: Any, at: datetime) -> dict[str, Any]:
    """Bounded sun position for the panel (numbers or None, never raises)."""
    try:
        position = sun_position(site, at)
    except TypeError, ValueError:
        return {"elevation_deg": None, "azimuth_deg": None}
    return {
        "elevation_deg": _json_number(position.elevation_deg),
        "azimuth_deg": _json_number(position.azimuth_deg),
    }


def serialize_step_result(result: StepResult) -> dict[str, Any]:
    """Bounded JSON-safe StepResult (no raw traces beyond reason/conditions).

    The serialized modes are the pre-night-gate daytime evaluations
    (see WindowResult): at night the rule traces/decisions carry the
    night OFF verdict while modes retain the underlying evaluation.
    """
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
    sun_at = last_result.evaluated_at if last_result else dt_util.utcnow()
    connection.send_result(
        msg["id"],
        {
            "entry_id": entry_id,
            "revision": runtime.config_revision,
            "last_raw_unknown": runtime.last_raw_unknown,
            "restore_complete": runtime.restore_complete,
            "reload_required": runtime.reload_required,
            "windows": windows,
            "sun": _serialize_sun(runtime.config.site, sun_at),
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
            "defaults": copy.deepcopy(parsed.defaults),
            "rooms": [room.to_dict() for room in parsed.rooms],
            "origins": copy.deepcopy(parsed.origins),
            "effective_indoor": dict(parsed.effective_indoor),
            "indoor_origins": dict(parsed.indoor_origins),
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
    connection.send_result(
        msg["id"],
        {
            "saved": True,
            "revision": runtime.config_revision,
            **_parsed_layer_metadata(parsed_draft),
        },
    )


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
            **_parsed_layer_metadata(parsed_draft),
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
    new_parsed = _dc_replace(parsed_draft, revision=new_revision)
    new_data = entry_data(new_parsed.name, new_parsed)

    # Published BEFORE persisting: async_update_entry eagerly starts the
    # update listener, which waits on this event instead of a fixed yield.
    own_write = _begin_own_write(store)

    try:
        hass.config_entries.async_update_entry(entry_obj, data=new_data)
    except Exception as err:  # noqa: BLE001 - live config untouched, report failure
        _finish_own_write(store, own_write)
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
        _finish_own_write(store, own_write)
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
    # Release the listener after the successful live swap: it re-checks the
    # revisions and ignores this apply (entry revision == runtime revision).
    _finish_own_write(store, own_write)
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
    """Resolve manual snapshot dicts through DEFAULT_SPECS into Snapshots.

    Unknown snapshot, reading and reading-entry keys raise ValueError
    (mapped to an invalid_snapshots result) instead of being dropped.
    """
    snapshots: list[Snapshot] = []
    for index, raw in enumerate(raw_snapshots):
        if not isinstance(raw, Mapping):
            raise ValueError(f"snapshots[{index}]: must be a mapping")
        unknown_keys = sorted(str(key) for key in raw if key not in ("taken_at", "readings"))
        if unknown_keys:
            raise ValueError(f"snapshots[{index}]: unknown key(s) {unknown_keys!r}")
        taken_at = _parse_dt(raw.get("taken_at"))
        readings_raw = raw.get("readings") or {}
        if not isinstance(readings_raw, Mapping):
            raise ValueError(f"snapshots[{index}].readings: must be a mapping")
        readings = {}
        for key, reading_raw in readings_raw.items():
            spec = _spec_for(str(key))
            if spec is None:
                # Never drop a reading silently: a typo would otherwise look
                # like a missing measurement in the simulation result.
                raise ValueError(f"snapshots[{index}].readings.{key}: unknown reading key")
            if not isinstance(reading_raw, Mapping):
                raise ValueError(f"snapshots[{index}].readings.{key}: must be a mapping")
            unknown_fields = sorted(
                str(field)
                for field in reading_raw
                if field not in ("value", "source", "observed_at")
            )
            if unknown_fields:
                raise ValueError(
                    f"snapshots[{index}].readings.{key}: unknown key(s) {unknown_fields!r}"
                )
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
        # adapt_interval=False: the full-series spacing already adapted
        # "effective"; re-adapting per chunk could diverge from a full run.
        run = run_series(
            chunk, effective, initial_state=state, policy=Policy.REPLAY, adapt_interval=False
        )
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


def _source_mix(snapshots) -> dict[str, int]:
    """Count OK-quality readings actually consumable by the engine, per source.

    Keys are the upper-case Source names (MEASURED/ARCHIVE/FORECAST/
    EXTERNAL/MODEL), always present. STALE/MISSING/INVALID/SUSPICIOUS
    readings and readings without a value are not consumed, so they are
    not counted.
    """
    counts = {"MEASURED": 0, "ARCHIVE": 0, "FORECAST": 0, "EXTERNAL": 0, "MODEL": 0}
    for snapshot in snapshots:
        for reading in snapshot.readings.values():
            if reading.quality is Quality.OK and reading.value is not None:
                key = str(getattr(reading.source, "value", reading.source)).upper()
                counts[key] = counts.get(key, 0) + 1
    return counts


def _run_trace_index(run: SimulationRun) -> dict[tuple[str, str], tuple[tuple, tuple, tuple]]:
    """Per (window, rule-value): (times, decisions, traces) parallel tuples."""
    collected: dict[tuple[str, str], tuple[list, list, list]] = {}
    for taken_at, result in run.entries:
        for window_id, window_result in result.windows.items():
            for kind, rule_result in window_result.rules.items():
                times, decisions, traces = collected.setdefault(
                    (window_id, kind.value), ([], [], [])
                )
                trace = rule_result.trace
                times.append(taken_at)
                decisions.append(rule_result.decision)
                traces.append((trace.mode, trace.code, trace.text_key))
    return {
        key: (tuple(times), tuple(decisions), tuple(traces))
        for key, (times, decisions, traces) in collected.items()
    }


def _trace_at(index, window_id: str, rule_value: str, at):
    """(mode, code, text_key) from the last entry at or before at, else Nones."""
    series = index.get((window_id, rule_value))
    if series is None:
        return None, None, None
    times, _decisions, traces = series
    position = bisect.bisect_right(times, at) - 1
    if position < 0:
        return None, None, None
    return traces[position]


def _run_summary(run: SimulationRun) -> dict[str, dict[str, dict[str, Any]]]:
    """Bounded per-(window, rule) summary computed by the backend.

    on_hours sums the held durations of ON decisions (entry i holds until
    entry i+1; the last entry contributes no duration) divided by 3600.
    unknown_share is the duration-weighted share of UNKNOWN decisions
    over the same held durations (count-based for a single entry, whose
    held duration is zero). Intervals are maximal constant-decision
    stretches capped at MAX_INTERVALS_PER_KEY, each carrying the mode /
    reason code / reason text key of the trace at the stretch start.
    """
    index = _run_trace_index(run)
    summary: dict[str, dict[str, dict[str, Any]]] = {}
    for (window_id, rule_value), (times, decisions, traces) in sorted(index.items()):
        on_seconds = 0.0
        unknown_seconds = 0.0
        total_seconds = 0.0
        for position, decision in enumerate(decisions):
            if position + 1 < len(times):
                duration = (times[position + 1] - times[position]).total_seconds()
            else:
                duration = 0.0
            total_seconds += duration
            if decision is Decision.ON:
                on_seconds += duration
            if decision is Decision.UNKNOWN:
                unknown_seconds += duration
        if total_seconds > 0:
            unknown_share = unknown_seconds / total_seconds
        elif decisions:
            unknown_share = sum(1 for d in decisions if d is Decision.UNKNOWN) / len(decisions)
        else:
            unknown_share = 0.0

        intervals: list[dict[str, Any]] = []
        stretch_start: int | None = None
        for position, decision in enumerate(decisions):
            if stretch_start is None:
                stretch_start = position
            elif decision is not decisions[stretch_start]:
                start_pos = stretch_start
                mode, code, text_key = traces[start_pos]
                intervals.append(
                    {
                        "start": times[start_pos].isoformat(),
                        "end": times[position].isoformat(),
                        "decision": decisions[start_pos].value,
                        "mode": mode,
                        "reason": code,
                        "reason_text_key": text_key,
                    }
                )
                stretch_start = position
        if stretch_start is not None and decisions:
            mode, code, text_key = traces[stretch_start]
            intervals.append(
                {
                    "start": times[stretch_start].isoformat(),
                    "end": times[-1].isoformat(),
                    "decision": decisions[stretch_start].value,
                    "mode": mode,
                    "reason": code,
                    "reason_text_key": text_key,
                }
            )
        summary.setdefault(window_id, {})[rule_value] = {
            "on_hours": on_seconds / 3600.0,
            "on_seconds": on_seconds,
            "unknown_share": unknown_share,
            "intervals": intervals[:MAX_INTERVALS_PER_KEY],
            "truncated": len(intervals) > MAX_INTERVALS_PER_KEY,
        }
    return summary


def _enrich_diff_intervals(diff_dict: Any, after_run: SimulationRun | None) -> Any:
    """Add the after-run trace (mode/reason/text_key) to diff intervals."""
    if after_run is None or not isinstance(diff_dict, dict):
        return diff_dict
    index = _run_trace_index(after_run)
    for window_id, rules in diff_dict.items():
        if not isinstance(rules, dict):
            continue
        for rule_value, entry in rules.items():
            if not isinstance(entry, dict):
                continue
            for interval in entry.get("intervals") or []:
                if not isinstance(interval, dict):
                    continue
                start_raw = interval.get("start")
                try:
                    start_at = _parse_dt(start_raw) if start_raw else None
                except TypeError, ValueError:
                    start_at = None
                if start_at is None:
                    mode, code, text_key = None, None, None
                else:
                    mode, code, text_key = _trace_at(
                        index, str(window_id), str(rule_value), start_at
                    )
                interval["after_mode"] = mode
                interval["after_reason"] = code
                interval["after_reason_text_key"] = text_key
                interval["mode"] = mode
                interval["reason"] = code
                interval["reason_text_key"] = text_key
    return diff_dict


def _run_and_summarize(
    snapshots,
    active_engine,
    after_engine,
    cancel_event: threading.Event,
) -> tuple[str, Any]:
    """Executor job: run the series and compute every payload piece.

    Returns ("ok", pieces) where pieces carries resolution_limited (from
    the runs), source_mix, runs summaries and the enriched diff (None
    when there is no after run), ("cancelled", None) when cancel_event
    was set at a chunk boundary, or ("run_failed", message) for any
    other exception (logged server-side). Running diff/summaries here
    keeps all long post-processing off the event loop; the handler
    re-checks cancel_event after the await before sending success.
    after_engine None means active-only (no draft run, no diff): the
    unified contract runs a draft only when the caller selected it.
    """
    try:
        before_run = _run_chunked(snapshots, active_engine, cancel_event)
        after_run = (
            _run_chunked(snapshots, after_engine, cancel_event)
            if after_engine is not None
            else None
        )
        diff_dict = (
            _enrich_diff_intervals(diff_runs(before_run, after_run).to_dict(), after_run)
            if after_run is not None
            else None
        )
        pieces = {
            "resolution_limited": bool(
                before_run.resolution_limited
                or (after_run.resolution_limited if after_run is not None else False)
            ),
            "source_mix": _source_mix(snapshots),
            "runs": {
                "active": _run_summary(before_run),
                "draft": _run_summary(after_run) if after_run is not None else None,
            },
            "diff": diff_dict,
        }
        return "ok", pieces
    except _SimulationCancelledError:
        return "cancelled", None
    except Exception as err:  # noqa: BLE001 - mapped to a run_failed result
        _LOGGER.exception("Solar Window simulation run failed: %s", err)
        return "run_failed", str(err)


@require_admin
@websocket_command(
    {
        probatio.Required("type"): _cmd("run_simulation"),
        probatio.Required("entry_id"): str,
        probatio.Required("source"): str,
        probatio.Required("job_id"): str,
        probatio.Optional("snapshots"): list,
        probatio.Optional("config"): probatio.Any(str, dict),
        probatio.Optional("config_source"): str,
        probatio.Optional("start"): str,
        probatio.Optional("end"): str,
    }
)
@async_response
async def handle_run_simulation(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Run a simulation from a fresh state; never touches the live config.

    source "manual" keeps the Task 7 behaviour (snapshots list, legacy
    config "active"/"draft"/inline dict, artificial=True). Sources
    "recorder"/"archive" load snapshots for [start, end] through the
    Task 8 loaders using the bindings/site of the chosen config
    (config_source "active" (default) or "draft", the stored draft),
    with the per-job cancel Event handed to the loader; the loader
    itself offloads its DB/HTTP work, and the engine series run in the
    executor in chunks of 200. Unified contract for every source:
    config_source selects which config runs as after (and which
    bindings load); a draft run happens only when config_source is
    draft and a draft exists, otherwise runs.draft and diff are null
    everywhere. Snapshot loads above 20_000 points (recorder/archive)
    return a too_large result; loader failures (grid guard, archive
    HTTP, ...) return load_failed results -- no exception escapes.

    start/end arrive as ISO datetimes: aware values are honoured as
    instants, naive values are interpreted as UTC (clients should send
    aware ISO; the panel builder converts local picker times to aware
    UTC ISO before sending). Ranges whose preflight point estimate
    (15-minute recorder grid / hourly archive midpoints) exceeds
    20_000 return too_large before any loading. Engine runs plus
    diff/summary post-processing run as ONE executor job; failures
    there return run_failed, and a cancel landing after the executor
    await still yields a cancelled (never success) result.
    """
    entry_id = msg["entry_id"]
    job_id = str(msg.get("job_id", ""))
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], {**_entry_not_found(entry_id), "job_id": job_id})
        return

    source = msg.get("source")
    if source not in ("manual", "recorder", "archive"):
        connection.send_result(
            msg["id"],
            {"error": "unsupported_source", "source": source, "job_id": job_id, "cancelled": False},
        )
        return

    jobs = store.setdefault("simulation_jobs", {})
    cancel_event = jobs.setdefault(job_id, threading.Event())
    try:
        runtime: DecisionRuntime = store["runtime"]
        active_parsed = _current_parsed(store)

        config_source_raw = msg.get("config_source")
        legacy_config = msg.get("config")
        inline_draft = legacy_config if isinstance(legacy_config, Mapping) else None
        if config_source_raw is not None:
            if config_source_raw not in ("active", "draft"):
                connection.send_result(
                    msg["id"],
                    {
                        "error": "invalid_config_source",
                        "config_source": config_source_raw,
                        "job_id": job_id,
                        "cancelled": False,
                    },
                )
                return
            config_source = str(config_source_raw)
        elif inline_draft is not None or legacy_config == "draft":
            config_source = "draft"
        elif legacy_config is None or legacy_config == "active":
            config_source = "active"
        else:
            connection.send_result(
                msg["id"], {"error": "no_draft", "job_id": job_id, "cancelled": False}
            )
            return

        stored_draft = _drafts(store).get(_user_id(connection))
        candidate_raw: Mapping[str, Any] | None = (
            inline_draft
            if inline_draft is not None
            else (stored_draft if isinstance(stored_draft, Mapping) else None)
        )
        # Unified contract: the draft candidate is only consulted when
        # the caller selected it (config_source draft; an inline legacy
        # draft dict without explicit config_source implies draft above).
        need_candidate = config_source == "draft"
        candidate_parsed: ParsedConfig | None = None
        if need_candidate and candidate_raw is not None:
            try:
                candidate_parsed = parse_entry_data(candidate_raw)
            except ConfigError as err:
                connection.send_result(
                    msg["id"],
                    {
                        "error": "invalid_config",
                        "message": str(err),
                        "job_id": job_id,
                        "cancelled": False,
                    },
                )
                return
        if config_source == "draft" and candidate_parsed is None:
            connection.send_result(
                msg["id"], {"error": "no_draft", "job_id": job_id, "cancelled": False}
            )
            return

        selected_parsed = candidate_parsed if config_source == "draft" else active_parsed
        assert selected_parsed is not None

        if source == "manual":
            raw_snapshots = msg.get("snapshots")
            if not isinstance(raw_snapshots, list):
                connection.send_result(msg["id"], {"error": "invalid_snapshots", "job_id": job_id})
                return
            if len(raw_snapshots) > MAX_SNAPSHOTS:
                connection.send_result(msg["id"], {"error": "too_large", "job_id": job_id})
                return
            try:
                snapshots = _build_snapshots(raw_snapshots)
            except (TypeError, ValueError) as err:
                connection.send_result(
                    msg["id"], {"error": "invalid_snapshots", "message": str(err), "job_id": job_id}
                )
                return
            if cancel_event.is_set():
                connection.send_result(msg["id"], {"job_id": job_id, "cancelled": True})
                return
            after_engine = (
                candidate_parsed.engine_config
                if config_source == "draft" and candidate_parsed is not None
                else None
            )

            kind, pieces = await hass.async_add_executor_job(
                partial(
                    _run_and_summarize,
                    snapshots,
                    runtime.config,
                    after_engine,
                    cancel_event,
                )
            )
            if kind == "cancelled" or cancel_event.is_set():
                connection.send_result(msg["id"], {"job_id": job_id, "cancelled": True})
                return
            if kind == "run_failed":
                connection.send_result(
                    msg["id"],
                    {
                        "error": "run_failed",
                        "message": str(pieces),
                        "job_id": job_id,
                        "cancelled": False,
                    },
                )
                return
            connection.send_result(
                msg["id"],
                {
                    "job_id": job_id,
                    "cancelled": False,
                    "source": "manual",
                    "artificial": True,
                    "load_source": "manual",
                    "not_live_equivalent": True,
                    "resolution_limited": pieces["resolution_limited"],
                    "warnings": [],
                    "source_mix": pieces["source_mix"],
                    "points": len(snapshots),
                    "runs": pieces["runs"],
                    "diff": pieces["diff"],
                },
            )
            return

        start_raw = msg.get("start")
        end_raw = msg.get("end")
        if not start_raw or not end_raw:
            connection.send_result(
                msg["id"],
                {
                    "error": "invalid_range",
                    "message": "start and end are required for recorder/archive simulations",
                    "job_id": job_id,
                    "cancelled": False,
                },
            )
            return
        try:
            start_dt = _parse_dt(start_raw)
            end_dt = _parse_dt(end_raw)
        except (TypeError, ValueError) as err:
            connection.send_result(
                msg["id"],
                {
                    "error": "invalid_range",
                    "message": str(err),
                    "job_id": job_id,
                    "cancelled": False,
                },
            )
            return
        if end_dt < start_dt:
            connection.send_result(
                msg["id"],
                {
                    "error": "invalid_range",
                    "message": "end must not be before start",
                    "job_id": job_id,
                    "cancelled": False,
                },
            )
            return
        if cancel_event.is_set():
            connection.send_result(msg["id"], {"job_id": job_id, "cancelled": True})
            return

        # Preflight BEFORE any loading: recorder grids step 15 min,
        # archive snapshots are hourly (midpoints), so the upper-bound
        # point estimate is range/step + 1 in both paths.
        if source == "recorder":
            estimated_points = (end_dt - start_dt) // timedelta(minutes=15) + 1
        else:
            estimated_points = (end_dt - start_dt) // timedelta(hours=1) + 1
        if estimated_points > MAX_RECORDER_SNAPSHOTS:
            connection.send_result(
                msg["id"],
                {
                    "error": "too_large",
                    "job_id": job_id,
                    "cancelled": False,
                    "estimated_points": estimated_points,
                },
            )
            return

        try:
            if source == "recorder":
                load_result = await load_history_snapshots(
                    hass,
                    selected_parsed.snapshot_config,
                    start_dt,
                    end_dt,
                    cancel_event=cancel_event,
                )
            else:
                load_result = await load_archive_snapshots(
                    selected_parsed.engine_config.site,
                    start_dt,
                    end_dt,
                    hass=hass,
                    cancel_event=cancel_event,
                )
        except CancelledLoad:
            connection.send_result(msg["id"], {"job_id": job_id, "cancelled": True})
            return
        except Exception as err:  # noqa: BLE001 - domain failure becomes a result
            _LOGGER.warning("Solar Window simulation load failed for %s: %s", entry_id, err)
            connection.send_result(
                msg["id"],
                {"error": "load_failed", "message": str(err), "job_id": job_id, "cancelled": False},
            )
            return

        if cancel_event.is_set():
            connection.send_result(msg["id"], {"job_id": job_id, "cancelled": True})
            return

        snapshots = sorted(
            (timed.snapshot for timed in load_result.snapshots), key=lambda snap: snap.taken_at
        )
        if len(snapshots) > MAX_RECORDER_SNAPSHOTS:
            connection.send_result(
                msg["id"],
                {
                    "error": "too_large",
                    "job_id": job_id,
                    "cancelled": False,
                    "points": len(snapshots),
                },
            )
            return

        draft_engine = (
            candidate_parsed.engine_config
            if config_source == "draft" and candidate_parsed is not None
            else None
        )

        kind, pieces = await hass.async_add_executor_job(
            partial(
                _run_and_summarize,
                snapshots,
                runtime.config,
                draft_engine,
                cancel_event,
            )
        )
        if kind == "cancelled" or cancel_event.is_set():
            connection.send_result(msg["id"], {"job_id": job_id, "cancelled": True})
            return
        if kind == "run_failed":
            connection.send_result(
                msg["id"],
                {
                    "error": "run_failed",
                    "message": str(pieces),
                    "job_id": job_id,
                    "cancelled": False,
                },
            )
            return
        load_source = getattr(load_result.source, "value", load_result.source)
        connection.send_result(
            msg["id"],
            {
                "job_id": job_id,
                "cancelled": False,
                "source": source,
                "artificial": False,
                "load_source": str(load_source),
                "not_live_equivalent": True,
                "resolution_limited": bool(
                    pieces["resolution_limited"] or getattr(load_result, "truncated", False)
                ),
                "warnings": list(load_result.warnings),
                "source_mix": pieces["source_mix"],
                "points": len(snapshots),
                "runs": pieces["runs"],
                "diff": pieces["diff"],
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


_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_local_day(
    day_raw: Any, timezone_name: str
) -> tuple[datetime, datetime, datetime] | None:
    """Resolve a YYYY-MM-DD local day to (start_utc, end_utc, noon_utc)."""
    if not isinstance(day_raw, str) or not _DAY_RE.match(day_raw):
        return None
    try:
        day = datetime.strptime(day_raw, "%Y-%m-%d").date()
    except ValueError:
        return None
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError, ValueError:
        tz = UTC
    start_local = datetime(day.year, day.month, day.day, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    noon_local = start_local + timedelta(hours=12)
    return (
        start_local.astimezone(UTC),
        end_local.astimezone(UTC),
        noon_local.astimezone(UTC),
    )


def _usable_reading_value(snapshot: Snapshot, key: str) -> Any:
    """Raw reading value when quality is OK, else None (chart gap)."""
    reading = snapshot.readings.get(key)
    if reading is None or reading.quality is not Quality.OK:
        return None
    return _json_number(reading.value)


def _shading_decisions(result: Any, window_id: str) -> tuple[str, str]:
    window_result = result.windows.get(window_id) if result is not None else None
    rule = window_result.rules.get(RuleKind.SHADING) if window_result is not None else None
    if rule is None:
        return "unknown", "unknown"
    return rule.decision.value, rule.raw_decision.value


def _build_day_points(snapshots, active_run, draft_run, window_id: str) -> list[dict[str, Any]]:
    active_by_time = dict(active_run.entries)
    draft_by_time = dict(draft_run.entries) if draft_run else {}
    points: list[dict[str, Any]] = []
    for snapshot in snapshots:
        decision, raw_decision = _shading_decisions(
            active_by_time.get(snapshot.taken_at), window_id
        )
        window_result = None
        active_result = active_by_time.get(snapshot.taken_at)
        if active_result is not None:
            window_result = active_result.windows.get(window_id)
        load = window_result.load if window_result is not None else None
        point: dict[str, Any] = {
            "t": snapshot.taken_at.isoformat(),
            "ghi": _usable_reading_value(snapshot, KEY_GHI),
            "dhi": _usable_reading_value(snapshot, KEY_DHI),
            "beam_wm2": _json_number(load.beam_wm2) if load is not None else None,
            "diffuse_wm2": _json_number(load.diffuse_wm2) if load is not None else None,
            "temp_outdoor": _usable_reading_value(snapshot, KEY_TEMP_OUTDOOR),
            "temp_indoor": _usable_reading_value(snapshot, indoor_temp_key(window_id)),
            "decision": decision,
            "raw_decision": raw_decision,
            "unknown": decision == "unknown",
        }
        if draft_run is not None:
            draft_decision, _draft_raw = _shading_decisions(
                draft_by_time.get(snapshot.taken_at), window_id
            )
            point["draft_decision"] = draft_decision
            point["draft_changed"] = draft_decision != decision
        points.append(point)
    return points


@require_admin
@websocket_command(
    {
        probatio.Required("type"): _cmd("get_day_chart"),
        probatio.Required("entry_id"): str,
        probatio.Required("window_id"): str,
        probatio.Required("day"): str,
        probatio.Required("source"): str,
        probatio.Optional("config_source"): str,
    }
)
@async_response
async def handle_get_day_chart(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Replay one local day for one window and return bounded chart points.

    Decisions are backend verdicts from run_series(REPLAY); the panel only
    renders them. With config_source="draft" both the active and the stored
    draft series run and every point carries draft_decision plus the
    backend-computed draft_changed flag. Domain failures (unknown window,
    invalid day, unsupported source, no draft) return an error result.
    """
    entry_id = msg["entry_id"]
    window_id = str(msg.get("window_id", ""))
    day_raw = msg.get("day")
    source = msg.get("source")
    config_source = msg.get("config_source") or "active"
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(msg["id"], _entry_not_found(entry_id))
        return
    if config_source not in ("active", "draft"):
        connection.send_result(
            msg["id"], {"error": "invalid_config_source", "config_source": config_source}
        )
        return
    if source not in ("recorder", "archive"):
        connection.send_result(msg["id"], {"error": "unsupported_source", "source": source})
        return

    runtime: DecisionRuntime = store["runtime"]
    site = runtime.config.site
    parsed_day = _parse_local_day(day_raw, site.timezone_name)
    if parsed_day is None:
        connection.send_result(msg["id"], {"error": "invalid_day", "day": day_raw})
        return
    start_utc, end_utc, noon_utc = parsed_day

    draft_parsed: ParsedConfig | None = None
    draft_engine = None
    if config_source == "draft":
        draft_raw = _drafts(store).get(_user_id(connection))
        if not isinstance(draft_raw, Mapping):
            connection.send_result(msg["id"], {"error": "no_draft"})
            return
        try:
            draft_parsed = parse_entry_data(draft_raw)
        except ConfigError as err:
            connection.send_result(msg["id"], {"error": "invalid_config", "message": str(err)})
            return
        draft_engine = draft_parsed.engine_config

    primary_engine = draft_engine if draft_engine is not None else runtime.config
    window = next((w for w in primary_engine.windows if w.window_id == window_id), None)
    if window is None:
        connection.send_result(msg["id"], {"error": "unknown_window", "window_id": window_id})
        return
    active_window = next((w for w in runtime.config.windows if w.window_id == window_id), window)

    snapshot_config = (
        draft_parsed.snapshot_config
        if draft_parsed is not None
        else _current_parsed(store).snapshot_config
    )
    try:
        if source == "recorder":
            load_result = await load_history_snapshots(hass, snapshot_config, start_utc, end_utc)
        else:
            load_result = await load_archive_snapshots(site, start_utc, end_utc, hass=hass)
    except Exception as err:  # noqa: BLE001 - domain failure becomes a result
        _LOGGER.warning("Solar Window day chart load failed for %s: %s", entry_id, err)
        connection.send_result(msg["id"], {"error": "load_failed", "message": str(err)})
        return

    snapshots = sorted(
        (timed.snapshot for timed in load_result.snapshots if start_utc <= timed.at < end_utc),
        key=lambda snap: snap.taken_at,
    )

    def _run_series_both():
        active = run_series(snapshots, runtime.config, policy=Policy.REPLAY)
        draft = (
            run_series(snapshots, draft_engine, policy=Policy.REPLAY)
            if draft_engine is not None
            else None
        )
        return active, draft

    try:
        active_run, draft_run = await hass.async_add_executor_job(_run_series_both)
    except Exception as err:  # noqa: BLE001 - domain failure becomes a result
        _LOGGER.warning("Solar Window day chart run failed for %s: %s", entry_id, err)
        connection.send_result(msg["id"], {"error": "run_failed", "message": str(err)})
        return

    direct, diffus, threshold_c = effective_thresholds(runtime.config, active_window)
    result: dict[str, Any] = {
        "entry_id": entry_id,
        "window_id": window_id,
        "day": day_raw,
        "source": source,
        "not_live_equivalent": True,
        "resolution_limited": bool(
            active_run.resolution_limited
            or (draft_run.resolution_limited if draft_run is not None else False)
        ),
        "points": _build_day_points(snapshots, active_run, draft_run, window_id),
        "thresholds": {"direct": direct, "diffus": diffus, "c": threshold_c},
        "sun": _serialize_sun(site, noon_utc),
    }
    if draft_run is not None and draft_engine is not None:
        draft_window = next((w for w in draft_engine.windows if w.window_id == window_id), window)
        d_direct, d_diffus, d_c = effective_thresholds(draft_engine, draft_window)
        result["draft_thresholds"] = {
            "direct": d_direct,
            "diffus": d_diffus,
            "c": d_c,
        }
    connection.send_result(msg["id"], result)


def _thermal_result_base(
    entry_id: str, window_id: str, room_key: str | None, **extra: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "entry_id": entry_id,
        "window_id": window_id,
        "room_key": room_key,
        "source": None,
        "truncated": False,
        "resolution_limited": False,
        "warnings": [],
        "feeds_rules": False,
        "note": O4_NOTE,
    }
    payload.update(extra)
    return payload


def _thermal_load_fields(load: Any) -> dict[str, Any]:
    source = getattr(load, "source", None)
    source_value = str(getattr(source, "value", source)) if source is not None else None
    truncated = bool(getattr(load, "truncated", False))
    raw_warnings = getattr(load, "warnings", ()) or ()
    return {
        "source": source_value,
        "truncated": truncated,
        "resolution_limited": truncated or source_value == "statistics",
        "warnings": [str(item) for item in raw_warnings],
    }


def _thermal_context(parsed: ParsedConfig, window_id: str) -> tuple[Any, str, str | None]:
    """Resolve active window/room_key/bindings or an error code."""
    window = next(
        (w for w in parsed.engine_config.windows if w.window_id == window_id),
        None,
    )
    if window is None:
        return None, window_id, "unknown_window"
    room_key = parsed.window_room_ids.get(window_id) or window_id
    if not parsed.effective_indoor.get(window_id):
        return window, room_key, "no_indoor"
    entity_ids = parsed.snapshot_config.entity_ids
    if KEY_TEMP_OUTDOOR not in entity_ids:
        return window, room_key, "no_outdoor"
    if KEY_GHI not in entity_ids:
        return window, room_key, "no_ghi"
    return window, room_key, None


@require_admin
@websocket_command(
    {
        probatio.Required("type"): _cmd("calibrate_thermal"),
        probatio.Required("entry_id"): str,
        probatio.Required("window_id"): str,
        probatio.Optional("days"): object,
    }
)
@async_response
async def handle_calibrate_thermal(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Calibrate the thermal model for one window from recorder history.

    Reads the ACTIVE parsed config (never a draft): effective indoor entity
    for the window, temp_outdoor binding and ghi binding from entry
    entity_ids (tuple/attribute bindings are accepted and resolved by the
    history loader). Loads up to `days` (default 14, range 1..30) of
    recorder snapshots on a 15-minute grid through load_history_snapshots,
    then builds the series and runs calibrate_thermal in the executor.

    Series semantics: room/outdoor are measured °C; solar is
    GHI * (g_value * effective glass area m²) in W as the solar_open_w heat
    input calibrate_thermal expects (see thermal_calibration.py). Snapshots
    missing any of the three readings are dropped, never interpolated.
    Adjacent pairs are only paired when their timestamps differ by the grid
    step exactly (15 min recorder; gaps are never crossed). Statistics-sourced
    loads (source=statistics) are deduplicated to the hourly statistic grid
    and calibrated with step_seconds=3600. The response carries source,
    truncated, resolution_limited and the loader warnings.

    A valid calibration is persisted in the config entry under
    thermal[room_id or window_id] via the same async_update_entry path drafts
    use, bumping the config revision once and updating live parsed metadata
    synchronously (non-structural: no reload). After every await the config
    is re-read fresh and the expected revision is checked (CAS): a concurrent
    draft apply/calibration returns revision_conflict instead of overwriting,
    and room_key/bindings are re-validated against the fresh parsed config.
    An invalid calibration (too few usable samples or RMSE above the limit)
    returns valid=false with the engine defaults and does NOT overwrite an
    existing stored calibration.

    O4: the stored calibration is never read by any rule, policy or
    evaluate() call; every response carries feeds_rules=false and O4_NOTE.
    Domain failures are result payloads (error keys), never exceptions:
    unknown_window, invalid_days, no_indoor, no_outdoor, no_ghi,
    recorder_unavailable, not_enough_data (plus persist_failed on write error).
    """
    entry_id = msg["entry_id"]
    window_id = str(msg.get("window_id", ""))
    store = _store(hass, entry_id)
    if store is None:
        connection.send_result(
            msg["id"],
            {
                **{"error": "entry_not_found", "entry_id": entry_id},
                "window_id": window_id,
                "feeds_rules": False,
                "note": O4_NOTE,
            },
        )
        return

    days_raw = msg.get("days", DEFAULT_DAYS)
    if (
        isinstance(days_raw, bool)
        or not isinstance(days_raw, int)
        or not MIN_DAYS <= days_raw <= MAX_DAYS
    ):
        connection.send_result(
            msg["id"],
            {
                "error": "invalid_days",
                "message": f"days must be an integer in {MIN_DAYS}..{MAX_DAYS}",
                "window_id": window_id,
                "feeds_rules": False,
                "note": O4_NOTE,
            },
        )
        return
    days = days_raw

    runtime: DecisionRuntime = store["runtime"]
    expected_revision = runtime.config_revision
    parsed = _current_parsed(store)
    window, room_key, context_error = _thermal_context(parsed, window_id)
    if context_error is not None:
        connection.send_result(
            msg["id"],
            _thermal_result_base(entry_id, window_id, room_key, error=context_error),
        )
        return

    end = dt_util.utcnow().replace(second=0, microsecond=0)
    start = end - timedelta(days=days)
    try:
        load = await load_history_snapshots(
            hass,
            parsed.snapshot_config,
            start,
            end,
            step=THERMAL_STEP,
        )
    except CancelledLoad:
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id,
                window_id,
                room_key,
                error="recorder_unavailable",
                message="history load was cancelled",
            ),
        )
        return
    except Exception as err:  # noqa: BLE001 - recorder failures are result payloads
        _LOGGER.warning(
            "Solar Window thermal calibration history load failed for %s/%s: %s",
            entry_id,
            window_id,
            err,
        )
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id,
                window_id,
                room_key,
                error="recorder_unavailable",
                message=str(err),
            ),
        )
        return

    load_fields = _thermal_load_fields(load)
    hourly = load_fields["source"] == "statistics"
    expected_step_seconds = 3600 if hourly else int(THERMAL_STEP.total_seconds())
    solar_gain = G_VALUE * window.geometry.effective_area_m2

    def _calibrate_job() -> tuple[bool, Any, Any]:
        series = build_thermal_series_timed(
            load.snapshots,
            window_id,
            solar_gain_factor_w_per_wm2=solar_gain,
            hourly=hourly,
            grid_step_seconds=float(expected_step_seconds),
        )
        if not series.room_c:
            return False, series, None
        calibration = calibrate_thermal(
            series.room_c,
            series.outdoor_c,
            series.solar_w,
            step_seconds=expected_step_seconds,
            elapsed_seconds=series.elapsed_seconds,
        )
        return True, series, calibration

    try:
        has_samples, _series, calibration = await hass.async_add_executor_job(_calibrate_job)
    except Exception as err:  # noqa: BLE001 - computation failures are result payloads
        _LOGGER.exception("Solar Window thermal calibration failed for %s/%s", entry_id, window_id)
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id,
                window_id,
                room_key,
                error="not_enough_data",
                message=str(err),
                **load_fields,
            ),
        )
        return

    cal_payload = calibration.to_dict() if calibration is not None else {}

    # Fresh read + CAS after every await: a concurrent draft apply or another
    # calibration changes the revision (and entry/parsed data). Never persist
    # a stale snapshot over it; conflict is a result payload.
    fresh_runtime: DecisionRuntime = store["runtime"]
    fresh_revision = fresh_runtime.config_revision
    if fresh_revision != expected_revision:
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id,
                window_id,
                room_key,
                **cal_payload,
                stored=False,
                error="revision_conflict",
                message=(
                    f"Konfiguration wurde während der Kalibrierung geändert "
                    f"(erwartete Revision {expected_revision}, aktuell {fresh_revision})"
                ),
                expected_revision=expected_revision,
                current_revision=fresh_revision,
                **load_fields,
            ),
        )
        return

    fresh_parsed = _current_parsed(store)
    fresh_window, fresh_room_key, fresh_error = _thermal_context(fresh_parsed, window_id)
    if fresh_error is not None or fresh_window is None:
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id,
                window_id,
                fresh_room_key,
                error=fresh_error or "unknown_window",
                **load_fields,
            ),
        )
        return
    room_key = fresh_room_key
    parsed = fresh_parsed
    runtime = fresh_runtime

    if not has_samples or calibration is None:
        missing_statistics = [
            warning for warning in load_fields["warnings"] if warning.startswith("no_statistics:")
        ]
        if missing_statistics:
            message = "Keine Statistikdaten für: " + ", ".join(missing_statistics)
        else:
            message = "no complete indoor/outdoor/GHI samples in the period"
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id,
                window_id,
                room_key,
                error="not_enough_data",
                message=message,
                missing_statistics=missing_statistics,
                **load_fields,
            ),
        )
        return

    if not calibration.valid:
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id,
                window_id,
                room_key,
                **cal_payload,
                stored=False,
                revision=runtime.config_revision,
                **load_fields,
            ),
        )
        return

    entry_obj = hass.config_entries.async_get_entry(entry_id)
    if entry_obj is None:
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id, window_id, room_key, error="entry_not_found", **load_fields
            ),
        )
        return

    new_thermal = dict(parsed.thermal)
    new_thermal[room_key] = calibration
    new_revision = runtime.config_revision + 1
    new_parsed = _dc_replace(parsed, thermal=new_thermal, revision=new_revision)
    new_data = entry_data(new_parsed.name, new_parsed)
    # Same own-write contract as apply_draft: the listener waits for the
    # synchronous revision bump below instead of a fixed loop yield.
    own_write = _begin_own_write(store)
    try:
        hass.config_entries.async_update_entry(entry_obj, data=new_data)
    except Exception as err:  # noqa: BLE001 - live state untouched, report failure
        _finish_own_write(store, own_write)
        _LOGGER.warning(
            "Solar Window thermal calibration could not persist entry %s: %s",
            entry_id,
            err,
        )
        connection.send_result(
            msg["id"],
            _thermal_result_base(
                entry_id,
                window_id,
                room_key,
                **cal_payload,
                stored=False,
                error="persist_failed",
                message=str(err),
                revision=runtime.config_revision,
                **load_fields,
            ),
        )
        return

    # Synchronous metadata revision bump: no await between persistence and
    # this block, so the update listener sees equal revisions and ignores our
    # own write (non-structural, no reload).
    runtime.config_revision = new_revision
    store["parsed"] = new_parsed
    _finish_own_write(store, own_write)
    connection.send_result(
        msg["id"],
        _thermal_result_base(
            entry_id,
            window_id,
            room_key,
            **cal_payload,
            stored=True,
            revision=new_revision,
            **load_fields,
        ),
    )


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
    handle_get_day_chart,
    handle_calibrate_thermal,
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
