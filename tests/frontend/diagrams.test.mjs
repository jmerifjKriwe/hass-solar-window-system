import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  buildFacadeDiagram,
  renderFacadeDiagram,
} from "../../custom_components/solar_window_system/frontend/config-diagram.js";
import {
  buildRuleDiagram,
  renderRuleDiagram,
} from "../../custom_components/solar_window_system/frontend/rule-diagram.js";
import {
  buildComparisonModel,
  renderComparisonHtml,
} from "../../custom_components/solar_window_system/frontend/simulation-view.js";
import {
  EDITABLE_WINDOW_FIELDS,
} from "../../custom_components/solar_window_system/frontend/window-view.js";

const WINDOW = {
  window_id: "w1",
  name: "Wohnzimmer <Sued>",
  geometry: {
    window_id: "w1",
    azimuth_deg: 180.0,
    tilt_deg: 90.0,
    width_m: 1.8,
    height_m: 1.4,
    frame_width_m: 0.125,
    shade_depth_m: 0.6,
    shade_offset_m: 0.1,
  },
  schwelle_poa_an: 300.0,
  schwelle_poa_diffus: 1000.0,
  schwelle_poa_c: 1000.0,
  temp_innen_a: 22.0,
};

const GEOMETRY_FIELDS = [
  "azimuth_deg",
  "tilt_deg",
  "width_m",
  "height_m",
  "frame_width_m",
  "shade_depth_m",
  "shade_offset_m",
];

describe("buildFacadeDiagram", () => {
  test("every geometry/shading size exactly once with its real value", () => {
    const model = buildFacadeDiagram(
      WINDOW,
      { elevation_deg: 42.0, azimuth_deg: 205.0 },
      { visible: true, shading_factor: 0.35 },
    );
    const fields = model.dimensions.map((d) => d.field);
    assert.deepEqual([...fields].sort(), [...GEOMETRY_FIELDS].sort());
    assert.equal(new Set(fields).size, fields.length);
    for (const field of GEOMETRY_FIELDS) {
      const dim = model.dimensions.find((d) => d.field === field);
      assert.equal(dim.value, WINDOW.geometry[field], field);
    }
    // azimuth belongs to the plan view, the rest to the elevation view.
    assert.equal(model.dimensions.find((d) => d.field === "azimuth_deg").view, "plan");
    for (const field of GEOMETRY_FIELDS.slice(1)) {
      assert.equal(model.dimensions.find((d) => d.field === field).view, "elevation", field);
    }
  });

  test("sun/visibility/shading come from backend state, never computed in JS", () => {
    // Sun below horizon yet backend says visible: the model must repeat the
    // backend verdict verbatim instead of deriving visibility locally.
    const model = buildFacadeDiagram(
      WINDOW,
      { elevation_deg: -10.0, azimuth_deg: 0.0 },
      { load: { visible: true, shading_factor: 0.5 } },
    );
    assert.equal(model.sun.elevation_deg, -10.0);
    assert.equal(model.sun.visible, true);
    assert.equal(model.sun.shading_factor, 0.5);
  });

  test("highlightField highlights exactly the matching dimension", () => {
    const model = buildFacadeDiagram(WINDOW, null, null, "width_m");
    assert.deepEqual(
      model.dimensions.filter((d) => d.highlighted).map((d) => d.field),
      ["width_m"],
    );
    const svg = renderFacadeDiagram(buildFacadeDiagram(WINDOW, null, null, "height_m"));
    assert.match(svg, /data-field="height_m"[^>]*data-highlighted="true"|data-highlighted="true"[^>]*data-field="height_m"/);
  });

  test("render escapes text and tolerates missing data", () => {
    const svg = renderFacadeDiagram(buildFacadeDiagram(WINDOW, null, null));
    assert.doesNotMatch(svg, /Wohnzimmer <Sued>/);
    assert.match(svg, /&lt;Sued&gt;/);
    const empty = buildFacadeDiagram(null, null, null);
    assert.equal(empty.dimensions.length, GEOMETRY_FIELDS.length);
    assert.ok(empty.dimensions.every((d) => d.value === null));
    assert.doesNotMatch(renderFacadeDiagram(empty), /undefined|NaN/);
  });

  test("form field highlight ids couple to diagram fields", () => {
    const widthField = EDITABLE_WINDOW_FIELDS.find((f) => f.field === "geometry.width_m");
    assert.ok(widthField, "editable geometry.width_m field exists");
    const model = buildFacadeDiagram(WINDOW, null, null, widthField.highlight);
    assert.deepEqual(
      model.dimensions.filter((d) => d.highlighted).map((d) => d.field),
      ["width_m"],
    );
  });
});

const RULE_TRACE = {
  decision: "on",
  raw_decision: "unknown",
  mode: 2,
  reason: "shading_active",
  reason_text_key: "reason.shading_active",
  conditions: [
    { key: "visible", state: "TRUE", value: null, threshold: null },
    { key: "poa_total", state: "UNKNOWN", value: null, threshold: 300.0 },
    { key: "poa_diffuse", state: "FALSE", value: 90.0, threshold: 1000.0 },
    { key: "<b>evil</b>", state: "TRUE", value: 1.0, threshold: 2.0 },
  ],
};

describe("buildRuleDiagram", () => {
  test("chain shows backend mode/reason and each condition value+threshold", () => {
    const model = buildRuleDiagram(RULE_TRACE, WINDOW);
    assert.equal(model.decision, "on");
    assert.equal(model.rawDecision, "unknown");
    assert.equal(model.mode, 2);
    assert.equal(model.reason, "shading_active");
    assert.deepEqual(model.steps.map((s) => s.state), ["true", "unknown", "false", "true"]);
    assert.equal(model.steps[1].threshold, 300.0);
    assert.equal(model.steps[2].value, 90.0);
  });

  test("UNKNOWN renders distinctly, never as off/false", () => {
    const svg = renderRuleDiagram(buildRuleDiagram(RULE_TRACE, WINDOW));
    assert.match(svg, /UNKNOWN|Unbekannt/);
    assert.match(svg, /data-state="unknown"/);
    assert.equal(svg.includes("<b>evil</b>"), false);
    assert.match(svg, /&lt;b&gt;evil&lt;\/b&gt;/);
    const model = buildRuleDiagram(RULE_TRACE, WINDOW);
    const unknownStep = model.steps.find((s) => s.state === "unknown");
    assert.notEqual(unknownStep.state, "false");
    assert.notEqual(unknownStep.label, "Aus");
  });

  test("window-level input yields one diagram per rule", () => {
    const model = buildRuleDiagram(
      {
        window_id: "w1",
        rules: {
          shading: RULE_TRACE,
          ventilate: { ...RULE_TRACE, decision: "unknown", reason: "mandatory_input_missing" },
        },
      },
      WINDOW,
    );
    assert.equal(model.rules.length, 2);
    assert.deepEqual(model.rules.map((r) => r.kind), ["shading", "ventilate"]);
    const svg = renderRuleDiagram(model);
    assert.match(svg, /shading_active/);
    assert.match(svg, /mandatory_input_missing/);
  });

  test("missing conditions do not crash", () => {
    const model = buildRuleDiagram({ decision: "unknown" }, WINDOW);
    assert.deepEqual(model.steps, []);
    assert.match(renderRuleDiagram(model), /Keine Bedingungen|unknown|Unbekannt/);
    assert.deepEqual(buildRuleDiagram(null, null).steps, []);
  });
});

describe("simulation-view comparison", () => {
  test("diff payload: hour deltas and intervals from backend values", () => {
    const model = buildComparisonModel({
      diff: {
        w1: {
          shading: {
            window_id: "w1",
            rule: "shading",
            on_seconds_before: 3600.0,
            on_seconds_after: 7200.0,
            intervals: [
              {
                start: "2026-06-01T10:00:00+02:00",
                end: "2026-06-01T12:00:00+02:00",
                before: "off",
                after: "on",
              },
            ],
            truncated: false,
          },
        },
      },
    });
    assert.equal(model.rows.length, 1);
    assert.equal(model.rows[0].windowId, "w1");
    assert.equal(model.rows[0].rule, "shading");
    assert.equal(model.rows[0].onHoursBefore, 1);
    assert.equal(model.rows[0].onHoursAfter, 2);
    assert.equal(model.rows[0].deltaHours, 1);
    assert.equal(model.rows[0].intervals.length, 1);
    assert.equal(model.rows[0].intervals[0].before, "off");
    assert.equal(model.rows[0].intervals[0].after, "on");
  });

  test("render lists intervals and hour delta, escaped, empty-safe", () => {
    const model = buildComparisonModel({
      w1: {
        shading: {
          window_id: "w1",
          rule: "shading",
          on_seconds_before: 0,
          on_seconds_after: 1800,
          intervals: [
            { start: "2026-06-01T10:00:00+02:00", end: "2026-06-01T10:30:00+02:00", before: "unknown", after: "on" },
          ],
        },
      },
    });
    const html = renderComparisonHtml(model);
    assert.match(html, /2026-06-01T10:00:00\+02:00/);
    assert.match(html, /2026-06-01T10:30:00\+02:00/);
    assert.match(html, /0[.,]5/);
    assert.match(renderComparisonHtml(buildComparisonModel(null)), /Keine|keine/);
    assert.match(renderComparisonHtml(buildComparisonModel({})), /Keine|keine/);
  });

  test("day-chart series input surfaces backend changed intervals only", () => {
    const model = buildComparisonModel({
      points: [
        { t: "2026-06-01T10:00:00+02:00", decision: "off", draft_decision: "on", draft_changed: true },
        { t: "2026-06-01T11:00:00+02:00", decision: "off", draft_decision: "off", draft_changed: false },
        { t: "2026-06-01T12:00:00+02:00", decision: "on" },
      ],
    });
    assert.equal(model.intervals.length, 1);
    assert.equal(model.intervals[0].after, "on");
    assert.equal(model.intervals[0].before, "off");
  });
});


describe("fix round 1 regressions", () => {
  test("I2: mode-less trace renders as alternatives with no UND connector", () => {
    const trace = {
      decision: "off",
      raw_decision: "off",
      mode: null,
      reason: "heat_release",
      conditions: [
        { key: "poa_total", state: "FALSE", value: 90.0, threshold: 300.0 },
        { key: "poa_diffuse", state: "FALSE", value: 80.0, threshold: 1000.0 },
        { key: "indoor_ok", state: "TRUE", value: 22.0, threshold: null },
      ],
    };
    const model = buildRuleDiagram(trace, WINDOW);
    assert.equal(model.mode, null);
    assert.notEqual(model.connector, "UND");
    const svg = renderRuleDiagram(model);
    assert.equal(svg.includes("UND"), false);
    assert.match(svg, /Alternativen/);
    // Steps are still shown as a neutral list.
    assert.equal(model.steps.length, 3);
    assert.match(svg, /poa_total/);
  });

  test("I2: mode trace keeps the UND connector", () => {
    const model = buildRuleDiagram(RULE_TRACE, WINDOW);
    assert.equal(model.connector, "UND");
    const svg = renderRuleDiagram(model);
    assert.match(svg, />UND</);
  });

  test("close_window trace does not claim pure UND connector", () => {
    const trace = {
      decision: "on",
      raw_decision: "on",
      mode: 7,
      reason: "close_window",
      reason_text_key: "reason.close_window",
      conditions: [
        { key: "not_maintenance", state: "TRUE", value: null, threshold: null },
        { key: "not_ventilation_recommended", state: "TRUE", value: null, threshold: null },
        { key: "thermal_barrier_protection", state: "TRUE", value: null, threshold: null },
        { key: "side_protections", state: "FALSE", value: null, threshold: null },
        { key: "close_window_formula", state: "TRUE", value: null, threshold: null },
      ],
    };
    // Single-trace form (panel debug view loses the kind key).
    const model = buildRuleDiagram(trace, WINDOW);
    assert.notEqual(model.connector, "UND");
    assert.equal(model.rules[0].connector, null);
    const svg = renderRuleDiagram(model);
    assert.equal(svg.includes(">UND<"), false);
    assert.match(svg, /UND\/ODER|Formel/);
    // Window-level form carries the kind explicitly.
    const windowModel = buildRuleDiagram(
      { window_id: "w1", rules: { close_window: trace } },
      WINDOW,
    );
    assert.equal(windowModel.rules[0].kind, "close_window");
    assert.notEqual(windowModel.rules[0].connector, "UND");
    assert.equal(renderRuleDiagram(windowModel).includes(">UND<"), false);
  });

  test("I3: non-consecutive changed points stay separate intervals", () => {
    const model = buildComparisonModel({
      points: [
        { t: "2026-06-01T09:00:00+02:00", decision: "off", draft_decision: "on", draft_changed: true },
        { t: "2026-06-01T10:00:00+02:00", decision: "off", draft_decision: "off", draft_changed: false },
        { t: "2026-06-01T11:00:00+02:00", decision: "off", draft_decision: "on", draft_changed: true },
      ],
    });
    assert.equal(model.intervals.length, 2);
    assert.equal(model.intervals[0].start, "2026-06-01T09:00:00+02:00");
    assert.equal(model.intervals[0].end, "2026-06-01T09:00:00+02:00");
    assert.equal(model.intervals[1].start, "2026-06-01T11:00:00+02:00");
    assert.equal(model.intervals[1].end, "2026-06-01T11:00:00+02:00");
  });

  test("I3: consecutive changed points still merge into one interval", () => {
    const model = buildComparisonModel({
      points: [
        { t: "2026-06-01T09:00:00+02:00", decision: "off", draft_decision: "on", draft_changed: true },
        { t: "2026-06-01T10:00:00+02:00", decision: "off", draft_decision: "on", draft_changed: true },
        { t: "2026-06-01T11:00:00+02:00", decision: "on", draft_decision: "on", draft_changed: false },
      ],
    });
    assert.equal(model.intervals.length, 1);
    assert.equal(model.intervals[0].start, "2026-06-01T09:00:00+02:00");
    assert.equal(model.intervals[0].end, "2026-06-01T10:00:00+02:00");
  });
});