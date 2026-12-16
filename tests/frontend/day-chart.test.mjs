import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  buildDayChart,
  renderDayChart,
} from "../../custom_components/solar_window_system/frontend/day-chart.js";
import {
  EDITABLE_WINDOW_FIELDS,
} from "../../custom_components/solar_window_system/frontend/window-view.js";

function pt(hour, overrides = {}) {
  const hh = String(hour).padStart(2, "0");
  return {
    t: "2026-06-01T" + hh + ":00:00+02:00",
    ghi: null, dhi: null, beam_wm2: null, diffuse_wm2: null,
    temp_outdoor: 20.0, temp_indoor: 22.0, decision: "off", raw_decision: "off", unknown: false, ...overrides,
  };
}

function makeSeries() {
  return {
    window_id: "w1", day: "2026-06-01", source: "recorder", not_live_equivalent: true, resolution_limited: false,
    thresholds: { direct: 300.0, diffus: 1000.0, c: 1000.0 },
    points: [
      pt(6, { beam_wm2: 0.0, diffuse_wm2: 10.0, ghi: 50.0, dhi: 10.0 }),
      pt(7, { beam_wm2: 100.0, diffuse_wm2: 20.0, ghi: 150.0, dhi: 20.0, temp_indoor: 22.5 }),
      pt(8, { beam_wm2: null, diffuse_wm2: 30.0, ghi: null, dhi: 30.0, decision: "unknown", raw_decision: "unknown", unknown: true, temp_indoor: null }),
      pt(9, { beam_wm2: 400.0, diffuse_wm2: 40.0, ghi: 500.0, dhi: 40.0, decision: "on", raw_decision: "on", temp_indoor: 23.0 }),
      pt(10, { beam_wm2: 600.0, diffuse_wm2: 50.0, ghi: 700.0, dhi: 50.0, decision: "on", raw_decision: "unknown", temp_indoor: 23.5 }),
    ],
  };
}
const WINDOW = { window_id: "w1", name: "W1", geometry: { azimuth_deg: 180.0 }, schwelle_poa_an: 300.0 };

describe("buildDayChart segments and bands", () => {
  test("lines break at gaps and never bridge a null point", () => {
    const model = buildDayChart(makeSeries(), WINDOW);
    const segments = model.segments.direct;
    assert.equal(segments.length, 2);
    assert.deepEqual(segments[0], [0, 1]);
    assert.deepEqual(segments[1], [3, 4]);
    for (const segment of segments) assert.ok(!segment.includes(2));
    const svg = renderDayChart(model);
    assert.equal((svg.match(/data-line="direct"/g) || []).length, 2);
  });
  test("recommendation band groups backend decisions; UNKNOWN is its own band", () => {
    const model = buildDayChart(makeSeries(), WINDOW);
    assert.deepEqual(model.recommendationBand.map((b) => b.decision), ["off", "unknown", "on"]);
    assert.deepEqual(model.recommendationBand.map((b) => b.count), [2, 1, 2]);
    assert.match(renderDayChart(model), /data-band="unknown"/);
  });
  test("quality strip marks only backend unknown points", () => {
    const model = buildDayChart(makeSeries(), WINDOW);
    assert.deepEqual(model.qualityStrip.map((q) => q.unknown), [false, false, true, false, false]);
  });
  test("room temperature has its own strip and scale, separate from irradiance", () => {
    const model = buildDayChart(makeSeries(), WINDOW);
    assert.equal(model.tempStrip.max, 23.5);
    assert.equal(model.tempStrip.min, 22.0);
    assert.ok(model.irradianceScale.max >= 600.0);
    assert.ok(model.tempStrip.max < model.irradianceScale.max);
    const svg = renderDayChart(model);
    assert.match(svg, /data-strip="temp"/);
    assert.match(svg, /data-strip="quality"/);
  });
  test("keeps concrete midday point values from the backend series", () => {
    const model = buildDayChart(makeSeries(), WINDOW);
    const noonish = model.points[4];
    assert.equal(noonish.t, "2026-06-01T10:00:00+02:00");
    assert.equal(noonish.direct, 600);
    assert.equal(noonish.diffuse, 50);
    assert.equal(noonish.decision, "on");
    assert.equal(noonish.rawDecision, "unknown");
    assert.equal(noonish.tempIndoor, 23.5);
  });
  test("missing/empty series does not crash and renders an empty chart", () => {
    for (const series of [null, undefined, {}, { points: "nope" }]) {
      const model = buildDayChart(series, WINDOW);
      assert.deepEqual(model.points, []);
      assert.match(renderDayChart(model), /Keine Daten|Keine Messwerte/);
    }
  });
});
describe("draft preview in day chart", () => {
  function draftSeries() {
    const series = makeSeries();
    const decisions = ["off", "on", "unknown", "on", "off"];
    const changed = [false, true, false, false, true];
    series.points = series.points.map((p, i) => ({ ...p, draft_decision: decisions[i], draft_changed: changed[i] }));
    series.draft_thresholds = { direct: 150.0, diffus: 1000.0, c: 1000.0 };
    return series;
  }
  test("changed intervals come only from backend draft flags", () => {
    const model = buildDayChart(draftSeries(), WINDOW, true);
    assert.equal(model.changedIntervals.length, 2);
    assert.deepEqual(model.changedIntervals.map((c) => c.index), [1, 4]);
    assert.equal(model.changedIntervals[0].before, "off");
    assert.equal(model.changedIntervals[0].after, "on");
  });
  test("without draftPreview no draft markers appear even if fields exist", () => {
    const model = buildDayChart(draftSeries(), WINDOW);
    assert.deepEqual(model.changedIntervals, []);
    assert.equal(model.draftThreshold, null);
  });
  test("draft threshold renders dashed, active threshold solid", () => {
    const model = buildDayChart(draftSeries(), WINDOW, true);
    assert.equal(model.thresholdLine.value, 300.0);
    assert.equal(model.draftThreshold.value, 150.0);
    assert.equal(model.draftThreshold.dashed, true);
    const svg = renderDayChart(model);
    assert.match(svg, /threshold-draft/);
    assert.match(svg, /stroke-dasharray="6 3"/);
  });
  test("draft_decision backend values without explicit flag still mark changes", () => {
    const series = makeSeries();
    series.points = series.points.map((p, i) => ({ ...p, draft_decision: i === 0 ? "on" : p.decision }));
    const model = buildDayChart(series, WINDOW, true);
    assert.deepEqual(model.changedIntervals.map((c) => c.index), [0]);
  });
  test("points without any draft_decision produce no markers", () => {
    const model = buildDayChart(makeSeries(), WINDOW, true);
    assert.deepEqual(model.changedIntervals, []);
  });
  test("highlightField couples chart threshold line to the form field id", () => {
    const field = EDITABLE_WINDOW_FIELDS.find((f) => f.field === "schwelle_poa_an");
    assert.ok(field);
    const model = buildDayChart(draftSeries(), WINDOW, true, field.highlight);
    assert.equal(model.thresholdLine.field, "schwelle_poa_an");
    assert.equal(model.thresholdLine.highlighted, true);
    const svg = renderDayChart(model);
    const re = new RegExp("data-field=\"" + field.highlight + "\"[^>]*data-highlighted=\"true\"|data-highlighted=\"true\"[^>]*data-field=\"" + field.highlight + "\"");
    assert.match(svg, re);
  });
});


describe("POA lines never fall back to GHI/DHI (I1)", () => {
  test("beam_wm2 null with ghi present breaks the direct segment", () => {
    const series = makeSeries();
    series.points = [
      pt(9, { beam_wm2: 100.0, diffuse_wm2: 20.0, ghi: 500.0, dhi: 50.0 }),
      pt(10, { beam_wm2: null, diffuse_wm2: 30.0, ghi: 500.0, dhi: 50.0 }),
      pt(11, { beam_wm2: 300.0, diffuse_wm2: null, ghi: 700.0, dhi: 60.0 }),
      pt(12, { beam_wm2: 400.0, diffuse_wm2: 40.0, ghi: 800.0, dhi: 60.0 }),
    ];
    const model = buildDayChart(series, WINDOW);
    // The null POA point is a gap: no direct segment spans index 1,
    // even though ghi=500 is present there.
    assert.equal(model.points[1].direct, null);
    assert.equal(model.points[1].ghi, 500.0);
    assert.deepEqual(model.segments.direct, [[0], [2, 3]]);
    // Same for diffuse: dhi present but diffuse_wm2 null at index 2.
    assert.equal(model.points[2].diffuse, null);
    assert.equal(model.points[2].dhi, 60.0);
    assert.deepEqual(model.segments.diffuse, [[0, 1], [3]]);
    const svg = renderDayChart(model);
    assert.equal((svg.match(/data-line="direct"/g) || []).length, 2);
  });
});