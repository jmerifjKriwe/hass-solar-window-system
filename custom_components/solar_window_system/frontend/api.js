// Transport + polling for the Solar Window System panel.
//
// The transport mirrors the Home Assistant websocket promise shape:
// transport(msg) -> Promise<result>. In the real panel this is
// hass.connection.sendMessagePromise; in tests and in the mock harness
// it is a plain function returning fixture payloads.

export const GET_STATE_TYPE = "solar_window_system/get_state";
export const GET_CONFIG_TYPE = "solar_window_system/get_config";
export const SAVE_DRAFT_TYPE = "solar_window_system/save_draft";
export const DISCARD_DRAFT_TYPE = "solar_window_system/discard_draft";
export const PREVIEW_CURRENT_TYPE = "solar_window_system/preview_current";
export const APPLY_DRAFT_TYPE = "solar_window_system/apply_draft";
export const GET_DAY_CHART_TYPE = "solar_window_system/get_day_chart";
export const RELOAD_INTEGRATION_TYPE = "solar_window_system/reload_integration";
export const RUN_SIMULATION_TYPE = "solar_window_system/run_simulation";
export const CANCEL_SIMULATION_TYPE = "solar_window_system/cancel_simulation";
export const CALIBRATE_THERMAL_TYPE = "solar_window_system/calibrate_thermal";
export const DEFAULT_POLL_INTERVAL_MS = 5000;

/**
 * Resolve the config entry id from the panel config handed over by
 * Home Assistant (registered in panel.py). Returns the entry_id
 * string, or null when the config carries none -- the panel then
 * renders its not-configured message. Config is the only source:
 * no globals or hass fields are consulted.
 */
export function resolveEntryId(config) {
  const entryId = config?.entry_id;
  return typeof entryId === "string" && entryId !== "" ? entryId : null;
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function deepClone(value) {
  if (value === null || value === undefined) {
    return value;
  }
  return JSON.parse(JSON.stringify(value));
}

/**
 * Merge a pasted legacy-import JSON into the current config as a draft.
 *
 * Pure mapping only (the backend validates the result on save_draft):
 * name/site/engine/entity_ids/thermal are injected from the current
 * config, windows + indoor_entity_ids are taken from the import, and
 * legacy_reference/source are stripped (top level and per window).
 * The merged draft carries no revision, so the normal save_draft ->
 * apply_draft(expected_revision) flow applies unchanged.
 *
 * importJson may be the pasted text or an already-parsed object.
 * Malformed input returns { ok: false, error } instead of throwing,
 * so the panel can show the error without crashing.
 */
export function mergeImportDraft(currentConfig, importJson) {
  const fail = (error) => ({ ok: false, error });
  if (!isPlainObject(currentConfig)) {
    return fail("Import fehlgeschlagen: keine aktuelle Konfiguration geladen.");
  }
  let imported = importJson;
  if (typeof importJson === "string") {
    try {
      imported = JSON.parse(importJson);
    } catch (err) {
      return fail(`Import fehlgeschlagen: ungültiges JSON (${err?.message ?? err}).`);
    }
  }
  if (!isPlainObject(imported)) {
    return fail("Import fehlgeschlagen: das JSON muss ein Objekt sein.");
  }
  if (!Array.isArray(imported.windows)) {
    return fail("Import fehlgeschlagen: 'windows' fehlt oder ist keine Liste.");
  }
  if (
    imported.indoor_entity_ids !== undefined &&
    !isPlainObject(imported.indoor_entity_ids)
  ) {
    return fail("Import fehlgeschlagen: 'indoor_entity_ids' muss ein Objekt sein.");
  }
  const merged = deepClone(currentConfig);
  merged.windows = deepClone(imported.windows).map((window) => {
    if (isPlainObject(window)) {
      delete window.legacy_reference;
      delete window.source;
    }
    return window;
  });
  merged.indoor_entity_ids = deepClone(imported.indoor_entity_ids ?? {});
  delete merged.legacy_reference;
  delete merged.source;
  delete merged.revision;
  return { ok: true, config: merged };
}

/**
 * Create the panel API over a websocket-like transport.
 * getState(entryId) sends { type: "solar_window_system/get_state",
 * entry_id } and resolves with the backend result payload.
 */
export function createApi(transport) {
  if (typeof transport !== "function") {
    throw new TypeError("createApi requires a transport function");
  }
  let pollTimer = null;
  let pollInFlight = false;
  // Generation token: stopPolling/startPolling bumps it, so a response
  // from an older (stopped or replaced) poll can never reach the new
  // callbacks or clear the new poll's in-flight flag.
  let pollGeneration = 0;

  function send(msg) {
    // Defer through a promise so a synchronously throwing transport
    // surfaces as a rejection the caller can handle uniformly.
    return Promise.resolve().then(() => transport(msg));
  }

  function getState(entryId) {
    return send({ type: GET_STATE_TYPE, entry_id: entryId });
  }

  function getConfig(entryId) {
    return send({ type: GET_CONFIG_TYPE, entry_id: entryId });
  }

  function saveDraft(entryId, draft) {
    return send({ type: SAVE_DRAFT_TYPE, entry_id: entryId, draft });
  }

  function discardDraft(entryId) {
    return send({ type: DISCARD_DRAFT_TYPE, entry_id: entryId });
  }

  function previewCurrent(entryId, draft) {
    const msg = { type: PREVIEW_CURRENT_TYPE, entry_id: entryId };
    if (draft !== undefined) {
      msg.draft = draft;
    }
    return send(msg);
  }

  function applyDraft(entryId, expectedRevision, draft) {
    const msg = {
      type: APPLY_DRAFT_TYPE,
      entry_id: entryId,
      expected_revision: expectedRevision,
    };
    if (draft !== undefined) {
      msg.draft = draft;
    }
    return send(msg);
  }

  function getDayChart(entryId, options = {}) {
    const msg = {
      type: GET_DAY_CHART_TYPE,
      entry_id: entryId,
      window_id: options.window_id ?? options.windowId,
      day: options.day,
      source: options.source,
    };
    if (options.config_source !== undefined) {
      msg.config_source = options.config_source;
    } else if (options.configSource !== undefined) {
      msg.config_source = options.configSource;
    }
    return send(msg);
  }

  function reloadIntegration(entryId) {
    return send({ type: RELOAD_INTEGRATION_TYPE, entry_id: entryId });
  }

  function runSimulation(requestMsg) {
    return send(requestMsg);
  }

  function cancelSimulation(entryId, jobId) {
    return send({ type: CANCEL_SIMULATION_TYPE, entry_id: entryId, job_id: jobId });
  }

  function calibrateThermal(entryId, windowId, days) {
    const msg = {
      type: CALIBRATE_THERMAL_TYPE,
      entry_id: entryId,
      window_id: windowId,
    };
    if (days !== undefined) {
      msg.days = days;
    }
    return send(msg);
  }

  /**
   * Poll getState every intervalMs (default 5s) while started.
   * Fetches immediately, skips ticks while a fetch is in flight, and
   * reports failures via options.onError without stopping the poll.
   * Returns a stop function; api.stopPolling() does the same.
   */
  function startPolling(entryId, onState, options = {}) {
    stopPolling();
    const generation = pollGeneration;
    const intervalMs = options.intervalMs ?? DEFAULT_POLL_INTERVAL_MS;
    const onError = options.onError;
    const tick = () => {
      if (pollInFlight) {
        return;
      }
      pollInFlight = true;
      getState(entryId)
        .then((state) => {
          if (generation === pollGeneration) {
            onState(state);
          }
        })
        .catch((err) => {
          if (generation === pollGeneration && typeof onError === "function") {
            onError(err);
          }
        })
        .finally(() => {
          if (generation === pollGeneration) {
            pollInFlight = false;
          }
        });
    };
    tick();
    pollTimer = setInterval(tick, intervalMs);
    return stopPolling;
  }

  function stopPolling() {
    pollGeneration += 1;
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    pollInFlight = false;
  }

  return {
    getState,
    getConfig,
    saveDraft,
    discardDraft,
    previewCurrent,
    applyDraft,
    getDayChart,
    reloadIntegration,
    runSimulation,
    cancelSimulation,
    calibrateThermal,
    startPolling,
    stopPolling,
  };
}