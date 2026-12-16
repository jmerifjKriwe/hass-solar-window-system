// Pure day-chart model + SVG rendering for the Solar Window panel.
//
// Input is the backend get_day_chart payload (points with backend
// decision/raw_decision/draft_decision verdicts). This module only
// segments display lines (a null value or a large time gap breaks the
// line, never bridged), groups consecutive backend decisions into a
// recommendation band, and marks changed intervals strictly from the
// backend draft flags (draft_changed, falling back to comparing the
// backend-supplied draft_decision with decision). No rule or threshold
// outcome is computed here; scales are display-only.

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

function numberOrNull(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function firstNumber(...values) {
  for (const value of values) {
    const num = numberOrNull(value);
    if (num !== null) {
      return num;
    }
  }
  return null;
}

function normalizeDecision(value) {
  return value === "on" || value === "off" ? value : "unknown";
}

function normalizePoint(raw, index) {
  const point = isPlainObject(raw) ? raw : {};
  const decision = normalizeDecision(point.decision);
  const draftDecision =
    point.draft_decision === null || point.draft_decision === undefined
      ? null
      : normalizeDecision(point.draft_decision);
  const tMs = Date.parse(point.t ?? "");
  return {
    index,
    t: typeof point.t === "string" ? point.t : "",
    tMs: Number.isFinite(tMs) ? tMs : null,
    // POA only (I1): a null beam/diffuse is a gap even when ghi/dhi exist.
    direct: firstNumber(point.beam_wm2, point.direct),
    diffuse: firstNumber(point.diffuse_wm2, point.diffuse),
    ghi: numberOrNull(point.ghi),
    dhi: numberOrNull(point.dhi),
    tempOutdoor: numberOrNull(point.temp_outdoor),
    tempIndoor: numberOrNull(point.temp_indoor),
    decision,
    rawDecision: normalizeDecision(point.raw_decision ?? point.rawDecision),
    draftDecision,
    draftChanged: typeof point.draft_changed === "boolean" ? point.draft_changed : null,
    unknown: point.unknown === true || decision === "unknown",
  };
}

function median(values) {
  if (values.length === 0) {
    return null;
  }
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
}

function segmentsFor(points, key) {
  const gaps = [];
  for (let i = 1; i < points.length; i += 1) {
    const prev = points[i - 1].tMs;
    const curr = points[i].tMs;
    if (prev !== null && curr !== null && curr > prev) {
      gaps.push(curr - prev);
    }
  }
  const medianGap = median(gaps);
  const segments = [];
  let current = [];
  const flush = () => {
    if (current.length > 0) {
      segments.push(current);
      current = [];
    }
  };
  points.forEach((point, index) => {
    const timeGap =
      index > 0 &&
      medianGap !== null &&
      point.tMs !== null &&
      points[index - 1].tMs !== null &&
      point.tMs - points[index - 1].tMs > 2.5 * medianGap;
    if (point[key] === null || timeGap) {
      flush();
    }
    if (point[key] !== null) {
      current.push(index);
    }
  });
  flush();
  return segments;
}

function isChangedPoint(point) {
  if (typeof point.draftChanged === "boolean") {
    return point.draftChanged;
  }
  return point.draftDecision !== null && point.draftDecision !== point.decision;
}

/**
 * Build the day-chart model.
 * series: backend get_day_chart payload ({points, thresholds,
 *   draft_thresholds?}). windowConfig: active/draft window config
 *   (context only). draftPreview: true (or an object) enables the
 *   draft threshold line and changed markers from backend flags.
 * highlightField: shared field id, e.g. "schwelle_poa_an".
 */
export function buildDayChart(series, windowConfig, draftPreview, highlightField) {
  const draftEnabled = draftPreview === true || isPlainObject(draftPreview);
  const rawPoints = Array.isArray(series?.points) ? series.points : [];
  const points = rawPoints.map(normalizePoint);

  const thresholds = isPlainObject(series?.thresholds) ? series.thresholds : {};
  const thresholdLine = {
    field: "schwelle_poa_an",
    value: numberOrNull(thresholds.direct),
    highlighted: highlightField === "schwelle_poa_an",
    dashed: false,
  };

  let draftThreshold = null;
  if (draftEnabled) {
    const draftDirect = firstNumber(
      series?.draft_thresholds?.direct,
      isPlainObject(draftPreview) ? draftPreview.thresholds?.direct : null,
      isPlainObject(draftPreview) ? draftPreview.direct : null,
    );
    if (draftDirect !== null) {
      draftThreshold = {
        field: "schwelle_poa_an",
        value: draftDirect,
        highlighted: highlightField === "schwelle_poa_an",
        dashed: true,
      };
    }
  }

  const changedIntervals = draftEnabled
    ? points
        .filter(isChangedPoint)
        .map((point) => ({
          index: point.index,
          t: point.t,
          before: point.decision,
          after: point.draftDecision ?? "unknown",
        }))
    : [];

  const recommendationBand = [];
  for (const point of points) {
    const last = recommendationBand[recommendationBand.length - 1];
    if (last && last.decision === point.decision) {
      last.endIndex = point.index;
      last.endT = point.t;
      last.count += 1;
    } else {
      recommendationBand.push({
        decision: point.decision,
        startIndex: point.index,
        endIndex: point.index,
        startT: point.t,
        endT: point.t,
        count: 1,
      });
    }
  }

  const irradianceValues = [
    ...points.flatMap((p) => [p.direct, p.diffuse]),
    thresholdLine.value,
    draftThreshold?.value ?? null,
  ].filter((v) => v !== null);
  const tempValues = points.map((p) => p.tempIndoor).filter((v) => v !== null);

  return {
    windowId: String(series?.window_id ?? windowConfig?.window_id ?? ""),
    day: typeof series?.day === "string" ? series.day : "",
    source: typeof series?.source === "string" ? series.source : "",
    notLiveEquivalent: series?.not_live_equivalent === true,
    resolutionLimited: series?.resolution_limited === true,
    points,
    segments: {
      direct: segmentsFor(points, "direct"),
      diffuse: segmentsFor(points, "diffuse"),
      tempIndoor: segmentsFor(points, "tempIndoor"),
    },
    recommendationBand,
    qualityStrip: points.map((p) => ({ index: p.index, t: p.t, unknown: p.unknown })),
    changedIntervals,
    thresholds: {
      direct: numberOrNull(thresholds.direct),
      diffus: numberOrNull(thresholds.diffus),
      c: numberOrNull(thresholds.c),
    },
    thresholdLine,
    draftThreshold,
    highlightField: highlightField ?? null,
    irradianceScale: {
      min: 0,
      max: irradianceValues.length > 0 ? Math.max(...irradianceValues) : 1,
    },
    tempStrip: {
      min: tempValues.length > 0 ? Math.min(...tempValues) : null,
      max: tempValues.length > 0 ? Math.max(...tempValues) : null,
    },
  };
}

const CHART = { width: 720, height: 340, left: 50, right: 700, top: 24, bottom: 224 };

function xFor(model, index) {
  const n = model.points.length;
  if (n <= 1) {
    return (CHART.left + CHART.right) / 2;
  }
  return CHART.left + (index * (CHART.right - CHART.left)) / (n - 1);
}

function slotW(model) {
  const n = model.points.length;
  return n <= 1 ? CHART.right - CHART.left : (CHART.right - CHART.left) / n;
}

function yIrr(model, value) {
  const max = model.irradianceScale.max > 0 ? model.irradianceScale.max : 1;
  const clamped = Math.max(0, Math.min(max, value));
  return CHART.bottom - (clamped / max) * (CHART.bottom - CHART.top);
}

function yTemp(model, value) {
  const top = 268;
  const bottom = 292;
  const min = model.tempStrip.min ?? 0;
  const max = model.tempStrip.max ?? min + 1;
  const span = max > min ? max - min : 1;
  return bottom - ((value - min) / span) * (bottom - top);
}

function polyline(model, segment, key, yFn) {
  const pts = segment
    .map((i) => `${xFor(model, i).toFixed(1)},${yFn(model.points[i][key]).toFixed(1)}`)
    .join(" ");
  return pts;
}

function bandFill(decision) {
  return decision === "on" ? "#4caf50" : decision === "off" ? "#bdbdbd" : "#ff9800";
}

/** Render the day-chart model as an SVG string (text escaped). */
export function renderDayChart(model) {
  if (!isPlainObject(model) || !Array.isArray(model.points) || model.points.length === 0) {
    return (
      `<svg viewBox="0 0 720 120" width="720" height="120" role="img" xmlns="http://www.w3.org/2000/svg">` +
      `<rect x="0" y="0" width="720" height="120" fill="#ffffff"/>` +
      `<text x="20" y="60" font-size="13" fill="#616161">Keine Daten vorhanden.</text></svg>`
    );
  }
  let svg =
    `<svg viewBox="0 0 ${CHART.width} ${CHART.height}" width="${CHART.width}" height="${CHART.height}" role="img" ` +
    `aria-label="Tagesverlauf ${escapeText(model.day ?? "")}" xmlns="http://www.w3.org/2000/svg">` +
    `<rect x="0" y="0" width="${CHART.width}" height="${CHART.height}" fill="#ffffff"/>` +
    `<text x="${CHART.left}" y="16" font-size="12" fill="#616161">Einstrahlung (W/m²) · ${escapeText(model.day ?? "")}${model.notLiveEquivalent ? " · Replay, nicht live-äquivalent" : ""}</text>`;

  // Recommendation band (backend decisions, grouped).
  const bandY = 232;
  for (const band of model.recommendationBand) {
    const x = xFor(model, band.startIndex) - slotW(model) / 2;
    const w = slotW(model) * band.count;
    svg += `<rect x="${x.toFixed(1)}" y="${bandY}" width="${w.toFixed(1)}" height="14" fill="${bandFill(band.decision)}" data-band="${escapeText(band.decision)}"/>`;
  }

  // Irradiance lines (broken at gaps).
  for (const segment of model.segments.direct) {
    svg += `<polyline points="${polyline(model, segment, "direct", (v) => yIrr(model, v))}" fill="none" stroke="#ef6c00" stroke-width="2" data-line="direct"/>`;
  }
  for (const segment of model.segments.diffuse) {
    svg += `<polyline points="${polyline(model, segment, "diffuse", (v) => yIrr(model, v))}" fill="none" stroke="#03a9f4" stroke-width="2" data-line="diffuse"/>`;
  }

  // Threshold lines (backend effective values).
  if (model.thresholdLine.value !== null) {
    const y = yIrr(model, model.thresholdLine.value).toFixed(1);
    svg +=
      `<line x1="${CHART.left}" x2="${CHART.right}" y1="${y}" y2="${y}" stroke="#616161" stroke-width="2" ` +
      `class="threshold-active" data-field="schwelle_poa_an" data-highlighted="${model.thresholdLine.highlighted ? "true" : "false"}"/>`;
  }
  if (model.draftThreshold) {
    const y = yIrr(model, model.draftThreshold.value).toFixed(1);
    svg +=
      `<line x1="${CHART.left}" x2="${CHART.right}" y1="${y}" y2="${y}" stroke="#9c27b0" stroke-width="2" stroke-dasharray="6 3" ` +
      `class="threshold-draft" data-field="schwelle_poa_an" data-highlighted="${model.draftThreshold.highlighted ? "true" : "false"}"/>`;
  }

  // Changed-interval markers (backend draft flags only).
  for (const changed of model.changedIntervals) {
    const x = xFor(model, changed.index);
    svg +=
      `<rect x="${(x - 5).toFixed(1)}" y="${CHART.top}" width="10" height="16" fill="none" stroke="#9c27b0" stroke-width="2" ` +
      `class="changed-marker" data-index="${changed.index}"/>` +
      `<line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${CHART.top}" y2="${CHART.bottom}" stroke="#9c27b0" stroke-width="1" stroke-dasharray="3 3"/>`;
  }

  // Room-temperature strip with its own scale.
  svg += `<g data-strip="temp"><rect x="${CHART.left}" y="262" width="${CHART.right - CHART.left}" height="36" fill="#fafafa" stroke="#e0e0e0"/>`;
  for (const segment of model.segments.tempIndoor) {
    svg += `<polyline points="${polyline(model, segment, "tempIndoor", (v) => yTemp(model, v))}" fill="none" stroke="#4caf50" stroke-width="2" data-line="temp_indoor"/>`;
  }
  svg += `<text x="${CHART.left}" y="258" font-size="11" fill="#616161">Raumtemperatur (°C, eigene Skala)</text></g>`;

  // Quality strip (backend unknown flags).
  svg += `<g data-strip="quality">`;
  for (const quality of model.qualityStrip) {
    const x = xFor(model, quality.index) - slotW(model) / 2;
    svg += `<rect x="${x.toFixed(1)}" y="306" width="${slotW(model).toFixed(1)}" height="12" fill="${quality.unknown ? "#ff9800" : "#e0e0e0"}" data-unknown="${quality.unknown ? "true" : "false"}"/>`;
  }
  svg += `<text x="${CHART.left}" y="302" font-size="11" fill="#616161">Datenqualität</text></g>`;

  svg +=
    `<text x="${CHART.left}" y="336" font-size="11" fill="#616161">POA direkt · POA diffus · Schwelle${model.draftThreshold ? " · Entwurf gestrichelt" : ""} · Band: Backend-Entscheidung</text>` +
    `</svg>`;
  return svg;
}