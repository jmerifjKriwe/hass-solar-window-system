import { describe, test } from "node:test";
import assert from "node:assert/strict";

import {
  LAYERED_FIELDS,
  SIGNAL_BINDINGS,
  applyBindingEdit,
  applyNewWindowToDraft,
  buildIndoorLevels,
  buildLayeredFieldRows,
  buildBindingRows,
  buildRoomOptions,
  buildRoomRows,
  deleteRoom,
  deriveRoomsFromWindows,
  moveRoom,
  removeWindowFromDraft,
  resolveIndoorLevelState,
  resolveWindowOriginState,
  slugifyRoomName,
  validateBindingEntityId,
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
  test("preserves rooms array order and counts windows and overrides", () => {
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
        ["wohnzimmer", 1, 2],
        ["kueche", 1, 1],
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


describe("removeWindowFromDraft", () => {
  function sampleDraft() {
    return {
      defaults: { schwelle_poa_an: 300 },
      rooms: [{ id: "wohnzimmer", name: "Wohnzimmer", overrides: {} }],
      windows: [
        { window_id: "w1", name: "Wohnzimmer Süd", room_id: "wohnzimmer", geometry: { width_m: 1.8 } },
        { window_id: "w2", name: "Küche West", geometry: { width_m: 1.2 } },
      ],
      indoor_entity_ids: { w1: "sensor.w1", w2: "sensor.w2" },
      entity_ids: { ghi: "sensor.ghi" },
    };
  }

  test("removes window, its indoor entry and its room assignment without mutating input", () => {
    const draft = sampleDraft();
    const before = structuredClone(draft);
    const result = removeWindowFromDraft(draft, "w1");
    assert.equal(result.ok, true);
    assert.deepEqual(draft, before);
    assert.deepEqual(result.draft.windows, [
      { window_id: "w2", name: "Küche West", geometry: { width_m: 1.2 } },
    ]);
    assert.equal(Object.prototype.hasOwnProperty.call(result.draft.indoor_entity_ids, "w1"), false);
    assert.equal(result.draft.indoor_entity_ids.w2, "sensor.w2");
    assert.deepEqual(result.draft.rooms, draft.rooms);
    assert.deepEqual(result.draft.defaults, draft.defaults);
    assert.deepEqual(result.draft.entity_ids, draft.entity_ids);
    assert.deepEqual(result.warnings, []);
  });

  test("unknown or duplicate window id is a no-op with an error", () => {
    const draft = sampleDraft();
    const before = structuredClone(draft);
    const unknown = removeWindowFromDraft(draft, "gibtsnicht");
    assert.equal(unknown.ok, false);
    assert.match(unknown.error, /nicht vorhanden|unbekannt/i);
    assert.deepEqual(unknown.draft, before);
    assert.deepEqual(draft, before);

    const duplicateDraft = sampleDraft();
    duplicateDraft.windows.push({ window_id: "w2", name: "Doppelt" });
    const duplicateBefore = structuredClone(duplicateDraft);
    const duplicate = removeWindowFromDraft(duplicateDraft, "w2");
    assert.equal(duplicate.ok, false);
    assert.match(duplicate.error, /mehrfach|doppelt/i);
    assert.deepEqual(duplicate.draft, duplicateBefore);
    assert.deepEqual(duplicateDraft, duplicateBefore);
  });

  test("allows removing the last window and warns about dropped bindings", () => {
    const draft = sampleDraft();
    const onlyW1 = {
      ...draft,
      windows: [draft.windows[0]],
    };
    const before = structuredClone(onlyW1);
    const result = removeWindowFromDraft(onlyW1, "w1");
    assert.equal(result.ok, true);
    assert.deepEqual(onlyW1, before);
    assert.deepEqual(result.draft.windows, []);
    assert.deepEqual(result.draft.indoor_entity_ids, { w2: "sensor.w2" });
    assert.equal(result.warnings.length, 1);
    assert.match(result.warnings[0], /letzte Fenster|Fensterliste ist leer/i);
    assert.match(result.warnings[0], /Indoor/i);
  });
});

describe("deleteRoom", () => {
  test("removes the room and leaves its windows intact without room_id", () => {
    const draft = {
      defaults: { schwelle_poa_an: 300 },
      rooms: [
        { id: "wohnzimmer", name: "Wohnzimmer", overrides: { schwelle_poa_an: 320 } },
        { id: "kueche", name: "Küche", overrides: {} },
      ],
      windows: [
        { window_id: "w1", name: "Süd", room_id: "wohnzimmer", geometry: { width_m: 1.8 } },
        { window_id: "w2", name: "West", room_id: "kueche", geometry: { width_m: 1.2 } },
        { window_id: "w3", name: "Terrasse" },
      ],
    };
    const before = structuredClone(draft);
    const result = deleteRoom(draft, "wohnzimmer");
    assert.equal(result.ok, true);
    assert.deepEqual(draft, before);
    assert.deepEqual(result.draft.rooms.map((room) => room.id), ["kueche"]);
    assert.equal(result.draft.windows.length, 3);
    const w1 = result.draft.windows.find((win) => win.window_id === "w1");
    assert.equal(w1.name, "Süd");
    assert.deepEqual(w1.geometry, { width_m: 1.8 });
    assert.equal(Object.prototype.hasOwnProperty.call(w1, "room_id"), false);
    assert.equal(
      result.draft.windows.find((win) => win.window_id === "w2").room_id,
      "kueche",
    );
    assert.equal(
      Object.prototype.hasOwnProperty.call(
        result.draft.windows.find((win) => win.window_id === "w3"),
        "room_id",
      ),
      false,
    );
  });

  test("unknown room is a no-op with an error", () => {
    const draft = { rooms: [{ id: "r1", name: "R1" }], windows: [{ window_id: "w1" }] };
    const before = structuredClone(draft);
    const result = deleteRoom(draft, "missing");
    assert.equal(result.ok, false);
    assert.match(result.error, /nicht vorhanden|unbekannt/i);
    assert.deepEqual(result.draft, before);
    assert.deepEqual(draft, before);
  });
});

describe("moveRoom", () => {
  const draft = {
    rooms: [
      { id: "a", name: "A" },
      { id: "b", name: "B" },
      { id: "c", name: "C" },
    ],
    windows: [],
  };

  test("moves a room up and down without mutating input", () => {
    const before = structuredClone(draft);
    const up = moveRoom(draft, "b", -1);
    assert.equal(up.ok, true);
    assert.equal(up.moved, true);
    assert.deepEqual(up.draft.rooms.map((room) => room.id), ["b", "a", "c"]);
    assert.deepEqual(draft, before);

    const down = moveRoom(draft, "b", 1);
    assert.equal(down.ok, true);
    assert.equal(down.moved, true);
    assert.deepEqual(down.draft.rooms.map((room) => room.id), ["a", "c", "b"]);
    assert.deepEqual(draft, before);
  });

  test("boundaries are a no-op, unknown room and invalid delta error", () => {
    const before = structuredClone(draft);
    for (const [roomId, delta] of [
      ["a", -1],
      ["c", 1],
    ]) {
      const boundary = moveRoom(draft, roomId, delta);
      assert.equal(boundary.ok, true);
      assert.equal(boundary.moved, false);
      assert.deepEqual(boundary.draft.rooms.map((room) => room.id), ["a", "b", "c"]);
      assert.deepEqual(draft, before);
    }
    const unknown = moveRoom(draft, "missing", 1);
    assert.equal(unknown.ok, false);
    assert.match(unknown.error, /nicht vorhanden|unbekannt/i);
    assert.deepEqual(unknown.draft, before);
    const badDelta = moveRoom(draft, "b", 0);
    assert.equal(badDelta.ok, false);
    assert.deepEqual(draft, before);
  });
});

describe("deriveRoomsFromWindows", () => {
  test("slugifies prefixes deterministically like HA entity ids", () => {
    assert.equal(slugifyRoomName("Küche"), "kuche");
    assert.equal(slugifyRoomName("Größe"), "grosse");
    assert.equal(slugifyRoomName("Straße"), "strasse");
    assert.equal(slugifyRoomName("EG WZ"), "eg_wz");
    assert.equal(slugifyRoomName("  EG  WZ  "), "eg_wz");
    assert.equal(slugifyRoomName("Öl"), "ol");
  });

  test("creates rooms from prefixes, dedupes prefixes and leaves non-prefixed windows roomless", () => {
    const windows = [
      { window_id: "w1", name: "EG WZ - Süd1", geometry: { width_m: 1.8 } },
      { window_id: "w2", name: "EG WZ - Nord", geometry: { width_m: 1.2 } },
      { window_id: "w3", name: "Küche - Ost", geometry: { width_m: 1.0 } },
      { window_id: "w4", name: "Terrasse", geometry: { width_m: 2.0 } },
      { window_id: "w5", name: " - ohne Praefix", geometry: { width_m: 1.0 } },
    ];
    const existing = [];
    const windowsBefore = structuredClone(windows);
    const existingBefore = structuredClone(existing);
    const result = deriveRoomsFromWindows(windows, existing);
    assert.deepEqual(windows, windowsBefore);
    assert.deepEqual(existing, existingBefore);
    assert.deepEqual(result.rooms, [
      { id: "eg_wz", name: "EG WZ", indoor_entity_id: null, overrides: {} },
      { id: "kuche", name: "Küche", indoor_entity_id: null, overrides: {} },
    ]);
    assert.equal(result.windows[0].room_id, "eg_wz");
    assert.equal(result.windows[1].room_id, "eg_wz");
    assert.equal(result.windows[2].room_id, "kuche");
    assert.equal(Object.prototype.hasOwnProperty.call(result.windows[3], "room_id"), false);
    assert.equal(Object.prototype.hasOwnProperty.call(result.windows[4], "room_id"), false);
    assert.deepEqual(result.windows[0].geometry, { width_m: 1.8 });
    assert.deepEqual(result.warnings, []);
  });

  test("separatorless windows keep their existing room assignment", () => {
    const windows = [
      { window_id: "w1", name: "Terrasse", room_id: "wohnzimmer" },
      { window_id: "w2", name: "EG WZ - Süd" },
    ];
    const result = deriveRoomsFromWindows(windows, []);
    assert.equal(result.windows[0].room_id, "wohnzimmer");
    assert.equal(result.windows[1].room_id, "eg_wz");
  });

  test("unusable prefix warns and leaves the window unchanged", () => {
    const windows = [{ window_id: "w1", name: "!!! - Ost", room_id: "alt" }];
    const result = deriveRoomsFromWindows(windows, []);
    assert.deepEqual(result.rooms, []);
    assert.equal(result.windows[0].room_id, "alt");
    assert.equal(result.warnings.length, 1);
    assert.match(result.warnings[0], /Raum-ID/);
  });

  test("reuses existing rooms matched by id without duplicating or mutating them", () => {
    const existing = [
      {
        id: "wohnzimmer",
        name: "Wohnzimmer Bestand",
        indoor_entity_id: "sensor.wz",
        overrides: { temp_innen_a: 23 },
      },
    ];
    const windows = [{ window_id: "w1", name: "Wohnzimmer - Süd" }];
    const existingBefore = structuredClone(existing);
    const result = deriveRoomsFromWindows(windows, existing);
    assert.deepEqual(existing, existingBefore);
    assert.deepEqual(result.rooms, existingBefore);
    assert.equal(result.windows[0].room_id, "wohnzimmer");
    assert.deepEqual(result.warnings, []);
  });

  test("warns on slug collision between distinct prefixes and keeps one room", () => {
    const windows = [
      { window_id: "w1", name: "EG WZ - A" },
      { window_id: "w2", name: "EG-WZ - B" },
    ];
    const result = deriveRoomsFromWindows(windows, []);
    assert.equal(result.rooms.length, 1);
    assert.equal(result.rooms[0].id, "eg_wz");
    assert.equal(result.rooms[0].name, "EG WZ");
    assert.equal(result.windows[0].room_id, "eg_wz");
    assert.equal(result.windows[1].room_id, "eg_wz");
    assert.equal(result.warnings.length, 1);
    assert.match(result.warnings[0], /eg_wz/);
  });
});

describe("signal bindings view-model", () => {
  const ALL_KEYS = [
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

  test("catalog lists every backend-known signal key in order with source hints", () => {
    assert.deepEqual(
      SIGNAL_BINDINGS.map((entry) => entry.key),
      ALL_KEYS,
    );
    for (const entry of SIGNAL_BINDINGS) {
      assert.ok(entry.label.length > 0, `label for ${entry.key}`);
      assert.ok(
        ["MEASURED", "FORECAST", "EXTERNAL"].includes(entry.sourceHint),
        `source hint for ${entry.key}`,
      );
    }
    const forecast2h = SIGNAL_BINDINGS.find((entry) => entry.key === "forecast_2h");
    assert.equal(forecast2h.attribute, "in_2h");
    const dhi = SIGNAL_BINDINGS.find((entry) => entry.key === "dhi");
    assert.equal(dhi.optional, true);
  });

  test("builds rows for configured, default-only, missing and attribute bindings", () => {
    const now = Date.parse("2026-06-01T12:00:00Z");
    const entityIds = {
      ghi: "sensor.ghi",
      temp_outdoor: "sensor.temp_ok",
      wind_kmh: "sensor.wind_missing",
      forecast_2h: ["sensor.forecast", "in_2h"],
    };
    const defaults = {
      ghi: "sensor.ghi_default",
      gust_kmh: "sensor.gust_default",
    };
    const beforeEntities = structuredClone(entityIds);
    const beforeDefaults = structuredClone(defaults);
    const states = {
      "sensor.ghi": {
        state: "420",
        attributes: { unit_of_measurement: "W/m²" },
        last_reported: "2026-06-01T11:58:00Z",
      },
      "sensor.temp_ok": {
        state: "18.5",
        attributes: { unit_of_measurement: "°C" },
        last_updated: "2026-06-01T11:59:30Z",
      },
      "sensor.forecast": {
        state: "21.0",
        attributes: { unit_of_measurement: "°C", in_2h: 20.4 },
        last_updated: "2026-06-01T11:45:00Z",
      },
    };
    const rows = buildBindingRows(entityIds, defaults, states, now);
    assert.deepEqual(
      rows.map((row) => row.key),
      ALL_KEYS,
    );
    const byKey = Object.fromEntries(rows.map((row) => [row.key, row]));
    assert.equal(byKey.ghi.entityId, "sensor.ghi");
    assert.equal(byKey.ghi.sourceHint, "MEASURED");
    assert.equal(byKey.ghi.status, "ok");
    assert.equal(byKey.ghi.stateText, "420 W/m²");
    assert.match(byKey.ghi.ageText, /2 min/);

    assert.equal(byKey.temp_outdoor.status, "ok");
    assert.equal(byKey.temp_outdoor.stateText, "18.5 °C");
    assert.match(byKey.temp_outdoor.ageText, /30 s/);

    // A key present only in defaults is listed but stays unbound: the
    // backend treats an absent key as missing, so the row must not
    // pretend the default is active after a user cleared it.
    assert.equal(byKey.gust_kmh.entityId, "");
    assert.equal(byKey.gust_kmh.attribute, "");
    assert.equal(byKey.gust_kmh.status, "missing");

    assert.equal(byKey.wind_kmh.entityId, "sensor.wind_missing");
    assert.equal(byKey.wind_kmh.status, "missing");
    assert.equal(byKey.wind_kmh.stateText, "");
    assert.equal(byKey.wind_kmh.ageText, "");

    assert.equal(byKey.forecast_2h.entityId, "sensor.forecast");
    assert.equal(byKey.forecast_2h.attribute, "in_2h");
    assert.equal(byKey.forecast_2h.status, "ok");
    assert.equal(byKey.forecast_2h.stateText, "20.4 °C");
    assert.match(byKey.forecast_2h.ageText, /15 min/);

    // Pure: inputs untouched.
    assert.deepEqual(entityIds, beforeEntities);
    assert.deepEqual(defaults, beforeDefaults);
  });

  test("does not report ok for an unavailable entity state", () => {
    const rows = buildBindingRows(
      { ghi: "sensor.ghi" },
      {},
      { "sensor.ghi": { state: "unavailable", attributes: {}, last_updated: "2026-06-01T11:59:00Z" } },
      Date.parse("2026-06-01T12:00:00Z"),
    );
    const ghi = rows.find((row) => row.key === "ghi");
    assert.equal(ghi.status, "unknown");
    assert.equal(ghi.stateText, "");
  });

  test("reports unknown when hass.states is unavailable and keeps future keys", () => {
    const rows = buildBindingRows(
      { ghi: "sensor.ghi", future_signal: "sensor.future" },
      null,
      undefined,
    );
    const byKey = Object.fromEntries(rows.map((row) => [row.key, row]));
    assert.equal(byKey.ghi.status, "unknown");
    assert.equal(byKey.ghi.stateText, "");
    assert.equal(byKey.ghi.ageText, "");
    assert.ok(byKey.future_signal, "unknown configured key is not dropped");
    assert.equal(byKey.future_signal.entityId, "sensor.future");
    assert.equal(byKey.future_signal.status, "unknown");
    assert.equal(byKey.future_signal.label, "future_signal");
  });

  test("uses defaults as bindings only when entityIds is absent, matching backend null semantics", () => {
    const rows = buildBindingRows(
      null,
      { ghi: "sensor.default_ghi" },
      { "sensor.default_ghi": { state: "100" } },
      Date.parse("2026-06-01T12:00:00Z"),
    );
    const ghi = rows.find((row) => row.key === "ghi");
    assert.equal(ghi.entityId, "sensor.default_ghi");
    assert.equal(ghi.status, "ok");
    assert.equal(ghi.stateText, "100");
  });

  test("attribute input is only exposed for forecast_2h", () => {
    const rows = buildBindingRows(
      { ghi: ["sensor.ghi", "ignored"], forecast_2h: ["sensor.fc", "in_2h"] },
      {},
      undefined,
    );
    const byKey = Object.fromEntries(rows.map((row) => [row.key, row]));
    assert.equal(byKey.ghi.entityId, "sensor.ghi");
    assert.equal(byKey.ghi.attribute, "");
    assert.equal(byKey.forecast_2h.attribute, "in_2h");
  });

  test("validates entity ids as non-empty domain.entity strings", () => {
    for (const valid of ["sensor.temp", "binary_sensor.wetter_warnung", "input_boolean.x_2"]) {
      const result = validateBindingEntityId(valid);
      assert.equal(result.ok, true, valid);
      assert.equal(result.error, undefined);
    }
    for (const invalid of ["", "   ", "sensor", "sensor.", ".foo", "Sensor.temp", "sensor.Temp", "sensor.temp-x"]) {
      const result = validateBindingEntityId(invalid);
      assert.equal(result.ok, false, JSON.stringify(invalid));
      assert.ok(typeof result.error === "string" && result.error.length > 0);
    }
    assert.equal(validateBindingEntityId(null).ok, false);
    assert.equal(validateBindingEntityId(42).ok, false);
  });

  test("applyBindingEdit sets, converts attributes and clears without mutating", () => {
    const draft = {
      name: "x",
      entity_ids: { ghi: "sensor.ghi", temp_outdoor: "sensor.temp" },
    };
    const before = structuredClone(draft);

    const setPlain = applyBindingEdit(draft, "wind_kmh", "  sensor.wind  ", "ignored");
    assert.equal(setPlain.entity_ids.wind_kmh, "sensor.wind");
    assert.equal(setPlain.entity_ids.ghi, "sensor.ghi");
    assert.notEqual(setPlain, draft);
    assert.notEqual(setPlain.entity_ids, draft.entity_ids);
    assert.deepEqual(draft, before);

    const setAttr = applyBindingEdit(draft, "forecast_2h", "sensor.fc", "in_2h");
    assert.deepEqual(setAttr.entity_ids.forecast_2h, ["sensor.fc", "in_2h"]);

    const setStringAttrKey = applyBindingEdit(draft, "forecast_2h", "sensor.fc", "  ");
    assert.equal(setStringAttrKey.entity_ids.forecast_2h, "sensor.fc");

    const cleared = applyBindingEdit(draft, "ghi", "", "");
    assert.equal(Object.prototype.hasOwnProperty.call(cleared.entity_ids, "ghi"), false);
    assert.equal(cleared.entity_ids.temp_outdoor, "sensor.temp");
    assert.deepEqual(draft, before);

    const emptyDraft = applyBindingEdit({ name: "x" }, "ghi", "sensor.ghi", "");
    assert.deepEqual(emptyDraft.entity_ids, { ghi: "sensor.ghi" });
    const clearedEmpty = applyBindingEdit(emptyDraft, "ghi", "");
    assert.deepEqual(clearedEmpty.entity_ids, {});
  });
});
