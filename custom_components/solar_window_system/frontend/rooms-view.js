// Pure view-model helpers for rooms, layered configuration and indoor
// temperature levels in the Solar Window System panel.
//
// Everything here is display mapping only (no DOM, no rule evaluation):
// the backend resolves effective values and origins; these helpers
// reshape get_config / draft config data into rows the panel renders.
// Unknown origin values are never silently shown as "Fenster".

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isNonEmptyString(value) {
  return typeof value === "string" && value !== "";
}

function valueOrNull(value) {
  if (value === undefined || value === null || value === "") {
    return null;
  }
  return value;
}

/**
 * Fixed order of the ten layered per-window fields, mirroring the
 * backend's _LAYERED_WINDOW_FIELDS order in config.py (thresholds then
 * temperatures). Each entry also carries the German panel label.
 */
export const LAYERED_FIELDS = [
  {
    field: "schwelle_poa_an",
    label: "Schwelle POA direkt (W/m²)",
    highlight: "schwelle_poa_an",
  },
  {
    field: "schwelle_poa_diffus",
    label: "Schwelle POA diffus (W/m²)",
    highlight: "schwelle_poa_diffus",
  },
  {
    field: "schwelle_poa_c",
    label: "Schwelle POA C (W/m²)",
    highlight: "schwelle_poa_c",
  },
  {
    field: "temp_innen_a",
    label: "Innenziel A (°C)",
    highlight: "temp_innen_a",
  },
  {
    field: "temp_innen_b",
    label: "Innenziel B (°C)",
    highlight: "temp_innen_b",
  },
  {
    field: "temp_innen_c",
    label: "Innenziel C (°C)",
    highlight: "temp_innen_c",
  },
  {
    field: "temp_aussen_a",
    label: "Außen A (°C)",
    highlight: "temp_aussen_a",
  },
  {
    field: "temp_aussen_b",
    label: "Außen B (°C)",
    highlight: "temp_aussen_b",
  },
  {
    field: "temp_aussen_c",
    label: "Außen C (°C)",
    highlight: "temp_aussen_c",
  },
  {
    field: "temp_prognose_c",
    label: "Prognose C (°C)",
    highlight: "temp_prognose_c",
  },
];

/** German origin labels per backend origin key. */
export const ORIGIN_LABELS = {
  window: "Fenster",
  room: "Raum",
  default: "Global",
};

/**
 * Derive the per-field window/room/default origins from a raw layered
 * window config and the room list (used for editable drafts, where the
 * backend origins reflect the saved active config, not the client copy).
 * Returns { field: "window" | "room" | "default" } for every layered field.
 */
export function deriveOriginsForWindow(windowConfig, rooms) {
  const window = isPlainObject(windowConfig) ? windowConfig : {};
  const roomId = isNonEmptyString(window.room_id) ? window.room_id : null;
  const roomList = Array.isArray(rooms) ? rooms : [];
  const room =
    roomId === null
      ? null
      : (roomList.find((entry) => isPlainObject(entry) && entry.id === roomId) ?? null);
  const overrides = isPlainObject(room?.overrides) ? room.overrides : {};
  const origins = {};
  for (const { field } of LAYERED_FIELDS) {
    if (Object.prototype.hasOwnProperty.call(window, field)) {
      origins[field] = "window";
    } else if (Object.prototype.hasOwnProperty.call(overrides, field)) {
      origins[field] = "room";
    } else {
      origins[field] = "default";
    }
  }
  return origins;
}

/**
 * Build the room list rows plus the count of unassigned windows.
 *
 * config is the entry-shaped config ({rooms, windows}, or the get_config
 * response with a nested config). Rooms are sorted by name; a window
 * without a room_id or referencing an unknown room counts as unassigned.
 * Returns { rooms: [{id, name, indoorEntityId, windowCount,
 * overrideCount}], unassignedWindowCount }.
 */
export function buildRoomRows(config) {
  let source = {};
  if (isPlainObject(config)) {
    if (isPlainObject(config.config)) {
      const nested = config.config;
      source = {
        ...nested,
        rooms: Array.isArray(nested.rooms)
          ? nested.rooms
          : Array.isArray(config.rooms)
            ? config.rooms
            : nested.rooms,
        windows: Array.isArray(nested.windows)
          ? nested.windows
          : Array.isArray(config.windows)
            ? config.windows
            : nested.windows,
      };
    } else if (Array.isArray(config.rooms) || Array.isArray(config.windows)) {
      source = config;
    }
  }
  const roomsRaw = Array.isArray(source.rooms) ? source.rooms : [];
  const windowsRaw = Array.isArray(source.windows) ? source.windows : [];
  const rooms = [];
  const counts = new Map();
  for (const room of roomsRaw) {
    if (!isPlainObject(room) || !isNonEmptyString(room.id)) {
      continue;
    }
    if (counts.has(room.id)) {
      continue;
    }
    counts.set(room.id, 0);
    const overrides = isPlainObject(room.overrides) ? room.overrides : {};
    rooms.push({
      id: room.id,
      name: typeof room.name === "string" && room.name ? room.name : room.id,
      indoorEntityId: valueOrNull(room.indoor_entity_id ?? room.indoorEntityId),
      windowCount: 0,
      overrideCount: Object.keys(overrides).length,
    });
  }
  let unassignedWindowCount = 0;
  for (const win of windowsRaw) {
    if (!isPlainObject(win)) {
      continue;
    }
    const roomId = isNonEmptyString(win.room_id) ? win.room_id : null;
    if (roomId !== null && counts.has(roomId)) {
      counts.set(roomId, counts.get(roomId) + 1);
    } else {
      unassignedWindowCount += 1;
    }
  }
  for (const room of rooms) {
    room.windowCount = counts.get(room.id) ?? 0;
  }
  rooms.sort((a, b) => {
    const byName = a.name.localeCompare(b.name, "de");
    return byName !== 0 ? byName : a.id.localeCompare(b.id);
  });
  return { rooms, unassignedWindowCount };
}

/**
 * Build one row per layered field for the window editor.
 *
 * windowView is the draft window object (explicit window fields) or an
 * effective window view; originsForWindow maps field -> backend origin;
 * defaults is the global defaults object; optional roomOverrides is the
 * effective room's overrides map (used to resolve room-origin values).
 *
 * Every row carries:
 *   { field, label, effectiveValue, origin, originLabel,
 *     overrideValue, unknownOrigin }
 * origin is "window" | "room" | "default". An unknown/missing origin is
 * mapped to "default"/"Global" but flagged unknownOrigin: true so the
 * panel can render it distinctly and never label it "Fenster".
 * overrideValue is the explicit window value, or null when inherited.
 */
export function buildLayeredFieldRows(
  windowView,
  originsForWindow,
  defaults,
  roomOverrides = null,
) {
  const win = isPlainObject(windowView) ? windowView : {};
  const origins = isPlainObject(originsForWindow) ? originsForWindow : {};
  const globalDefaults = isPlainObject(defaults) ? defaults : {};
  const roomValues = isPlainObject(roomOverrides) ? roomOverrides : null;
  const hasOwn = (obj, key) =>
    isPlainObject(obj) && Object.prototype.hasOwnProperty.call(obj, key);

  return LAYERED_FIELDS.map(({ field, label }) => {
    const rawOrigin = origins[field];
    const known =
      rawOrigin === "window" || rawOrigin === "room" || rawOrigin === "default";
    const origin = known ? rawOrigin : "default";
    const unknownOrigin = !known;

    let effectiveValue;
    if (origin === "window") {
      effectiveValue = valueOrNull(win[field]);
    } else if (origin === "room") {
      if (hasOwn(roomValues, field)) {
        effectiveValue = valueOrNull(roomValues[field]);
      } else if (hasOwn(win, field)) {
        effectiveValue = valueOrNull(win[field]);
      } else {
        effectiveValue = valueOrNull(globalDefaults[field]);
      }
    } else {
      if (hasOwn(globalDefaults, field)) {
        effectiveValue = valueOrNull(globalDefaults[field]);
      } else if (hasOwn(win, field)) {
        effectiveValue = valueOrNull(win[field]);
      } else {
        effectiveValue = null;
      }
    }

    const overrideValue =
      origin === "window" && hasOwn(win, field) ? valueOrNull(win[field]) : null;

    return {
      field,
      label,
      effectiveValue,
      origin,
      originLabel: ORIGIN_LABELS[origin],
      overrideValue,
      unknownOrigin,
    };
  });
}

/**
 * Resolve the three indoor-temperature binding levels for one window.
 *
 * Accepts the entry-shaped config ({defaults, rooms, windows,
 * indoor_entity_ids}) or the get_config response (nested config plus
 * top-level defaults/rooms). Precedence window > room > global; returns
 * {global, room, window, effective, origin} with origin
 * "window" | "room" | "default" | null (null when nothing is bound).
 */
export function resolveWindowOriginState(windowId, backendMeta, windowConfig, rooms) {
  if (
    isPlainObject(backendMeta) &&
    isPlainObject(backendMeta.origins) &&
    isPlainObject(backendMeta.origins[windowId])
  ) {
    return { origins: backendMeta.origins[windowId], source: "backend" };
  }
  // Clearly-labelled fallback only when the backend response carried no
  // origins for this window.
  return {
    origins: deriveOriginsForWindow(windowConfig, rooms),
    source: "fallback",
  };
}

/**
 * Resolve indoor levels, preferring backend effective_indoor/indoor_origins
 * (save_draft / preview_current / get_config metadata) and falling back to
 * the local three-level mapping only when the backend supplied neither.
 */
export function resolveIndoorLevelState(config, windowId, backendMeta) {
  const levels = buildIndoorLevels(config, windowId);
  const hasEffective =
    isPlainObject(backendMeta) &&
    isPlainObject(backendMeta.effective_indoor) &&
    Object.prototype.hasOwnProperty.call(backendMeta.effective_indoor, windowId);
  const hasOrigin =
    isPlainObject(backendMeta) &&
    isPlainObject(backendMeta.indoor_origins) &&
    Object.prototype.hasOwnProperty.call(backendMeta.indoor_origins, windowId);
  if (hasEffective || hasOrigin) {
    return {
      ...levels,
      effective: hasEffective
        ? valueOrNull(backendMeta.effective_indoor[windowId])
        : levels.effective,
      origin: hasOrigin
        ? valueOrNull(backendMeta.indoor_origins[windowId])
        : levels.origin,
      source: "backend",
    };
  }
  return { ...levels, source: "fallback" };
}

export function buildIndoorLevels(config, windowId) {
  const empty = {
    global: null,
    room: null,
    window: null,
    effective: null,
    origin: null,
  };
  if (!isPlainObject(config)) {
    return empty;
  }
  let raw = config;
  let defaults = config.defaults;
  let rooms = config.rooms;
  if (isPlainObject(config.config)) {
    raw = config.config;
    if (!isPlainObject(defaults)) {
      defaults = raw.defaults;
    }
    if (!Array.isArray(rooms)) {
      rooms = raw.rooms;
    }
  }
  const global = valueOrNull(
    isPlainObject(defaults)
      ? (defaults.indoor_entity_id ?? defaults.indoorEntityId)
      : null,
  );
  const windowsRaw = Array.isArray(raw.windows) ? raw.windows : [];
  const win =
    typeof windowId === "string"
      ? (windowsRaw.find(
          (entry) => isPlainObject(entry) && entry.window_id === windowId,
        ) ?? null)
      : null;
  const roomId =
    win && isNonEmptyString(win.room_id)
      ? win.room_id
      : win && isNonEmptyString(win.roomId)
        ? win.roomId
        : null;
  const roomList = Array.isArray(rooms) ? rooms : [];
  const roomObj =
    roomId === null
      ? null
      : (roomList.find((entry) => isPlainObject(entry) && entry.id === roomId) ??
        null);
  const room = valueOrNull(
    roomObj ? (roomObj.indoor_entity_id ?? roomObj.indoorEntityId) : null,
  );
  const indoorMap = isPlainObject(raw.indoor_entity_ids)
    ? raw.indoor_entity_ids
    : isPlainObject(raw.indoorEntityIds)
      ? raw.indoorEntityIds
      : {};
  const window =
    typeof windowId === "string" ? valueOrNull(indoorMap[windowId]) : null;

  let effective = null;
  let origin = null;
  if (window !== null) {
    effective = window;
    origin = "window";
  } else if (room !== null) {
    effective = room;
    origin = "room";
  } else if (global !== null) {
    effective = global;
    origin = "default";
  }
  return { global, room, window, effective, origin };
}
