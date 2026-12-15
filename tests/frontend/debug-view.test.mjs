import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  buildConditionRows,
  conditionStateLabel,
  formatConditionValue,
} from "../../custom_components/solar_window_system/frontend/debug-view.js";

describe("buildConditionRows", () => {
  test("maps TRUE/FALSE conditions with value and threshold", () => {
    const rows = buildConditionRows({
      conditions: [
        { key: "visible", state: "TRUE", value: null, threshold: null },
        { key: "poa", state: "FALSE", value: 120.5, threshold: 300 },
      ],
    });
    assert.deepEqual(rows[0], {
      key: "visible",
      state: "true",
      stateSymbol: "✓",
      label: "Erfüllt",
      value: null,
      threshold: null,
    });
    assert.equal(rows[1].state, "false");
    assert.equal(rows[1].stateSymbol, "✗");
    assert.equal(rows[1].value, 120.5);
    assert.equal(rows[1].threshold, 300);
  });

  test("UNKNOWN renders as its own state, never as off/false", () => {
    const rows = buildConditionRows({
      conditions: [{ key: "indoor", state: "UNKNOWN", value: null, threshold: null }],
    });
    assert.equal(rows[0].state, "unknown");
    assert.equal(rows[0].stateSymbol, "?");
    assert.equal(rows[0].label, "Unbekannt");
    assert.notEqual(rows[0].state, "false");
    assert.notEqual(conditionStateLabel("UNKNOWN").state, conditionStateLabel("FALSE").state);
  });

  test("accepts a bare conditions array and tolerates missing data", () => {
    assert.equal(buildConditionRows([{ key: "a", state: "TRUE" }]).length, 1);
    assert.deepEqual(buildConditionRows(null), []);
    assert.deepEqual(buildConditionRows(undefined), []);
    assert.deepEqual(buildConditionRows({}), []);
    assert.deepEqual(buildConditionRows({ conditions: "nope" }), []);
  });

  test("unknown condition states do not crash and stay distinct", () => {
    const rows = buildConditionRows({
      conditions: [{ key: "x", state: "MAYBE", value: 1, threshold: 2 }],
    });
    assert.equal(rows[0].state, "unknown");
    assert.equal(rows[0].label, "MAYBE");
  });
});

describe("formatConditionValue", () => {
  test("formats null as dash and numbers verbatim", () => {
    assert.equal(formatConditionValue(null), "–");
    assert.equal(formatConditionValue(undefined), "–");
    assert.equal(formatConditionValue(120.5), "120.5");
    assert.equal(formatConditionValue(0), "0");
    assert.equal(formatConditionValue(true), "ja");
    assert.equal(formatConditionValue(false), "nein");
  });
});
