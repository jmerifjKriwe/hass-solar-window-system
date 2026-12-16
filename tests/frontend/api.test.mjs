import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  CALIBRATE_THERMAL_TYPE,
  createApi,
  GET_STATE_TYPE,
  mergeImportDraft,
  resolveEntryId,
} from "../../custom_components/solar_window_system/frontend/api.js";

describe("createApi.getState", () => {
  test("sends type + entry_id shaped like the HA websocket message", async () => {
    const seen = [];
    const api = createApi((msg) => {
      seen.push(msg);
      return Promise.resolve({ windows: {} });
    });
    const result = await api.getState("entry-42");
    assert.deepEqual(seen, [{ type: "solar_window_system/get_state", entry_id: "entry-42" }]);
    assert.equal(GET_STATE_TYPE, "solar_window_system/get_state");
    assert.deepEqual(result, { windows: {} });
  });

  test("rejects a non-function transport", () => {
    assert.throws(() => createApi(null), TypeError);
    assert.throws(() => createApi("x"), TypeError);
  });

  test("propagates transport errors to the caller of getState", async () => {
    const api = createApi(() => Promise.reject(new Error("boom")));
    await assert.rejects(api.getState("e1"), /boom/);
  });
});

describe("polling", () => {
  // Deterministic interval stub: capture the callback startPolling
  // registers with setInterval and invoke it manually per tick, so
  // no assertion depends on wall-clock timing. The stub is installed
  // only for the duration of each test (restored in finally), and
  // a microtask flush between ticks lets each fetch settle (the
  // poller skips ticks while a fetch is in flight). api.js resolves
  // setInterval/clearInterval from the global at call time, so no
  // production change is needed.
  async function flushMicrotasks() {
    for (let i = 0; i < 20; i += 1) {
      await Promise.resolve();
    }
  }

  function installFakeInterval() {
    const originalSetInterval = globalThis.setInterval;
    const originalClearInterval = globalThis.clearInterval;
    const fake = {
      id: { fakeInterval: true },
      callback: null,
      intervalMs: null,
      clearedWith: null,
      tick() {
        if (this.callback) {
          this.callback();
        }
      },
      restore() {
        globalThis.setInterval = originalSetInterval;
        globalThis.clearInterval = originalClearInterval;
      },
    };
    globalThis.setInterval = (callback, ms) => {
      fake.callback = callback;
      fake.intervalMs = ms;
      return fake.id;
    };
    globalThis.clearInterval = (timer) => {
      fake.clearedWith = timer;
      if (timer === fake.id) {
        fake.callback = null;
      }
    };
    return fake;
  }

  test("fetches immediately, then on interval, and stops cleanly", async () => {
    const timers = installFakeInterval();
    let calls = 0;
    const states = [];
    const api = createApi(() => {
      calls += 1;
      return Promise.resolve({ revision: calls });
    });
    try {
      const stop = api.startPolling("entry-1", (s) => states.push(s), { intervalMs: 10 });
      assert.equal(timers.intervalMs, 10);
      assert.equal(typeof timers.callback, "function");
      await flushMicrotasks();
      assert.equal(calls, 1);
      assert.deepEqual(states, [{ revision: 1 }]);
      timers.tick();
      await flushMicrotasks();
      assert.equal(calls, 2);
      timers.tick();
      await flushMicrotasks();
      assert.equal(calls, 3);
      assert.deepEqual(states, [{ revision: 1 }, { revision: 2 }, { revision: 3 }]);
      stop();
      assert.equal(timers.clearedWith, timers.id);
      assert.equal(timers.callback, null);
      await flushMicrotasks();
      assert.equal(calls, 3);
    } finally {
      api.stopPolling();
      timers.restore();
    }
  });

  test("a response from a stopped poll is ignored", async () => {
    const timers = installFakeInterval();
    let resolveFirst;
    const states = [];
    const api = createApi(
      () =>
        new Promise((resolve) => {
          resolveFirst = resolve;
        }),
    );
    try {
      api.startPolling("entry-1", (s) => states.push(s), { intervalMs: 10 });
      await flushMicrotasks();
      api.stopPolling();
      resolveFirst({ revision: 1 });
      await flushMicrotasks();
      assert.deepEqual(states, []);
    } finally {
      api.stopPolling();
      timers.restore();
    }
  });

  test("an old in-flight response does not clear the restarted poll", async () => {
    const timers = installFakeInterval();
    const resolvers = [];
    const states = [];
    const api = createApi(
      () =>
        new Promise((resolve) => {
          resolvers.push(resolve);
        }),
    );
    try {
      api.startPolling("entry-1", (s) => states.push(s), { intervalMs: 10 });
      await flushMicrotasks();
      api.stopPolling();
      api.startPolling("entry-1", (s) => states.push(s), { intervalMs: 10 });
      await flushMicrotasks();
      // Old fetch resolves first: ignored, and the new poll's in-flight
      // flag must stay set (no second tick while its fetch is pending).
      resolvers[0]({ revision: 1 });
      await flushMicrotasks();
      assert.deepEqual(states, []);
      timers.tick();
      assert.equal(resolvers.length, 2);
      resolvers[1]({ revision: 2 });
      await flushMicrotasks();
      assert.deepEqual(states, [{ revision: 2 }]);
    } finally {
      api.stopPolling();
      timers.restore();
    }
  });

  test("transport errors go to onError and polling continues", async () => {
    const timers = installFakeInterval();
    let calls = 0;
    const errors = [];
    const states = [];
    const api = createApi(() => {
      calls += 1;
      return calls < 3 ? Promise.reject(new Error("down")) : Promise.resolve({ ok: true });
    });
    try {
      const stop = api.startPolling("entry-1", (s) => states.push(s), {
        intervalMs: 10,
        onError: (err) => errors.push(err.message),
      });
      await flushMicrotasks();
      assert.equal(calls, 1);
      assert.deepEqual(errors, ["down"]);
      timers.tick();
      await flushMicrotasks();
      assert.equal(calls, 2);
      assert.deepEqual(errors, ["down", "down"]);
      timers.tick();
      await flushMicrotasks();
      assert.equal(calls, 3);
      assert.deepEqual(errors, ["down", "down"]);
      assert.deepEqual(states, [{ ok: true }]);
      stop();
      assert.equal(timers.clearedWith, timers.id);
    } finally {
      api.stopPolling();
      timers.restore();
    }
  });

  test("stopPolling stops a started poll", async () => {
    const timers = installFakeInterval();
    let calls = 0;
    const api = createApi(() => {
      calls += 1;
      return Promise.resolve({});
    });
    try {
      api.startPolling("entry-1", () => {}, { intervalMs: 10 });
      await flushMicrotasks();
      assert.equal(calls, 1);
      timers.tick();
      await flushMicrotasks();
      assert.equal(calls, 2);
      api.stopPolling();
      assert.equal(timers.clearedWith, timers.id);
      assert.equal(timers.callback, null);
      await flushMicrotasks();
      assert.equal(calls, 2);
    } finally {
      api.stopPolling();
      timers.restore();
    }
  });
});
describe("resolveEntryId", () => {
  test("returns the panel config entry_id", () => {
    assert.equal(resolveEntryId({ entry_id: "entry-1" }), "entry-1");
  });

  test("returns null without a usable config entry_id", () => {
    assert.equal(resolveEntryId(null), null);
    assert.equal(resolveEntryId(undefined), null);
    assert.equal(resolveEntryId({}), null);
    assert.equal(resolveEntryId({ entry_id: "" }), null);
    assert.equal(resolveEntryId({ entry_id: 42 }), null);
    assert.equal(resolveEntryId("entry-1"), null);
  });

  test("ignores mock globals and hass lookalikes (config only)", () => {
    globalThis.__solarWindowMockEntryId = "mock_entry";
    try {
      assert.equal(resolveEntryId({ entry_id: "cfg_entry" }), "cfg_entry");
      assert.equal(resolveEntryId(null), null);
      assert.equal(resolveEntryId({}), null);
    } finally {
      delete globalThis.__solarWindowMockEntryId;
    }
    assert.equal(resolveEntryId({ solarWindowEntryId: "mock_entry" }), null);
  });
});

describe("createApi draft commands", () => {
  async function capture(invoke) {
    const seen = [];
    const api = createApi((msg) => { seen.push(msg); return Promise.resolve({ ok: true }); });
    await invoke(api);
    return seen;
  }
  test("getConfig sends get_config", async () => {
    assert.deepEqual(await capture((a) => a.getConfig("e1")), [
      { type: "solar_window_system/get_config", entry_id: "e1" },
    ]);
  });
  test("saveDraft/discardDraft/previewCurrent send draft payloads", async () => {
    const draft = { windows: [] };
    assert.deepEqual(await capture((a) => a.saveDraft("e1", draft)), [
      { type: "solar_window_system/save_draft", entry_id: "e1", draft },
    ]);
    assert.deepEqual(await capture((a) => a.discardDraft("e1")), [
      { type: "solar_window_system/discard_draft", entry_id: "e1" },
    ]);
    assert.deepEqual(await capture((a) => a.previewCurrent("e1", draft)), [
      { type: "solar_window_system/preview_current", entry_id: "e1", draft },
    ]);
    assert.deepEqual(await capture((a) => a.previewCurrent("e1")), [
      { type: "solar_window_system/preview_current", entry_id: "e1" },
    ]);
  });
  test("applyDraft sends expected_revision and optional draft", async () => {
    const draft = { windows: [] };
    assert.deepEqual(await capture((a) => a.applyDraft("e1", 3, draft)), [
      { type: "solar_window_system/apply_draft", entry_id: "e1", expected_revision: 3, draft },
    ]);
    assert.deepEqual(await capture((a) => a.applyDraft("e1", 3)), [
      { type: "solar_window_system/apply_draft", entry_id: "e1", expected_revision: 3 },
    ]);
  });
  test("getDayChart sends window/day/source/config_source", async () => {
    assert.deepEqual(
      await capture((a) => a.getDayChart("e1", { window_id: "w1", day: "2026-06-01", source: "recorder" })),
      [{ type: "solar_window_system/get_day_chart", entry_id: "e1", window_id: "w1", day: "2026-06-01", source: "recorder" }],
    );
    assert.deepEqual(
      await capture((a) => a.getDayChart("e1", { window_id: "w1", day: "2026-06-01", source: "archive", config_source: "draft" })),
      [{ type: "solar_window_system/get_day_chart", entry_id: "e1", window_id: "w1", day: "2026-06-01", source: "archive", config_source: "draft" }],
    );
  });
  test("reloadIntegration sends reload_integration", async () => {
    assert.deepEqual(await capture((a) => a.reloadIntegration("e1")), [
      { type: "solar_window_system/reload_integration", entry_id: "e1" },
    ]);
  });
  test("runSimulation sends the built request verbatim", async () => {
    const msg = {
      type: "solar_window_system/run_simulation",
      entry_id: "e1",
      job_id: "job-9",
      source: "recorder",
      config_source: "draft",
      start: "2026-06-01T00:00",
      end: "2026-06-02T00:00",
    };
    assert.deepEqual(await capture((a) => a.runSimulation(msg)), [msg]);
  });
  test("cancelSimulation sends cancel_simulation with entry and job ids", async () => {
    assert.deepEqual(await capture((a) => a.cancelSimulation("e1", "job-9")), [
      { type: "solar_window_system/cancel_simulation", entry_id: "e1", job_id: "job-9" },
    ]);
  });
  test("calibrateThermal sends window_id and optional days", async () => {
    assert.equal(CALIBRATE_THERMAL_TYPE, "solar_window_system/calibrate_thermal");
    assert.deepEqual(await capture((a) => a.calibrateThermal("e1", "w1", 14)), [
      {
        type: "solar_window_system/calibrate_thermal",
        entry_id: "e1",
        window_id: "w1",
        days: 14,
      },
    ]);
    assert.deepEqual(await capture((a) => a.calibrateThermal("e1", "w1")), [
      { type: "solar_window_system/calibrate_thermal", entry_id: "e1", window_id: "w1" },
    ]);
  });
});

describe("mergeImportDraft", () => {
  const CURRENT = {
    name: "Solar Window System",
    site: { latitude_deg: 50.29, longitude_deg: 8.87, elevation_m: 123.0, timezone_name: "Europe/Berlin" },
    engine: { preset_factor: 1.0, sensitivity: 1.0 },
    entity_ids: { ghi: "sensor.weather_station_solar_radiation" },
    indoor_entity_ids: { w1: "sensor.indoor_w1" },
    thermal: { w1: { h_w_per_k: 70.0 } },
    windows: [{ window_id: "w1", name: "Alt" }],
    revision: 3,
  };
  const IMPORT_WIN = { window_id: "w2", name: "Neu", legacy_reference: { note: "x" } };

  test("merges windows+indoor from import, injects current name/site/engine/entity_ids/thermal", () => {
    const importJson = JSON.stringify({
      windows: [IMPORT_WIN],
      indoor_entity_ids: { w2: "sensor.indoor_w2" },
      legacy_reference: { w2: { note: "pruefen" } },
      source: { file: "legacy.yaml", window_count: 1 },
      name: "IMPORT NAME",
      site: { latitude_deg: 0 },
      engine: { preset_factor: 9 },
      entity_ids: { ghi: "sensor.evil" },
      thermal: {},
    });
    const before = JSON.stringify(CURRENT);
    const result = mergeImportDraft(CURRENT, importJson);
    assert.equal(result.ok, true);
    const merged = result.config;
    assert.equal(merged.name, CURRENT.name);
    assert.deepEqual(merged.site, CURRENT.site);
    assert.deepEqual(merged.engine, CURRENT.engine);
    assert.deepEqual(merged.entity_ids, CURRENT.entity_ids);
    assert.deepEqual(merged.thermal, CURRENT.thermal);
    assert.equal(merged.windows.length, 1);
    assert.equal(merged.windows[0].window_id, "w2");
    assert.deepEqual(merged.indoor_entity_ids, { w2: "sensor.indoor_w2" });
    assert.equal("legacy_reference" in merged, false);
    assert.equal("source" in merged, false);
    assert.equal("legacy_reference" in merged.windows[0], false);
    assert.equal("revision" in merged, false);
    assert.equal(JSON.stringify(CURRENT), before, "current config not mutated");
  });

  test("accepts an already-parsed object import", () => {
    const result = mergeImportDraft(CURRENT, { windows: [IMPORT_WIN], indoor_entity_ids: {} });
    assert.equal(result.ok, true);
    assert.equal(result.config.windows[0].window_id, "w2");
    assert.deepEqual(result.config.indoor_entity_ids, {});
  });

  test("malformed JSON returns an error result instead of throwing", () => {
    const result = mergeImportDraft(CURRENT, "{nope");
    assert.equal(result.ok, false);
    assert.match(result.error, /JSON|Import|import/i);
  });

  test("import without a windows array returns an error result", () => {
    const result = mergeImportDraft(CURRENT, JSON.stringify({ indoor_entity_ids: {} }));
    assert.equal(result.ok, false);
    assert.match(result.error, /windows/);
    const bad = mergeImportDraft(CURRENT, JSON.stringify({ windows: "nope" }));
    assert.equal(bad.ok, false);
  });
});