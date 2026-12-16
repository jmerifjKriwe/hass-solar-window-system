import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  LAYERED_FIELDS,
  buildIndoorLevels,
  buildLayeredFieldRows,
  buildRoomRows,
  resolveIndoorLevelState,
  resolveWindowOriginState,
} from "../../custom_components/solar_window_system/frontend/rooms-view.js";

const DEFAULTS = {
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
};

describe("buildRoomRows", () => {
  test("sorts rooms by name and counts windows and overrides", () => {
    const config = {
      rooms: [
        { id: "kueche", name: "Küche", indoor_entity_id: null, overrides: { temp_innen_a: 23 } },
        {
          id: "wohnzimmer",
          name: "Wohnzimmer",
          indoor_entity_id: "sensor.wohnzimmer_temp",
          overrides: { schwelle_poa_an: 320, temp_innen_b: 25 },
        },
      ],
      windows: [
        { window_id: "w1", room_id: "wohnzimmer" },
        { window_id: "w2", room_id: "kueche" },
        { window_id: "w3", room_id: "wohnzimmer" },
        { window_id: "w4" },
        { window_id: "w5", room_id: "gibtsnicht" },
      ],
    };
    const result = buildRoomRows(config);
    assert.deepEqual(result.rooms, [
      {
        id: "kueche",
        name: "Küche",
        indoorEntityId: null,
        windowCount: 1,
        overrideCount: 1,
      },
      {
        id: "wohnzimmer",
        name: "Wohnzimmer",
        indoorEntityId: "sensor.wohnzimmer_temp",
        windowCount: 2,
        overrideCount: 2,
      },
    ]);
    // w4 without room and w5 referencing an unknown room count as unassigned.
    assert.equal(result.unassignedWindowCount, 2);
  });

  test("reads windows from the nested config and room metadata of a full get_config response", () => {
    const rooms = [
      {
        id: "wohnzimmer",
        name: "Wohnzimmer",
        indoor_entity_id: "sensor.temperaturwohnzimmer_temperature",
        overrides: { schwelle_poa_an: 320, temp_innen_b: 25 },
      },
      { id: "kueche", name: "Küche", indoor_entity_id: null, overrides: { temp_innen_a: 23 } },
    ];
    const response = {
      entry_id: "entry",
      revision: 3,
      config: {
        rooms: structuredClone(rooms),
        windows: [
          { window_id: "w1", room_id: "wohnzimmer" },
          { window_id: "w2", room_id: "kueche" },
          { window_id: "w3" },
        ],
      },
      defaults: DEFAULTS,
      rooms,
      origins: {},
      effective_indoor: {},
      indoor_origins: {},
      draft: null,
    };
    const result = buildRoomRows(response);
    assert.deepEqual(
      result.rooms.map((room) => [room.id, room.windowCount, room.overrideCount]),
      [
        ["kueche", 1, 1],
        ["wohnzimmer", 1, 2],
      ],
    );
    assert.equal(result.unassignedWindowCount, 1);
  });

  test("robust against missing/empty rooms and unknown refs", () => {
    assert.deepEqual(buildRoomRows(null), { rooms: [], unassignedWindowCount: 0 });
    assert.deepEqual(buildRoomRows({}), { rooms: [], unassignedWindowCount: 0 });
    assert.deepEqual(buildRoomRows({ rooms: [], windows: [] }), {
      rooms: [],
      unassignedWindowCount: 0,
    });
    const orphan = buildRoomRows({
      rooms: [{ id: "r1", name: "Raum", overrides: null }],
      windows: [{ window_id: "w1", room_id: "missing" }, null, { room_id: "r1" }],
    });
    assert.equal(orphan.rooms[0].windowCount, 1);
    assert.equal(orphan.rooms[0].overrideCount, 0);
    assert.equal(orphan.unassignedWindowCount, 1);
  });

  test("exposes the fixed backend layered field order", () => {
    assert.deepEqual(
      LAYERED_FIELDS.map((entry) => entry.field),
      [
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
      ],
    );
  });
});

describe("buildLayeredFieldRows", () => {
  const allFieldOrigins = {
    schwelle_poa_an: "window",
    schwelle_poa_diffus: "normal",
    schwelle_poa_c: "default",
    temp_innen_a: "room",
    temp_innen_b: "default",
    temp_innen_c: "default",
    temp_aussen_a: "default",
    temp_aussen_b: "default",
    temp_aussen_c: "default",
    temp_prognose_c: "default",
  };

  test("resolves window, room, default and unknown origins", () => {
    // windowView carries explicit window fields; roomOverrides supplies the room layer.
    const rows = buildLayeredFieldRows(
      { schwelle_poa_an: 310, geometry: { width_m: 1.8 } },
      allFieldOrigins,
      DEFAULTS,
      { temp_innen_a: 23 },
    );
    assert.equal(rows.length, 10);
    const byField = Object.fromEntries(rows.map((row) => [row.field, row]));

    assert.equal(byField.schwelle_poa_an.effectiveValue, 310);
    assert.equal(byField.schwelle_poa_an.origin, "window");
    assert.equal(byField.schwelle_poa_an.originLabel, "Fenster");
    assert.equal(byField.schwelle_poa_an.overrideValue, 310);
    assert.equal(byField.schwelle_poa_an.unknownOrigin, false);

    assert.equal(byField.temp_innen_a.effectiveValue, 23);
    assert.equal(byField.temp_innen_a.origin, "room");
    assert.equal(byField.temp_innen_a.originLabel, "Raum");
    assert.equal(byField.temp_innen_a.overrideValue, null);
    assert.equal(byField.temp_innen_a.unknownOrigin, false);

    assert.equal(byField.schwelle_poa_c.effectiveValue, 1000);
    assert.equal(byField.schwelle_poa_c.origin, "default");
    assert.equal(byField.schwelle_poa_c.originLabel, "Global");
    assert.equal(byField.schwelle_poa_c.overrideValue, null);
    assert.equal(byField.schwelle_poa_c.unknownOrigin, false);

    // Unknown origin values (e.g. an older backend) must never render as "Fenster".
    const unknown = byField.schwelle_poa_diffus;
    assert.equal(unknown.origin, "default");
    assert.equal(unknown.originLabel, "Global");
    assert.equal(unknown.unknownOrigin, true);
    assert.notEqual(unknown.originLabel, "Fenster");
  });

  test("missing origins object flags every row as unknownOrigin", () => {
    const rows = buildLayeredFieldRows({}, null, DEFAULTS);
    assert.equal(rows.length, 10);
    for (const row of rows) {
      assert.equal(row.origin, "default");
      assert.equal(row.originLabel, "Global");
      assert.equal(row.unknownOrigin, true);
      assert.equal(row.overrideValue, null);
      assert.equal(row.effectiveValue, DEFAULTS[row.field]);
    }
  });

  test("uses the effective window view when no roomOverrides are passed", () => {
    const effectiveView = {
      ...Object.fromEntries(LAYERED_FIELDS.map((f) => [f.field, DEFAULTS[f.field]])),
      temp_innen_a: 24,
    };
    const rows = buildLayeredFieldRows(
      effectiveView,
      { temp_innen_a: "room" },
      DEFAULTS,
    );
    const row = rows.find((r) => r.field === "temp_innen_a");
    assert.equal(row.effectiveValue, 24);
    assert.equal(row.origin, "room");
    assert.equal(row.overrideValue, null);
  });
});

describe("backend metadata resolution", () => {
  test("prefers backend origins and marks fallback only when absent", () => {
    const windowConfig = { schwelle_poa_an: 310, room_id: "wohnzimmer" };
    const rooms = [
      { id: "wohnzimmer", name: "Wohnzimmer", overrides: { schwelle_poa_an: 320 } },
    ];
    const backend = {
      origins: {
        w1: { schwelle_poa_an: "room", temp_innen_a: "default" },
      },
    };
    const backendState = resolveWindowOriginState("w1", backend, windowConfig, rooms);
    assert.equal(backendState.source, "backend");
    assert.equal(backendState.origins.schwelle_poa_an, "room");

    const fallbackState = resolveWindowOriginState("w1", null, windowConfig, rooms);
    assert.equal(fallbackState.source, "fallback");
    assert.equal(fallbackState.origins.schwelle_poa_an, "window");

    const missingWindow = resolveWindowOriginState(
      "w2",
      { origins: { w1: { schwelle_poa_an: "room" } } },
      windowConfig,
      rooms,
    );
    assert.equal(missingWindow.source, "fallback");
  });

  test("prefers backend effective_indoor and indoor_origins, fallback otherwise", () => {
    const config = {
      defaults: { indoor_entity_id: "sensor.global" },
      rooms: [{ id: "r1", name: "R1", indoor_entity_id: "sensor.room" }],
      windows: [{ window_id: "w1", room_id: "r1" }],
      indoor_entity_ids: { w1: "sensor.window" },
    };
    const backend = resolveIndoorLevelState(config, "w1", {
      effective_indoor: { w1: "sensor.backend_effective" },
      indoor_origins: { w1: "default" },
    });
    assert.equal(backend.source, "backend");
    assert.equal(backend.effective, "sensor.backend_effective");
    assert.equal(backend.origin, "default");
    assert.equal(backend.window, "sensor.window");
    assert.equal(backend.room, "sensor.room");

    const fallback = resolveIndoorLevelState(config, "w1", null);
    assert.equal(fallback.source, "fallback");
    assert.equal(fallback.effective, "sensor.window");
    assert.equal(fallback.origin, "window");
  });
});

describe("buildIndoorLevels", () => {
  const entryConfig = {
    defaults: {
      schwelle_poa_an: 300,
      indoor_entity_id: "sensor.indoor_global",
    },
    rooms: [
      {
        id: "wohnzimmer",
        name: "Wohnzimmer",
        indoor_entity_id: "sensor.indoor_wohnzimmer",
        overrides: {},
      },
      { id: "kueche", name: "Küche", indoor_entity_id: null, overrides: {} },
    ],
    windows: [
      { window_id: "w1", room_id: "wohnzimmer" },
      { window_id: "w2", room_id: "kueche" },
      { window_id: "w3" },
    ],
    indoor_entity_ids: { w1: "sensor.indoor_w1" },
  };

  test("resolves window > room > global precedence", () => {
    assert.deepEqual(buildIndoorLevels(entryConfig, "w1"), {
      global: "sensor.indoor_global",
      room: "sensor.indoor_wohnzimmer",
      window: "sensor.indoor_w1",
      effective: "sensor.indoor_w1",
      origin: "window",
    });
    assert.deepEqual(buildIndoorLevels(entryConfig, "w2"), {
      global: "sensor.indoor_global",
      room: null,
      window: null,
      effective: "sensor.indoor_global",
      origin: "default",
    });
    assert.deepEqual(buildIndoorLevels(entryConfig, "w3"), {
      global: "sensor.indoor_global",
      room: null,
      window: null,
      effective: "sensor.indoor_global",
      origin: "default",
    });
  });

  test("none configured yields origin null and effective null", () => {
    const none = {
      defaults: { schwelle_poa_an: 300 },
      rooms: [],
      windows: [{ window_id: "w1" }],
      indoor_entity_ids: {},
    };
    assert.deepEqual(buildIndoorLevels(none, "w1"), {
      global: null,
      room: null,
      window: null,
      effective: null,
      origin: null,
    });
  });

  test("room level wins over missing global and global falls back when room has none", () => {
    const roomOnly = {
      defaults: { schwelle_poa_an: 300 },
      rooms: [{ id: "r1", name: "R1", indoor_entity_id: "sensor.r1" }],
      windows: [{ window_id: "w1", room_id: "r1" }],
      indoor_entity_ids: {},
    };
    const roomLevels = buildIndoorLevels(roomOnly, "w1");
    assert.equal(roomLevels.room, "sensor.r1");
    assert.equal(roomLevels.effective, "sensor.r1");
    assert.equal(roomLevels.origin, "room");

    const globalOnly = {
      defaults: { indoor_entity_id: "sensor.global" },
      rooms: [{ id: "r1", name: "R1" }],
      windows: [{ window_id: "w1", room_id: "r1" }],
      indoor_entity_ids: {},
    };
    const globalLevels = buildIndoorLevels(globalOnly, "w1");
    assert.equal(globalLevels.effective, "sensor.global");
    assert.equal(globalLevels.origin, "default");
  });

  test("accepts get_config response shape and handles unknown window", () => {
    const response = {
      config: entryConfig,
      defaults: entryConfig.defaults,
      rooms: entryConfig.rooms,
      effective_indoor: { w1: "sensor.indoor_w1", w2: "sensor.indoor_global" },
      indoor_origins: { w1: "window", w2: "default" },
    };
    assert.deepEqual(buildIndoorLevels(response, "w1"), {
      global: "sensor.indoor_global",
      room: "sensor.indoor_wohnzimmer",
      window: "sensor.indoor_w1",
      effective: "sensor.indoor_w1",
      origin: "window",
    });
    assert.deepEqual(buildIndoorLevels(null, "w1"), {
      global: null,
      room: null,
      window: null,
      effective: null,
      origin: null,
    });
    assert.deepEqual(buildIndoorLevels(entryConfig, "missing"), {
      global: "sensor.indoor_global",
      room: null,
      window: null,
      effective: "sensor.indoor_global",
      origin: "default",
    });
  });
});
