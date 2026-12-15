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
 * The get_state payload carries no window names, so the name falls back
 * to the window_id unless the payload provides one (windowNames map or
 * a per-window name field).
 */
export function buildWindowRows(state) {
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
    const names = isPlainObject(state.windowNames) ? state.windowNames : {};
    const name =
      (typeof windowEntry.name === "string" && windowEntry.name) ||
      (typeof names[windowId] === "string" && names[windowId]) ||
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
