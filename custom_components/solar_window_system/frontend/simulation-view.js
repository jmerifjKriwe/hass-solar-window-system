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

function formatHours(hours) {
  const rounded = Math.round(hours * 100) / 100;
  return String(rounded).replace(".", ",");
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