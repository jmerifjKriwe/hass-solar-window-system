// Pure view-model helpers for the Solar Window System panel.
//
// Everything here is display mapping only: it reshapes the backend
// get_state payload (see websocket_api.py) into row objects the panel
// can render. No rule or threshold computation happens in the browser;
// the backend remains the single source of every decision.

/** German labels per backend rule kind (engine RuleKind values). */
export const RULE_LABELS_DE = {
  shading: "Beschattung",
  close_window: "Fenster schließen",
  ventilate: "Lüften",
  wind_cooling: "Windkühlung",
};

/** Label for a rule kind; unknown kinds pass through verbatim. */
export function ruleLabel(kind) {
  if (kind === null || kind === undefined || kind === "") {
    return "unknown";
  }
  const key = String(kind);
  return RULE_LABELS_DE[key] ?? key;
}

/**
 * Normalize a backend decision value to on|off|unknown.
 * Null (not yet confirmed) and any unexpected value stay "unknown" --
 * they must never render as off.
 */
export function normalizeRuleState(value) {
  if (value === "on" || value === "off") {
    return value;
  }
  return "unknown";
}

/** German label for a normalized rule state. */
export function ruleStateLabel(state) {
  switch (normalizeRuleState(state)) {
    case "on":
      return "Ein";
    case "off":
      return "Aus";
    default:
      return "Unbekannt";
  }
}

/**
 * Overall data-quality mapping, mirroring the data-status sensor:
 * last_raw_unknown false -> ok, true -> degraded, anything else
 * (including null before the first applied result) -> unknown.
 * A string quality/data_status field, when present, is honored as a
 * fallback for payload variants.
 */
export function qualityLabel(state) {
  const raw =
    state && typeof state === "object"
      ? (state.last_raw_unknown ?? state.quality ?? state.data_status)
      : undefined;
  if (raw === false || raw === "ok") {
    return { key: "ok", label: "OK", isProblem: false };
  }
  if (raw === true || raw === "degraded") {
    return { key: "degraded", label: "Eingeschränkt", isProblem: true };
  }
  return { key: "unknown", label: "Unbekannt", isProblem: true };
}

/**
 * Persistent reload banner model from the get_state flag: shown in
 * the live view whenever the backend reports reload_required, so the
 * hint survives closing/discarding the editor after a structural apply.
 */
export function buildReloadRequiredBanner(state) {
  const reloadRequired =
    state !== null && typeof state === "object" && state.reload_required === true;
  return {
    reloadRequired,
    show: reloadRequired,
    message: reloadRequired
      ? "Strukturelle Änderung übernommen: Die Integration muss neu geladen werden, damit sie aktiv wird."
      : null,
    buttonLabel: reloadRequired ? "Integration neu laden" : null,
  };
}

/** Escape a value for safe interpolation into HTML text/attributes. */
export function escapeHtml(value) {
  if (value === null || value === undefined) {
    return "";
  }
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/**
 * Collect per-kind rule inputs for one window from the confirmed map
 * (state.windows[windowId]: kind -> decision|null), an optional
 * per-window rules collection (dict of kind -> result/state, or list
 * of rule entries), and the serialized trace rules
 * (state.last_result.windows[windowId].rules).
 */
function collectKinds(confirmedMap, windowEntry, traceRules) {
  const kinds = [];
  const addKind = (kind) => {
    if (typeof kind === "string" && kind !== "" && !kinds.includes(kind)) {
      kinds.push(kind);
    }
  };
  if (isPlainObject(confirmedMap)) {
    for (const kind of Object.keys(confirmedMap)) {
      addKind(kind);
    }
  }
  const entryRules = isPlainObject(windowEntry) ? windowEntry.rules : undefined;
  if (Array.isArray(entryRules)) {
    for (const rule of entryRules) {
      addKind(rule?.kind ?? rule?.window_id);
    }
  } else if (isPlainObject(entryRules)) {
    // Entries that are plain decision strings belong to the confirmed
    // map shape; result objects carry a kind in their trace instead.
    for (const kind of Object.keys(entryRules)) {
      addKind(kind);
    }
  }
  if (isPlainObject(traceRules)) {
    for (const kind of Object.keys(traceRules)) {
      addKind(kind);
    }
  }
  return kinds;
}

function buildRuleRow(kind, confirmedMap, windowEntry, trace) {
  const confirmedRaw = isPlainObject(confirmedMap) ? confirmedMap[kind] : undefined;
  let state;
  if (typeof confirmedRaw === "string" || confirmedRaw === null) {
    state = normalizeRuleState(confirmedRaw);
  } else if (isPlainObject(confirmedRaw)) {
    state = normalizeRuleState(confirmedRaw.decision ?? confirmedRaw.state);
  } else {
    const entryRules = isPlainObject(windowEntry) ? windowEntry.rules : undefined;
    const entryRule = Array.isArray(entryRules)
      ? entryRules.find((r) => (r?.kind ?? r?.window_id) === kind)
      : isPlainObject(entryRules)
        ? entryRules[kind]
        : undefined;
    if (typeof entryRule === "string" || entryRule === null) {
      state = normalizeRuleState(entryRule);
    } else if (isPlainObject(entryRule)) {
      state = normalizeRuleState(entryRule.decision ?? entryRule.state);
    } else if (trace) {
      state = normalizeRuleState(trace.decision ?? trace.raw_decision);
    } else {
      state = "unknown";
    }
  }
  return {
    kind,
    label: ruleLabel(kind),
    state,
    stateLabel: ruleStateLabel(state),
    mode: trace?.mode ?? null,
    reason: trace?.reason ?? null,
    reasonTextKey: trace?.reason_text_key ?? trace?.reasonTextKey ?? null,
    rawState: trace ? normalizeRuleState(trace.raw_decision ?? trace.decision) : null,
    conditions: Array.isArray(trace?.conditions) ? trace.conditions : null,
  };
}

/**
 * Build display rows from a get_state payload.
 *
 * Returns [{ windowId, name, rules: [{ kind, label, state, stateLabel,
 * mode, reason, reasonTextKey, rawState, conditions }], dataProblem }].
 * The get_state payload carries no window names: the caller passes a
 * window_id -> name map (from get_config) as the second argument, and
 * the name falls back to the window_id when no map entry exists.
 */
export function buildWindowRows(state, windowNames) {
  if (!state || typeof state !== "object") {
    return [];
  }
  const lastResultWindows =
    state.last_result && isPlainObject(state.last_result.windows)
      ? state.last_result.windows
      : {};
  const degraded = state.last_raw_unknown === true;
  const rows = [];

  const windowsValue = state.windows;
  const entries = [];
  if (Array.isArray(windowsValue)) {
    for (const entry of windowsValue) {
      if (!entry || typeof entry !== "object") {
        continue;
      }
      const windowId = String(entry.windowId ?? entry.window_id ?? entry.id ?? "");
      if (windowId === "") {
        continue;
      }
      entries.push([windowId, entry]);
    }
  } else if (isPlainObject(windowsValue)) {
    for (const [windowId, entry] of Object.entries(windowsValue)) {
      entries.push([windowId, entry]);
    }
  } else {
    return [];
  }

  for (const [windowId, entry] of entries) {
    const windowEntry = isPlainObject(entry) ? entry : {};
    // In the real payload the per-window value IS the confirmed map.
    // In array payloads the entry itself carries the rules.
    const confirmedMap = Array.isArray(windowsValue) ? null : windowEntry;
    const traceWindow = isPlainObject(lastResultWindows[windowId])
      ? lastResultWindows[windowId]
      : {};
    const traceRules = isPlainObject(traceWindow.rules) ? traceWindow.rules : {};
    const kinds = collectKinds(confirmedMap, windowEntry, traceRules);
    const rules = kinds.map((kind) =>
      buildRuleRow(kind, confirmedMap, windowEntry, traceRules[kind]),
    );
    // Name precedence: explicit caller map (panel passes the get_config
    // names) wins over a payload windowNames map, then a per-entry name;
    // the window_id stays the fallback.
    const paramName =
      isPlainObject(windowNames) && typeof windowNames[windowId] === "string"
        ? windowNames[windowId]
        : "";
    const names = isPlainObject(state.windowNames) ? state.windowNames : {};
    const name =
      paramName ||
      (typeof names[windowId] === "string" && names[windowId]) ||
      (typeof windowEntry.name === "string" && windowEntry.name) ||
      windowId;
    rows.push({
      windowId,
      name,
      rules,
      dataProblem: degraded || rules.some((rule) => rule.state === "unknown"),
    });
  }
  return rows;
}


/**
 * Editable per-window config fields for the panel edit view.
 * "field" is the dotted config path (also the form input's data-field);
 * "highlight" is the shared highlightField id used by the facade diagram
 * (geometry sizes) and the day chart (threshold lines), so selecting a
 * form field highlights the same data-field in the diagrams.
 */
export const EDITABLE_WINDOW_FIELDS = [
  { field: "schwelle_poa_an", label: "Schwelle POA direkt (W/m²)", highlight: "schwelle_poa_an" },
  { field: "schwelle_poa_diffus", label: "Schwelle POA diffus (W/m²)", highlight: "schwelle_poa_diffus" },
  { field: "schwelle_poa_c", label: "Schwelle POA C (W/m²)", highlight: "schwelle_poa_c" },
  { field: "geometry.azimuth_deg", label: "Azimut (°)", highlight: "azimuth_deg" },
  { field: "geometry.tilt_deg", label: "Neigung (°)", highlight: "tilt_deg" },
  { field: "geometry.width_m", label: "Breite (m)", highlight: "width_m" },
  { field: "geometry.height_m", label: "Höhe (m)", highlight: "height_m" },
  { field: "geometry.frame_width_m", label: "Rahmenbreite (m)", highlight: "frame_width_m" },
  { field: "geometry.shade_depth_m", label: "Schattentiefe (m)", highlight: "shade_depth_m" },
  { field: "geometry.shade_offset_m", label: "Schattenversatz (m)", highlight: "shade_offset_m" },
  { field: "temp_innen_a", label: "Innenziel A (°C)", highlight: "temp_innen_a" },
  { field: "temp_innen_b", label: "Innenziel B (°C)", highlight: "temp_innen_b" },
  { field: "temp_innen_c", label: "Innenziel C (°C)", highlight: "temp_innen_c" },
  { field: "temp_aussen_a", label: "Außen A (°C)", highlight: "temp_aussen_a" },
  { field: "temp_aussen_b", label: "Außen B (°C)", highlight: "temp_aussen_b" },
  { field: "temp_aussen_c", label: "Außen C (°C)", highlight: "temp_aussen_c" },
  { field: "temp_prognose_c", label: "Prognose C (°C)", highlight: "temp_prognose_c" },
];

/** Read a dotted-path field (e.g. "geometry.width_m") from a window config. */
export function getWindowFieldValue(windowConfig, field) {
  if (!windowConfig || typeof windowConfig !== "object" || typeof field !== "string") {
    return undefined;
  }
  let current = windowConfig;
  for (const part of field.split(".")) {
    if (!current || typeof current !== "object") {
      return undefined;
    }
    current = current[part];
  }
  return current;
}

/** Set a dotted-path field on a window config copy (creating objects). */
export function setWindowFieldValue(windowConfig, field, value) {
  if (!windowConfig || typeof windowConfig !== "object" || typeof field !== "string") {
    return windowConfig;
  }
  const parts = field.split(".");
  let current = windowConfig;
  for (const part of parts.slice(0, -1)) {
    if (!current[part] || typeof current[part] !== "object") {
      current[part] = {};
    }
    current = current[part];
  }
  current[parts[parts.length - 1]] = value;
  return windowConfig;
}

/** Finite number or null (focus-restore descriptors are plain data). */
function finiteNumberOrNull(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * Decide what a re-render should restore focus to, from the focus
 * captured before the DOM swap (preFocus) and the last-edited numeric
 * field (_focusField fallback): an import-textarea capture always
 * wins (so a stale _focusField cannot steal focus afterwards), then
 * a numeric-field capture, then the _focusField fallback.
 * Returns {kind:"import", selectionStart, selectionEnd},
 * {kind:"field", field}, or null. Pure, no DOM.
 */
export function resolveFocusRestore(preFocus, focusField) {
  if (isPlainObject(preFocus) && preFocus.kind === "import") {
    return {
      kind: "import",
      selectionStart: finiteNumberOrNull(preFocus.selectionStart),
      selectionEnd: finiteNumberOrNull(preFocus.selectionEnd),
    };
  }
  if (
    isPlainObject(preFocus) &&
    preFocus.kind === "field" &&
    typeof preFocus.field === "string" &&
    preFocus.field
  ) {
    return { kind: "field", field: preFocus.field };
  }
  if (typeof focusField === "string" && focusField) {
    return { kind: "field", field: focusField };
  }
  return null;
}

/**
 * Selection range to re-apply after a focus restore: the captured
 * range clamped into [0, textLength] (order normalized), or the
 * end-of-text caret when no usable range was captured. Pure.
 */
export function selectionRangeForRestore(textLength, selectionStart, selectionEnd) {
  const len =
    typeof textLength === "number" && Number.isFinite(textLength) && textLength > 0
      ? Math.floor(textLength)
      : 0;
  const clamp = (value) => Math.max(0, Math.min(len, Math.floor(value)));
  if (finiteNumberOrNull(selectionStart) !== null && finiteNumberOrNull(selectionEnd) !== null) {
    const a = clamp(selectionStart);
    const b = clamp(selectionEnd);
    return a <= b ? [a, b] : [b, a];
  }
  return [len, len];
}

/**
 * Whether the first-import section (legacy JSON intake for a fresh
 * entry) should be shown for a windows list: exactly when the list
 * is a known, empty array. Windows present, or an unknown/absent
 * list (still loading), hide it. Pure, no DOM.
 */
export function shouldShowImportSection(windows) {
  return Array.isArray(windows) && windows.length === 0;
}