import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  createApi,
  GET_STATE_TYPE,
  resolveEntryId,
} from "../../custom_components/solar_window_system/frontend/api.js";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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
  test("fetches immediately, then on interval, and stops cleanly", async () => {
    let calls = 0;
    const states = [];
    const api = createApi(() => {
      calls += 1;
      return Promise.resolve({ revision: calls });
    });
    const stop = api.startPolling("entry-1", (s) => states.push(s), { intervalMs: 10 });
    await sleep(45);
    stop();
    const callsAtStop = calls;
    assert.ok(calls >= 3, `expected >=3 calls, got ${calls}`);
    assert.ok(states.length >= 3);
    await sleep(35);
    assert.equal(calls, callsAtStop);
  });

  test("transport errors go to onError and polling continues", async () => {
    let calls = 0;
    const errors = [];
    const api = createApi(() => {
      calls += 1;
      return calls < 3 ? Promise.reject(new Error("down")) : Promise.resolve({ ok: true });
    });
    const stop = api.startPolling("entry-1", () => {}, {
      intervalMs: 10,
      onError: (err) => errors.push(err.message),
    });
    await sleep(50);
    stop();
    assert.ok(errors.length >= 1);
    assert.ok(calls >= 3);
  });

  test("stopPolling stops a started poll", async () => {
    let calls = 0;
    const api = createApi(() => {
      calls += 1;
      return Promise.resolve({});
    });
    api.startPolling("entry-1", () => {}, { intervalMs: 10 });
    await sleep(25);
    api.stopPolling();
    const atStop = calls;
    await sleep(25);
    assert.equal(calls, atStop);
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
