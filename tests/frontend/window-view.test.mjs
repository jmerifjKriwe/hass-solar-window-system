import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  EDITABLE_WINDOW_FIELDS,
  buildWindowRows,
  escapeHtml,
  getWindowFieldValue,
  normalizeRuleState,
  qualityLabel,
  ruleLabel,
  resolveFocusRestore,
  ruleStateLabel,
  selectionRangeForRestore,
  setWindowFieldValue,
  buildReloadRequiredBanner,
  shouldShowImportSection,
} from "../../custom_components/solar_window_system/frontend/window-view.js";

const MIXED_STATE = {
  entry_id: "entry1",
  revision: 3,
  last_raw_unknown: true,
  restore_complete: true,
  windows: {
    w1: { shading: "on", close_window: "off", ventilate: null, wind_cooling: "off" },
    w2: { shading: "off", close_window: "unknown", ventilate: "on", wind_cooling: "off" },
  },
  last_result: {
    taken_at: "2026-06-01T10:00:00+02:00",
    policy: "live",
    windows: {
      w1: {
        load: null,
        rules: {
          shading: {
            decision: "on",
            raw_decision: "on",
            mode: 2,
            reason: "shading_active",
            reason_text_key: "reason.shading_active",
            conditions: [
              { key: "visible", state: "TRUE", value: null, threshold: null },
              { key: "poa", state: "FALSE", value: 120.5, threshold: 300 },
            ],
            load: null,
          },
          ventilate: {
            decision: "unknown",
            raw_decision: "unknown",
            mode: 0,
            reason: "mandatory_input_missing",
            reason_text_key: "reason.mandatory_input_missing",
            conditions: [{ key: "indoor", state: "UNKNOWN", value: null, threshold: null }],
            load: null,
          },
        },
        modes: [],
      },
    },
  },
};

describe("buildWindowRows", () => {
  test("maps confirmed on/off/null to on/off/unknown with German labels", () => {
    const rows = buildWindowRows(MIXED_STATE);
    assert.equal(rows.length, 2);
    const w1 = rows[0];
    assert.equal(w1.windowId, "w1");
    assert.equal(w1.name, "w1"); // no name in get_state payload: fall back to id
    assert.deepEqual(
      w1.rules.map((r) => [r.kind, r.label, r.state]),
      [
        ["shading", "Beschattung", "on"],
        ["close_window", "Fenster schließen", "off"],
        ["ventilate", "Lüften", "unknown"],
        ["wind_cooling", "Windkühlung", "off"],
      ],
    );
  });

  test("merges trace mode/reason/conditions from last_result", () => {
    const rows = buildWindowRows(MIXED_STATE);
    const shading = rows[0].rules[0];
    assert.equal(shading.mode, 2);
    assert.equal(shading.reason, "shading_active");
    assert.equal(shading.reasonTextKey, "reason.shading_active");
    assert.equal(shading.rawState, "on");
    assert.equal(shading.conditions.length, 2);
    const ventilate = rows[0].rules[2];
    assert.equal(ventilate.state, "unknown");
    assert.equal(ventilate.reasonTextKey, "reason.mandatory_input_missing");
  });

  test("flags dataProblem when any rule is unknown or raw decisions degraded", () => {
    const rows = buildWindowRows(MIXED_STATE);
    assert.equal(rows[0].dataProblem, true); // ventilate unknown
    assert.equal(rows[1].dataProblem, true); // close_window unknown + degraded
    const ok = buildWindowRows({
      last_raw_unknown: false,
      windows: { w1: { shading: "off" } },
      last_result: null,
    });
    assert.equal(ok[0].dataProblem, false);
  });

  test("unknown rule kinds pass through verbatim and do not crash", () => {
    const rows = buildWindowRows({
      last_raw_unknown: false,
      windows: { w9: { telepathy: "on", shading: "off" } },
      last_result: null,
    });
    assert.equal(rows[0].rules[0].kind, "telepathy");
    assert.equal(rows[0].rules[0].label, "telepathy");
    assert.equal(rows[0].rules[0].state, "on");
    assert.equal(ruleLabel("telepathy"), "telepathy");
    assert.equal(ruleLabel(null), "unknown");
  });

  test("empty or missing windows yield no rows and do not crash", () => {
    assert.deepEqual(buildWindowRows({ windows: {}, last_result: null }), []);
    assert.deepEqual(buildWindowRows({}), []);
    assert.deepEqual(buildWindowRows(null), []);
    assert.deepEqual(buildWindowRows(undefined), []);
    assert.deepEqual(buildWindowRows({ windows: { w1: {} } })[0].rules, []);
  });

  test("null confirmed decision without trace stays unknown, never off", () => {
    const rows = buildWindowRows({
      windows: { w1: { shading: null } },
      last_result: null,
    });
    assert.equal(rows[0].rules[0].state, "unknown");
  });
});

describe("state and quality labels", () => {
  test("normalizeRuleState covers on/off/unknown/null/garbage", () => {
    assert.equal(normalizeRuleState("on"), "on");
    assert.equal(normalizeRuleState("off"), "off");
    assert.equal(normalizeRuleState("unknown"), "unknown");
    assert.equal(normalizeRuleState(null), "unknown");
    assert.equal(normalizeRuleState(undefined), "unknown");
    assert.equal(normalizeRuleState("ON"), "unknown");
  });

  test("ruleStateLabel distinguishes unknown from off", () => {
    assert.equal(ruleStateLabel("on"), "Ein");
    assert.equal(ruleStateLabel("off"), "Aus");
    assert.equal(ruleStateLabel("unknown"), "Unbekannt");
    assert.notEqual(ruleStateLabel("unknown"), ruleStateLabel("off"));
  });

  test("qualityLabel maps last_raw_unknown", () => {
    assert.deepEqual(qualityLabel({ last_raw_unknown: false }), {
      key: "ok",
      label: "OK",
      isProblem: false,
    });
    const degraded = qualityLabel({ last_raw_unknown: true });
    assert.equal(degraded.key, "degraded");
    assert.equal(degraded.isProblem, true);
    const unknown = qualityLabel({ last_raw_unknown: null });
    assert.equal(unknown.key, "unknown");
    assert.equal(unknown.isProblem, true);
    assert.equal(qualityLabel(null).key, "unknown");
    assert.equal(qualityLabel({ quality: "ok" }).key, "ok");
  });
});

describe("escapeHtml", () => {
  test("escapes markup, quotes and ampersands", () => {
    assert.equal(
      escapeHtml(`<img src=x onerror="alert(1)"> & ' &`),
      "&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; &#39; &amp;",
    );
    assert.equal(escapeHtml(null), "");
    assert.equal(escapeHtml(undefined), "");
    assert.equal(escapeHtml(42), "42");
  });
});

describe("buildWindowRows windowNames parameter", () => {
  test("explicit window_id->name map supplies display names, fallback to id", () => {
    const state = {
      last_raw_unknown: false,
      windows: { w1: { shading: "off" }, w2: { shading: "on" } },
      last_result: null,
    };
    const rows = buildWindowRows(state, { w1: "Wohnzimmer Süd" });
    assert.equal(rows[0].name, "Wohnzimmer Süd");
    assert.equal(rows[1].name, "w2");
  });
  test("map parameter wins over state.windowNames", () => {
    const state = {
      last_raw_unknown: false,
      windowNames: { w1: "FromState" },
      windows: { w1: { shading: "off" } },
      last_result: null,
    };
    assert.equal(buildWindowRows(state, { w1: "FromParam" })[0].name, "FromParam");
    assert.equal(buildWindowRows(state)[0].name, "FromState");
  });
});

describe("editable window fields", () => {
  test("threshold and geometry fields exist with shared highlight ids", () => {
    const byField = Object.fromEntries(EDITABLE_WINDOW_FIELDS.map((f) => [f.field, f]));
    assert.equal(byField["schwelle_poa_an"].highlight, "schwelle_poa_an");
    assert.equal(byField["schwelle_poa_diffus"].highlight, "schwelle_poa_diffus");
    assert.equal(byField["geometry.azimuth_deg"].highlight, "azimuth_deg");
    assert.equal(byField["geometry.width_m"].highlight, "width_m");
    assert.equal(byField["geometry.shade_depth_m"].highlight, "shade_depth_m");
    assert.equal(byField["geometry.shade_offset_m"].highlight, "shade_offset_m");
    assert.ok(byField["geometry.frame_width_m"]);
    assert.ok(byField["temp_innen_a"]);
  });
  test("get/set nested field values on a window config copy", () => {
    const win = { schwelle_poa_an: 300, geometry: { width_m: 1.8 } };
    assert.equal(getWindowFieldValue(win, "schwelle_poa_an"), 300);
    assert.equal(getWindowFieldValue(win, "geometry.width_m"), 1.8);
    setWindowFieldValue(win, "geometry.width_m", 2.4);
    assert.equal(win.geometry.width_m, 2.4);
    setWindowFieldValue(win, "schwelle_poa_an", 150);
    assert.equal(win.schwelle_poa_an, 150);
    assert.equal(getWindowFieldValue(win, "geometry.height_m"), undefined);
    assert.equal(getWindowFieldValue(null, "geometry.width_m"), undefined);
  });
});

describe("focus restore helpers (pure)", () => {
  test("resolveFocusRestore: import capture wins over stale _focusField", () => {
    assert.deepEqual(
      resolveFocusRestore({ kind: "import", selectionStart: 11, selectionEnd: 19 }, "schwelle_poa_an"),
      { kind: "import", selectionStart: 11, selectionEnd: 19 },
    );
    assert.deepEqual(resolveFocusRestore({ kind: "import" }, "schwelle_poa_an"), {
      kind: "import",
      selectionStart: null,
      selectionEnd: null,
    });
  });

  test("resolveFocusRestore: field capture, then _focusField fallback, then null", () => {
    assert.deepEqual(resolveFocusRestore({ kind: "field", field: "width_m" }, "schwelle_poa_an"), {
      kind: "field",
      field: "width_m",
    });
    assert.deepEqual(resolveFocusRestore(null, "schwelle_poa_an"), {
      kind: "field",
      field: "schwelle_poa_an",
    });
    assert.equal(resolveFocusRestore(null, null), null);
    assert.equal(resolveFocusRestore({}, ""), null);
    assert.equal(resolveFocusRestore(undefined, undefined), null);
  });

  test("selectionRangeForRestore preserves and clamps ranges", () => {
    assert.deepEqual(selectionRangeForRestore(20, 2, 9), [2, 9]);
    assert.deepEqual(selectionRangeForRestore(20, 9, 2), [2, 9]);
    assert.deepEqual(selectionRangeForRestore(5, 100, 200), [5, 5]);
    assert.deepEqual(selectionRangeForRestore(20, -3, 4), [0, 4]);
    assert.deepEqual(selectionRangeForRestore(0, 0, 0), [0, 0]);
  });

  test("selectionRangeForRestore falls back to end-of-text without a range", () => {
    assert.deepEqual(selectionRangeForRestore(20, null, null), [20, 20]);
    assert.deepEqual(selectionRangeForRestore(20, undefined, 3), [20, 20]);
    assert.deepEqual(selectionRangeForRestore(20, NaN, NaN), [20, 20]);
  });
});

describe("reload-required banner model (pure)", () => {
  test("reload_required true from state -> banner shown", () => {
    const banner = buildReloadRequiredBanner({ reload_required: true });
    assert.equal(banner.reloadRequired, true);
    assert.equal(banner.show, true);
    assert.match(banner.message, /neu geladen werden/);
    assert.equal(banner.buttonLabel, "Integration neu laden");
  });
  test("reload_required false/absent/non-boolean -> no banner", () => {
    for (const state of [{ reload_required: false }, {}, null, undefined, { reload_required: "true" }]) {
      const banner = buildReloadRequiredBanner(state);
      assert.equal(banner.reloadRequired, false);
      assert.equal(banner.show, false);
    }
  });
});

describe("first-import section visibility (pure)", () => {
  test("zero windows -> shown", () => {
    assert.equal(shouldShowImportSection([]), true);
  });
  test("windows present -> not shown in live view", () => {
    assert.equal(shouldShowImportSection([{ windowId: "w1" }]), false);
    assert.equal(
      shouldShowImportSection([{ windowId: "w1" }, { windowId: "w2" }]),
      false,
    );
  });
  test("unknown/absent list (still loading) -> not shown", () => {
    assert.equal(shouldShowImportSection(null), false);
    assert.equal(shouldShowImportSection(undefined), false);
    assert.equal(shouldShowImportSection({}), false);
    assert.equal(shouldShowImportSection("w1"), false);
  });
});