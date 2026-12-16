// Pure rule-diagram model + SVG rendering for the Solar Window panel.
//
// The model is built from the backend trace only (decision, raw
// decision, mode, reason, conditions with value/threshold/state).
// Conditions of one backend mode are AND-linked; UNKNOWN is a
// first-class state and renders distinctly, never as off/false. The
// decision shown is always the backend verdict, never recomputed here.

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function escapeText(value) {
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

function normalizeDecision(value) {
  return value === "on" || value === "off" ? value : "unknown";
}

function decisionLabel(decision) {
  switch (normalizeDecision(decision)) {
    case "on":
      return "Ein";
    case "off":
      return "Aus";
    default:
      return "Unbekannt";
  }
}

function conditionStep(condition) {
  const entry = isPlainObject(condition) ? condition : {};
  const raw = entry.state === null || entry.state === undefined ? "" : String(entry.state);
  let state = "unknown";
  let symbol = "?";
  let label = "Unbekannt";
  switch (raw.toUpperCase()) {
    case "TRUE":
      state = "true";
      symbol = "✓";
      label = "Erfüllt";
      break;
    case "FALSE":
      state = "false";
      symbol = "✗";
      label = "Nicht erfüllt";
      break;
    case "UNKNOWN":
      break;
    default:
      label = raw === "" ? "Unbekannt" : raw;
      break;
  }
  return {
    key:
      entry.key === null || entry.key === undefined || entry.key === ""
        ? "unknown"
        : String(entry.key),
    state,
    symbol,
    label,
    value: entry.value ?? null,
    threshold: entry.threshold ?? null,
  };
}

function formatStepValue(value) {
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

function buildSingleRule(kind, trace) {
  const entry = isPlainObject(trace) ? trace : {};
  const mode = entry.mode ?? null;
  const resolvedKind = kind ?? entry.kind ?? entry.rule ?? null;
  const reasonTextKey = entry.reason_text_key ?? entry.reasonTextKey ?? null;
  const isCloseWindowFormula =
    resolvedKind === "close_window" ||
    entry.reason === "close_window" ||
    reasonTextKey === "reason.close_window";
  return {
    kind: resolvedKind,
    decision: normalizeDecision(entry.decision),
    rawDecision: normalizeDecision(entry.raw_decision ?? entry.rawDecision),
    mode,
    reason: entry.reason ?? null,
    reasonTextKey,
    isCloseWindowFormula,
    composite: isCloseWindowFormula,
    // UND is only claimed for a backend mode trace (single-mode
    // conjunction, I2); mode-less traces list alternatives neutrally.
    // close_window is a composite AND/OR formula (its winner mode is
    // only one branch), so it must never claim a pure UND connector.
    connector: isCloseWindowFormula ? null : mode !== null ? "UND" : null,
    steps: Array.isArray(entry.conditions) ? entry.conditions.map(conditionStep) : [],
  };
}

/**
 * Build the rule diagram model.
 * windowResult is one backend rule trace ({decision, raw_decision,
 * mode, reason, conditions}) or a window result ({window_id, rules:
 * {kind: trace}}) yielding one diagram per rule. config is accepted
 * for context (window id/name) and never used to recompute anything.
 */
export function buildRuleDiagram(windowResult, config) {
  const windowId =
    windowResult?.window_id ?? windowResult?.windowId ?? config?.window_id ?? "";
  let rules;
  if (isPlainObject(windowResult?.rules)) {
    rules = Object.entries(windowResult.rules).map(([kind, trace]) =>
      buildSingleRule(kind, trace),
    );
  } else {
    rules = [buildSingleRule(null, windowResult)];
  }
  const first = rules[0] ?? buildSingleRule(null, null);
  return {
    windowId: String(windowId),
    kind: first.kind,
    decision: first.decision,
    rawDecision: first.rawDecision,
    mode: first.mode,
    reason: first.reason,
    reasonTextKey: first.reasonTextKey,
    connector: first.connector,
    isCloseWindowFormula: first.isCloseWindowFormula === true,
    composite: first.composite === true,
    steps: first.steps,
    rules,
  };
}

function renderSingleRule(rule, top) {
  const heading = [
    rule.kind ? String(rule.kind) : null,
    rule.isCloseWindowFormula === true
      ? "Formel (UND/ODER)"
      : rule.mode !== null && rule.mode !== undefined
        ? `Modus ${rule.mode}`
        : "Kein Modus erfüllt — Alternativen",
    rule.reason,
    `Entscheidung: ${decisionLabel(rule.decision)}`,
    `Roh: ${decisionLabel(rule.rawDecision)}`,
  ]
    .filter((part) => part !== null && part !== "")
    .join(" · ");
  let svg = `<text x="20" y="${top + 18}" font-size="14" font-weight="600" fill="#212121">${escapeText(heading)}</text>`;
  if (!rule.steps || rule.steps.length === 0) {
    svg += `<text x="20" y="${top + 44}" font-size="13" fill="#616161">Keine Bedingungen übermittelt.</text>`;
    return { svg, height: 64 };
  }
  let y = top + 30;
  rule.steps.forEach((step, index) => {
    if (index > 0) {
      if (rule.connector) {
        svg += `<text x="36" y="${y + 2}" font-size="11" font-weight="600" fill="#616161">${escapeText(rule.connector)}</text>`;
        y += 16;
      } else {
        y += 8;
      }
    }
    const fill =
      step.state === "true" ? "#e8f5e9" : step.state === "false" ? "#f5f5f5" : "#fff3e0";
    const stroke = step.state === "unknown" ? "#ff9800" : "#9e9e9e";
    svg +=
      `<g data-state="${escapeText(step.state)}">` +
      `<rect x="20" y="${y}" width="680" height="40" fill="${fill}" stroke="${stroke}" stroke-width="${step.state === "unknown" ? 2 : 1}"/>` +
      `<text x="34" y="${y + 26}" font-size="15" font-weight="600" fill="#212121">${escapeText(step.symbol)} ${escapeText(step.key)}</text>` +
      `<text x="360" y="${y + 26}" font-size="13" fill="#212121">${escapeText(step.label)} (${escapeText(step.state.toUpperCase())})</text>` +
      `<text x="520" y="${y + 26}" font-size="13" fill="#212121">Wert: ${escapeText(formatStepValue(step.value))} · Schwelle: ${escapeText(formatStepValue(step.threshold))}</text>` +
      `</g>`;
    y += 52;
  });
  return { svg, height: y - top + 12 };
}

/** Render the rule diagram model as an SVG string (text escaped). */
export function renderRuleDiagram(model) {
  const rules = Array.isArray(model?.rules) && model.rules.length > 0 ? model.rules : null;
  if (!rules) {
    return (
      `<svg viewBox="0 0 720 90" width="720" height="90" role="img" xmlns="http://www.w3.org/2000/svg">` +
      `<rect x="0" y="0" width="720" height="90" fill="#ffffff"/>` +
      `<text x="20" y="48" font-size="13" fill="#616161">Keine Bedingungen übermittelt. Entscheidung: Unbekannt</text></svg>`
    );
  }
  let body = "";
  let top = 8;
  for (const rule of rules) {
    const rendered = renderSingleRule(rule, top);
    body += rendered.svg;
    top += rendered.height;
  }
  const height = Math.max(90, top + 8);
  return (
    `<svg viewBox="0 0 720 ${height}" width="720" height="${height}" role="img" ` +
    `aria-label="Regelbild" xmlns="http://www.w3.org/2000/svg">` +
    `<rect x="0" y="0" width="720" height="${height}" fill="#ffffff"/>` +
    body +
    `</svg>`
  );
}