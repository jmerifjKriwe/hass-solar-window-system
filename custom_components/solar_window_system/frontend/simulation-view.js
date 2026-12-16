// Pure draft-vs-active comparison display for the Solar Window panel.
//
// Consumes backend payloads only: the SimulationDiff mapping from
// run_simulation ({window_id: {rule: {on_seconds_before/after,
// intervals}}}) or a get_day_chart series (changed intervals from the
// backend draft_decision/draft_changed point flags). Hour deltas are
// a display conversion of backend durations. No rule outcomes are
// computed here. Full simulation controls live in a later task; this
// module provides the comparison/interval display used by the edit
// view preview.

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

function numberOrZero(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function formatDelta(hours) {
  const rounded = Math.round(hours * 100) / 100;
  const sign = rounded > 0 ? "+" : "";
  return `${sign}${String(rounded).replace(".", ",")}`;
}

function normalizeInterval(interval) {
  const entry = isPlainObject(interval) ? interval : {};
  return {
    start: typeof entry.start === "string" ? entry.start : "",
    end: typeof entry.end === "string" ? entry.end : "",
    before: typeof entry.before === "string" ? entry.before : "unknown",
    after: typeof entry.after === "string" ? entry.after : "unknown",
  };
}

function rowsFromDiff(diff) {
  const rows = [];
  if (!isPlainObject(diff)) {
    return rows;
  }
  for (const [windowId, rules] of Object.entries(diff)) {
    if (!isPlainObject(rules)) {
      continue;
    }
    for (const [rule, entry] of Object.entries(rules)) {
      const data = isPlainObject(entry) ? entry : {};
      const onHoursBefore = numberOrZero(data.on_seconds_before) / 3600;
      const onHoursAfter = numberOrZero(data.on_seconds_after) / 3600;
      rows.push({
        windowId: String(data.window_id ?? windowId),
        rule: String(data.rule ?? rule),
        onHoursBefore,
        onHoursAfter,
        deltaHours: onHoursAfter - onHoursBefore,
        intervals: Array.isArray(data.intervals) ? data.intervals.map(normalizeInterval) : [],
        truncated: data.truncated === true,
      });
    }
  }
  return rows;
}

function intervalsFromSeries(payload) {
  if (!Array.isArray(payload?.points)) {
    return [];
  }
  const intervals = [];
  payload.points.forEach((point, index) => {
    if (!isPlainObject(point)) {
      return;
    }
    const changed =
      typeof point.draft_changed === "boolean"
        ? point.draft_changed
        : point.draft_decision !== null &&
          point.draft_decision !== undefined &&
          point.draft_decision !== point.decision;
    if (!changed) {
      return;
    }
    const before = typeof point.decision === "string" ? point.decision : "unknown";
    const after =
      typeof point.draft_decision === "string" ? point.draft_decision : "unknown";
    const last = intervals[intervals.length - 1];
    // Merge only truly consecutive original points (I3): index must be
    // the immediate successor of the interval's last point.
    if (last && last.before === before && last.after === after && index === last.endIndex + 1) {
      last.end = String(point.t ?? "");
      last.endIndex = index;
      last.count += 1;
    } else {
      intervals.push({
        start: String(point.t ?? ""),
        end: String(point.t ?? ""),
        before,
        after,
        startIndex: index,
        endIndex: index,
        count: 1,
      });
    }
  });
  return intervals.map(({ start, end, before, after }) => ({ start, end, before, after }));
}

/**
 * Build the comparison model from a backend diff payload
 * ({diff: {...}} or the nested diff itself) or a day-chart series.
 * Returns { rows: [...], intervals: [...] }.
 */
export function buildComparisonModel(payload) {
  if (isPlainObject(payload) && isPlainObject(payload.diff)) {
    return { rows: rowsFromDiff(payload.diff), intervals: [] };
  }
  if (Array.isArray(payload?.points)) {
    return { rows: [], intervals: intervalsFromSeries(payload) };
  }
  if (isPlainObject(payload)) {
    const rows = rowsFromDiff(payload);
    if (rows.length > 0) {
      return { rows, intervals: [] };
    }
  }
  return { rows: [], intervals: [] };
}

/** Render the comparison model as an HTML string (text escaped). */
export function renderComparisonHtml(model) {
  const rows = Array.isArray(model?.rows) ? model.rows : [];
  const intervals = Array.isArray(model?.intervals) ? model.intervals : [];
  if (rows.length === 0 && intervals.length === 0) {
    return `<div class="sim-empty">Keine Unterschiede zwischen aktiv und Entwurf.</div>`;
  }
  let html = "";
  if (rows.length > 0) {
    html += `<table class="sim-table"><thead><tr><th>Fenster</th><th>Regel</th><th>Ein-Stunden aktiv</th><th>Ein-Stunden Entwurf</th><th>Differenz (Std.)</th></tr></thead><tbody>`;
    for (const row of rows) {
      html +=
        `<tr><td>${escapeText(row.windowId)}</td><td>${escapeText(row.rule)}</td>` +
        `<td>${escapeText(formatHours(row.onHoursBefore))}</td>` +
        `<td>${escapeText(formatHours(row.onHoursAfter))}</td>` +
        `<td>${escapeText(formatDelta(row.deltaHours))}</td></tr>`;
      if (row.intervals.length > 0) {
        html += `<tr><td colspan="5"><ul class="sim-intervals">`;
        for (const interval of row.intervals) {
          html +=
            `<li>${escapeText(interval.start)} – ${escapeText(interval.end)}: ` +
            `${escapeText(interval.before)} → ${escapeText(interval.after)}</li>`;
        }
        html += `</ul></td></tr>`;
      }
    }
    html += `</tbody></table>`;
  }
  if (intervals.length > 0) {
    html += `<ul class="sim-intervals">`;
    for (const interval of intervals) {
      html +=
        `<li>${escapeText(interval.start)} – ${escapeText(interval.end)}: ` +
        `${escapeText(interval.before)} → ${escapeText(interval.after)}</li>`;
    }
    html += `</ul>`;
  }
  return html;
}
// --- Task 13: run_simulation request building + result summarising --------
// Pure display mapping over backend payloads only. Interval timestamps are
// copied verbatim (formatInterval never computes a duration), UNKNOWN
// shares come from backend numbers, and no rule outcome is computed here.

export const SIMULATION_SOURCES = ["manual", "recorder", "archive"];

export const SOURCE_LABELS = {
  MEASURED: "Gemessen (MEASURED)",
  ARCHIVE: "Archiv (ARCHIVE)",
  FORECAST: "Prognose (FORECAST)",
  EXTERNAL: "Extern (EXTERNAL)",
  MODEL: "Modell (MODEL)",
};

const SOURCE_ORDER = ["MEASURED", "ARCHIVE", "FORECAST", "EXTERNAL", "MODEL"];

export function formatHours(hours) {
  if (typeof hours !== "number" || !Number.isFinite(hours)) {
    return "–";
  }
  const rounded = Math.round(hours * 100) / 100;
  return String(rounded).replace(".", ",");
}

export function formatUnknownShare(share) {
  if (typeof share !== "number" || !Number.isFinite(share)) {
    return "–";
  }
  const rounded = Math.round(share * 1000) / 10;
  return `${String(rounded).replace(".", ",")} %`;
}

export function formatInterval(interval) {
  if (!isPlainObject(interval)) {
    return "";
  }
  const start = typeof interval.start === "string" ? interval.start : "";
  const end = typeof interval.end === "string" ? interval.end : "";
  if (start && end && start !== end) {
    return `${start} – ${end}`;
  }
  return start || end || "";
}

function parseInstant(value) {
  if (value instanceof Date) {
    return Number.isFinite(value.getTime()) ? value : null;
  }
  if (typeof value !== "string" || value.trim() === "") {
    return null;
  }
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) ? parsed : null;
}

// Convert a picker value (naive local string, aware string or Date)
// to an aware UTC ISO instant. Naive datetime-local strings parse as
// LOCAL time in JS, so toISOString() yields the correct instant (I4);
// the backend contract is aware ISO (naive would be read as UTC).
function instantToIsoString(value) {
  const instant = parseInstant(value);
  return instant ? instant.toISOString() : "";
}

/**
 * Parse the manual snapshot JSON text. Returns { ok, snapshots, error }.
 * Parse/shape problems are reported, never thrown.
 */
export function parseManualSnapshots(text) {
  if (Array.isArray(text)) {
    return { ok: true, snapshots: text, error: null };
  }
  if (typeof text !== "string" || text.trim() === "") {
    return { ok: false, snapshots: null, error: "Snapshots fehlen (JSON-Liste eintragen)." };
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (err) {
    return { ok: false, snapshots: null, error: `Ungültiges JSON (${err?.message ?? err}).` };
  }
  if (!Array.isArray(parsed)) {
    return { ok: false, snapshots: null, error: "Snapshots müssen eine JSON-Liste sein." };
  }
  return { ok: true, snapshots: parsed, error: null };
}

/**
 * Build a solar_window_system/run_simulation message from panel form
 * state { entryId/entry_id, jobId/job_id, source, configSource/
 * config_source, start, end, snapshots, snapshotsText/manualText }.
 * Returns { ok: true, msg, request } or { ok: false, msg: null, errors }
 * with per-field messages keyed by the websocket field names.
 */
export function buildSimulationRequest(formState) {
  const form = isPlainObject(formState) ? formState : {};
  const errors = {};
  const entryId = form.entryId ?? form.entry_id;
  if (typeof entryId !== "string" || entryId === "") {
    errors.entry_id = "Eintrags-ID (entry_id) fehlt.";
  }
  const jobId = form.jobId ?? form.job_id;
  if (typeof jobId !== "string" || jobId === "") {
    errors.job_id = "Job-ID fehlt.";
  }
  const source = form.source;
  if (!SIMULATION_SOURCES.includes(source)) {
    errors.source = "Quelle muss manual, recorder oder archive sein.";
  }
  const configSource = form.configSource ?? form.config_source ?? "active";
  if (configSource !== "active" && configSource !== "draft") {
    errors.config_source = "Konfiguration muss active oder draft sein.";
  }

  const msg = {
    type: "solar_window_system/run_simulation",
    entry_id: typeof entryId === "string" ? entryId : "",
    job_id: typeof jobId === "string" ? jobId : "",
    source: typeof source === "string" ? source : "",
    config_source: typeof configSource === "string" ? configSource : "active",
  };

  if (source === "recorder" || source === "archive") {
    const start = parseInstant(form.start);
    const end = parseInstant(form.end);
    if (!form.start || !start) {
      errors.start = "Start muss ein gültiges Datum/Uhrzeit sein.";
    }
    if (!form.end || !end) {
      errors.end = "Ende muss ein gültiges Datum/Uhrzeit sein.";
    }
    if (start && end && end.getTime() < start.getTime()) {
      errors.end = "Ende muss nach dem Start liegen (Start/Ende vertauscht?).";
    }
    if (!errors.start) {
      msg.start = instantToIsoString(form.start);
    }
    if (!errors.end) {
      msg.end = instantToIsoString(form.end);
    }
  } else if (source === "manual") {
    const raw = form.snapshotsText ?? form.manualText ?? form.snapshots;
    const parsed = parseManualSnapshots(raw);
    if (!parsed.ok) {
      errors.snapshots = parsed.error;
    } else {
      msg.snapshots = parsed.snapshots;
    }
  }

  if (Object.keys(errors).length > 0) {
    return { ok: false, msg: null, request: null, errors };
  }
  return { ok: true, msg, request: msg, errors: {} };
}

function numberOrNull(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function normalizeRunInterval(interval) {
  const entry = isPlainObject(interval) ? interval : {};
  const start = typeof entry.start === "string" ? entry.start : "";
  const end = typeof entry.end === "string" ? entry.end : "";
  const decision = typeof entry.decision === "string" ? entry.decision : null;
  // Diff intervals carry explicit before/after sides (null = channel
  // absent in that run -> rendered as an em dash, never as UNKNOWN).
  // Run-only intervals carry a single real decision instead: render
  // them single-sided from that decision (I3).
  const hasBefore = "before" in entry;
  const hasAfter = "after" in entry;
  let before;
  let after;
  const singleSided = !hasBefore && !hasAfter;
  if (singleSided) {
    before = decision;
    after = null;
  } else {
    before = hasBefore ? (typeof entry.before === "string" ? entry.before : "—") : "—";
    after = hasAfter ? (typeof entry.after === "string" ? entry.after : "—") : "—";
  }
  return {
    start,
    end,
    before,
    after,
    decision,
    singleSided,
    mode: entry.after_mode ?? entry.mode ?? null,
    reason: entry.after_reason ?? entry.reason ?? null,
    reasonTextKey: entry.after_reason_text_key ?? entry.reason_text_key ?? entry.text_key ?? null,
  };
}
function runEntry(runs, side, windowId, rule) {
  const perWindow = runs?.[side]?.[windowId];
  const entry = perWindow?.[rule];
  return isPlainObject(entry) ? entry : null;
}

/**
 * Summarise a run_simulation result into a display model:
 * { cancelled, error, message, source, artificial, notLiveEquivalent,
 *   resolutionLimited, loadSource, warnings, sourceMix, points, rows,
 *   badges }. Rows prefer backend diff seconds, fall back to the runs
 * summaries' on_hours; active-only results (diff null) carry a null
 * after/delta instead of an invented one. UNKNOWN shares are copied
 * from the backend runs summaries.
 */
export function summarizeSimulationResult(result) {
  const payload = isPlainObject(result) ? result : {};
  const cancelled = payload.cancelled === true;
  const error = typeof payload.error === "string" ? payload.error : null;
  const message = typeof payload.message === "string" ? payload.message : null;
  const warnings = Array.isArray(payload.warnings)
    ? payload.warnings.map((w) => String(w))
    : [];
  const sourceMixMap = isPlainObject(payload.source_mix) ? payload.source_mix : {};
  const known = SOURCE_ORDER.filter((key) => key in sourceMixMap).map((key) => ({
    source: key,
    label: SOURCE_LABELS[key],
    count: numberOrZero(sourceMixMap[key]),
  }));
  const unknownKeys = Object.keys(sourceMixMap)
    .filter((key) => !SOURCE_ORDER.includes(key))
    .sort();
  const sourceMix = [
    ...known,
    ...unknownKeys.map((key) => ({
      source: key,
      label: SOURCE_LABELS[key] ?? key,
      count: numberOrZero(sourceMixMap[key]),
    })),
  ];

  const badges = [];
  if (payload.not_live_equivalent === true) {
    badges.push({ key: "not_live_equivalent", label: "Nicht live-äquivalent" });
  }
  if (payload.resolution_limited === true) {
    badges.push({ key: "resolution_limited", label: "Auflösung begrenzt" });
  }
  if (payload.artificial === true) {
    badges.push({ key: "artificial", label: "Künstliches Szenario" });
  }
  if (cancelled) {
    badges.push({ key: "cancelled", label: "Abgebrochen" });
  }

  const runs = isPlainObject(payload.runs) ? payload.runs : null;
  const rows = [];
  if (!cancelled && !error) {
    const diffRows = rowsFromDiff(payload.diff);
    const seen = new Set();
    for (const diffRow of diffRows) {
      const key = `${diffRow.windowId}:${diffRow.rule}`;
      seen.add(key);
      const active = runEntry(runs, "active", diffRow.windowId, diffRow.rule);
      const draft = runEntry(runs, "draft", diffRow.windowId, diffRow.rule);
      const beforeFromRun = numberOrNull(active?.on_hours);
      const afterFromRun = numberOrNull(draft?.on_hours);
      const hasSeconds =
        isPlainObject(payload.diff?.[diffRow.windowId]?.[diffRow.rule]) &&
        (typeof payload.diff[diffRow.windowId][diffRow.rule].on_seconds_before === "number" ||
          typeof payload.diff[diffRow.windowId][diffRow.rule].on_seconds_after === "number");
      const before = hasSeconds ? diffRow.onHoursBefore : (beforeFromRun ?? diffRow.onHoursBefore);
      const after = hasSeconds ? diffRow.onHoursAfter : (afterFromRun ?? diffRow.onHoursAfter);
      rows.push({
        windowId: diffRow.windowId,
        rule: diffRow.rule,
        onHoursBefore: before,
        onHoursAfter: after,
        deltaHours: before !== null && after !== null ? after - before : null,
        unknownShareBefore: numberOrNull(active?.unknown_share),
        unknownShareAfter: numberOrNull(draft?.unknown_share),
        unknownShare: numberOrNull(draft?.unknown_share) ?? numberOrNull(active?.unknown_share),
        intervals: (
          Array.isArray(payload.diff?.[diffRow.windowId]?.[diffRow.rule]?.intervals)
            ? payload.diff[diffRow.windowId][diffRow.rule].intervals
            : diffRow.intervals
        ).map(normalizeRunInterval),
        truncated: diffRow.truncated === true,
      });
    }
    // Active-only (or draft-only additions): surface run summaries that
    // have no diff entry, with null after/delta -- never invented.
    for (const side of ["active", "draft"]) {
      const sideRuns = runs?.[side];
      if (!isPlainObject(sideRuns)) {
        continue;
      }
      for (const [windowId, rules] of Object.entries(sideRuns)) {
        if (!isPlainObject(rules)) {
          continue;
        }
        for (const [rule, entry] of Object.entries(rules)) {
          const key = `${windowId}:${rule}`;
          if (seen.has(key)) {
            continue;
          }
          seen.add(key);
          const data = isPlainObject(entry) ? entry : {};
          const active = runEntry(runs, "active", windowId, rule);
          const draft = runEntry(runs, "draft", windowId, rule);
          const before = numberOrNull(active?.on_hours);
          const after = numberOrNull(draft?.on_hours);
          const runIntervals =
            side === "draft" && Array.isArray(data.intervals)
              ? data.intervals
              : Array.isArray(active?.intervals)
                ? active.intervals
                : [];
          rows.push({
            windowId: String(windowId),
            rule: String(rule),
            onHoursBefore: before,
            onHoursAfter: after,
            deltaHours: before !== null && after !== null ? after - before : null,
            unknownShareBefore: numberOrNull(active?.unknown_share),
            unknownShareAfter: numberOrNull(draft?.unknown_share),
            unknownShare: numberOrNull(draft?.unknown_share) ?? numberOrNull(active?.unknown_share),
            intervals: runIntervals.map(normalizeRunInterval),
            truncated: data.truncated === true,
          });
        }
      }
    }
  }

  return {
    cancelled,
    error,
    message,
    source: typeof payload.source === "string" ? payload.source : null,
    artificial: payload.artificial === true,
    notLiveEquivalent: payload.not_live_equivalent === true,
    resolutionLimited: payload.resolution_limited === true,
    loadSource: typeof payload.load_source === "string" ? payload.load_source : null,
    warnings,
    sourceMix,
    points: numberOrNull(payload.points),
    rows,
    badges,
  };
}

/** Render a summarised simulation result as escaped HTML. */
export function renderSimulationResultHtml(model) {
  const summary = isPlainObject(model) ? model : summarizeSimulationResult(model);
  if (summary.error) {
    return `<div class="banner banner-error">Simulation fehlgeschlagen: ${escapeText(summary.error)}${summary.message ? ` – ${escapeText(summary.message)}` : ""}</div>`;
  }
  if (summary.cancelled) {
    return `<div class="sim-empty">Simulation abgebrochen.</div>`;
  }
  let html = "";
  if (Array.isArray(summary.badges) && summary.badges.length > 0) {
    html += `<div class="sim-badges">`;
    for (const badge of summary.badges) {
      html += `<span class="preview-badge">${escapeText(badge.label)}</span>`;
    }
    html += `</div>`;
  }
  if (Array.isArray(summary.warnings) && summary.warnings.length > 0) {
    html += `<ul class="sim-warnings">`;
    for (const warning of summary.warnings) {
      html += `<li>${escapeText(warning)}</li>`;
    }
    html += `</ul>`;
  }
  if (Array.isArray(summary.sourceMix) && summary.sourceMix.length > 0) {
    html += `<div class="sim-source-mix">Quellen: `;
    html += summary.sourceMix
      .map((entry) => `${escapeText(entry.label)}: ${escapeText(entry.count)}`)
      .join(" · ");
    html += `</div>`;
  }
  const rows = Array.isArray(summary.rows) ? summary.rows : [];
  if (rows.length === 0) {
    html += `<div class="sim-empty">Keine Simulationsdaten.</div>`;
    return html;
  }
  if (summary.points !== null && summary.points !== undefined) {
    html += `<div class="sim-points">${escapeText(summary.points)} Punkte</div>`;
  }
  html += `<table class="sim-table"><thead><tr><th>Fenster</th><th>Regel</th><th>Stunden vorher</th><th>Stunden nachher</th><th>Δ (Std.)</th><th>UNKNOWN-Anteil</th></tr></thead><tbody>`;
  for (const row of rows) {
    const delta =
      row.deltaHours === null || row.deltaHours === undefined
        ? "–"
        : formatDelta(row.deltaHours);
    const unknown =
      row.unknownShareBefore !== null &&
      row.unknownShareBefore !== undefined &&
      row.unknownShareAfter !== null &&
      row.unknownShareAfter !== undefined
        ? formatUnknownShare(row.unknownShareBefore) + " → " + formatUnknownShare(row.unknownShareAfter)
        : formatUnknownShare(row.unknownShare);
    html +=
      `<tr><td>${escapeText(row.windowId)}</td><td>${escapeText(row.rule)}</td>` +
      `<td>${escapeText(formatHours(row.onHoursBefore))}</td>` +
      `<td>${escapeText(formatHours(row.onHoursAfter))}</td>` +
      `<td>${escapeText(delta)}</td>` +
      `<td>${escapeText(unknown)}</td></tr>`;
    if (Array.isArray(row.intervals) && row.intervals.length > 0) {
      html += `<tr><td colspan="6"><ul class="sim-intervals">`;
      for (const interval of row.intervals) {
        const when = formatInterval(interval);
        let line;
        if (interval.singleSided) {
          const decisionLabel = interval.decision ?? interval.before ?? "—";
          line = when ? `${escapeText(when)}: ${escapeText(decisionLabel)}` : escapeText(decisionLabel);
        } else {
          line = when
            ? `${escapeText(when)}: ${escapeText(interval.before)} → ${escapeText(interval.after)}`
            : `${escapeText(interval.before)} → ${escapeText(interval.after)}`;
        }        const reasonParts = [];
        if (interval.mode !== null && interval.mode !== undefined) {
          reasonParts.push(`Modus ${interval.mode}`);
        }
        if (interval.reasonTextKey) {
          reasonParts.push(interval.reasonTextKey);
        } else if (interval.reason) {
          reasonParts.push(interval.reason);
        }
        if (reasonParts.length > 0) {
          line += ` (${escapeText(reasonParts.join(", "))})`;
        }
        html += `<li>${line}</li>`;
      }
      html += `</ul></td></tr>`;
    }
  }
  html += `</tbody></table>`;
  return html;
}