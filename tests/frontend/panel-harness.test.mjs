import { describe, test } from "node:test";
import assert from "node:assert/strict";

// Minimal DOM stub so the real custom element module can be exercised in
// Node without a browser: the panel's rendered HTML is captured as a string
// and its draft/editor methods are driven directly.

class FakeShadowRoot {
  constructor() {
    this.innerHTML = "";
    this.activeElement = null;
  }
  addEventListener() {}
  querySelector() {
    return null;
  }
}

class FakeHTMLElement {
  constructor() {
    this._shadow = new FakeShadowRoot();
  }
  attachShadow() {
    return this._shadow;
  }
  get shadowRoot() {
    return this._shadow;
  }
}

globalThis.HTMLElement = FakeHTMLElement;
globalThis.CSS = { escape: (value) => String(value) };
const registry = new Map();
if (!globalThis.customElements) {
  globalThis.customElements = {
    get: (name) => registry.get(name),
    define: (name, cls) => registry.set(name, cls),
  };
}

await import("../../custom_components/solar_window_system/frontend/panel.js");
const Panel = registry.get("solar-window-system-panel") ?? customElements.get("solar-window-system-panel");

const LAYERED_FIELDS = [
  "schwelle_poa_an",
  "schwelle_poa_diffus",
  "schwelle_poa_c",
  "temp_innen_a",
  "temp_innen_b",
  "temp_innen_c",
  "temp_aussen_a",
  "temp_aussen_b",
  "temp_aussen_c",
  "temp_prognose_c",
];

function baseConfig() {
  return {
    name: "Solar Window System",
    site: {
      latitude_deg: 50.29,
      longitude_deg: 8.87,
      elevation_m: 123,
      timezone_name: "Europe/Berlin",
    },
    engine: { preset_factor: 1.0, sensitivity: 1.0 },
    defaults: {
      schwelle_poa_an: 300,
      schwelle_poa_diffus: 1000,
      schwelle_poa_c: 1000,
      temp_innen_a: 22,
      temp_innen_b: 26,
      temp_innen_c: 26,
      temp_aussen_a: 30,
      temp_aussen_b: 35,
      temp_aussen_c: 35,
      temp_prognose_c: 35,
      indoor_entity_id: "sensor.indoor_global",
    },
    rooms: [
      {
        id: "wohnzimmer",
        name: "Wohnzimmer",
        indoor_entity_id: "sensor.temperaturwohnzimmer_temperature",
        overrides: { schwelle_poa_an: 320, temp_innen_b: 25 },
      },
      {
        id: "kueche",
        name: "Küche",
        indoor_entity_id: null,
        overrides: { temp_innen_a: 23 },
      },
    ],
    entity_ids: { ghi: "sensor.ghi" },
    indoor_entity_ids: {},
    thermal: {},
    windows: [
      {
        window_id: "w1",
        name: "Wohnzimmer Süd",
        geometry: {
          window_id: "w1",
          azimuth_deg: 180,
          tilt_deg: 90,
          width_m: 1.8,
          height_m: 1.4,
          frame_width_m: 0.125,
          shade_depth_m: 0.6,
          shade_offset_m: 0.1,
        },
        room_id: "wohnzimmer",
        schwelle_poa_an: 310,
        temp_innen_c: 27,
        kinderschutz: false,
        start_hour: null,
      },
      {
        window_id: "w2",
        name: "Küche West",
        geometry: {
          window_id: "w2",
          azimuth_deg: 270,
          tilt_deg: 90,
          width_m: 1.8,
          height_m: 1.4,
          frame_width_m: 0.125,
          shade_depth_m: 0.6,
          shade_offset_m: 0.1,
        },
        room_id: "kueche",
        kinderschutz: false,
        start_hour: null,
      },
    ],
  };
}

function deriveMeta(config) {
  const origins = {};
  const effective_indoor = {};
  const indoor_origins = {};
  for (const win of config.windows ?? []) {
    const room = (config.rooms ?? []).find((entry) => entry?.id === win.room_id) ?? null;
    const overrides = room?.overrides ?? {};
    origins[win.window_id] = {};
    for (const field of LAYERED_FIELDS) {
      origins[win.window_id][field] = Object.prototype.hasOwnProperty.call(win, field)
        ? "window"
        : Object.prototype.hasOwnProperty.call(overrides, field)
          ? "room"
          : "default";
    }
    const indoorMap = config.indoor_entity_ids ?? {};
    if (Object.prototype.hasOwnProperty.call(indoorMap, win.window_id) && indoorMap[win.window_id]) {
      effective_indoor[win.window_id] = indoorMap[win.window_id];
      indoor_origins[win.window_id] = "window";
    } else if (room?.indoor_entity_id) {
      effective_indoor[win.window_id] = room.indoor_entity_id;
      indoor_origins[win.window_id] = "room";
    } else if (config.defaults?.indoor_entity_id) {
      effective_indoor[win.window_id] = config.defaults.indoor_entity_id;
      indoor_origins[win.window_id] = "default";
    } else {
      effective_indoor[win.window_id] = null;
      indoor_origins[win.window_id] = null;
    }
  }
  return { origins, effective_indoor, indoor_origins };
}

function stateFixture() {
  return {
    entry_id: "mock_entry",
    revision: 7,
    last_raw_unknown: false,
    restore_complete: true,
    windows: {
      w1: { shading: "on", close_window: "off", ventilate: "off", wind_cooling: "off" },
      w2: { shading: "off", close_window: "off", ventilate: "off", wind_cooling: "off" },
    },
    last_result: null,
    sun: { elevation_deg: 38.5, azimuth_deg: 205.2 },
  };
}

async function createHarness(options = {}) {
  const config = structuredClone(options.config ?? baseConfig());
  let draft = options.initialDraft ? structuredClone(options.initialDraft) : null;
  let revision = 7;
  const calls = [];
  const savedDrafts = [];

  const transport = (rawMsg) => {
    const msg = structuredClone(rawMsg);
    calls.push(msg);
    switch (msg.type) {
      case "solar_window_system/get_state":
        return Promise.resolve({ ...stateFixture(), ...(options.state ?? {}), revision });
      case "solar_window_system/get_config": {
        const meta =
          typeof options.getConfigMeta === "function"
            ? options.getConfigMeta(config)
            : deriveMeta(config);
        return Promise.resolve({
          entry_id: "mock_entry",
          revision,
          config: structuredClone(config),
          ...structuredClone(meta ?? {}),
          draft: draft ? structuredClone(draft) : null,
        });
      }
      case "solar_window_system/save_draft": {
        savedDrafts.push(structuredClone(msg.draft));
        if (typeof options.saveDraft === "function") {
          return Promise.resolve(
            options.saveDraft(msg.draft, {
              acceptDraft: (payload, metaOverride) => {
                draft = structuredClone(payload);
                delete draft.revision;
                const meta =
                  metaOverride !== undefined
                    ? metaOverride
                    : typeof options.draftMeta === "function"
                      ? options.draftMeta(payload)
                      : deriveMeta(payload);
                return { saved: true, revision, ...structuredClone(meta ?? {}) };
              },
            }),
          );
        }
        const meta =
          typeof options.draftMeta === "function"
            ? options.draftMeta(msg.draft)
            : deriveMeta(msg.draft);
        draft = structuredClone(msg.draft);
        delete draft.revision;
        return Promise.resolve({ saved: true, revision, ...structuredClone(meta ?? {}) });
      }
      case "solar_window_system/preview_current": {
        const payload = msg.draft ?? draft ?? config;
        if (typeof options.previewCurrent === "function") {
          const custom = options.previewCurrent(payload, msg);
          if (custom !== undefined) {
            return Promise.resolve(custom);
          }
        }
        const meta =
          typeof options.draftMeta === "function"
            ? options.draftMeta(payload)
            : deriveMeta(payload);
        return Promise.resolve({
          entry_id: "mock_entry",
          taken_at: "2026-06-01T10:00:00+02:00",
          ...structuredClone(meta ?? {}),
          result: {
            taken_at: "2026-06-01T10:00:00+02:00",
            windows: {
              w1: { load: null, rules: {}, modes: [] },
              w2: { load: null, rules: {}, modes: [] },
            },
          },
        });
      }
      case "solar_window_system/get_day_chart":
        if (typeof options.getDayChart === "function") {
          const custom = options.getDayChart(msg);
          if (custom !== undefined) {
            return Promise.resolve(custom);
          }
        }
        return Promise.resolve({
          entry_id: "mock_entry",
          window_id: msg.window_id,
          day: msg.day,
          source: msg.source,
          points: [],
          thresholds: { direct: 310, diffus: 1000, c: 1000 },
        });
      case "solar_window_system/apply_draft": {
        if (typeof options.applyDraft === "function") {
          return Promise.resolve(options.applyDraft(msg));
        }
        draft = null;
        revision += 1;
        return Promise.resolve({ applied: true, revision, reload_required: false });
      }
      case "solar_window_system/discard_draft":
        if (typeof options.discardDraft === "function") {
          const result = options.discardDraft(msg, {
            clearDraft: () => {
              draft = null;
            },
          });
          return Promise.resolve(result).then((value) => value ?? { discarded: true });
        }
        draft = null;
        return Promise.resolve({ discarded: true });
      case "solar_window_system/reload_integration":
        return Promise.resolve({ reloaded: true });
      case "solar_window_system/calibrate_thermal": {
        if (typeof options.calibrateThermal === "function") {
          return Promise.resolve(options.calibrateThermal(msg, { config }));
        }
        return Promise.resolve({
          entry_id: "mock_entry",
          window_id: msg.window_id,
          room_key: msg.window_id,
          h_w_per_k: 82,
          c_kwh_per_k: 3.8,
          rmse_c: 0.42,
          valid: true,
          n_samples: 96,
          stored: true,
          revision: revision + 1,
          feeds_rules: false,
          note: "O4: Die Kalibrierung ist kein Regeleingang und wird von keiner Regel gelesen.",
        });
      }
      default:
        return Promise.resolve({ error: "unsupported" });
    }
  };

  const fakeHass = { connection: { sendMessagePromise: (msg) => transport(msg) } };
  const panel = new Panel();
  panel._connected = true;
  panel._config = { entry_id: "mock_entry" };
  panel._hass = fakeHass;
  await panel._maybeStart();
  for (let i = 0; i < 80 && (!panel._configData || !panel._state); i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  panel._api.stopPolling();
  panel._render();
  return { panel, calls, savedDrafts, config };
}

function cleanup(panel) {
  if (panel._debounceTimer !== null) {
    clearTimeout(panel._debounceTimer);
    panel._debounceTimer = null;
  }
  if (panel._settingsDebounceTimer !== null) {
    clearTimeout(panel._settingsDebounceTimer);
    panel._settingsDebounceTimer = null;
  }
  panel._api?.stopPolling();
  panel._connected = false;
}

function fakeInput(attrName, attrValue, value) {
  return {
    value,
    getAttribute: (name) => (name === attrName ? attrValue : null),
  };
}

function layeredRowHtml(html, field) {
  const marker = `data-window-override="${field}"`;
  const markerIndex = html.indexOf(marker);
  assert.ok(markerIndex >= 0, `missing override input for ${field}`);
  const rowStart = html.lastIndexOf('<div class="layered-row">', markerIndex);
  const rowEnd = html.indexOf('<div class="layered-row">', markerIndex);
  return html.slice(rowStart, rowEnd === -1 ? undefined : rowEnd);
}

function deferred() {
  let resolve;
  const promise = new Promise((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function clickTarget(attrName, attrValue) {
  const node = {
    hasAttribute: (name) => name === attrName,
    getAttribute: (name) => (name === attrName ? attrValue : null),
    closest(sel) {
      return sel === "button" ? node : null;
    },
  };
  return { target: node };
}

describe("panel backend metadata and fallback", () => {
  test("renders backend origins and indoor metadata instead of client derivation", async () => {
    const backendMeta = (config) => {
      const meta = deriveMeta(config);
      // Deliberately differs from client precedence: backend says room for
      // schwelle_poa_an even though the draft window sets 310 itself.
      meta.origins.w1.schwelle_poa_an = "room";
      meta.effective_indoor.w1 = "sensor.backend_indoor";
      meta.indoor_origins.w1 = "default";
      return meta;
    };
    const h = await createHarness({
      getConfigMeta: backendMeta,
      draftMeta: backendMeta,
    });
    try {
      await h.panel._openEditor("w1");
      const html = h.panel.shadowRoot.innerHTML;
      assert.equal(h.panel._editing.baseKind, "active");
      assert.equal(h.panel._editing.layerMeta.source, "backend");
      assert.ok(html.includes("Effektiv: 320"));
      assert.ok(!html.includes("Effektiv: 310"));
      assert.ok(html.includes("origin-room"));
      assert.ok(html.includes(">Raum<"));
      assert.ok(html.includes("sensor.backend_indoor"));
      assert.ok(!html.includes("fallback-origin-note"));
      assert.ok(!html.includes("Herkunft clientseitig abgeleitet"));
    } finally {
      cleanup(h.panel);
    }
  });

  test("labels fallback clearly when backend metadata is absent", async () => {
    const h = await createHarness({
      getConfigMeta: () => ({}),
      draftMeta: () => ({}),
    });
    try {
      await h.panel._openEditor("w1");
      const html = h.panel.shadowRoot.innerHTML;
      assert.equal(h.panel._editing.layerMeta, null);
      assert.ok(html.includes("Herkunft clientseitig abgeleitet (Fallback)"));
      assert.ok(html.includes("fallback-origin-note"));
      assert.ok(html.includes("Effektiv: 310"));
      assert.ok(html.includes(">Fenster<"));
    } finally {
      cleanup(h.panel);
    }
  });

  test("plain rendering escapes even when deps failed to load", async () => {
    const h = await createHarness();
    try {
      h.panel._deps = undefined;
      h.panel._renderPlain('<img src=x onerror="alert(1)">', "banner-error");
      const html = h.panel.shadowRoot.innerHTML;
      assert.ok(!html.includes("<img"));
      assert.ok(html.includes("&lt;img"));
    } finally {
      cleanup(h.panel);
    }
  });

  test("tracks explicit draft/active editor state", async () => {
    const active = await createHarness();
    try {
      await active.panel._openEditor("w1");
      assert.equal(active.panel._editing.baseKind, "active");
    } finally {
      cleanup(active.panel);
    }
    const draft = await createHarness({ initialDraft: baseConfig() });
    try {
      await draft.panel._openEditor("w1");
      assert.equal(draft.panel._editing.baseKind, "draft");
    } finally {
      cleanup(draft.panel);
    }
  });
});

describe("panel simulation section", () => {
  test("renders in the empty-window branch and normalizes a stale draft select", async () => {
    const config = baseConfig();
    config.windows = [];
    const h = await createHarness({ config });
    try {
      h.panel._simulation.configSource = "draft";
      await h.panel._loadConfig("mock_entry");
      h.panel._render();
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-sim-field="source"/);
      assert.equal(h.panel._simulation.configSource, "active");
    } finally {
      cleanup(h.panel);
    }
  });

  test("focus restore in sim branches clears _focusField", async () => {
    const h = await createHarness();
    try {
      h.panel._focusField = "stale";
      h.panel._restoreFocus({ kind: "sim-field", field: "source" });
      assert.equal(h.panel._focusField, null);

      h.panel._simulation.source = "manual";
      h.panel._render();
      h.panel._focusField = "stale";
      h.panel._restoreFocus({ kind: "sim-manual", selectionStart: 1, selectionEnd: 2 });
      assert.equal(h.panel._focusField, null);
    } finally {
      cleanup(h.panel);
    }
  });

  test("renders in the backend error branch", async () => {
    const h = await createHarness({ state: { error: "boom", windows: undefined } });
    try {
      h.panel._render();
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /Fehler vom Backend/);
      assert.match(html, /data-sim-field="source"/);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel editable global defaults", () => {
  test("renders every layered default as a numeric input and saves edits", async () => {
    const h = await createHarness();
    try {
      let html = h.panel.shadowRoot.innerHTML;
      for (const field of LAYERED_FIELDS) {
        assert.ok(html.includes(`data-default-field="${field}"`), `missing input for ${field}`);
      }
      await h.panel._onDefaultInputValue("temp_aussen_a", "12");
      const flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, true);
      assert.equal(h.savedDrafts.at(-1).defaults.temp_aussen_a, 12);
      assert.equal(h.panel._settingsEdit.error, null);
      html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-default-field="temp_aussen_a"[^>]*value="12"/);

      await h.panel._onDefaultInputValue("temp_innen_a", "abc");
      assert.match(h.panel._settingsEdit.error, /Ungültiger Wert/);
      assert.equal(h.panel._settingsEdit.draftConfig.defaults.temp_innen_a, 22);
    } finally {
      cleanup(h.panel);
    }
  });

  test("deleting an unresolvable default shows backend error and reverts the field", async () => {
    const h = await createHarness({
      saveDraft: (payload, ctx) => {
        if (!Object.prototype.hasOwnProperty.call(payload.defaults ?? {}, "schwelle_poa_an")) {
          return {
            saved: false,
            error: "invalid_config",
            message:
              "windows[1].schwelle_poa_an: missing and no room/default provides it (window_id 'w2')",
          };
        }
        return ctx.acceptDraft(payload);
      },
    });
    try {
      await h.panel._onDefaultInputValue("schwelle_poa_an", "");
      const flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, false);
      assert.match(h.panel._settingsEdit.error, /schwelle_poa_an/);
      assert.equal(h.panel._settingsEdit.draftConfig.defaults.schwelle_poa_an, 300);
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-default-field="schwelle_poa_an"[^>]*value="300"/);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel safe editor switches and timers", () => {
  test("flushes and awaits a pending settings save before opening the window editor", async () => {
    let holdNextSave = false;
    let heldResolve = null;
    let heldPayload = null;
    const h = await createHarness({
      saveDraft: (payload, ctx) => {
        if (holdNextSave) {
          holdNextSave = false;
          heldPayload = structuredClone(payload);
          return new Promise((resolve) => {
            heldResolve = () => resolve(ctx.acceptDraft(payload));
          });
        }
        return ctx.acceptDraft(payload);
      },
    });
    try {
      await h.panel._openRoomEditor("wohnzimmer");
      h.panel._onRoomOverrideInput(fakeInput("data-room-override", "temp_innen_b", "24"));
      assert.notEqual(h.panel._settingsDebounceTimer, null);
      holdNextSave = true;
      const switchPromise = h.panel._openEditor("w1");
      for (let i = 0; i < 50 && heldResolve === null; i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 5));
      }
      assert.ok(heldPayload, "pending settings draft was flushed before switching");
      assert.equal(heldPayload.rooms[0].overrides.temp_innen_b, 24);
      assert.equal(h.panel._settingsDebounceTimer, null);
      // Switch is blocked until the awaited save finishes.
      assert.equal(h.panel._editing, null);
      assert.ok(h.panel._settingsEdit);
      heldResolve();
      await switchPromise;
      assert.equal(h.panel._settingsEdit, null);
      assert.equal(h.panel._editing.windowId, "w1");
      assert.equal(h.panel._configData.draft.rooms[0].overrides.temp_innen_b, 24);
    } finally {
      cleanup(h.panel);
    }
  });

  test("flushes a pending window save before opening the room editor", async () => {
    const h = await createHarness();
    try {
      await h.panel._openEditor("w1");
      h.panel._onWindowOverrideInput(fakeInput("data-window-override", "temp_innen_c", "29"));
      assert.notEqual(h.panel._debounceTimer, null);
      await h.panel._openRoomEditor("wohnzimmer");
      assert.equal(h.panel._debounceTimer, null);
      assert.equal(h.panel._editing, null);
      assert.equal(h.panel._settingsEdit.selectedRoomId, "wohnzimmer");
      const saved = h.savedDrafts.find(
        (draft) => draft.windows?.find((w) => w.window_id === "w1")?.temp_innen_c === 29,
      );
      assert.ok(saved, "window draft with the pending override was saved before switching");
    } finally {
      cleanup(h.panel);
    }
  });

  test("clears pending save timers on apply so no stale draft is saved afterwards", async () => {
    const windowHarness = await createHarness();
    try {
      await windowHarness.panel._openEditor("w1");
      windowHarness.panel._onWindowOverrideInput(
        fakeInput("data-window-override", "temp_innen_b", "24"),
      );
      assert.notEqual(windowHarness.panel._debounceTimer, null);
      const savesBeforeApply = windowHarness.savedDrafts.length;
      await windowHarness.panel._applyDraft();
      assert.equal(windowHarness.panel._debounceTimer, null);
      assert.equal(windowHarness.savedDrafts.length, savesBeforeApply);
      await new Promise((resolve) => setTimeout(resolve, 450));
      assert.equal(windowHarness.savedDrafts.length, savesBeforeApply);
    } finally {
      cleanup(windowHarness.panel);
    }

    const settingsHarness = await createHarness();
    try {
      await settingsHarness.panel._openRoomEditor("wohnzimmer");
      settingsHarness.panel._onRoomOverrideInput(
        fakeInput("data-room-override", "temp_innen_b", "24"),
      );
      assert.notEqual(settingsHarness.panel._settingsDebounceTimer, null);
      const savesBeforeApply = settingsHarness.savedDrafts.length;
      await settingsHarness.panel._applySettingsDraft();
      assert.equal(settingsHarness.panel._settingsDebounceTimer, null);
      await new Promise((resolve) => setTimeout(resolve, 450));
      assert.equal(settingsHarness.savedDrafts.length, savesBeforeApply);
    } finally {
      cleanup(settingsHarness.panel);
    }
  });
});

describe("panel preview rule diagrams", () => {
  test("renders every backend rule trace, not only shading", async () => {
    const h = await createHarness({
      previewCurrent: () => ({
        entry_id: "mock_entry",
        taken_at: "2026-06-01T10:00:00+02:00",
        result: {
          taken_at: "2026-06-01T10:00:00+02:00",
          windows: {
            w1: {
              load: null,
              rules: {
                shading: {
                  decision: "on",
                  raw_decision: "on",
                  mode: 4,
                  reason: "solar_direct",
                  conditions: [],
                },
                close_window: {
                  decision: "off",
                  raw_decision: "off",
                  mode: 0,
                  reason: "none",
                  conditions: [],
                },
              },
              modes: [],
            },
          },
        },
      }),
    });
    try {
      await h.panel._openEditor("w1");
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-preview-rule="shading"/);
      assert.match(html, /data-preview-rule="close_window"/);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel stale preview and chart clearing", () => {
  test("clears stale preview and day chart after refresh errors", async () => {
    let previewError = null;
    let chartError = null;
    const h = await createHarness({
      previewCurrent: () => previewError ?? undefined,
      getDayChart: () => chartError ?? undefined,
    });
    try {
      await h.panel._openEditor("w1");
      assert.ok(h.panel._editing.preview);
      assert.ok(h.panel._editing.dayChart);

      previewError = { error: "preview_failed", message: "Vorschau kaputt" };
      await h.panel._refreshPreview();
      assert.equal(h.panel._editing.preview, null);
      assert.match(h.panel._editing.error, /Vorschau kaputt/);

      previewError = null;
      await h.panel._refreshPreview();
      assert.ok(h.panel._editing.preview);
      assert.ok(h.panel._editing.dayChart);

      chartError = { error: "chart_failed", message: "Chart kaputt" };
      await h.panel._refreshPreview();
      assert.equal(h.panel._editing.dayChart, null);
      assert.match(h.panel._editing.error, /Chart kaputt/);

      delete h.panel._dayCharts.w1;
      await h.panel._toggleDayChart("w1");
      assert.equal(h.panel._dayCharts.w1, undefined);
      assert.match(h.panel._dayChartErrors.w1, /Chart kaputt/);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel discard clears pending debounce before awaiting backend", () => {
  test("window editor discard cancels its pending save during the await", async () => {
    let releaseDiscard = null;
    const heldDiscard = new Promise((resolve) => {
      releaseDiscard = resolve;
    });
    let discardCalls = 0;
    const h = await createHarness({
      discardDraft: (msg, ctx) => {
        discardCalls += 1;
        ctx.clearDraft();
        return heldDiscard;
      },
    });
    try {
      await h.panel._openEditor("w1");
      h.panel._onWindowOverrideInput(
        fakeInput("data-window-override", "temp_innen_c", "29"),
      );
      assert.notEqual(h.panel._debounceTimer, null);
      const savesBeforeDiscard = h.savedDrafts.length;
      const discardPromise = h.panel._discardDraft();
      assert.equal(h.panel._editing, null);
      assert.equal(h.panel._debounceTimer, null);
      await new Promise((resolve) => setTimeout(resolve, 450));
      assert.equal(h.savedDrafts.length, savesBeforeDiscard);
      releaseDiscard({ discarded: true });
      await discardPromise;
      assert.equal(discardCalls, 1);
      assert.equal(h.panel._editing, null);
      assert.equal(h.savedDrafts.length, savesBeforeDiscard);
    } finally {
      cleanup(h.panel);
    }
  });

  test("settings editor discard cancels its pending save during the await", async () => {
    let releaseDiscard = null;
    const heldDiscard = new Promise((resolve) => {
      releaseDiscard = resolve;
    });
    let discardCalls = 0;
    const h = await createHarness({
      discardDraft: (msg, ctx) => {
        discardCalls += 1;
        ctx.clearDraft();
        return heldDiscard;
      },
    });
    try {
      await h.panel._openRoomEditor("wohnzimmer");
      h.panel._onRoomOverrideInput(
        fakeInput("data-room-override", "temp_innen_b", "24"),
      );
      assert.notEqual(h.panel._settingsDebounceTimer, null);
      const savesBeforeDiscard = h.savedDrafts.length;
      const discardPromise = h.panel._discardSettingsDraft();
      assert.equal(h.panel._settingsEdit, null);
      assert.equal(h.panel._settingsDebounceTimer, null);
      await new Promise((resolve) => setTimeout(resolve, 450));
      assert.equal(h.savedDrafts.length, savesBeforeDiscard);
      releaseDiscard({ discarded: true });
      await discardPromise;
      assert.equal(discardCalls, 1);
      assert.equal(h.panel._settingsEdit, null);
      assert.equal(h.savedDrafts.length, savesBeforeDiscard);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel apply reverts unresolved default deletions", () => {
  function applyWithUnresolvedDefaults(fields) {
    return (msg) => {
      const draft = msg.draft ?? {};
      const defaults = draft.defaults ?? {};
      const missing = fields.find(
        (field) => !Object.prototype.hasOwnProperty.call(defaults, field),
      );
      if (missing) {
        return {
          applied: false,
          error: "invalid_config",
          message: `windows[0].${missing}: missing and no room/default provides it (window_id 'w1')`,
          current_revision: 7,
        };
      }
      return { applied: true, revision: 8, reload_required: false };
    };
  }

  test("single cleared default is restored when Apply rejects the draft", async () => {
    const h = await createHarness({
      applyDraft: applyWithUnresolvedDefaults(["temp_aussen_a"]),
    });
    try {
      await h.panel._openSettingsEditor();
      await h.panel._onDefaultInputValue("temp_aussen_a", "");
      assert.notEqual(h.panel._settingsDebounceTimer, null);
      await h.panel._applySettingsDraft();
      const edit = h.panel._settingsEdit;
      assert.ok(edit);
      assert.match(edit.error, /temp_aussen_a/);
      assert.equal(edit.draftConfig.defaults.temp_aussen_a, 30);
      assert.deepEqual(edit.pendingDefaultReverts, {});
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-default-field="temp_aussen_a"[^>]*value="30"/);
      await h.panel._applySettingsDraft();
      assert.equal(h.panel._settingsEdit, null);
    } finally {
      cleanup(h.panel);
    }
  });

  test("multiple cleared defaults are all restored from one backend error", async () => {
    const h = await createHarness({
      applyDraft: applyWithUnresolvedDefaults(["temp_aussen_a", "temp_aussen_b"]),
    });
    try {
      await h.panel._openSettingsEditor();
      await h.panel._onDefaultInputValue("temp_aussen_a", "");
      await h.panel._onDefaultInputValue("temp_aussen_b", "");
      await h.panel._applySettingsDraft();
      const edit = h.panel._settingsEdit;
      assert.ok(edit);
      assert.match(edit.error, /temp_aussen_a/);
      assert.equal(edit.draftConfig.defaults.temp_aussen_a, 30);
      assert.equal(edit.draftConfig.defaults.temp_aussen_b, 35);
      assert.deepEqual(edit.pendingDefaultReverts, {});
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-default-field="temp_aussen_a"[^>]*value="30"/);
      assert.match(html, /data-default-field="temp_aussen_b"[^>]*value="35"/);
      await h.panel._applySettingsDraft();
      assert.equal(h.panel._settingsEdit, null);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel local draft edits invalidate stale layer metadata", () => {
  test("typed window override and focus re-render keep the value and fresh origin", async () => {
    let holdSave = false;
    let heldPayload = null;
    let heldResolve = null;
    const h = await createHarness({
      saveDraft: (payload, ctx) => {
        if (holdSave) {
          holdSave = false;
          heldPayload = structuredClone(payload);
          return new Promise((resolve) => {
            heldResolve = () => resolve(ctx.acceptDraft(payload));
          });
        }
        return ctx.acceptDraft(payload);
      },
    });
    try {
      await h.panel._openEditor("w2");
      holdSave = true;
      h.panel._onWindowOverrideInput(
        fakeInput("data-window-override", "temp_innen_c", "29"),
      );
      h.panel._onFocusIn({
        target: {
          closest: (selector) =>
            selector === "input[data-window-override]"
              ? fakeInput("data-window-override", "temp_aussen_a", "")
              : null,
        },
      });
      let row = layeredRowHtml(h.panel.shadowRoot.innerHTML, "temp_innen_c");
      assert.match(row, /value="29"/);
      assert.match(row, /Effektiv: 29/);
      assert.match(row, /origin-window/);
      assert.doesNotMatch(row, /origin-default|Effektiv: 26/);

      await new Promise((resolve) => setTimeout(resolve, 450));
      assert.ok(heldPayload, "debounced save was issued");
      assert.equal(
        heldPayload.windows.find((win) => win.window_id === "w2").temp_innen_c,
        29,
      );
      h.panel._onWindowOverrideInput(
        fakeInput("data-window-override", "temp_innen_c", ""),
      );
      heldResolve();
      await new Promise((resolve) => setTimeout(resolve, 20));
      h.panel._onFocusIn({
        target: {
          closest: (selector) =>
            selector === "input[data-window-override]"
              ? fakeInput("data-window-override", "temp_aussen_b", "")
              : null,
        },
      });
      row = layeredRowHtml(h.panel.shadowRoot.innerHTML, "temp_innen_c");
      assert.match(row, /Effektiv: 26/);
      assert.match(row, /origin-default/);
      assert.doesNotMatch(row, /origin-window/);
      assert.doesNotMatch(row, /Effektiv: –/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("local indoor override clears stale backend indoor metadata", async () => {
    const h = await createHarness();
    try {
      await h.panel._openEditor("w1");
      h.panel._onWindowIndoorInput("sensor.window_w1");
      h.panel._onFocusIn({
        target: {
          closest: (selector) =>
            selector === "input[data-window-override]"
              ? fakeInput("data-window-override", "temp_aussen_a", "")
              : null,
        },
      });
      const html = h.panel.shadowRoot.innerHTML;
      const effectiveStart = html.indexOf('class="level-row level-effective"');
      assert.ok(effectiveStart >= 0);
      const effectiveRow = html.slice(effectiveStart, effectiveStart + 400);
      assert.match(effectiveRow, /sensor\.window_w1/);
      assert.match(effectiveRow, /origin-window/);
      assert.doesNotMatch(effectiveRow, /origin-room/);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel room and global indoor editing", () => {
  test("_addRoom appends a selectable room draft and saves it", async () => {
    const h = await createHarness();
    try {
      await h.panel._openSettingsEditor();
      await h.panel._addRoom();
      const edit = h.panel._settingsEdit;
      assert.ok(edit);
      assert.equal(edit.selectedRoomId, "raum-1");
      const room = edit.draftConfig.rooms.find((entry) => entry.id === "raum-1");
      assert.deepEqual(room, {
        id: "raum-1",
        name: "Neuer Raum",
        indoor_entity_id: null,
        overrides: {},
      });
      assert.match(h.panel.shadowRoot.innerHTML, /Raum bearbeiten: Neuer Raum/);
      const saved = h.savedDrafts.at(-1);
      assert.ok(saved.rooms.some((entry) => entry.id === "raum-1"));
      await h.panel._addRoom();
      assert.equal(h.panel._settingsEdit.selectedRoomId, "raum-2");
      assert.ok(
        h.panel._settingsEdit.draftConfig.rooms.some((entry) => entry.id === "raum-2"),
      );
    } finally {
      cleanup(h.panel);
    }
  });

  test("_onRoomFieldInput edits name and indoor binding and rejects an empty name", async () => {
    const h = await createHarness();
    try {
      await h.panel._openRoomEditor("wohnzimmer");
      const edit = h.panel._settingsEdit;
      h.panel._onRoomFieldInput("name", "Wohnen");
      h.panel._onRoomFieldInput("indoor", "sensor.wohnzimmer_neu");
      let room = edit.draftConfig.rooms.find((entry) => entry.id === "wohnzimmer");
      assert.equal(room.name, "Wohnen");
      assert.equal(room.indoor_entity_id, "sensor.wohnzimmer_neu");
      h.panel._onRoomFieldInput("indoor", "  ");
      assert.equal(room.indoor_entity_id, null);
      h.panel._onRoomFieldInput("name", "Wohnzimmer");
      const flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, true);
      const saved = h.savedDrafts.at(-1);
      const savedRoom = saved.rooms.find((entry) => entry.id === "wohnzimmer");
      assert.equal(savedRoom.name, "Wohnzimmer");
      assert.equal(savedRoom.indoor_entity_id, null);
      h.panel._onRoomFieldInput("name", "   ");
      room = edit.draftConfig.rooms.find((entry) => entry.id === "wohnzimmer");
      assert.equal(room.name, "Wohnzimmer");
      assert.match(edit.error, /Name/);
      assert.match(h.panel.shadowRoot.innerHTML, /Ungültiger Wert für „Name“/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("_onGlobalIndoorInput edits and clears the global indoor default", async () => {
    const h = await createHarness();
    try {
      await h.panel._openSettingsEditor();
      const edit = h.panel._settingsEdit;
      await h.panel._onGlobalIndoorInput("sensor.indoor_neu");
      assert.equal(edit.draftConfig.defaults.indoor_entity_id, "sensor.indoor_neu");
      let flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, true);
      assert.equal(h.savedDrafts.at(-1).defaults.indoor_entity_id, "sensor.indoor_neu");
      await h.panel._onGlobalIndoorInput("   ");
      assert.equal(
        Object.prototype.hasOwnProperty.call(
          edit.draftConfig.defaults,
          "indoor_entity_id",
        ),
        false,
      );
      flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, true);
      assert.equal(
        Object.prototype.hasOwnProperty.call(
          h.savedDrafts.at(-1).defaults,
          "indoor_entity_id",
        ),
        false,
      );
    } finally {
      cleanup(h.panel);
    }
  });
});


function changeTargetFor(selector, attrName, attrValue, value) {
  return {
    target: {
      closest: (candidate) =>
        candidate === selector ? fakeInput(attrName, attrValue, value) : null,
    },
  };
}

describe("panel window room assignment", () => {
  test("window editor room select sets and clears draft window room_id through the save flow", async () => {
    const h = await createHarness();
    try {
      await h.panel._openEditor("w2");
      let html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-window-room/);
      assert.match(html, />Kein Raum</);
      assert.match(html, />Wohnzimmer</);
      assert.match(html, /option value="kueche"[^>]*selected/);

      h.panel._onChange(
        changeTargetFor("select[data-window-room]", "data-window-room", "", "wohnzimmer"),
      );
      let draftWindow = h.panel._editing.draftConfig.windows.find(
        (win) => win.window_id === "w2",
      );
      assert.equal(draftWindow.room_id, "wohnzimmer");
      assert.notEqual(h.panel._debounceTimer, null);
      let flushed = await h.panel._flushWindowEditor();
      assert.equal(flushed, true);
      let saved = h.savedDrafts.at(-1);
      assert.equal(
        saved.windows.find((win) => win.window_id === "w2").room_id,
        "wohnzimmer",
      );

      h.panel._onChange(
        changeTargetFor("select[data-window-room]", "data-window-room", "", ""),
      );
      draftWindow = h.panel._editing.draftConfig.windows.find(
        (win) => win.window_id === "w2",
      );
      assert.equal(
        Object.prototype.hasOwnProperty.call(draftWindow, "room_id"),
        false,
      );
      flushed = await h.panel._flushWindowEditor();
      assert.equal(flushed, true);
      saved = h.savedDrafts.at(-1);
      const savedW2 = saved.windows.find((win) => win.window_id === "w2");
      assert.equal(Object.prototype.hasOwnProperty.call(savedW2, "room_id"), false);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel create window form", () => {
  async function fillValidNewWindow(panel, overrides = {}) {
    const values = {
      windowId: "w3",
      name: "Terrasse",
      roomId: "",
      width: "1.5",
      height: "1.2",
      azimuth: "180",
      ...overrides,
    };
    for (const [field, value] of Object.entries(values)) {
      panel._onNewWindowField(field, value);
    }
  }

  test("creates a roomless window, closes the form and shows the structural reload hint", async () => {
    const h = await createHarness({
      applyDraft: (msg) => {
        const structural = (msg.draft?.windows ?? []).length > 2;
        return { applied: true, revision: 8, reload_required: structural };
      },
    });
    try {
      await h.panel._openSettingsEditor();
      await h.panel._openNewWindowForm();
      let html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-new-window-form/);
      assert.match(html, />Kein Raum</);
      assert.match(html, /data-new-window-field="tilt"[^>]*value="90"/);

      await fillValidNewWindow(h.panel);
      const savesBefore = h.savedDrafts.length;
      await h.panel._submitNewWindow();

      const edit = h.panel._settingsEdit;
      assert.ok(edit);
      assert.equal(edit.newWindow, null);
      const added = edit.draftConfig.windows.find((win) => win.window_id === "w3");
      assert.ok(added);
      assert.equal(added.name, "Terrasse");
      assert.equal(added.geometry.azimuth_deg, 180);
      assert.equal(added.geometry.tilt_deg, 90);
      assert.equal(added.geometry.width_m, 1.5);
      assert.equal(added.geometry.height_m, 1.2);
      assert.equal(Object.prototype.hasOwnProperty.call(added, "room_id"), false);
      assert.equal(
        Object.prototype.hasOwnProperty.call(added, "schwelle_poa_an"),
        false,
      );
      assert.ok(h.savedDrafts.length > savesBefore);
      assert.ok(
        h.savedDrafts.at(-1).windows.some((win) => win.window_id === "w3"),
      );

      html = h.panel.shadowRoot.innerHTML;
      assert.doesNotMatch(html, /data-new-window-form/);
      assert.match(html, /strukturell/i);
      assert.match(html, /reload_required/);
      assert.match(html, /Übernehmen/);

      await h.panel._applySettingsDraft();
      assert.ok(h.panel._settingsEdit, "structural apply keeps the reload hint visible");
      html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /Strukturelle Änderung übernommen/);
      assert.match(html, /reload_required/);
      assert.match(html, /Integration neu geladen/);
      assert.match(html, /data-reload-integration/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("shows field errors and does not call the backend when fast validation fails", async () => {
    const h = await createHarness();
    try {
      await h.panel._openSettingsEditor();
      await h.panel._openNewWindowForm();
      await fillValidNewWindow(h.panel, {
        windowId: "w1",
        width: "0.2",
        azimuth: "400",
      });
      const savesBefore = h.savedDrafts.length;
      await h.panel._submitNewWindow();

      const edit = h.panel._settingsEdit;
      assert.ok(edit?.newWindow, "form stays open on validation errors");
      assert.match(edit.newWindow.errors.windowId, /bereits vergeben/);
      assert.match(edit.newWindow.errors.width, /Rahmenbreite/);
      assert.match(edit.newWindow.errors.azimuth, /360/);
      assert.equal(h.savedDrafts.length, savesBefore);

      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-new-window-form/);
      assert.match(html, /data-new-window-error="windowId"/);
      assert.match(html, /data-new-window-field="width"[^>]*value="0.2"/);
      assert.equal(edit.draftConfig.windows.length, 2);
    } finally {
      cleanup(h.panel);
    }
  });

  test("keeps the form open with typed values when backend save_draft rejects the payload", async () => {
    const h = await createHarness({
      saveDraft: (payload) => {
        if ((payload.windows ?? []).some((win) => win.window_id === "w3")) {
          return {
            saved: false,
            error: "invalid_config",
            message: "windows[2].geometry.width_m: must exceed 2 * frame_width_m",
          };
        }
        return { saved: true, revision: 7 };
      },
    });
    try {
      await h.panel._openSettingsEditor();
      await h.panel._openNewWindowForm();
      await fillValidNewWindow(h.panel);
      await h.panel._submitNewWindow();

      const edit = h.panel._settingsEdit;
      assert.ok(edit?.newWindow, "form stays open after backend error");
      assert.match(edit.newWindow.error, /width_m/);
      assert.equal(edit.draftConfig.windows.length, 2);
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-new-window-form/);
      assert.match(html, /windows\[2\]\.geometry\.width_m/);
      assert.match(html, /data-new-window-field="windowId"[^>]*value="w3"/);
      assert.match(html, /data-new-window-field="name"[^>]*value="Terrasse"/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("ignores a second submit while the first save is in flight", async () => {
    const gate = deferred();
    let newWindowSaves = 0;
    const h = await createHarness({
      saveDraft: (payload) => {
        if ((payload.windows ?? []).some((win) => win.window_id === "w3")) {
          newWindowSaves += 1;
          return gate.promise;
        }
        return { saved: true, revision: 7 };
      },
    });
    try {
      await h.panel._openSettingsEditor();
      await h.panel._openNewWindowForm();
      await fillValidNewWindow(h.panel);
      const first = h.panel._submitNewWindow();
      const second = h.panel._submitNewWindow();
      await new Promise((resolve) => setTimeout(resolve, 0));
      assert.equal(newWindowSaves, 1, "double click sends only one save_draft");
      gate.resolve({ saved: true, revision: 7 });
      await Promise.all([first, second]);
      assert.equal(h.panel._settingsEdit.newWindow, null);
    } finally {
      cleanup(h.panel);
    }
  });

  test("clears a rendered backend error when the field is edited", async () => {
    const h = await createHarness({
      saveDraft: (payload) =>
        (payload.windows ?? []).some((win) => win.window_id === "w3")
          ? {
              saved: false,
              error: "invalid_config",
              message: "windows[2].geometry.width_m: too small",
            }
          : { saved: true, revision: 7 },
    });
    try {
      await h.panel._openSettingsEditor();
      await h.panel._openNewWindowForm();
      await fillValidNewWindow(h.panel);
      await h.panel._submitNewWindow();
      assert.match(h.panel.shadowRoot.innerHTML, /windows\[2\]\.geometry\.width_m/);

      h.panel._onNewWindowField("width", "1.6");
      const html = h.panel.shadowRoot.innerHTML;
      assert.doesNotMatch(html, /windows\[2\]\.geometry\.width_m/);
      assert.match(html, /data-new-window-field="width"[^>]*value="1.6"/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("reopening the create form keeps typed values", async () => {
    const h = await createHarness();
    try {
      await h.panel._openSettingsEditor();
      await h.panel._openNewWindowForm();
      await fillValidNewWindow(h.panel, { name: "Zwischenstand" });
      await h.panel._openNewWindowForm();
      assert.equal(h.panel._settingsEdit.newWindow.name, "Zwischenstand");
      assert.match(
        h.panel.shadowRoot.innerHTML,
        /data-new-window-field="name"[^>]*value="Zwischenstand"/,
      );
    } finally {
      cleanup(h.panel);
    }
  });

  test("reschedules the pending settings save when the new-window save fails", async () => {
    const h = await createHarness({
      saveDraft: (payload) =>
        (payload.windows ?? []).some((win) => win.window_id === "w3")
          ? { saved: false, error: "invalid_config", message: "bad window" }
          : { saved: true, revision: 7 },
    });
    try {
      await h.panel._openSettingsEditor();
      h.panel._scheduleSettingsRefresh();
      assert.notEqual(h.panel._settingsDebounceTimer, null);
      await h.panel._openNewWindowForm();
      await fillValidNewWindow(h.panel);
      await h.panel._submitNewWindow();
      assert.notEqual(
        h.panel._settingsDebounceTimer,
        null,
        "cancelled debounce is rescheduled after the failed submit",
      );
      await new Promise((resolve) => setTimeout(resolve, 450));
      const lastSaved = h.savedDrafts.at(-1);
      assert.ok(lastSaved);
      assert.equal(
        lastSaved.windows.some((win) => win.window_id === "w3"),
        false,
        "the rescheduled save persists the pre-submit draft",
      );
    } finally {
      cleanup(h.panel);
    }
  });

  test("escapes room names, room ids, form values and backend errors", async () => {
    const config = baseConfig();
    config.rooms[0].name = '<img src=x onerror="alert(1)">';
    config.rooms.push({
      id: '<img src=x onerror="alert(2)">',
      name: "Böser Raum",
      indoor_entity_id: null,
      overrides: {},
    });
    const h = await createHarness({
      config,
      saveDraft: (payload) =>
        (payload.windows ?? []).some((win) => win.window_id === "w3")
          ? {
              saved: false,
              error: "invalid_config",
              message: '<img src=x onerror="alert(3)">',
            }
          : { saved: true, revision: 7 },
    });
    try {
      await h.panel._openEditor("w1");
      let html = h.panel.shadowRoot.innerHTML;
      assert.ok(!html.includes('<img src=x onerror='));
      assert.ok(
        html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"),
      );

      await h.panel._openNewWindowForm();
      await fillValidNewWindow(h.panel, {
        name: '<script>alert("x")</script>',
        width: "0",
      });
      await h.panel._submitNewWindow();
      html = h.panel.shadowRoot.innerHTML;
      assert.ok(!html.includes('<script>alert("x")</script>'));
      assert.ok(html.includes("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;"));
      assert.ok(!html.includes('<img src=x onerror='));
      assert.ok(
        html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"),
      );
      // Room ids render as option values/labels and must be escaped too.
      assert.ok(
        html.includes("&lt;img src=x onerror=&quot;alert(2)&quot;&gt;"),
      );

      h.panel._onNewWindowField("width", "1.5");
      await h.panel._submitNewWindow();
      html = h.panel.shadowRoot.innerHTML;
      // The backend error banner is escaped like any other injected text.
      assert.ok(!html.includes('<img src=x onerror="alert(3)">'));
      assert.ok(
        html.includes("&lt;img src=x onerror=&quot;alert(3)&quot;&gt;"),
      );
    } finally {
      cleanup(h.panel);
    }
  });
});


describe("panel remove window flow", () => {
  test("requires confirmation, saves through save_draft and shows structural reload notice after apply", async () => {
    const config = baseConfig();
    config.indoor_entity_ids = { w2: "sensor.indoor_w2", w1: "sensor.indoor_w1" };
    const h = await createHarness({
      config,
      applyDraft: (msg) => {
        const structural = (msg.draft?.windows ?? []).length !== 2;
        return { applied: true, revision: 8, reload_required: structural };
      },
    });
    try {
      await h.panel._openEditor("w2");
      let html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /Fenster entfernen/);
      assert.match(html, /data-remove-window/);
      assert.doesNotMatch(html, /data-remove-window-confirm/);
      const savesBefore = h.savedDrafts.length;

      // Confirming without the inline confirmation step must not save.
      await h.panel._confirmRemoveWindow();
      assert.equal(h.savedDrafts.length, savesBefore);
      assert.equal(
        h.panel._editing.draftConfig.windows.some((win) => win.window_id === "w2"),
        true,
      );

      h.panel._onClick(clickTarget("data-remove-window", ""));
      assert.equal(h.panel._editing.removeConfirm, true);
      html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-remove-window-confirm/);
      assert.match(html, /data-remove-window-cancel/);
      assert.equal(h.savedDrafts.length, savesBefore);

      h.panel._onClick(clickTarget("data-remove-window-cancel", ""));
      assert.equal(h.panel._editing.removeConfirm, false);
      html = h.panel.shadowRoot.innerHTML;
      assert.doesNotMatch(html, /data-remove-window-confirm/);

      h.panel._onClick(clickTarget("data-remove-window", ""));
      await h.panel._confirmRemoveWindow();
      const edit = h.panel._editing;
      assert.equal(edit.windowId, "w1");
      assert.equal(edit.removeConfirm, false);
      assert.deepEqual(
        edit.draftConfig.windows.map((win) => win.window_id),
        ["w1"],
      );
      assert.equal(
        Object.prototype.hasOwnProperty.call(edit.draftConfig.indoor_entity_ids, "w2"),
        false,
      );
      assert.equal(edit.draftConfig.indoor_entity_ids.w1, "sensor.indoor_w1");
      const saved = h.savedDrafts.at(-1);
      assert.deepEqual(
        saved.windows.map((win) => win.window_id),
        ["w1"],
      );
      assert.equal(
        Object.prototype.hasOwnProperty.call(saved.indoor_entity_ids, "w2"),
        false,
      );
      assert.match(edit.notice, /strukturell/i);
      assert.match(edit.notice, /reload_required/);

      await h.panel._applyDraft();
      assert.ok(h.panel._editing, "structural apply keeps the reload hint visible");
      html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /Strukturelle Änderung übernommen/);
      assert.match(html, /data-reload-integration/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("ignores a second confirm while the remove save is in flight", async () => {
    let heldResolve = null;
    let holdNextSave = false;
    const h = await createHarness({
      saveDraft: (payload, ctx) => {
        if (!holdNextSave) {
          return ctx.acceptDraft(payload);
        }
        holdNextSave = false;
        return new Promise((resolve) => {
          heldResolve = () => resolve(ctx.acceptDraft(payload));
        });
      },
    });
    try {
      await h.panel._openEditor("w2");
      h.panel._onClick(clickTarget("data-remove-window", ""));
      const savesBefore = h.savedDrafts.length;
      holdNextSave = true;
      const first = h.panel._confirmRemoveWindow();
      for (let i = 0; i < 50 && heldResolve === null; i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 5));
      }
      assert.ok(heldResolve, "first remove save reached the transport");
      await h.panel._confirmRemoveWindow();
      assert.equal(h.savedDrafts.length, savesBefore + 1, "double click saves only once");
      heldResolve();
      await first;
      assert.equal(h.panel._editing.removeInFlight, false);
    } finally {
      cleanup(h.panel);
    }
  });

  test("warns for the last window and surfaces backend save errors", async () => {
    const config = baseConfig();
    config.windows = [config.windows[0]];
    config.indoor_entity_ids = { w1: "sensor.indoor_w1" };
    const h = await createHarness({
      config,
      saveDraft: () => ({
        saved: false,
        error: "invalid_config",
        message: "indoor_entity_ids: unknown window_id 'w1' (no such window in windows)",
      }),
    });
    try {
      await h.panel._openEditor("w1");
      h.panel._onClick(clickTarget("data-remove-window", ""));
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-remove-window-confirm/);
      assert.match(html, /letzte Fenster|Fensterliste ist leer/i);
      assert.match(html, /Indoor/i);
      await h.panel._confirmRemoveWindow();
      const edit = h.panel._editing;
      assert.match(edit.error, /unknown window_id/);
      assert.equal(edit.draftConfig.windows.length, 1);
      assert.match(h.panel.shadowRoot.innerHTML, /unknown window_id/);
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel room delete and reorder", () => {
  test("deletes a room only after inline confirmation and keeps its windows roomless", async () => {
    const h = await createHarness();
    try {
      await h.panel._openSettingsEditor();
      let html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-delete-room="wohnzimmer"/);
      assert.match(html, /data-move-room-up="wohnzimmer"/);
      assert.match(html, /data-move-room-down="kueche"/);
      const savesBefore = h.savedDrafts.length;

      // Confirming without requesting the inline confirmation is a no-op.
      await h.panel._confirmDeleteRoom("wohnzimmer");
      assert.equal(h.savedDrafts.length, savesBefore);
      assert.equal(
        h.panel._settingsEdit.draftConfig.rooms.some((room) => room.id === "wohnzimmer"),
        true,
      );

      h.panel._onClick(clickTarget("data-delete-room", "wohnzimmer"));
      html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-confirm-delete-room="wohnzimmer"/);
      assert.match(html, /data-cancel-delete-room/);
      assert.match(html, /bleiben mit ihren Daten erhalten/);
      assert.match(html, /ohne Raum/);
      assert.equal(h.savedDrafts.length, savesBefore);

      h.panel._onClick(clickTarget("data-cancel-delete-room", ""));
      assert.equal(h.panel._settingsEdit.roomDeleteConfirmId, null);

      h.panel._onClick(clickTarget("data-delete-room", "wohnzimmer"));
      await h.panel._confirmDeleteRoom("wohnzimmer");
      const edit = h.panel._settingsEdit;
      assert.equal(edit.roomDeleteConfirmId, null);
      assert.deepEqual(
        edit.draftConfig.rooms.map((room) => room.id),
        ["kueche"],
      );
      assert.equal(edit.draftConfig.windows.length, 2);
      const w1 = edit.draftConfig.windows.find((win) => win.window_id === "w1");
      assert.ok(w1);
      assert.equal(w1.name, "Wohnzimmer Süd");
      assert.deepEqual(w1.geometry, baseConfig().windows[0].geometry);
      assert.equal(Object.prototype.hasOwnProperty.call(w1, "room_id"), false);
      const saved = h.savedDrafts.at(-1);
      assert.deepEqual(saved.rooms.map((room) => room.id), ["kueche"]);
      assert.equal(saved.windows.length, 2);
      assert.equal(
        Object.prototype.hasOwnProperty.call(
          saved.windows.find((win) => win.window_id === "w1"),
          "room_id",
        ),
        false,
      );
      assert.match(edit.notice, /gelöscht|ohne Raumzuordnung/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("reorders rooms in rendered output and saved draft order", async () => {
    const h = await createHarness();
    try {
      await h.panel._openSettingsEditor();
      await h.panel._moveRoom("kueche", -1);
      const edit = h.panel._settingsEdit;
      assert.deepEqual(
        edit.draftConfig.rooms.map((room) => room.id),
        ["kueche", "wohnzimmer"],
      );
      assert.deepEqual(
        h.savedDrafts.at(-1).rooms.map((room) => room.id),
        ["kueche", "wohnzimmer"],
      );
      const html = h.panel.shadowRoot.innerHTML;
      const kuecheIndex = html.indexOf('data-edit-room="kueche"');
      const wohnzimmerIndex = html.indexOf('data-edit-room="wohnzimmer"');
      assert.ok(kuecheIndex >= 0 && wohnzimmerIndex >= 0);
      assert.ok(kuecheIndex < wohnzimmerIndex);

      const savesBefore = h.savedDrafts.length;
      await h.panel._moveRoom("kueche", -1);
      assert.equal(h.savedDrafts.length, savesBefore);
      assert.deepEqual(
        edit.draftConfig.rooms.map((room) => room.id),
        ["kueche", "wohnzimmer"],
      );
    } finally {
      cleanup(h.panel);
    }
  });
});

describe("panel first-import room derivation", () => {
  function freshConfig() {
    const config = baseConfig();
    config.windows = [];
    config.rooms = [];
    config.indoor_entity_ids = {};
    return config;
  }

  function importFixture() {
    const geometry = (width) => ({
      azimuth_deg: 180,
      tilt_deg: 90,
      width_m: width,
      height_m: 1.4,
      frame_width_m: 0.125,
    });
    return {
      windows: [
        { window_id: "eg_wz_sued", name: "EG WZ - Süd1", geometry: geometry(1.8) },
        { window_id: "eg_wz_nord", name: "EG WZ - Nord", geometry: geometry(1.4) },
        { window_id: "kueche_ost", name: "Küche - Ost", geometry: geometry(1.0) },
        { window_id: "terrasse", name: "Terrasse", geometry: geometry(2.0) },
      ],
      indoor_entity_ids: {},
    };
  }

  test("derives rooms by default and saves them with the imported draft without applying", async () => {
    const h = await createHarness({
      config: freshConfig(),
      state: { windows: {}, last_result: null },
    });
    try {
      let html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-import-first-text/);
      assert.match(html, /data-import-derive-rooms/);
      assert.match(html, /data-import-derive-rooms[^>]*checked/);
      h.panel._ensureFirstImport().importText = JSON.stringify(importFixture());
      await h.panel._applyFirstImport();

      const saved = h.savedDrafts.at(-1);
      assert.ok(saved);
      assert.deepEqual(
        saved.rooms.map((room) => [room.id, room.name]),
        [
          ["eg_wz", "EG WZ"],
          ["kuche", "Küche"],
        ],
      );
      const byId = Object.fromEntries(saved.windows.map((win) => [win.window_id, win]));
      assert.equal(byId.eg_wz_sued.room_id, "eg_wz");
      assert.equal(byId.eg_wz_nord.room_id, "eg_wz");
      assert.equal(byId.kueche_ost.room_id, "kuche");
      assert.equal(Object.prototype.hasOwnProperty.call(byId.terrasse, "room_id"), false);
      assert.equal(
        h.calls.some((call) => call.type === "solar_window_system/apply_draft"),
        false,
      );
      html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /kein automatisches Übernehmen/i);
      // The save response carries the layered meta; remembering it keeps the
      // origin badges from falling back to a banner until the next preview.
      assert.ok(
        h.panel._configData.draftMeta?.origins,
        "draft meta comes from the save response, not only from a later preview",
      );
    } finally {
      cleanup(h.panel);
    }
  });

  test("checkbox off keeps windows roomless and existing rooms unchanged", async () => {
    const config = freshConfig();
    config.rooms = [
      { id: "bestand", name: "Bestandsraum", indoor_entity_id: null, overrides: {} },
    ];
    const h = await createHarness({
      config,
      state: { windows: {}, last_result: null },
    });
    try {
      h.panel._ensureFirstImport().importText = JSON.stringify(importFixture());
      h.panel._onChange({
        target: {
          closest: (selector) =>
            selector === "[data-import-derive-rooms]" ? { checked: false } : null,
        },
      });
      assert.equal(h.panel._firstImport.deriveRooms, false);
      await h.panel._applyFirstImport();
      const saved = h.savedDrafts.at(-1);
      assert.deepEqual(saved.rooms, [
        { id: "bestand", name: "Bestandsraum", indoor_entity_id: null, overrides: {} },
      ]);
      for (const win of saved.windows) {
        assert.equal(Object.prototype.hasOwnProperty.call(win, "room_id"), false);
      }
    } finally {
      cleanup(h.panel);
    }
  });
});


describe("panel signal entity bindings", () => {
  const SIGNAL_KEYS = [
    "ghi",
    "dhi",
    "temp_outdoor",
    "wind_kmh",
    "gust_kmh",
    "forecast_1h",
    "forecast_2h",
    "daily_high",
    "daily_high_peak_at",
    "weather_warning",
    "maintenance",
  ];

  function configWithBindings(entityIds) {
    const config = baseConfig();
    config.entity_ids = structuredClone(entityIds);
    return config;
  }

  test("renders every signal binding with ok and missing status chips from fake hass states", async () => {
    const h = await createHarness({
      config: configWithBindings({
        ghi: "sensor.ghi",
        temp_outdoor: "sensor.temp_outdoor",
        wind_kmh: "sensor.gone",
        forecast_2h: ["sensor.forecast", "in_2h"],
      }),
    });
    try {
      h.panel._hass.states = {
        "sensor.ghi": {
          state: "420",
          attributes: { unit_of_measurement: "W/m²" },
          last_reported: new Date(Date.now() - 120000).toISOString(),
        },
        "sensor.temp_outdoor": {
          state: "18.5",
          attributes: { unit_of_measurement: "°C" },
          last_updated: new Date(Date.now() - 30000).toISOString(),
        },
        "sensor.forecast": {
          state: "21.0",
          attributes: { unit_of_measurement: "°C", in_2h: 20.4 },
          last_updated: new Date(Date.now() - 60000).toISOString(),
        },
      };
      h.panel._render();
      const html = h.panel.shadowRoot.innerHTML;
      assert.ok(html.includes("Signal-Entitäten"));
      for (const key of SIGNAL_KEYS) {
        assert.ok(html.includes(`data-binding-entity="${key}"`), `missing binding row ${key}`);
      }
      assert.match(html, /data-binding-entity="ghi"[^>]*value="sensor\.ghi"/);
      assert.match(html, /ok · 420 W\/m²/);
      assert.match(html, /ok · 18\.5 °C/);
      assert.match(html, /ok · 20\.4 °C/);
      assert.match(html, /data-binding-status="wind_kmh">fehlt/);
      assert.match(html, /data-binding-status="dhi">fehlt/);
      assert.match(html, /Optional: ohne Bindung wird das Signal nicht verwendet/);
      assert.match(html, /data-binding-attribute="forecast_2h"[^>]*value="in_2h"/);
      assert.doesNotMatch(html, /data-binding-attribute="ghi"/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("reports unknown status when hass.states is unavailable", async () => {
    const h = await createHarness({ config: configWithBindings({ ghi: "sensor.ghi" }) });
    try {
      delete h.panel._hass.states;
      h.panel._render();
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /unbekannt/);
      assert.doesNotMatch(html, /ok ·/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("editing a binding saves it through the settings draft flow", async () => {
    const h = await createHarness({ config: configWithBindings({ ghi: "sensor.ghi" }) });
    try {
      await h.panel._onBindingEntityInput("temp_outdoor", "sensor.temp_new");
      const flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, true);
      const saved = h.savedDrafts.at(-1);
      assert.equal(saved.entity_ids.temp_outdoor, "sensor.temp_new");
      assert.equal(saved.entity_ids.ghi, "sensor.ghi");
      assert.equal(h.panel._settingsEdit.error, null);

      await h.panel._onBindingEntityInput("forecast_2h", "sensor.forecast");
      await h.panel._onBindingAttributeInput("forecast_2h", "in_2h");
      assert.equal(await h.panel._flushSettingsEditor(), true);
      const savedAttr = h.savedDrafts.at(-1);
      assert.deepEqual(savedAttr.entity_ids.forecast_2h, ["sensor.forecast", "in_2h"]);
    } finally {
      cleanup(h.panel);
    }
  });

  test("clearing a binding removes the key from the saved draft and hints UNKNOWN", async () => {
    const h = await createHarness({
      config: configWithBindings({
        ghi: "sensor.ghi",
        temp_outdoor: "sensor.temp_outdoor",
      }),
    });
    try {
      await h.panel._onBindingEntityInput("temp_outdoor", "");
      const flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, true);
      const saved = h.savedDrafts.at(-1);
      assert.equal(
        Object.prototype.hasOwnProperty.call(saved.entity_ids, "temp_outdoor"),
        false,
      );
      assert.equal(saved.entity_ids.ghi, "sensor.ghi");
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-binding-entity="temp_outdoor"[^>]*value=""/);
      assert.match(html, /data-binding-status="temp_outdoor">unbekannt/);
      assert.match(html, /Keine Bindung: Signal fehlt, betroffene Modi bleiben UNKNOWN\./);
    } finally {
      cleanup(h.panel);
    }
  });

  test("backend validation error keeps the typed binding and shows the message", async () => {
    const h = await createHarness({
      config: configWithBindings({ ghi: "sensor.ghi" }),
      saveDraft: (payload, ctx) => {
        if (payload.entity_ids?.temp_outdoor === "sensor.bad") {
          return {
            saved: false,
            error: "invalid_config",
            message: "entity_ids.temp_outdoor: entity not allowed (sensor.bad)",
          };
        }
        return ctx.acceptDraft(payload);
      },
    });
    try {
      await h.panel._onBindingEntityInput("temp_outdoor", "sensor.bad");
      const flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, false);
      assert.equal(
        h.panel._settingsEdit.draftConfig.entity_ids.temp_outdoor,
        "sensor.bad",
      );
      assert.match(h.panel._settingsEdit.error, /entity_ids\.temp_outdoor/);
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /entity_ids\.temp_outdoor/);
      assert.match(html, /data-binding-entity="temp_outdoor"[^>]*value="sensor\.bad"/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("per-character input events keep typed text and change commits the complete ID", async () => {
    const h = await createHarness({ config: configWithBindings({}) });
    const inputTarget = (key, value) => ({
      target: {
        closest: (selector) =>
          selector === "input[data-binding-entity]"
            ? fakeInput("data-binding-entity", key, value)
            : null,
      },
    });
    try {
      const htmlBefore = h.panel.shadowRoot.innerHTML;
      const typed = "sensor.temp_new";
      for (let index = 1; index <= typed.length; index += 1) {
        h.panel._onInput(inputTarget("temp_outdoor", typed.slice(0, index)));
      }
      assert.equal(h.panel.shadowRoot.innerHTML, htmlBefore, "typing must not re-render");
      assert.equal(h.panel._settingsDebounceTimer, null, "typing must not schedule a save");
      assert.equal(h.savedDrafts.length, 0);
      assert.equal(
        Object.prototype.hasOwnProperty.call(
          h.panel._settingsEdit.draftConfig.entity_ids,
          "temp_outdoor",
        ),
        false,
      );
      assert.equal(
        h.panel._bindingPendingValue(h.panel._settingsEdit, "entity", "temp_outdoor"),
        typed,
      );
      // Even an incidental render keeps the typed text in the input.
      h.panel._render();
      assert.match(
        h.panel.shadowRoot.innerHTML,
        /data-binding-entity="temp_outdoor"[^>]*value="sensor\.temp_new"/,
      );

      h.panel._onChange(inputTarget("temp_outdoor", typed));
      for (
        let i = 0;
        i < 50 &&
        h.panel._settingsEdit.draftConfig.entity_ids.temp_outdoor !== typed;
        i += 1
      ) {
        await new Promise((resolve) => setTimeout(resolve, 2));
      }
      assert.equal(h.panel._settingsEdit.error, null);
      assert.equal(h.panel._settingsEdit.draftConfig.entity_ids.temp_outdoor, typed);
      const flushed = await h.panel._flushSettingsEditor();
      assert.equal(flushed, true);
      assert.equal(h.savedDrafts.at(-1).entity_ids.temp_outdoor, typed);
    } finally {
      cleanup(h.panel);
    }
  });

  test("invalid complete entity value shows error and keeps typed text", async () => {
    const h = await createHarness({ config: configWithBindings({ ghi: "sensor.ghi" }) });
    try {
      h.panel._onChange(
        changeTargetFor(
          "input[data-binding-entity]",
          "data-binding-entity",
          "ghi",
          "sensor.",
        ),
      );
      for (let i = 0; i < 50 && !h.panel._settingsEdit?.error; i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 2));
      }
      const edit = h.panel._settingsEdit;
      assert.match(edit.error, /Ungültige Entity-ID/);
      assert.equal(edit.draftConfig.entity_ids.ghi, "sensor.ghi");
      assert.equal(h.panel._settingsDebounceTimer, null);
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-binding-entity="ghi"[^>]*value="sensor\."/);
      assert.match(html, /Ungültige Entity-ID/);
      const fakeActive = {
        matches: (selector) => selector === "input[data-binding-entity]",
        getAttribute: (name) => (name === "data-binding-entity" ? "ghi" : null),
      };
      assert.equal(
        h.panel._focusSelectorFor(fakeActive),
        'input[data-binding-entity="ghi"]',
      );
    } finally {
      cleanup(h.panel);
    }
  });

  test("attribute input commits only on change and keeps text on error", async () => {
    const h = await createHarness({
      config: configWithBindings({
        forecast_2h: ["sensor.forecast", "in_2h"],
      }),
      saveDraft: (payload, ctx) => {
        if (payload.entity_ids?.forecast_2h?.[1] === "bad_attr") {
          return {
            saved: false,
            error: "invalid_config",
            message: "entity_ids.forecast_2h: attribute rejected",
          };
        }
        return ctx.acceptDraft(payload);
      },
    });
    const attrTarget = (value) => ({
      target: {
        closest: (selector) =>
          selector === "input[data-binding-attribute]"
            ? fakeInput("data-binding-attribute", "forecast_2h", value)
            : null,
      },
    });
    try {
      const htmlBefore = h.panel.shadowRoot.innerHTML;
      const typed = "in_2h_new";
      for (let index = 1; index <= typed.length; index += 1) {
        h.panel._onInput(attrTarget(typed.slice(0, index)));
      }
      assert.equal(h.panel.shadowRoot.innerHTML, htmlBefore);
      assert.equal(h.panel._settingsDebounceTimer, null);
      assert.equal(h.savedDrafts.length, 0);
      assert.deepEqual(h.panel._settingsEdit.draftConfig.entity_ids.forecast_2h, [
        "sensor.forecast",
        "in_2h",
      ]);

      h.panel._onChange(attrTarget(typed));
      for (
        let i = 0;
        i < 50 &&
        h.panel._settingsEdit.draftConfig.entity_ids.forecast_2h?.[1] !== typed;
        i += 1
      ) {
        await new Promise((resolve) => setTimeout(resolve, 2));
      }
      assert.deepEqual(h.panel._settingsEdit.draftConfig.entity_ids.forecast_2h, [
        "sensor.forecast",
        typed,
      ]);
      assert.equal(await h.panel._flushSettingsEditor(), true);
      assert.deepEqual(h.savedDrafts.at(-1).entity_ids.forecast_2h, [
        "sensor.forecast",
        typed,
      ]);

      h.panel._onChange(attrTarget("bad_attr"));
      for (
        let i = 0;
        i < 50 &&
        h.panel._settingsEdit.draftConfig.entity_ids.forecast_2h?.[1] !== "bad_attr";
        i += 1
      ) {
        await new Promise((resolve) => setTimeout(resolve, 2));
      }
      assert.equal(await h.panel._flushSettingsEditor(), false);
      assert.match(h.panel._settingsEdit.error, /attribute rejected/);
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-binding-attribute="forecast_2h"[^>]*value="bad_attr"/);
      assert.match(html, /attribute rejected/);
    } finally {
      cleanup(h.panel);
    }
  });
});



describe("panel thermal calibration", () => {
  async function waitFor(predicate, label = "condition") {
    for (let i = 0; i < 120 && !predicate(); i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    assert.ok(predicate(), "timed out waiting for " + label);
  }

  test("window editor shows the thermal calibration button and O4 note", async () => {
    const h = await createHarness();
    try {
      await h.panel._openEditor("w1");
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-calibrate-thermal/);
      assert.match(html, /Thermik kalibrieren/);
      assert.match(html, /data-thermal-o4-note/);
      assert.match(html, /kein Regeleingang/);
      assert.match(html, /O4/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("button disables while running, sends the command, renders result and refreshes stored config", async () => {
    const d = deferred();
    let h;
    h = await createHarness({
      calibrateThermal: (msg) => {
        return d.promise;
      },
    });
    try {
      await h.panel._openEditor("w1");
      h.panel._onClick(clickTarget("data-calibrate-thermal", ""));

      let html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-calibrate-thermal[^>]*disabled/);
      assert.match(html, /Kalibriert/);
      assert.match(html, /thermal-spinner/);
      assert.equal(h.panel._editing.thermal.running, true);

      await waitFor(
        () => h.calls.some((call) => call.type === "solar_window_system/calibrate_thermal"),
        "calibrate command",
      );
      const call = h.calls.find((c) => c.type === "solar_window_system/calibrate_thermal");
      assert.equal(call.entry_id, "mock_entry");
      assert.equal(call.window_id, "w1");
      assert.equal(call.days, 14);

      // Simulate the backend persisting the calibration into the active config
      // before the panel refreshes get_config.
      h.config.thermal = {
        ...(h.config.thermal ?? {}),
        wohnzimmer: {
          h_w_per_k: 82,
          c_kwh_per_k: 3.8,
          rmse_c: 0.42,
          valid: true,
          n_samples: 96,
        },
      };
      d.resolve({
        entry_id: "mock_entry",
        window_id: "w1",
        room_key: "w1",
        h_w_per_k: 82,
        c_kwh_per_k: 3.8,
        rmse_c: 0.42,
        valid: true,
        n_samples: 96,
        stored: true,
        revision: 8,
        feeds_rules: false,
        note: "O4: Die Kalibrierung ist kein Regeleingang und wird von keiner Regel gelesen.",
      });

      await waitFor(
        () => /data-thermal-result/.test(h.panel.shadowRoot.innerHTML),
        "thermal result",
      );
      html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-thermal-result/);
      assert.match(html, /H 82 W\/K/);
      assert.match(html, /C 3.8 kWh\/K/);
      assert.match(html, /RMSE 0.42 °C/);
      assert.match(html, /n=96/);
      assert.match(html, /kein Regeleingang/);
      assert.match(html, /data-thermal-stored/);
      assert.match(html, /Gespeicherte Kalibrierung \(wohnzimmer\)/);
      assert.match(html, /H 82 W\/K/);
      assert.match(html, /n=96/);
      assert.equal(h.panel._editing.thermal.running, false);
      assert.ok(
        h.calls.filter((c) => c.type === "solar_window_system/get_config").length >= 2,
        "successful calibration refreshes get_config",
      );
      const buttonTag = html.match(/<button[^>]*data-calibrate-thermal[^>]*>/)?.[0] ?? "";
      assert.doesNotMatch(buttonTag, /disabled/);
    } finally {
      cleanup(h.panel);
    }
  });

  test("renders backend error result and keeps the O4 note", async () => {
    const h = await createHarness({
      calibrateThermal: () =>
        Promise.resolve({
          error: "no_indoor",
          message: "Keine Innentemperatur gebunden.",
          feeds_rules: false,
        }),
    });
    try {
      await h.panel._openEditor("w1");
      await h.panel._calibrateThermal();
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-thermal-error/);
      assert.match(html, /no_indoor/);
      assert.match(html, /Keine Innentemperatur gebunden/);
      assert.match(html, /kein Regeleingang/);
      assert.equal(h.panel._editing.thermal.running, false);
    } finally {
      cleanup(h.panel);
    }
  });

  test("renders invalid calibration as not stored while keeping existing calibration", async () => {
    const config = baseConfig();
    config.thermal = {
      wohnzimmer: {
        h_w_per_k: 70,
        c_kwh_per_k: 4,
        rmse_c: 0.5,
        valid: true,
        n_samples: 40,
      },
    };
    const h = await createHarness({
      config,
      calibrateThermal: () =>
        Promise.resolve({
          entry_id: "mock_entry",
          window_id: "w1",
          room_key: "w1",
          h_w_per_k: 70,
          c_kwh_per_k: 4,
          rmse_c: null,
          valid: false,
          n_samples: 9,
          stored: false,
          revision: 7,
          feeds_rules: false,
          note: "O4: Die Kalibrierung ist kein Regeleingang und wird von keiner Regel gelesen.",
        }),
    });
    try {
      await h.panel._openEditor("w1");
      await h.panel._calibrateThermal();
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-thermal-result/);
      assert.match(html, /nicht gespeichert/);
      assert.match(html, /n=9/);
      assert.match(html, /Gespeicherte Kalibrierung \(wohnzimmer\)/);
      assert.match(html, /H 70 W\/K/);
      assert.match(html, /kein Regeleingang/);
    } finally {
      cleanup(h.panel);
    }
  });
});



describe("panel thermal calibration load metadata", () => {
  test("renders source, reduced resolution and warnings from the calibration result", async () => {
    const h = await createHarness({
      calibrateThermal: () =>
        Promise.resolve({
          entry_id: "mock_entry",
          window_id: "w1",
          room_key: "wohnzimmer",
          h_w_per_k: 84,
          c_kwh_per_k: 3.75,
          rmse_c: 0.41,
          valid: true,
          n_samples: 312,
          stored: true,
          revision: 8,
          source: "statistics",
          truncated: true,
          resolution_limited: true,
          warnings: ["use_statistics", "row_limit_fallback_statistics"],
          feeds_rules: false,
          note: "O4: Die Kalibrierung ist kein Regeleingang und wird von keiner Regel gelesen.",
        }),
    });
    try {
      await h.panel._openEditor("w1");
      await h.panel._calibrateThermal();
      const html = h.panel.shadowRoot.innerHTML;
      assert.match(html, /data-thermal-meta/);
      assert.match(html, /Quelle: statistics/);
      assert.match(html, /reduzierte Auflösung/);
      assert.match(html, /Stundengitter/);
      assert.match(html, /use_statistics/);
      assert.match(html, /row_limit_fallback_statistics/);
      assert.match(html, /kein Regeleingang/);
    } finally {
      cleanup(h.panel);
    }
  });
});

