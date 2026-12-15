// Pure facade-diagram model + SVG rendering for the Solar Window panel.
//
// The model carries every geometry/shading size of one window exactly
// once, at its place (azimuth in the plan view, the rest in the
// elevation view), with the real config value. Sun position, visibility
// and shading factor come verbatim from the backend state: this module
// never derives visibility or shading itself. Rendering scales shapes
// for display only; the labelled values are always the config values.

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

function formatValue(value, unit) {
  if (value === null || value === undefined) {
    return "–";
  }
  return unit ? `${value} ${unit}` : String(value);
}

/** The seven geometry/shading sizes, each exactly once, with their view. */
export const FACADE_DIMENSIONS = [
  { field: "azimuth_deg", label: "Azimut", unit: "°", view: "plan" },
  { field: "tilt_deg", label: "Neigung", unit: "°", view: "elevation" },
  { field: "width_m", label: "Breite", unit: "m", view: "elevation" },
  { field: "height_m", label: "Höhe", unit: "m", view: "elevation" },
  { field: "frame_width_m", label: "Rahmen", unit: "m", view: "elevation" },
  { field: "shade_depth_m", label: "Schattentiefe", unit: "m", view: "elevation" },
  { field: "shade_offset_m", label: "Schattenversatz", unit: "m", view: "elevation" },
];

/**
 * Build the facade diagram model for one window config.
 * windowConfig: draft/active window object ({geometry: {...}, ...}).
 * sun: { elevation_deg, azimuth_deg } from the backend (or null).
 * state: backend load ({visible, shading_factor}) or {load: {...}}.
 * highlightField: shared field id (e.g. "width_m") to highlight.
 */
export function buildFacadeDiagram(windowConfig, sun, state, highlightField) {
  const geometry = isPlainObject(windowConfig?.geometry) ? windowConfig.geometry : {};
  const dimensions = FACADE_DIMENSIONS.map((dim) => ({
    field: dim.field,
    label: dim.label,
    unit: dim.unit,
    view: dim.view,
    value: numberOrNull(geometry[dim.field]),
    highlighted: highlightField === dim.field,
  }));
  const load = isPlainObject(state?.load) ? state.load : isPlainObject(state) ? state : null;
  return {
    windowId: String(windowConfig?.window_id ?? geometry.window_id ?? ""),
    name: typeof windowConfig?.name === "string" ? windowConfig.name : "",
    dimensions,
    highlightField: highlightField ?? null,
    sun: {
      elevation_deg: numberOrNull(sun?.elevation_deg),
      azimuth_deg: numberOrNull(sun?.azimuth_deg),
      visible: load && "visible" in load ? Boolean(load.visible) : null,
      shading_factor: numberOrNull(load?.shading_factor),
    },
  };
}

function dimValue(model, field) {
  return model?.dimensions?.find((d) => d.field === field)?.value ?? null;
}

/** Render the facade diagram model as an SVG string (text escaped). */
export function renderFacadeDiagram(model) {
  const safe = isPlainObject(model) ? model : { dimensions: [], sun: {} };
  const dims = Array.isArray(safe.dimensions) ? safe.dimensions : [];
  const widthM = dimValue(safe, "width_m") ?? 1.8;
  const heightM = dimValue(safe, "height_m") ?? 1.4;
  const frameM = dimValue(safe, "frame_width_m") ?? 0;
  const shadeM = dimValue(safe, "shade_depth_m") ?? 0;
  const azimuth = dimValue(safe, "azimuth_deg");

  // Display-only scaling of the elevation drawing (labels stay real).
  const winW = Math.max(40, Math.min(240, widthM * 110));
  const winH = Math.max(40, Math.min(170, heightM * 110));
  const framePx = Math.max(0, Math.min(24, frameM * 110));
  const shadePx = Math.max(0, Math.min(150, shadeM * 110));
  const ex = 430;
  const ey = 76;
  const planWinW = Math.min(winW, 110);

  const azimuthRad = azimuth !== null ? ((azimuth - 90) * Math.PI) / 180 : null;
  const arrowX = azimuthRad !== null ? 150 + 62 * Math.cos(azimuthRad) : 150;
  const arrowY = azimuthRad !== null ? 120 + 62 * Math.sin(azimuthRad) : 58;

  const labelFor = (field) => dims.find((d) => d.field === field);
  const dimText = (field, x, y, anchor = "start") => {
    const dim = labelFor(field);
    if (!dim) {
      return "";
    }
    const cls = dim.highlighted ? "dim-label dim-highlighted" : "dim-label";
    return (
      `<text x="${x}" y="${y}" text-anchor="${anchor}" class="${cls}" ` +
      `data-field="${escapeText(dim.field)}" data-highlighted="${dim.highlighted ? "true" : "false"}" ` +
      `font-size="13" fill="#212121">${escapeText(dim.label)}: ${escapeText(formatValue(dim.value, dim.unit))}</text>`
    );
  };

  const sun = safe.sun ?? {};
  const visibleText =
    sun.visible === null || sun.visible === undefined
      ? "unbekannt"
      : sun.visible
        ? "ja"
        : "nein";
  const title = [safe.name, safe.windowId].filter(Boolean).join(" ");

  return (
    `<svg viewBox="0 0 720 320" width="720" height="320" role="img" ` +
    `aria-label="Fassadendiagramm ${escapeText(title)}" xmlns="http://www.w3.org/2000/svg">` +
    `<title>Fassadendiagramm ${escapeText(title)}</title>` +
    `<rect x="0" y="0" width="720" height="320" fill="#ffffff"/>` +
    // Plan view (top-down): compass with the window azimuth.
    `<text x="30" y="30" font-size="14" font-weight="600" fill="#212121">Grundriss</text>` +
    `<circle cx="150" cy="120" r="78" fill="#f5f5f5" stroke="#9e9e9e"/>` +
    `<text x="150" y="52" text-anchor="middle" font-size="12" fill="#616161">N</text>` +
    `<line x1="150" y1="120" x2="${arrowX.toFixed(1)}" y2="${arrowY.toFixed(1)}" stroke="#03a9f4" stroke-width="3"/>` +
    `<rect x="${(150 - planWinW / 2).toFixed(1)}" y="132" width="${planWinW.toFixed(1)}" height="10" fill="#03a9f4"/>` +
    dimText("azimuth_deg", 30, 230) +
    dimText("tilt_deg", 30, 252) +
    // Elevation view: window, frame and top overhang.
    `<text x="${ex}" y="16" font-size="14" font-weight="600" fill="#212121">Ansicht</text>` +
    (shadePx > 0
      ? `<rect x="${ex}" y="${ey - 14}" width="${shadePx.toFixed(1)}" height="10" fill="#ff9800"/>`
      : "") +
    `<rect x="${ex}" y="${ey}" width="${winW.toFixed(1)}" height="${winH.toFixed(1)}" fill="#e3f2fd" stroke="#616161"/>` +
    (framePx > 0
      ? `<rect x="${(ex + framePx).toFixed(1)}" y="${(ey + framePx).toFixed(1)}" width="${(winW - 2 * framePx).toFixed(1)}" height="${(winH - 2 * framePx).toFixed(1)}" fill="#ffffff" stroke="#9e9e9e"/>`
      : "") +
    dimText("width_m", ex + winW / 2, ey + winH + 24, "middle") +
    dimText("height_m", ex + winW + 14, ey + winH / 2 + 4) +
    dimText("frame_width_m", ex, ey + winH + 48) +
    dimText("shade_depth_m", ex, ey - 22) +
    dimText("shade_offset_m", ex, ey - 42) +
    // Backend sun state, verbatim.
    `<text x="30" y="306" font-size="13" fill="#212121">Sonne: Azimut ${escapeText(formatValue(sun.azimuth_deg, "°"))}` +
    ` · Höhe ${escapeText(formatValue(sun.elevation_deg, "°"))}` +
    ` · sichtbar: ${escapeText(visibleText)}` +
    ` · Schattungsfaktor: ${escapeText(formatValue(sun.shading_factor, ""))}</text>` +
    `</svg>`
  );
}