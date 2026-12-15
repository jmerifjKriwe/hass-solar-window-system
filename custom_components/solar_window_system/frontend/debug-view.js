// Pure debug-trace helpers for the Solar Window System panel.
//
// Maps the backend-serialized condition list of one rule result
// ([{ key, state, value, threshold }]) into display rows. UNKNOWN is a
// first-class state here: it renders distinctly and never as FALSE/off.

/** Map a serialized condition state to symbol + German label. */
export function conditionStateLabel(state) {
  const raw = state === null || state === undefined ? "" : String(state);
  switch (raw.toUpperCase()) {
    case "TRUE":
      return { state: "true", stateSymbol: "✓", label: "Erfüllt" };
    case "FALSE":
      return { state: "false", stateSymbol: "✗", label: "Nicht erfüllt" };
    case "UNKNOWN":
      return { state: "unknown", stateSymbol: "?", label: "Unbekannt" };
    default:
      return {
        state: "unknown",
        stateSymbol: "?",
        label: raw === "" ? "Unbekannt" : raw,
      };
  }
}

/** Format a condition value/threshold for display (no computation). */
export function formatConditionValue(value) {
  if (value === null || value === undefined) {
    return "–";
  }
  if (value === true) {
    return "ja";
  }
  if (value === false) {
    return "nein";
  }
  return String(value);
}

/**
 * Build condition display rows from a rule result object
 * ({ conditions: [...] }) or a bare conditions array.
 * Returns [{ key, state, stateSymbol, label, value, threshold }].
 */
export function buildConditionRows(ruleResult) {
  const conditions = Array.isArray(ruleResult)
    ? ruleResult
    : ruleResult && typeof ruleResult === "object"
      ? ruleResult.conditions
      : undefined;
  if (!Array.isArray(conditions)) {
    return [];
  }
  return conditions.map((condition) => {
    const entry = condition && typeof condition === "object" ? condition : {};
    const mapped = conditionStateLabel(entry.state);
    return {
      key:
        entry.key === null || entry.key === undefined || entry.key === ""
          ? "unknown"
          : String(entry.key),
      state: mapped.state,
      stateSymbol: mapped.stateSymbol,
      label: mapped.label,
      value: entry.value ?? null,
      threshold: entry.threshold ?? null,
    };
  });
}
