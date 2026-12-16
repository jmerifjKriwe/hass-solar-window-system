import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  LAYERED_FIELDS,
  applyNewWindowToDraft,
  buildIndoorLevels,
  buildLayeredFieldRows,
  buildRoomOptions,
  buildRoomRows,
  resolveIndoorLevelState,
  resolveWindowOriginState,
  validateNewWindow,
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


describe("buildRoomOptions", () => {
  const rooms = [
    { id: "wohnzimmer", name: "Wohnzimmer" },
    { id: "kueche", name: "Küche" },
    { id: "bad", name: "Bad" },
    { id: "wohnzimmer", name: "Duplikat" },
    { id: "", name: "Ohne ID" },
    null,
  ];

  test("includes Kein Raum first and selects it when no room is assigned", () => {
    const options = buildRoomOptions(rooms, null);
    assert.deepEqual(options, [
      { value: "", label: "Kein Raum", selected: true },
      { value: "bad", label: "Bad", selected: false },
      { value: "kueche", label: "Küche", selected: false },
      { value: "wohnzimmer", label: "Wohnzimmer", selected: false },
    ]);
    assert.equal(buildRoomOptions(rooms, undefined)[0].selected, true);
    assert.equal(buildRoomOptions(null, "")[0].selected, true);
  });

  test("displays room names and selects the current room", () => {
    const options = buildRoomOptions(rooms, "kueche");
    assert.equal(options[0].selected, false);
    const selected = options.filter((option) => option.selected);
    assert.equal(selected.length, 1);
    assert.deepEqual(selected[0], {
      value: "kueche",
      label: "Küche",
      selected: true,
    });
  });

  test("shows an unknown current room_id explicitly and keeps it selected", () => {
    const options = buildRoomOptions(rooms, "gibtsnicht");
    assert.equal(options[0].selected, false);
    const unknown = options.find((option) => option.value === "gibtsnicht");
    assert.ok(unknown);
    assert.equal(unknown.selected, true);
    assert.equal(unknown.unknown, true);
    assert.match(unknown.label, /gibtsnicht/);
    assert.match(unknown.label, /unbekannt/);
  });
});

describe("validateNewWindow", () => {
  const baseFields = {
    windowId: "w3",
    name: "",
    roomId: "",
    width: "1.5",
    height: "1.2",
    azimuth: "180",
    tilt: "90",
  };

  test("accepts a valid new window with empty optional fields", () => {
    assert.deepEqual(validateNewWindow(baseFields, ["w1", "w2"]), {
      ok: true,
      errors: {},
    });
    const minimal = { ...baseFields };
    delete minimal.tilt;
    assert.deepEqual(validateNewWindow(minimal, []), { ok: true, errors: {} });
  });

  test("requires a slug-like unique window_id", () => {
    let result = validateNewWindow({ ...baseFields, windowId: "  " }, []);
    assert.equal(result.ok, false);
    assert.match(result.errors.windowId, /erforderlich/i);

    for (const bad of ["-w3", "w 3", "w/3", "wä3", "w.3"]) {
      result = validateNewWindow({ ...baseFields, windowId: bad }, []);
      assert.equal(result.ok, false, bad);
      assert.match(result.errors.windowId, /Slug|Fenster-ID/i);
    }

    result = validateNewWindow({ ...baseFields, windowId: "w2" }, ["w1", "w2"]);
    assert.equal(result.ok, false);
    assert.match(result.errors.windowId, /bereits vergeben/);
  });

  test("requires positive geometry above twice the frame width", () => {
    let result = validateNewWindow({ ...baseFields, width: "" }, []);
    assert.equal(result.ok, false);
    assert.match(result.errors.width, /erforderlich/i);

    result = validateNewWindow({ ...baseFields, width: "0" }, []);
    assert.match(result.errors.width, /größer als 0/);

    result = validateNewWindow({ ...baseFields, width: "-1.2" }, []);
    assert.match(result.errors.width, /größer als 0/);

    result = validateNewWindow({ ...baseFields, width: "0.25" }, []);
    assert.equal(result.ok, false);
    assert.match(result.errors.width, /Rahmenbreite/);

    result = validateNewWindow({ ...baseFields, height: "0.25" }, []);
    assert.equal(result.ok, false);
    assert.match(result.errors.height, /Rahmenbreite/);

    result = validateNewWindow({ ...baseFields, height: "0.2" }, []);
    assert.match(result.errors.height, /Rahmenbreite/);

    result = validateNewWindow({ ...baseFields, width: "0.6" }, [], { frameWidth: 0.3 });
    assert.equal(result.ok, false);
    assert.match(result.errors.width, /Rahmenbreite/);
  });

  test("validates azimuth 0..360 and tilt 0..90", () => {
    const azimuthCases = [["0", true], ["360", true], ["-1", false], ["360.1", false], ["", false], ["abc", false]];
    for (const [azimuth, ok] of azimuthCases) {
      const result = validateNewWindow({ ...baseFields, azimuth }, []);
      assert.equal(result.ok, ok, "azimuth " + azimuth);
      if (!ok) {
        assert.ok(result.errors.azimuth);
      }
    }
    const tiltCases = [["0", true], ["90", true], ["-0.1", false], ["90.1", false], ["abc", false]];
    for (const [tilt, ok] of tiltCases) {
      const result = validateNewWindow({ ...baseFields, tilt }, []);
      assert.equal(result.ok, ok, "tilt " + tilt);
      if (!ok) {
        assert.ok(result.errors.tilt);
      }
    }
  });

  test("optional layered fields must be numeric when provided", () => {
    assert.equal(
      validateNewWindow({ ...baseFields, schwelle_poa_an: "" }, []).ok,
      true,
    );
    assert.equal(
      validateNewWindow({ ...baseFields, schwelle_poa_an: "310", temp_innen_a: "22.5" }, []).ok,
      true,
    );
    const result = validateNewWindow({ ...baseFields, temp_innen_a: "warm" }, []);
    assert.equal(result.ok, false);
    assert.match(result.errors.temp_innen_a, /Zahl/);
  });
});

describe("applyNewWindowToDraft", () => {
  const draft = {
    defaults: { schwelle_poa_an: 300 },
    rooms: [{ id: "wohnzimmer", name: "Wohnzimmer", overrides: {} }],
    windows: [{ window_id: "w1", name: "Alt", geometry: { window_id: "w1" } }],
  };
  const fields = {
    windowId: " w3 ",
    name: "  ",
    roomId: "",
    width: "1.5",
    height: "1.2",
    azimuth: "180",
    tilt: "",
    schwelle_poa_an: "",
    temp_innen_a: "22.5",
  };

  test("appends a window without mutating the input draft or fields", () => {
    const draftBefore = structuredClone(draft);
    const fieldsBefore = structuredClone(fields);
    const next = applyNewWindowToDraft(draft, fields);

    assert.notEqual(next, draft);
    assert.deepEqual(draft, draftBefore);
    assert.deepEqual(fields, fieldsBefore);
    assert.equal(next.windows.length, 2);
    assert.equal(next.windows[0].window_id, "w1");
    assert.deepEqual(next.windows[1], {
      window_id: "w3",
      name: "w3",
      geometry: {
        window_id: "w3",
        azimuth_deg: 180,
        tilt_deg: 90,
        width_m: 1.5,
        height_m: 1.2,
      },
      temp_innen_a: 22.5,
    });
    assert.equal(Object.prototype.hasOwnProperty.call(next.windows[1], "room_id"), false);
    assert.equal(Object.prototype.hasOwnProperty.call(next.windows[1], "schwelle_poa_an"), false);
  });

  test("keeps explicit name, room assignment and optional layered values", () => {
    const next = applyNewWindowToDraft(draft, {
      ...fields,
      name: "Terrasse",
      roomId: "wohnzimmer",
      tilt: "85",
      schwelle_poa_an: "310",
      temp_innen_a: "",
      temp_aussen_a: "-5",
    });
    const added = next.windows[1];
    assert.equal(added.name, "Terrasse");
    assert.equal(added.room_id, "wohnzimmer");
    assert.equal(added.geometry.tilt_deg, 85);
    assert.equal(added.schwelle_poa_an, 310);
    assert.equal(added.temp_aussen_a, -5);
    assert.equal(Object.prototype.hasOwnProperty.call(added, "temp_innen_a"), false);
  });

  test("handles a draft without a windows array and does not mutate cloned rooms", () => {
    const empty = { rooms: draft.rooms };
    const next = applyNewWindowToDraft(empty, fields);
    assert.equal(next.windows.length, 1);
    assert.equal(empty.windows, undefined);
    next.rooms[0].name = "Geändert";
    assert.equal(draft.rooms[0].name, "Wohnzimmer");
  });
});
