import { describe, test } from "node:test";
import assert from "node:assert/strict";

import { PANEL_CSS } from "../../custom_components/solar_window_system/frontend/styles.js";

describe("PANEL_CSS", () => {
  test("uses HA theme variables with fallbacks, no external resources", () => {
    assert.match(PANEL_CSS, /var\(--primary-color,/);
    assert.match(PANEL_CSS, /var\(--card-background-color,/);
    assert.match(PANEL_CSS, /var\(--primary-text-color,/);
    assert.doesNotMatch(PANEL_CSS, /@import/);
    assert.doesNotMatch(PANEL_CSS, /https?:\/\//);
    assert.doesNotMatch(PANEL_CSS, /url\(/);
  });

  test("defines distinct unknown styling", () => {
    assert.match(PANEL_CSS, /\.state-unknown/);
    assert.match(PANEL_CSS, /\.cond-unknown/);
  });
});
