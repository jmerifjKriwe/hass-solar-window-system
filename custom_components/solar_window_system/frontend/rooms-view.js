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
 * Canonical signal binding catalog for the "Signal-Entitäten" editor.
 *
 * Source of truth for the key set and source hints:
 * custom_components/solar_window_system/snapshot.py DEFAULT_SPECS
 * (and engine.model.Source); dhi has a backend spec but no default
 * entity id and is therefore optional. Labels are German UI text.
 *
 * Default entity ids are deliberately NOT duplicated here: get_config
 * carries the configured entity_ids map, and those values seed the
 * defaults argument of buildBindingRows. When the backend response
 * only carries configured keys, this catalog ensures every known key
 * still appears as an unbound (missing) row instead of disappearing.
 */
export const SIGNAL_BINDINGS = [
  {
    key: "ghi",
    label: "Globalstrahlung (GHI)",
    sourceHint: "MEASURED",
    optional: false,
  },
  {
    key: "dhi",
    label: "Diffusstrahlung (DHI, optional)",
    sourceHint: "MEASURED",
    optional: true,
  },
  {
    key: "temp_outdoor",
    label: "Außentemperatur",
    sourceHint: "MEASURED",
    optional: false,
  },
  {
    key: "wind_kmh",
    label: "Windgeschwindigkeit",
    sourceHint: "MEASURED",
    optional: false,
  },
  {
    key: "gust_kmh",
    label: "Windböen",
    sourceHint: "MEASURED",
    optional: false,
  },
  {
    key: "forecast_1h",
    label: "Temperaturprognose (1 h)",
    sourceHint: "FORECAST",
    optional: false,
  },
  {
    key: "forecast_2h",
    label: "Temperaturprognose (2 h)",
    sourceHint: "FORECAST",
    optional: false,
    attribute: "in_2h",
  },
  {
    key: "daily_high",
    label: "Tageshöchsttemperatur",
    sourceHint: "FORECAST",
    optional: false,
  },
  {
    key: "daily_high_peak_at",
    label: "Zeitpunkt Tageshöchstwert",
    sourceHint: "FORECAST",
    optional: false,
  },
  {
    key: "weather_warning",
    label: "Wetterwarnung",
    sourceHint: "EXTERNAL",
    optional: false,
  },
  {
    key: "maintenance",
    label: "Wartungsmodus",
    sourceHint: "EXTERNAL",
    optional: false,
  },
];

const BINDING_ENTITY_ID_PATTERN = /^[a-z_]+\.[a-z0-9_]+$/;

function bindingCatalogEntry(key) {
  return SIGNAL_BINDINGS.find((entry) => entry.key === key) ?? null;
}

function bindingSupportsAttribute(key) {
  const entry = bindingCatalogEntry(key);
  return typeof entry?.attribute === "string" && entry.attribute !== "";
}

function parseBindingValue(raw, supportsAttribute) {
  if (Array.isArray(raw)) {
    const entityId = typeof raw[0] === "string" ? raw[0].trim() : "";
    const rawAttribute = typeof raw[1] === "string" ? raw[1].trim() : "";
    return {
      entityId,
      attribute: supportsAttribute ? rawAttribute : "",
    };
  }
  if (typeof raw === "string") {
    return { entityId: raw.trim(), attribute: "" };
  }
  return { entityId: "", attribute: "" };
}

function readSignalState(statesLookup, entityId) {
  if (entityId === "" || statesLookup === null || statesLookup === undefined) {
    return undefined;
  }
  if (typeof statesLookup === "function") {
    return statesLookup(entityId);
  }
  if (
    typeof statesLookup === "object" &&
    !(statesLookup instanceof Map) &&
    Object.prototype.hasOwnProperty.call(statesLookup, entityId)
  ) {
    return statesLookup[entityId];
  }
  if (typeof statesLookup.get === "function") {
    return statesLookup.get(entityId);
  }
  return undefined;
}

function formatRelativeAge(timestamp, nowMs) {
  if (typeof timestamp !== "string" && typeof timestamp !== "number") {
    return "";
  }
  const parsed = typeof timestamp === "number" ? timestamp : Date.parse(timestamp);
  if (!Number.isFinite(parsed)) {
    return "";
  }
  const diffSeconds = Math.max(0, Math.floor((nowMs - parsed) / 1000));
  if (diffSeconds < 60) {
    return `vor ${diffSeconds} s`;
  }
  const minutes = Math.floor(diffSeconds / 60);
  if (minutes < 60) {
    return `vor ${minutes} min`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `vor ${hours} h`;
  }
  const days = Math.floor(hours / 24);
  return `vor ${days} ${days === 1 ? "Tag" : "Tagen"}`;
}

/**
 * Build display rows for the signal binding editor.
 *
 * entityIds is the draft entity_ids map (absent/null falls back to
 * defaults exactly like backend _parse_entity_ids(None)). defaults is
 * the configured map from get_config and also supplies extra keys to
 * list; a key absent from entityIds is shown as unbound (empty input,
 * status missing), never silently filled with a default value. states
 * is hass.states (plain object, Map, or lookup function); when absent
 * every status is "unknown". Returns [{key, label, entityId,
 * attribute, sourceHint, status, stateText, ageText}].
 */
export function buildBindingRows(entityIds, defaults, statesLookup, nowMs = Date.now()) {
  const defaultsMap = isPlainObject(defaults) ? defaults : {};
  const bindingMap = isPlainObject(entityIds) ? entityIds : defaultsMap;
  const keys = SIGNAL_BINDINGS.map((entry) => entry.key);
  for (const source of [defaultsMap, bindingMap]) {
    for (const key of Object.keys(source)) {
      if (!keys.includes(key)) {
        keys.push(key);
      }
    }
  }
  const statesAvailable =
    statesLookup !== null &&
    statesLookup !== undefined &&
    (typeof statesLookup === "object" || typeof statesLookup === "function");
  const now = typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now();
  return keys.map((key) => {
    const catalog = bindingCatalogEntry(key);
    const supportsAttribute = bindingSupportsAttribute(key);
    const rawValue = Object.prototype.hasOwnProperty.call(bindingMap, key)
      ? bindingMap[key]
      : undefined;
    const { entityId, attribute } = parseBindingValue(rawValue, supportsAttribute);
    const row = {
      key,
      label: catalog?.label ?? key,
      entityId,
      attribute,
      hasAttribute: supportsAttribute,
      attributePlaceholder: catalog?.attribute ?? "",
      optional: catalog?.optional === true,
      sourceHint: catalog?.sourceHint ?? "",
      status: "unknown",
      stateText: "",
      ageText: "",
    };
    if (!statesAvailable) {
      row.status = "unknown";
      return row;
    }
    if (entityId === "") {
      row.status = "missing";
      return row;
    }
    const stateObject = readSignalState(statesLookup, entityId);
    if (stateObject === null || stateObject === undefined) {
      row.status = "missing";
      return row;
    }
    const attributes = isPlainObject(stateObject.attributes) ? stateObject.attributes : {};
    const value = attribute === "" ? stateObject.state : attributes[attribute];
    const normalizedValue =
      typeof value === "string" ? value.trim().toLowerCase() : null;
    if (
      value === undefined ||
      value === null ||
      value === "" ||
      normalizedValue === "unavailable" ||
      normalizedValue === "unknown"
    ) {
      row.status = "unknown";
      return row;
    }
    const unit =
      typeof attributes.unit_of_measurement === "string" &&
      attributes.unit_of_measurement !== ""
        ? ` ${attributes.unit_of_measurement}`
        : "";
    row.status = "ok";
    row.stateText = `${String(value)}${unit}`;
    const timestamp =
      stateObject.last_reported !== undefined && stateObject.last_reported !== null
        ? stateObject.last_reported
        : stateObject.last_updated;
    row.ageText = formatRelativeAge(timestamp, now);
    return row;
  });
}

/**
 * Client-side shape check for a signal binding entity id. The backend
 * save_draft/parse_entry_data remains authoritative.
 * Returns {ok: true} or {ok: false, error}.
 */
export function validateBindingEntityId(value) {
  if (typeof value !== "string") {
    return { ok: false, error: "Entity-ID ist erforderlich." };
  }
  const trimmed = value.trim();
  if (trimmed === "") {
    return { ok: false, error: "Entity-ID ist erforderlich." };
  }
  if (!BINDING_ENTITY_ID_PATTERN.test(trimmed)) {
    return {
      ok: false,
      error: "Entity-ID muss die Form domain.entity haben (z. B. sensor.temperatur).",
    };
  }
  return { ok: true };
}

/**
 * Apply one binding edit to a draft config without mutating draft.
 * An empty entityId deletes the key from entity_ids (backend treats the
 * signal as missing). The attribute is stored only for keys whose
 * catalog entry supports one (forecast_2h); an empty attribute stores a
 * plain entity_id string. Returns a fresh draft object.
 */
export function applyBindingEdit(draft, key, entityId, attribute) {
  const next = isPlainObject(draft) ? clonePlainData(draft) : {};
  const current = isPlainObject(next.entity_ids) ? next.entity_ids : {};
  const nextIds = { ...current };
  const entity = typeof entityId === "string" ? entityId.trim() : "";
  if (entity === "") {
    delete nextIds[key];
  } else if (bindingSupportsAttribute(key)) {
    const attr = typeof attribute === "string" ? attribute.trim() : "";
    nextIds[key] = attr === "" ? entity : [entity, attr];
  } else {
    nextIds[key] = entity;
  }
  next.entity_ids = nextIds;
  return next;
}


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
 * response with a nested config). Rooms keep the entry's rooms array order
 * (the backend preserves that order, and the panel reorders/deletes rooms
 * in place); a window without a room_id or referencing an unknown room
 * counts as unassigned. Returns { rooms: [{id, name, indoorEntityId,
 * windowCount, overrideCount}], unassignedWindowCount }.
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


/** Same slug shape the backend enforces for window_id (_WINDOW_ID_RE). */
export const WINDOW_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;

/** Backend defaults for a newly created window (see config.py _parse_geometry). */
export const NEW_WINDOW_DEFAULT_TILT_DEG = 90;
export const NEW_WINDOW_DEFAULT_FRAME_WIDTH_M = 0.125;

/**
 * Build the <select> options for assigning a window to a room.
 * The first option is always "Kein Raum" (value ""). Room options are
 * sorted by display name and carry the room name as label. A current
 * room_id that is not present in the room list is kept as an explicit
 * "(unbekannt)" option so an invalid draft value never silently turns
 * into "Kein Raum".
 * Returns [{value, label, selected, unknown?}].
 */
export function buildRoomOptions(rooms, currentRoomId) {
  const current =
    typeof currentRoomId === "string" && currentRoomId !== "" ? currentRoomId : null;
  const roomList = Array.isArray(rooms) ? rooms : [];
  const byId = new Map();
  for (const room of roomList) {
    if (!isPlainObject(room) || !isNonEmptyString(room.id) || byId.has(room.id)) {
      continue;
    }
    const name =
      typeof room.name === "string" && room.name.trim() !== "" ? room.name : room.id;
    byId.set(room.id, {
      value: room.id,
      label: name,
      selected: current === room.id,
    });
  }
  const roomOptions = [...byId.values()].sort((a, b) => {
    const byName = a.label.localeCompare(b.label, "de");
    return byName !== 0 ? byName : a.value.localeCompare(b.value);
  });
  const options = [
    { value: "", label: "Kein Raum", selected: current === null },
    ...roomOptions,
  ];
  if (current !== null && !byId.has(current)) {
    options.push({
      value: current,
      label: `${current} (unbekannt)`,
      selected: true,
      unknown: true,
    });
  }
  return options;
}

function numberFieldState(value) {
  if (value === null || value === undefined) {
    return { missing: true, value: null };
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (trimmed === "") {
      return { missing: true, value: null };
    }
    const numeric = Number(trimmed);
    return { missing: false, value: Number.isFinite(numeric) ? numeric : NaN };
  }
  if (typeof value === "number") {
    return { missing: false, value: Number.isFinite(value) ? value : NaN };
  }
  return { missing: false, value: NaN };
}

function formatNumber(value) {
  return String(Number(value.toPrecision(12)));
}

function existingIdSet(existingWindowIds) {
  if (existingWindowIds instanceof Set) {
    return new Set(
      [...existingWindowIds].filter((entry) => typeof entry === "string"),
    );
  }
  const entries = Array.isArray(existingWindowIds) ? existingWindowIds : [];
  const ids = new Set();
  for (const entry of entries) {
    if (typeof entry === "string") {
      ids.add(entry);
    } else if (isPlainObject(entry) && typeof entry.window_id === "string") {
      ids.add(entry.window_id);
    }
  }
  return ids;
}

/**
 * Fast client-side validation for the "Fenster anlegen" form. Backend
 * save_draft/parse_entry_data remains authoritative; this only catches
 * the common shape mistakes early with per-field German messages.
 *
 * fields: {windowId, name, roomId, width, height, azimuth, tilt,
 *          ...optional layered snake_case fields}
 * existingWindowIds: iterable of current draft window ids (or window
 *                    objects carrying window_id)
 * options: {frameWidth?: number} (defaults to backend 0.125 m)
 * Returns {ok, errors} with camelCase keys (layered keys stay snake_case).
 */
export function validateNewWindow(fields, existingWindowIds, options = {}) {
  const source = isPlainObject(fields) ? fields : {};
  const errors = {};
  const windowId =
    typeof source.windowId === "string"
      ? source.windowId.trim()
      : String(source.windowId ?? "").trim();
  if (windowId === "") {
    errors.windowId = "Fenster-ID ist erforderlich.";
  } else if (!WINDOW_ID_PATTERN.test(windowId)) {
    errors.windowId =
      "Fenster-ID muss ein Slug sein ([A-Za-z0-9_-], Beginn alphanumerisch).";
  } else if (existingIdSet(existingWindowIds).has(windowId)) {
    errors.windowId = `Fenster-ID „${windowId}“ ist bereits vergeben.`;
  }

  let frameWidth = NEW_WINDOW_DEFAULT_FRAME_WIDTH_M;
  const optionFrame = isPlainObject(options) ? numberFieldState(options.frameWidth) : { missing: true };
  if (!optionFrame.missing && Number.isFinite(optionFrame.value) && optionFrame.value >= 0) {
    frameWidth = optionFrame.value;
  } else {
    const fieldFrame = numberFieldState(source.frameWidth);
    if (!fieldFrame.missing && Number.isFinite(fieldFrame.value) && fieldFrame.value >= 0) {
      frameWidth = fieldFrame.value;
    }
  }

  for (const [key, label] of [
    ["width", "Breite (m)"],
    ["height", "Höhe (m)"],
  ]) {
    const parsed = numberFieldState(source[key]);
    if (parsed.missing) {
      errors[key] = `${label} ist erforderlich.`;
    } else if (!Number.isFinite(parsed.value)) {
      errors[key] = `${label} muss eine Zahl sein.`;
    } else if (parsed.value <= 0) {
      errors[key] = `${label} muss größer als 0 sein.`;
    } else if (parsed.value <= 2 * frameWidth) {
      errors[key] =
        `${label} muss größer als die doppelte Rahmenbreite (` +
        `${formatNumber(2 * frameWidth)} m) sein.`;
    }
  }

  const azimuth = numberFieldState(source.azimuth);
  if (azimuth.missing) {
    errors.azimuth = "Azimut (°) ist erforderlich.";
  } else if (!Number.isFinite(azimuth.value)) {
    errors.azimuth = "Azimut (°) muss eine Zahl sein.";
  } else if (azimuth.value < 0 || azimuth.value > 360) {
    errors.azimuth = "Azimut (°) muss zwischen 0 und 360 liegen.";
  }

  const tilt = numberFieldState(source.tilt);
  if (!tilt.missing) {
    if (!Number.isFinite(tilt.value)) {
      errors.tilt = "Neigung (°) muss eine Zahl sein.";
    } else if (tilt.value < 0 || tilt.value > 90) {
      errors.tilt = "Neigung (°) muss zwischen 0 und 90 liegen.";
    }
  }

  for (const { field, label } of LAYERED_FIELDS) {
    const parsed = numberFieldState(source[field]);
    if (parsed.missing) {
      continue;
    }
    if (!Number.isFinite(parsed.value)) {
      errors[field] = `„${label}“ muss eine Zahl sein.`;
    } else if (field.startsWith("schwelle_") && parsed.value < 0) {
      errors[field] = `„${label}“ muss größer oder gleich 0 sein.`;
    }
  }

  return { ok: Object.keys(errors).length === 0, errors };
}

function clonePlainData(value) {
  return JSON.parse(JSON.stringify(value));
}

/**
 * Append a new window to a draft config without mutating draft or fields.
 * Optional empty name falls back to window_id, empty room leaves room_id
 * absent, empty layered fields stay absent (inherit room/default), and
 * tilt defaults to 90. Returns a fresh draft object.
 */
export function applyNewWindowToDraft(draft, fields) {
  const next = isPlainObject(draft) ? clonePlainData(draft) : {};
  if (!Array.isArray(next.windows)) {
    next.windows = [];
  }
  const source = isPlainObject(fields) ? fields : {};
  const windowId =
    typeof source.windowId === "string"
      ? source.windowId.trim()
      : String(source.windowId ?? "").trim();
  const rawName =
    typeof source.name === "string"
      ? source.name.trim()
      : String(source.name ?? "").trim();
  const name = rawName === "" ? windowId : rawName;
  const numericValue = (key, fallback) => {
    const parsed = numberFieldState(source[key]);
    if (parsed.missing || !Number.isFinite(parsed.value)) {
      return fallback;
    }
    return parsed.value;
  };
  const geometry = {
    window_id: windowId,
    azimuth_deg: numericValue("azimuth", 0),
    tilt_deg: numericValue("tilt", NEW_WINDOW_DEFAULT_TILT_DEG),
    width_m: numericValue("width", 0),
    height_m: numericValue("height", 0),
  };
  const frameWidth = numberFieldState(source.frameWidth);
  if (!frameWidth.missing && Number.isFinite(frameWidth.value)) {
    geometry.frame_width_m = frameWidth.value;
  }
  const win = { window_id: windowId, name, geometry };
  const roomId =
    typeof source.roomId === "string"
      ? source.roomId.trim()
      : String(source.roomId ?? "").trim();
  if (roomId !== "") {
    win.room_id = roomId;
  }
  for (const { field } of LAYERED_FIELDS) {
    const parsed = numberFieldState(source[field]);
    if (!parsed.missing && Number.isFinite(parsed.value)) {
      win[field] = parsed.value;
    }
  }
  next.windows.push(win);
  return next;
}


/**
 * Remove one window from a draft config without mutating draft.
 * Drops the window (with its room_id assignment) and the matching
 * indoor_entity_ids override. Duplicate or unknown ids are a no-op with
 * an error. Removing the last window is allowed (the list may be empty)
 * and returns a warning that the window list is now empty and the indoor
 * binding for that window is gone (global defaults are untouched; the
 * backend rejects indoor_entity_ids keys without a matching window).
 * Returns { ok, draft, warnings, error? }.
 */
export function removeWindowFromDraft(draft, windowId) {
  const next = isPlainObject(draft) ? clonePlainData(draft) : {};
  const id = typeof windowId === "string" ? windowId : "";
  const windows = Array.isArray(next.windows) ? next.windows : [];
  const matches = windows.filter(
    (win) => isPlainObject(win) && win.window_id === id,
  );
  if (id === "" || matches.length === 0) {
    return {
      ok: false,
      draft: next,
      warnings: [],
      error: `Fenster „${id}“ ist im Entwurf nicht vorhanden.`,
    };
  }
  if (matches.length > 1) {
    return {
      ok: false,
      draft: next,
      warnings: [],
      error: `Fenster-ID „${id}“ ist im Entwurf mehrfach vorhanden und kann nicht eindeutig entfernt werden.`,
    };
  }
  next.windows = windows.filter(
    (win) => !(isPlainObject(win) && win.window_id === id),
  );
  if (
    isPlainObject(next.indoor_entity_ids) &&
    Object.prototype.hasOwnProperty.call(next.indoor_entity_ids, id)
  ) {
    delete next.indoor_entity_ids[id];
  }
  const warnings = [];
  if (next.windows.length === 0) {
    warnings.push(
      "Es war das letzte Fenster: Die Fensterliste ist danach leer; die Indoor-Bindung und die fensterspezifischen Werte dieses Fensters entfallen (globale Standardwerte bleiben erhalten).",
    );
  }
  return { ok: true, draft: next, warnings };
}

/**
 * Delete a room from a draft config without mutating draft. The room is
 * removed from rooms; every window whose room_id references it keeps all
 * of its data and simply loses room_id (it becomes roomless, never
 * deleted). Unknown rooms are a no-op with an error.
 * Returns { ok, draft, error? }.
 */
export function deleteRoom(draft, roomId) {
  const next = isPlainObject(draft) ? clonePlainData(draft) : {};
  const rooms = Array.isArray(next.rooms) ? next.rooms : [];
  const id = typeof roomId === "string" ? roomId : "";
  if (id === "" || !rooms.some((room) => isPlainObject(room) && room.id === id)) {
    return {
      ok: false,
      draft: next,
      error: `Raum „${id}“ ist im Entwurf nicht vorhanden.`,
    };
  }
  next.rooms = rooms.filter((room) => !(isPlainObject(room) && room.id === id));
  if (Array.isArray(next.windows)) {
    for (const win of next.windows) {
      if (isPlainObject(win) && win.room_id === id) {
        delete win.room_id;
      }
    }
  }
  return { ok: true, draft: next };
}

/**
 * Move a room one position up (-1) or down (+1) in the draft's rooms
 * array without mutating draft. The backend preserves rooms array order,
 * so this order is what persists. Boundary moves are a no-op (ok true,
 * moved false); unknown rooms or other deltas error.
 * Returns { ok, draft, moved, error? }.
 */
export function moveRoom(draft, roomId, delta) {
  const next = isPlainObject(draft) ? clonePlainData(draft) : {};
  const rooms = Array.isArray(next.rooms) ? next.rooms : [];
  const id = typeof roomId === "string" ? roomId : "";
  if (delta !== -1 && delta !== 1) {
    return {
      ok: false,
      draft: next,
      moved: false,
      error: "Raum-Reihenfolge kann nur um eine Position verschoben werden.",
    };
  }
  const index = rooms.findIndex((room) => isPlainObject(room) && room.id === id);
  if (index === -1) {
    return {
      ok: false,
      draft: next,
      moved: false,
      error: `Raum „${id}“ ist im Entwurf nicht vorhanden.`,
    };
  }
  const target = index + delta;
  if (target < 0 || target >= rooms.length) {
    return { ok: true, draft: next, moved: false };
  }
  const reordered = [...rooms];
  const [entry] = reordered.splice(index, 1);
  reordered.splice(target, 0, entry);
  next.rooms = reordered;
  return { ok: true, draft: next, moved: true };
}

/**
 * Deterministic room-id slug mirroring Home Assistant entity-id slugify
 * for the characters relevant here: lowercase, umlauts/diacritics
 * stripped to their base letter (ä->a, ö->o, ü->u), ß->ss, runs of
 * non-alphanumerics collapsed to "_" and trimmed. Empty when nothing
 * usable remains.
 */
export function slugifyRoomName(value) {
  if (typeof value !== "string") {
    return "";
  }
  const lowered = value.trim().toLowerCase();
  if (lowered === "") {
    return "";
  }
  return lowered
    .replace(/ß/g, "ss")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

/**
 * Derive rooms from window names (prefix before the first " - ") and
 * assign each matching window a room_id, without mutating inputs.
 *
 * Room name is the trimmed prefix; room id is slugifyRoomName(prefix).
 * Existing rooms matched by id are reused (including their name and
 * bindings) and are never duplicated. Duplicate prefixes share one room;
 * distinct prefixes that slug to the same new id reuse that room and
 * emit a warning. Windows without " - " (or with an empty prefix) keep
 * their existing room_id untouched; an unusable prefix (slug empty)
 * leaves the window unchanged with a warning. New rooms are appended
 * after existing rooms in
 * first-seen order and carry indoor_entity_id: null, overrides: {}.
 * Returns { rooms, windows, warnings }.
 */
export function deriveRoomsFromWindows(windows, existingRooms) {
  const windowsList = Array.isArray(windows) ? clonePlainData(windows) : [];
  const existingList = Array.isArray(existingRooms)
    ? clonePlainData(existingRooms)
    : [];
  const rooms = existingList.map((room) => room);
  const byId = new Map();
  for (const room of rooms) {
    if (isPlainObject(room) && isNonEmptyString(room.id) && !byId.has(room.id)) {
      byId.set(room.id, room);
    }
  }
  const createdPrefixById = new Map();
  const warnings = [];
  const derivedWindows = windowsList.map((rawWindow) => {
    const win = rawWindow;
    if (!isPlainObject(win)) {
      return win;
    }
    const name = typeof win.name === "string" ? win.name : "";
    const separatorIndex = name.indexOf(" - ");
    if (separatorIndex <= 0) {
      return win;
    }
    const prefix = name.slice(0, separatorIndex).trim();
    if (prefix === "") {
      return win;
    }
    const slug = slugifyRoomName(prefix);
    if (slug === "") {
      warnings.push(
        `Fenster „${typeof win.window_id === "string" ? win.window_id : name}“: Raum-Präfix „${prefix}“ ergibt keine gültige Raum-ID; Fenster bleibt ohne Raum.`,
      );
      return win;
    }
    if (!byId.has(slug)) {
      const room = {
        id: slug,
        name: prefix,
        indoor_entity_id: null,
        overrides: {},
      };
      rooms.push(room);
      byId.set(slug, room);
      createdPrefixById.set(slug, prefix);
    } else if (
      createdPrefixById.has(slug) &&
      createdPrefixById.get(slug) !== prefix
    ) {
      warnings.push(
        `Raum-ID „${slug}“ entsteht aus mehreren Präfixen; „${prefix}“ wird dem Raum „${createdPrefixById.get(slug)}“ zugeordnet.`,
      );
    }
    win.room_id = slug;
    return win;
  });
  return { rooms, windows: derivedWindows, warnings };
}
