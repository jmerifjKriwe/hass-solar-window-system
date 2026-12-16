// Solar Window System sidebar panel element (vanilla, no framework).
//
// Home Assistant creates this element for the registered sidebar panel
// and hands it the `hass` object (property setter) plus the panel
// config registered in panel.py (property `config`, carrying the
// entry_id). The element polls the backend get_state command through
// api.js over hass.connection.sendMessagePromise and renders the live
// window overview, per-window explanatory diagrams (facade, rule
// chain, day chart) and the draft edit view. Every decision, threshold
// and changed interval shown here comes from the backend; this file
// only maps backend results to display text and edits a client copy
// of the config that the backend validates on save/preview/apply.
// Labels must state plainly that previews on the draft run against a
// copy of the live state ("Vorschau mit aktuellem Zustand"). No CDN,
// no build step.
//
// Intra-frontend imports carry the manifest version as ?v=<version>:
// panel.py registers this module with that query, and the version is
// read back from import.meta.url so every lazily imported sibling
// module is requested with the same version. Without a version query
// (mock harness, tests) the imports fall back to plain relative URLs.

export const PANEL_ELEMENT_NAME = "solar-window-system-panel";

const VERSION = new URL(import.meta.url).searchParams.get("v");
const versioned = (file) =>
  `./${file}${VERSION ? `?v=${encodeURIComponent(VERSION)}` : ""}`;

let depsPromise = null;

function loadDeps() {
  if (!depsPromise) {
    const promise = Promise.all([
      import(versioned("api.js")),
      import(versioned("window-view.js")),
      import(versioned("debug-view.js")),
      import(versioned("config-diagram.js")),
      import(versioned("rule-diagram.js")),
      import(versioned("day-chart.js")),
      import(versioned("simulation-view.js")),
      import(versioned("rooms-view.js")),
      import(versioned("styles.js")),
    ]).then(
      ([
        api,
        windowView,
        debugView,
        configDiagram,
        ruleDiagram,
        dayChart,
        simulationView,
        roomsView,
        styles,
      ]) => ({
        createApi: api.createApi,
        resolveEntryId: api.resolveEntryId,
        mergeImportDraft: api.mergeImportDraft,
        buildWindowRows: windowView.buildWindowRows,
        buildReloadRequiredBanner: windowView.buildReloadRequiredBanner,
        qualityLabel: windowView.qualityLabel,
        escapeHtml: windowView.escapeHtml,
        EDITABLE_WINDOW_FIELDS: windowView.EDITABLE_WINDOW_FIELDS,
        getWindowFieldValue: windowView.getWindowFieldValue,
        setWindowFieldValue: windowView.setWindowFieldValue,
        shouldShowImportSection: windowView.shouldShowImportSection,
        resolveFocusRestore: windowView.resolveFocusRestore,
        selectionRangeForRestore: windowView.selectionRangeForRestore,
        buildConditionRows: debugView.buildConditionRows,
        formatConditionValue: debugView.formatConditionValue,
        buildFacadeDiagram: configDiagram.buildFacadeDiagram,
        renderFacadeDiagram: configDiagram.renderFacadeDiagram,
        buildRuleDiagram: ruleDiagram.buildRuleDiagram,
        renderRuleDiagram: ruleDiagram.renderRuleDiagram,
        buildDayChart: dayChart.buildDayChart,
        renderDayChart: dayChart.renderDayChart,
        buildComparisonModel: simulationView.buildComparisonModel,
        renderComparisonHtml: simulationView.renderComparisonHtml,
        buildSimulationRequest: simulationView.buildSimulationRequest,
        summarizeSimulationResult: simulationView.summarizeSimulationResult,
        renderSimulationResultHtml: simulationView.renderSimulationResultHtml,
        LAYERED_FIELDS: roomsView.LAYERED_FIELDS,
        ORIGIN_LABELS: roomsView.ORIGIN_LABELS,
        SIGNAL_BINDINGS: roomsView.SIGNAL_BINDINGS,
        buildBindingRows: roomsView.buildBindingRows,
        applyBindingEdit: roomsView.applyBindingEdit,
        validateBindingEntityId: roomsView.validateBindingEntityId,
        buildRoomRows: roomsView.buildRoomRows,
        buildRoomOptions: roomsView.buildRoomOptions,
        validateNewWindow: roomsView.validateNewWindow,
        applyNewWindowToDraft: roomsView.applyNewWindowToDraft,
        removeWindowFromDraft: roomsView.removeWindowFromDraft,
        deleteRoom: roomsView.deleteRoom,
        moveRoom: roomsView.moveRoom,
        deriveRoomsFromWindows: roomsView.deriveRoomsFromWindows,
        buildLayeredFieldRows: roomsView.buildLayeredFieldRows,
        buildIndoorLevels: roomsView.buildIndoorLevels,
        resolveWindowOriginState: roomsView.resolveWindowOriginState,
        resolveIndoorLevelState: roomsView.resolveIndoorLevelState,
        deriveOriginsForWindow: roomsView.deriveOriginsForWindow,
        PANEL_CSS: styles.PANEL_CSS,
      }),
    );
    depsPromise = promise;
    // Clear the cached promise on rejection so a later retry can
    // reload the deps instead of reusing a permanently rejected one.
    promise.catch(() => {
      if (depsPromise === promise) {
        depsPromise = null;
      }
    });
  }
  return depsPromise;
}

function escapeHtmlFallback(value) {
  if (value === null || value === undefined) {
    return "";
  }
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function clonePlain(value) {
  return value === null || value === undefined
    ? value
    : JSON.parse(JSON.stringify(value));
}

function todayLocal() {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

class SolarWindowSystemPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._config = null;
    this._deps = null;
    this._api = null;
    this._entryId = null;
    this._state = null;
    this._error = null;
    this._rows = [];
    this._expanded = new Set();
    this._connected = false;
    this._started = false;
    this._configData = null;
    this._configRevision = null;
    this._windowNames = {};
    this._configLoading = null;
    this._dayCharts = {};
    this._dayChartErrors = {};
    this._editing = null;
    this._settingsEdit = null;
    this._firstImport = null;
    this._highlightField = null;
    this._focusField = null;
    this._debounceTimer = null;
    this._settingsDebounceTimer = null;
    this._editSeq = 0;
    this._settingsSeq = 0;
    this._simulation = {
      source: "recorder",
      configSource: "active",
      // Naive LOCAL picker values for the datetime-local inputs;
      // buildSimulationRequest converts them to aware UTC ISO (I4).
      start: `${todayLocal()}T00:00`,
      end: `${todayLocal()}T23:59`,
      manualText: "[]",
      status: "idle",
      result: null,
      fieldErrors: {},
      jobId: null,
      running: false,
    };
    this.shadowRoot.addEventListener("click", (event) => this._onClick(event));
    this.shadowRoot.addEventListener("input", (event) => this._onInput(event));
    this.shadowRoot.addEventListener("change", (event) => this._onChange(event));
    this.shadowRoot.addEventListener("focusin", (event) => this._onFocusIn(event));
  }

  set hass(hass) {
    this._hass = hass;
    this._maybeStart();
  }

  get hass() {
    return this._hass;
  }

  set config(config) {
    this._config = config;
    this._maybeStart();
  }

  get config() {
    return this._config;
  }

  connectedCallback() {
    this._connected = true;
    this._maybeStart();
  }

  disconnectedCallback() {
    this._connected = false;
    this._api?.stopPolling();
    this._api = null;
    this._started = false;
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
    if (this._settingsDebounceTimer !== null) {
      clearTimeout(this._settingsDebounceTimer);
      this._settingsDebounceTimer = null;
    }
  }

  // Entry resolution comes from the panel config only (set by Home
  // Assistant from panel.py registration, see resolveEntryId in
  // api.js). Without an entry_id the panel renders its
  // not-configured message instead of polling anything.
  _resolveEntryId() {
    return this._deps ? this._deps.resolveEntryId(this._config) : null;
  }

  async _maybeStart() {
    if (!this._connected || !this._hass || this._started) {
      return;
    }
    this._started = true;
    try {
      this._deps = await loadDeps();
    } catch (err) {
      this._started = false;
      this._renderPlain(
        `Module konnten nicht geladen werden: ${err?.message ?? err}`,
        "banner-error",
      );
      return;
    }
    if (!this._connected) {
      this._started = false;
      return;
    }
    const entryId = this._resolveEntryId();
    if (!entryId) {
      this._started = false;
      this._renderNotConfigured();
      return;
    }
    this._entryId = entryId;
    this.shadowRoot.innerHTML = `<style>${this._deps.PANEL_CSS}</style><div class="loading">Wird geladen…</div>`;
    this._api = this._deps.createApi((msg) => {
      const hass = this._hass;
      if (!hass?.connection?.sendMessagePromise) {
        return Promise.reject(new Error("Keine HA-Verbindung verfügbar"));
      }
      return hass.connection.sendMessagePromise(msg);
    });
    void this._loadConfig(entryId);
    this._api.startPolling(
      entryId,
      (state) => {
        this._state = state;
        this._error = null;
        if (
          state &&
          typeof state.revision === "number" &&
          this._configRevision !== null &&
          state.revision !== this._configRevision &&
          !this._renderBlocked()
        ) {
          void this._loadConfig(entryId);
        }
        // I4: while editing, skip the full poll re-render so typed
        // text/focus in the editor survive the 5s poll. The fresh
        // state is kept in this._state; the editor refreshes via its
        // own preview flow and renders on close/apply/discard. The
        // zero-window first-import section is protected the same way.
        if (!this._renderBlocked()) {
          this._render();
        }
      },
      {
        onError: (err) => {
          this._error = err;
          this._renderError();
        },
      },
    );
  }

  /** Load get_config: window names for the live view + editor cache. */
  async _loadConfig(entryId) {
    if (!this._api || !entryId) {
      return null;
    }
    if (this._configLoading) {
      return this._configLoading;
    }
    this._configLoading = (async () => {
      try {
        const result = await this._api.getConfig(entryId);
        if (result && !result.error) {
          this._configData = result;
          if (
            (result.draft === null || result.draft === undefined) &&
            this._simulation?.configSource === "draft"
          ) {
            // No draft anymore: a stale "Entwurf" select would run against
            // nothing (the backend rejects it), so fall back to active.
            this._simulation.configSource = "active";
          }
          this._configRevision =
            typeof result.revision === "number" ? result.revision : null;
          const names = {};
          for (const win of result.config?.windows ?? []) {
            if (win?.window_id && typeof win.name === "string" && win.name) {
              names[win.window_id] = win.name;
            }
          }
          this._windowNames = names;
        }
        return result;
      } catch {
        return null;
      } finally {
        this._configLoading = null;
      }
    })();
    const result = await this._configLoading;
    if (this._state && !this._renderBlocked()) {
      this._render();
    }
    return result;
  }

  _activeWindowConfig(windowId) {
    const windows = this._configData?.config?.windows;
    if (!Array.isArray(windows)) {
      return null;
    }
    return windows.find((w) => w.window_id === windowId) ?? null;
  }

  _traceWindow(windowId) {
    const windows = this._state?.last_result?.windows;
    if (!windows || typeof windows !== "object") {
      return null;
    }
    return windows[windowId] ?? null;
  }

  // --- events -------------------------------------------------------

  _onClick(event) {
    const target = event.target?.closest?.("button");
    if (!target) {
      return;
    }
    if (target.hasAttribute("data-edit-window")) {
      void this._openEditor(target.getAttribute("data-edit-window"));
      return;
    }
    if (target.hasAttribute("data-settings-edit")) {
      void this._openSettingsEditor();
      return;
    }
    if (target.hasAttribute("data-edit-room")) {
      void this._openRoomEditor(target.getAttribute("data-edit-room"));
      return;
    }
    if (target.hasAttribute("data-add-room")) {
      void this._addRoom();
      return;
    }
    if (target.hasAttribute("data-add-window")) {
      void this._openNewWindowForm();
      return;
    }
    if (target.hasAttribute("data-remove-window")) {
      this._requestRemoveWindow();
      return;
    }
    if (target.hasAttribute("data-remove-window-confirm")) {
      void this._confirmRemoveWindow();
      return;
    }
    if (target.hasAttribute("data-remove-window-cancel")) {
      this._cancelRemoveWindow();
      return;
    }
    if (target.hasAttribute("data-move-room-up")) {
      void this._moveRoom(target.getAttribute("data-move-room-up"), -1);
      return;
    }
    if (target.hasAttribute("data-move-room-down")) {
      void this._moveRoom(target.getAttribute("data-move-room-down"), 1);
      return;
    }
    if (target.hasAttribute("data-delete-room")) {
      this._requestDeleteRoom(target.getAttribute("data-delete-room"));
      return;
    }
    if (target.hasAttribute("data-confirm-delete-room")) {
      void this._confirmDeleteRoom(target.getAttribute("data-confirm-delete-room"));
      return;
    }
    if (target.hasAttribute("data-cancel-delete-room")) {
      this._cancelDeleteRoom();
      return;
    }
    if (target.hasAttribute("data-new-window-submit")) {
      void this._submitNewWindow();
      return;
    }
    if (target.hasAttribute("data-new-window-cancel")) {
      this._cancelNewWindowForm();
      return;
    }
    if (target.hasAttribute("data-settings-apply")) {
      void this._applySettingsDraft();
      return;
    }
    if (target.hasAttribute("data-settings-discard")) {
      void this._discardSettingsDraft();
      return;
    }
    if (target.hasAttribute("data-settings-reload-config")) {
      void this._reloadSettingsConfig();
      return;
    }
    if (target.hasAttribute("data-day-window")) {
      void this._toggleDayChart(target.getAttribute("data-day-window"));
      return;
    }
    if (target.hasAttribute("data-apply-draft")) {
      void this._applyDraft();
      return;
    }
    if (target.hasAttribute("data-discard-draft")) {
      void this._discardDraft();
      return;
    }
    if (target.hasAttribute("data-reload-config")) {
      void this._reloadConfigInEditor();
      return;
    }
    if (target.hasAttribute("data-reload-integration")) {
      void this._reloadIntegration();
      return;
    }
    if (target.hasAttribute("data-import-apply")) {
      this._applyImport();
      return;
    }
    if (target.hasAttribute("data-first-import-apply")) {
      void this._applyFirstImport();
      return;
    }
    if (target.hasAttribute("data-first-apply")) {
      void this._applyFirstDraft();
      return;
    }
    if (target.hasAttribute("data-first-discard")) {
      void this._discardFirstImport();
      return;
    }
    if (target.hasAttribute("data-first-reload-config")) {
      void this._reloadFirstConfig();
      return;
    }
    if (target.hasAttribute("data-sim-run")) {
      void this._runSimulation();
      return;
    }
    if (target.hasAttribute("data-sim-cancel")) {
      void this._cancelSimulation();
      return;
    }
    if (target.hasAttribute("data-calibrate-thermal")) {
      void this._calibrateThermal();
      return;
    }
    const button = target.closest?.("button[data-window-index]");
    if (!button) {
      return;
    }
    const key = `${button.dataset.windowIndex}:${button.dataset.ruleIndex}`;
    if (this._expanded.has(key)) {
      this._expanded.delete(key);
    } else {
      this._expanded.add(key);
    }
    if (this._state) {
      this._render();
    }
  }

  _onInput(event) {
    const firstTextarea = event.target?.closest?.("textarea[data-import-first-text]");
    if (firstTextarea) {
      this._ensureFirstImport().importText = firstTextarea.value;
      return;
    }
    const textarea = event.target?.closest?.("textarea[data-import-text]");
    if (textarea) {
      if (this._editing) {
        this._editing.importText = textarea.value;
      }
      return;
    }
    const simManual = event.target?.closest?.("textarea[data-sim-manual]");
    if (simManual && this._simulation) {
      this._simulation.manualText = simManual.value;
      return;
    }
    const simField = event.target?.closest?.("[data-sim-field]");
    if (simField && this._simulation) {
      const simName = simField.getAttribute("data-sim-field");
      if (simName) {
        this._simulation[simName] = simField.value;
      }
      return;
    }
    const defaultField = event.target?.closest?.("input[data-default-field]");
    if (defaultField) {
      void this._onDefaultInputValue(
        defaultField.getAttribute("data-default-field"),
        defaultField.value,
      );
      return;
    }
    const globalIndoor = event.target?.closest?.("input[data-global-indoor]");
    if (globalIndoor) {
      void this._onGlobalIndoorInput(globalIndoor.value);
      return;
    }
    const bindingEntity = event.target?.closest?.("input[data-binding-entity]");
    if (bindingEntity) {
      this._rememberBindingTyping(
        "entity",
        bindingEntity.getAttribute("data-binding-entity"),
        bindingEntity.value,
      );
      return;
    }
    const bindingAttribute = event.target?.closest?.("input[data-binding-attribute]");
    if (bindingAttribute) {
      this._rememberBindingTyping(
        "attribute",
        bindingAttribute.getAttribute("data-binding-attribute"),
        bindingAttribute.value,
      );
      return;
    }
    const newWindowField = event.target?.closest?.("[data-new-window-field]");
    if (newWindowField && this._settingsEdit?.newWindow) {
      this._onNewWindowField(
        newWindowField.getAttribute("data-new-window-field"),
        newWindowField.value,
      );
      return;
    }
    const roomField = event.target?.closest?.("input[data-room-field]");
    if (roomField && this._settingsEdit) {
      this._onRoomFieldInput(roomField.getAttribute("data-room-field"), roomField.value);
      return;
    }
    const roomOverride = event.target?.closest?.("input[data-room-override]");
    if (roomOverride && this._settingsEdit) {
      this._onRoomOverrideInput(roomOverride);
      return;
    }
    const windowOverride = event.target?.closest?.("input[data-window-override]");
    if (windowOverride && this._editing) {
      this._onWindowOverrideInput(windowOverride);
      return;
    }
    const windowIndoor = event.target?.closest?.("input[data-window-indoor]");
    if (windowIndoor && this._editing) {
      this._onWindowIndoorInput(windowIndoor.value);
      return;
    }
    const input = event.target?.closest?.("input[data-edit-field]");
    if (!input || !this._editing) {
      return;
    }
    const deps = this._deps;
    const field = input.getAttribute("data-edit-field");
    const descriptor = deps.EDITABLE_WINDOW_FIELDS.find((f) => f.field === field);
    const draftWindow = this._draftWindow();
    if (!draftWindow || !descriptor) {
      return;
    }
    this._highlightField = descriptor.highlight;
    this._focusField = field;
    const raw = input.value.trim();
    const value = Number(raw);
    if (raw === "" || !Number.isFinite(value)) {
      this._editing.error = `Ungültiger Wert für „${descriptor.label}“.`;
      this._render();
      return;
    }
    deps.setWindowFieldValue(draftWindow, field, value);
    this._markWindowDraftEdited(this._editing);
    this._editing.error = null;
    this._scheduleRefresh();
  }

  _onChange(event) {
    const deriveCheckbox = event.target?.closest?.("[data-import-derive-rooms]");
    if (deriveCheckbox) {
      const fi = this._ensureFirstImport();
      fi.deriveRooms = deriveCheckbox.checked !== false;
      return;
    }
    const windowRoom = event.target?.closest?.("select[data-window-room]");
    if (windowRoom && this._editing) {
      this._setWindowRoom(windowRoom.value);
      return;
    }
    const bindingEntity = event.target?.closest?.("input[data-binding-entity]");
    if (bindingEntity) {
      void this._onBindingEntityInput(
        bindingEntity.getAttribute("data-binding-entity"),
        bindingEntity.value,
      );
      return;
    }
    const bindingAttribute = event.target?.closest?.("input[data-binding-attribute]");
    if (bindingAttribute) {
      void this._onBindingAttributeInput(
        bindingAttribute.getAttribute("data-binding-attribute"),
        bindingAttribute.value,
      );
      return;
    }
    const newWindowField = event.target?.closest?.("[data-new-window-field]");
    if (newWindowField && this._settingsEdit?.newWindow) {
      this._onNewWindowField(
        newWindowField.getAttribute("data-new-window-field"),
        newWindowField.value,
      );
      return;
    }
    const simField = event.target?.closest?.("[data-sim-field]");
    if (!simField || !this._simulation) {
      return;
    }
    const field = simField.getAttribute("data-sim-field");
    if (!field) {
      return;
    }
    this._simulation[field] = simField.value;
    if (field === "source") {
      this._render();
    }
  }

  _onFocusIn(event) {
    const overrideInput = event.target?.closest?.("input[data-window-override]");
    if (overrideInput && this._editing) {
      const field = overrideInput.getAttribute("data-window-override");
      const descriptor = this._deps.LAYERED_FIELDS.find((f) => f.field === field);
      if (!descriptor) {
        return;
      }
      if (this._highlightField !== descriptor.highlight) {
        this._highlightField = descriptor.highlight;
        this._focusField = null;
        this._render();
      }
      return;
    }
    const input = event.target?.closest?.("input[data-edit-field]");
    if (!input || !this._editing) {
      return;
    }
    const field = input.getAttribute("data-edit-field");
    const descriptor = this._deps.EDITABLE_WINDOW_FIELDS.find((f) => f.field === field);
    if (!descriptor) {
      return;
    }
    if (this._highlightField !== descriptor.highlight) {
      this._highlightField = descriptor.highlight;
      this._focusField = field;
      this._render();
    }
  }

  _scheduleRefresh() {
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
    }
    this._debounceTimer = setTimeout(() => {
      this._debounceTimer = null;
      void this._refreshPreview();
    }, 400);
  }


  _layerMetaFromResponse(response) {
    if (!response || typeof response !== "object") {
      return null;
    }
    const origins =
      response.origins && typeof response.origins === "object" ? response.origins : null;
    const effectiveIndoor =
      response.effective_indoor && typeof response.effective_indoor === "object"
        ? response.effective_indoor
        : null;
    const indoorOrigins =
      response.indoor_origins && typeof response.indoor_origins === "object"
        ? response.indoor_origins
        : null;
    if (!origins && !effectiveIndoor && !indoorOrigins) {
      return null;
    }
    return {
      origins: origins ? clonePlain(origins) : null,
      effective_indoor: effectiveIndoor ? clonePlain(effectiveIndoor) : null,
      indoor_origins: indoorOrigins ? clonePlain(indoorOrigins) : null,
      source: "backend",
    };
  }

  _activeLayerMeta() {
    if (!this._configData) {
      return null;
    }
    const meta = this._layerMetaFromResponse({
      origins: this._configData.origins,
      effective_indoor: this._configData.effective_indoor,
      indoor_origins: this._configData.indoor_origins,
    });
    return meta;
  }

  _applyLayerMeta(edit, response) {
    if (!edit) {
      return false;
    }
    const meta = this._layerMetaFromResponse(response);
    if (!meta) {
      return false;
    }
    edit.layerMeta = {
      origins: meta.origins ?? edit.layerMeta?.origins ?? null,
      effective_indoor:
        meta.effective_indoor ?? edit.layerMeta?.effective_indoor ?? null,
      indoor_origins: meta.indoor_origins ?? edit.layerMeta?.indoor_origins ?? null,
      source: "backend",
    };
    return true;
  }

  _rememberDraft(payload, response) {
    if (this._configData && payload && typeof payload === "object") {
      this._configData.draft = clonePlain(payload);
      this._configData.draftMeta = this._layerMetaFromResponse(response);
    }
  }

  _revertUnresolvedDefaults(edit, message) {
    if (!edit?.pendingDefaultReverts || typeof edit.pendingDefaultReverts !== "object") {
      return;
    }
    const pending = Object.entries(edit.pendingDefaultReverts);
    if (pending.length === 0) {
      return;
    }
    const text = String(message ?? "");
    const defaults =
      edit.draftConfig?.defaults &&
      typeof edit.draftConfig.defaults === "object" &&
      !Array.isArray(edit.draftConfig.defaults)
        ? edit.draftConfig.defaults
        : null;
    if (!defaults) {
      return;
    }
    // The backend parser fails fast on the first unresolvable layered
    // field, so one message may name only one of several deleted defaults.
    // Once an unresolved-default error touches any pending deletion, restore
    // every pending default in the same pass so the draft is valid again.
    const mentionsPending = pending.some(([field]) => text.includes(field));
    const unresolvedDefault = /missing and no room\/default provides it/i.test(text);
    if (!mentionsPending && !unresolvedDefault) {
      return;
    }
    for (const [field, previous] of pending) {
      defaults[field] = previous;
      delete edit.pendingDefaultReverts[field];
    }
  }

  _markWindowDraftEdited(edit) {
    if (edit) {
      edit.layerMeta = null;
    }
    this._editSeq += 1;
  }

  _markSettingsDraftEdited(edit) {
    if (edit) {
      edit.layerMeta = null;
    }
    this._settingsSeq += 1;
  }

  _sameWindowPayload(edit, payload) {
    if (!edit || this._editing !== edit) {
      return false;
    }
    return JSON.stringify(this._draftPayload()) === JSON.stringify(payload);
  }

  _sameSettingsPayload(edit, payload) {
    if (!edit || this._settingsEdit !== edit) {
      return false;
    }
    const current = clonePlain(edit.draftConfig) ?? {};
    delete current.revision;
    return JSON.stringify(current) === JSON.stringify(payload);
  }

  _selectedRoom(edit) {
    const rooms = edit?.draftConfig?.rooms;
    if (!Array.isArray(rooms)) {
      return null;
    }
    return rooms.find((room) => room?.id === edit.selectedRoomId) ?? null;
  }

  _nextRoomId(draftConfig) {
    const rooms = Array.isArray(draftConfig?.rooms) ? draftConfig.rooms : [];
    const used = new Set(rooms.map((room) => room?.id).filter((id) => typeof id === "string"));
    for (let index = 1; index < 1000; index += 1) {
      const candidate = `raum-${index}`;
      if (!used.has(candidate)) {
        return candidate;
      }
    }
    return `raum-${Date.now()}`;
  }

  async _ensureSettingsEdit() {
    if (this._settingsEdit) {
      return this._settingsEdit;
    }
    if (!this._api || !this._entryId) {
      return null;
    }
    if (this._editing) {
      const flushed = await this._flushWindowEditor();
      if (!flushed) {
        return null;
      }
      this._editing = null;
    }
    if (!this._configData) {
      await this._loadConfig(this._entryId);
    }
    const hasDraft =
      this._configData?.draft !== null && this._configData?.draft !== undefined;
    const base = hasDraft ? this._configData.draft : this._configData?.config;
    if (!base) {
      return null;
    }
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
    this._settingsEdit = {
      draftConfig: clonePlain(base),
      baseKind: hasDraft ? "draft" : "active",
      layerMeta: hasDraft
        ? (this._configData?.draftMeta ?? null)
        : this._activeLayerMeta(),
      pendingDefaultReverts: {},
      bindingInputs: { entity: {}, attribute: {} },
      baseRevision:
        typeof this._configRevision === "number"
          ? this._configRevision
          : (this._state?.revision ?? 0),
      selectedRoomId: null,
      roomDeleteConfirmId: null,
      newWindow: null,
      preview: null,
      error: null,
      notice: null,
      conflictRevision: null,
      reloadRequired: false,
    };
    this._highlightField = null;
    this._focusField = null;
    return this._settingsEdit;
  }

  async _onGlobalIndoorInput(value) {
    const hadEdit = !!this._settingsEdit;
    const edit = await this._ensureSettingsEdit();
    if (!edit) {
      return;
    }
    const defaults =
      edit.draftConfig.defaults &&
      typeof edit.draftConfig.defaults === "object" &&
      !Array.isArray(edit.draftConfig.defaults)
        ? edit.draftConfig.defaults
        : {};
    const trimmed = String(value ?? "").trim();
    if (trimmed === "") {
      delete defaults.indoor_entity_id;
    } else {
      defaults.indoor_entity_id = trimmed;
    }
    edit.draftConfig.defaults = defaults;
    this._markSettingsDraftEdited(edit);
    const hadError = !!edit.error;
    edit.error = null;
    if (!hadEdit || hadError) {
      this._render();
    }
    this._scheduleSettingsRefresh();
  }

  _bindingRow(edit, key) {
    const entityIds = edit?.draftConfig?.entity_ids;
    const rows = this._deps.buildBindingRows(entityIds, entityIds, undefined);
    return rows.find((row) => row.key === key) ?? null;
  }

  _storeBindingPending(edit, kind, key, value) {
    if (!edit || typeof key !== "string" || key === "") {
      return;
    }
    if (
      !edit.bindingInputs ||
      typeof edit.bindingInputs !== "object" ||
      Array.isArray(edit.bindingInputs)
    ) {
      edit.bindingInputs = { entity: {}, attribute: {} };
    }
    if (
      !edit.bindingInputs[kind] ||
      typeof edit.bindingInputs[kind] !== "object" ||
      Array.isArray(edit.bindingInputs[kind])
    ) {
      edit.bindingInputs[kind] = {};
    }
    edit.bindingInputs[kind][key] = String(value ?? "");
  }

  _clearBindingPending(edit, kind, key) {
    const bucket = edit?.bindingInputs?.[kind];
    if (bucket && typeof bucket === "object" && Object.prototype.hasOwnProperty.call(bucket, key)) {
      delete bucket[key];
    }
  }

  _bindingPendingValue(edit, kind, key) {
    const bucket = edit?.bindingInputs?.[kind];
    if (!bucket || typeof bucket !== "object") {
      return null;
    }
    const value = bucket[key];
    return typeof value === "string" ? value : null;
  }

  _rememberBindingTyping(kind, key, value) {
    if (typeof key !== "string" || key === "") {
      return;
    }
    const remember = (edit) => {
      if (edit && this._settingsEdit === edit) {
        this._storeBindingPending(edit, kind, key, value);
      }
    };
    if (this._settingsEdit) {
      remember(this._settingsEdit);
      return;
    }
    // Open the settings draft (blocking the poll re-render) without
    // saving, rendering or touching the draft while the user types.
    const pendingEdit = this._ensureSettingsEdit();
    if (this._settingsEdit) {
      remember(this._settingsEdit);
      return;
    }
    void pendingEdit.then((edit) => remember(edit));
  }

  async _onBindingEntityInput(key, value) {
    if (typeof key !== "string" || key === "") {
      return;
    }
    const edit = await this._ensureSettingsEdit();
    if (!edit) {
      return;
    }
    const text = String(value ?? "");
    const raw = text.trim();
    if (raw !== "") {
      const validation = this._deps.validateBindingEntityId(raw);
      if (!validation.ok) {
        this._storeBindingPending(edit, "entity", key, text);
        const row = this._bindingRow(edit, key);
        edit.error = `Ungültige Entity-ID für „${row?.label ?? key}“: ${validation.error}`;
        this._render();
        return;
      }
    }
    this._clearBindingPending(edit, "entity", key);
    if (raw === "") {
      this._clearBindingPending(edit, "attribute", key);
    }
    const current = this._bindingRow(edit, key);
    const attribute = raw === "" ? "" : (current?.attribute ?? "");
    edit.draftConfig = this._deps.applyBindingEdit(
      edit.draftConfig,
      key,
      raw,
      attribute,
    );
    this._markSettingsDraftEdited(edit);
    edit.error = null;
    this._render();
    this._scheduleSettingsRefresh();
  }

  async _onBindingAttributeInput(key, value) {
    if (typeof key !== "string" || key === "") {
      return;
    }
    const edit = await this._ensureSettingsEdit();
    if (!edit) {
      return;
    }
    const text = String(value ?? "");
    const raw = text.trim();
    const current = this._bindingRow(edit, key);
    if (!current || current.entityId === "") {
      this._storeBindingPending(edit, "attribute", key, text);
      edit.error =
        `Attribut für „${current?.label ?? key}“ kann erst nach einer Entity-ID gesetzt werden.`;
      this._render();
      return;
    }
    this._clearBindingPending(edit, "attribute", key);
    edit.draftConfig = this._deps.applyBindingEdit(
      edit.draftConfig,
      key,
      current.entityId,
      raw,
    );
    this._markSettingsDraftEdited(edit);
    edit.error = null;
    this._render();
    this._scheduleSettingsRefresh();
  }

  async _onDefaultInputValue(field, value) {
    const hadEdit = !!this._settingsEdit;
    const edit = await this._ensureSettingsEdit();
    if (!edit) {
      return;
    }
    const descriptor = this._deps.LAYERED_FIELDS.find((entry) => entry.field === field);
    if (!descriptor) {
      return;
    }
    const defaults =
      edit.draftConfig.defaults &&
      typeof edit.draftConfig.defaults === "object" &&
      !Array.isArray(edit.draftConfig.defaults)
        ? edit.draftConfig.defaults
        : {};
    if (
      !edit.pendingDefaultReverts ||
      typeof edit.pendingDefaultReverts !== "object" ||
      Array.isArray(edit.pendingDefaultReverts)
    ) {
      edit.pendingDefaultReverts = {};
    }
    const raw = String(value ?? "").trim();
    if (raw === "") {
      if (Object.prototype.hasOwnProperty.call(defaults, field)) {
        edit.pendingDefaultReverts[field] = defaults[field];
        delete defaults[field];
      }
      edit.draftConfig.defaults = defaults;
      this._markSettingsDraftEdited(edit);
      const hadError = !!edit.error;
      edit.error = null;
      if (!hadEdit || hadError) {
        this._render();
      }
      this._scheduleSettingsRefresh();
      return;
    }
    const numeric = Number(raw);
    if (!Number.isFinite(numeric)) {
      edit.error = `Ungültiger Wert für „${descriptor.label}“.`;
      this._render();
      return;
    }
    delete edit.pendingDefaultReverts[field];
    defaults[field] = numeric;
    edit.draftConfig.defaults = defaults;
    this._markSettingsDraftEdited(edit);
    const hadError = !!edit.error;
    edit.error = null;
    if (!hadEdit || hadError) {
      this._render();
    }
    this._scheduleSettingsRefresh();
  }

  _onRoomFieldInput(fieldName, value) {
    const edit = this._settingsEdit;
    if (!edit) {
      return;
    }
    const room = this._selectedRoom(edit);
    if (!room) {
      return;
    }
    if (fieldName === "name") {
      const text = String(value ?? "");
      if (!text.trim()) {
        edit.error = "Ungültiger Wert für „Name“.";
        this._render();
        return;
      }
      room.name = text;
    } else if (fieldName === "indoor") {
      const trimmed = String(value ?? "").trim();
      room.indoor_entity_id = trimmed === "" ? null : trimmed;
    } else {
      return;
    }
    this._markSettingsDraftEdited(edit);
    const hadError = !!edit.error;
    edit.error = null;
    if (hadError) {
      this._render();
    }
    this._scheduleSettingsRefresh();
  }

  _onRoomOverrideInput(input) {
    const edit = this._settingsEdit;
    if (!edit) {
      return;
    }
    const room = this._selectedRoom(edit);
    if (!room) {
      return;
    }
    const field = input.getAttribute("data-room-override");
    const descriptor = this._deps.LAYERED_FIELDS.find((entry) => entry.field === field);
    if (!descriptor) {
      return;
    }
    const raw = input.value.trim();
    if (raw === "") {
      if (room.overrides && typeof room.overrides === "object") {
        delete room.overrides[field];
      }
      this._markSettingsDraftEdited(edit);
      const hadError = !!edit.error;
      edit.error = null;
      if (hadError) {
        this._render();
      }
      this._scheduleSettingsRefresh();
      return;
    }
    const numeric = Number(raw);
    if (!Number.isFinite(numeric)) {
      edit.error = `Ungültiger Wert für „${descriptor.label}“.`;
      this._render();
      return;
    }
    if (!room.overrides || typeof room.overrides !== "object" || Array.isArray(room.overrides)) {
      room.overrides = {};
    }
    room.overrides[field] = numeric;
    this._markSettingsDraftEdited(edit);
    const hadError = !!edit.error;
    edit.error = null;
    if (hadError) {
      this._render();
    }
    this._scheduleSettingsRefresh();
  }

  _onWindowOverrideInput(input) {
    const edit = this._editing;
    if (!edit) {
      return;
    }
    const draftWindow = this._draftWindow();
    if (!draftWindow) {
      return;
    }
    const field = input.getAttribute("data-window-override");
    const descriptor = this._deps.LAYERED_FIELDS.find((entry) => entry.field === field);
    if (!descriptor) {
      return;
    }
    this._highlightField = descriptor.highlight;
    this._focusField = null;
    const raw = input.value.trim();
    if (raw === "") {
      delete draftWindow[field];
      this._markWindowDraftEdited(edit);
      const hadError = !!edit.error;
      edit.error = null;
      if (hadError) {
        this._render();
      }
      this._scheduleRefresh();
      return;
    }
    const numeric = Number(raw);
    if (!Number.isFinite(numeric)) {
      edit.error = `Ungültiger Wert für „${descriptor.label}“.`;
      this._render();
      return;
    }
    draftWindow[field] = numeric;
    this._markWindowDraftEdited(edit);
    const hadError = !!edit.error;
    edit.error = null;
    if (hadError) {
      this._render();
    }
    this._scheduleRefresh();
  }

  _onWindowIndoorInput(value) {
    const edit = this._editing;
    if (!edit) {
      return;
    }
    const draftConfig = edit.draftConfig;
    if (!draftConfig || typeof draftConfig !== "object") {
      return;
    }
    if (
      !draftConfig.indoor_entity_ids ||
      typeof draftConfig.indoor_entity_ids !== "object" ||
      Array.isArray(draftConfig.indoor_entity_ids)
    ) {
      draftConfig.indoor_entity_ids = {};
    }
    const trimmed = String(value ?? "").trim();
    if (trimmed === "") {
      delete draftConfig.indoor_entity_ids[edit.windowId];
    } else {
      draftConfig.indoor_entity_ids[edit.windowId] = trimmed;
    }
    this._markWindowDraftEdited(edit);
    const hadError = !!edit.error;
    edit.error = null;
    if (hadError) {
      this._render();
    }
    this._scheduleRefresh();
  }

  _setWindowRoom(value) {
    const edit = this._editing;
    if (!edit) {
      return;
    }
    const draftWindow = this._draftWindow();
    if (!draftWindow) {
      return;
    }
    const roomId = typeof value === "string" ? value.trim() : "";
    if (roomId === "") {
      delete draftWindow.room_id;
    } else {
      draftWindow.room_id = roomId;
    }
    this._markWindowDraftEdited(edit);
    const hadError = !!edit.error;
    edit.error = null;
    if (hadError) {
      this._render();
    }
    this._scheduleRefresh();
  }

  _requestRemoveWindow() {
    const edit = this._editing;
    if (!edit || !this._draftWindow()) {
      return;
    }
    edit.removeConfirm = true;
    edit.error = null;
    this._render();
  }

  _cancelRemoveWindow() {
    const edit = this._editing;
    if (!edit) {
      return;
    }
    edit.removeConfirm = false;
    this._render();
  }

  async _confirmRemoveWindow() {
    const edit = this._editing;
    if (!edit) {
      return;
    }
    if (!edit.removeConfirm) {
      edit.error = "Bitte das Entfernen des Fensters zuerst bestätigen.";
      this._render();
      return;
    }
    if (edit.removeInFlight) {
      return;
    }
    if (!this._api || !this._entryId) {
      return;
    }
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
    this._editSeq += 1;
    const result = this._deps.removeWindowFromDraft(edit.draftConfig, edit.windowId);
    if (!result.ok) {
      edit.error = result.error;
      edit.removeConfirm = false;
      this._render();
      return;
    }
    const payload = clonePlain(result.draft) ?? {};
    delete payload.revision;
    edit.removeInFlight = true;
    try {
      const saved = await this._api.saveDraft(this._entryId, payload);
      if (this._editing !== edit) {
        return;
      }
      if (saved?.error || saved?.saved === false) {
        edit.error =
          saved?.message ??
          saved?.error ??
          "Entfernen des Fensters fehlgeschlagen.";
        edit.removeConfirm = false;
        this._render();
        return;
      }
      edit.draftConfig = result.draft;
      edit.removeConfirm = false;
      edit.error = null;
      edit.layerMeta = null;
      edit.preview = null;
      edit.dayChart = null;
      this._rememberDraft(payload, saved);
      if (!this._applyLayerMeta(edit, saved)) {
        edit.layerMeta = null;
      }
      const remaining = Array.isArray(result.draft.windows) ? result.draft.windows : [];
      if (remaining.length > 0 && !remaining.some((win) => win?.window_id === edit.windowId)) {
        edit.windowId = remaining[0].window_id;
      }
      const warnings = Array.isArray(result.warnings) ? result.warnings.join(" ") : "";
      edit.notice =
        `Fenster entfernt. Das Entfernen ist eine strukturelle Änderung: Erst „Übernehmen“ ` +
        `macht den Entwurf aktiv; danach meldet das Backend reload_required und die Integration ` +
        `muss neu geladen werden (Entry-Reload).` +
        (warnings ? ` ${warnings}` : "");
      this._render();
      if (remaining.length > 0) {
        await this._refreshPreview();
      }
    } catch (err) {
      if (this._editing === edit) {
        edit.error = err?.message ?? String(err);
        edit.removeConfirm = false;
        this._render();
      }
    } finally {
      edit.removeInFlight = false;
    }
  }

  _scheduleSettingsRefresh() {
    if (this._settingsDebounceTimer !== null) {
      clearTimeout(this._settingsDebounceTimer);
    }
    this._settingsDebounceTimer = setTimeout(() => {
      this._settingsDebounceTimer = null;
      void this._refreshSettingsPreview();
    }, 400);
  }

  async _refreshSettingsPreview() {
    const edit = this._settingsEdit;
    if (!edit || !this._api || !this._entryId) {
      return;
    }
    const seq = ++this._settingsSeq;
    const payload = clonePlain(edit.draftConfig) ?? {};
    delete payload.revision;
    try {
      const saved = await this._api.saveDraft(this._entryId, payload);
      if (
        seq !== this._settingsSeq ||
        !this._settingsEdit ||
        !this._sameSettingsPayload(edit, payload)
      ) {
        return;
      }
      if (saved?.error) {
        const message = saved.message ?? saved.error;
        this._revertUnresolvedDefaults(edit, message);
        edit.error = message;
        this._render();
        return;
      }
      edit.pendingDefaultReverts = {};
      this._rememberDraft(payload, saved);
      if (!this._applyLayerMeta(edit, saved)) {
        edit.layerMeta = null;
      }
      const preview = await this._api.previewCurrent(this._entryId, payload);
      if (
        seq !== this._settingsSeq ||
        !this._settingsEdit ||
        !this._sameSettingsPayload(edit, payload)
      ) {
        return;
      }
      if (preview?.error) {
        const message = preview.message ?? preview.error;
        edit.preview = null;
        this._revertUnresolvedDefaults(edit, message);
        edit.error = message;
        this._render();
        return;
      }
      edit.preview = preview;
      if (!this._applyLayerMeta(edit, preview)) {
        edit.layerMeta = null;
      }
      this._rememberDraft(payload, preview);
      edit.error = null;
      this._render();
    } catch (err) {
      if (
        seq === this._settingsSeq &&
        this._settingsEdit &&
        this._sameSettingsPayload(edit, payload)
      ) {
        this._settingsEdit.error = err?.message ?? String(err);
        this._render();
      }
    }
  }

  // --- draft editing flow ------------------------------------------

  _draftWindow() {
    const edit = this._editing;
    if (!edit) {
      return null;
    }
    const windows = edit.draftConfig?.windows;
    if (!Array.isArray(windows)) {
      return null;
    }
    return windows.find((w) => w.window_id === edit.windowId) ?? null;
  }

  _draftPayload() {
    const payload = clonePlain(this._editing?.draftConfig) ?? {};
    delete payload.revision;
    return payload;
  }

  async _flushWindowEditor() {
    const edit = this._editing;
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
    if (!edit) {
      return true;
    }
    this._editSeq += 1;
    if (!this._api || !this._entryId) {
      return false;
    }
    const payload = this._draftPayload();
    try {
      const saved = await this._api.saveDraft(this._entryId, payload);
      if (this._editing !== edit) {
        return true;
      }
      if (!this._sameWindowPayload(edit, payload)) {
        edit.layerMeta = null;
        return false;
      }
      if (saved?.error) {
        edit.error = saved.message ?? saved.error;
        this._render();
        return false;
      }
      this._rememberDraft(payload, saved);
      this._applyLayerMeta(edit, saved);
      return true;
    } catch (err) {
      if (this._editing === edit && this._sameWindowPayload(edit, payload)) {
        edit.error = err?.message ?? String(err);
        this._render();
      }
      return false;
    }
  }

  async _flushSettingsEditor() {
    const edit = this._settingsEdit;
    if (this._settingsDebounceTimer !== null) {
      clearTimeout(this._settingsDebounceTimer);
      this._settingsDebounceTimer = null;
    }
    if (!edit) {
      return true;
    }
    this._settingsSeq += 1;
    if (!this._api || !this._entryId) {
      return false;
    }
    const payload = clonePlain(edit.draftConfig) ?? {};
    delete payload.revision;
    try {
      const saved = await this._api.saveDraft(this._entryId, payload);
      if (this._settingsEdit !== edit) {
        return true;
      }
      if (!this._sameSettingsPayload(edit, payload)) {
        edit.layerMeta = null;
        return false;
      }
      if (saved?.error) {
        const message = saved.message ?? saved.error;
        this._revertUnresolvedDefaults(edit, message);
        edit.error = message;
        this._render();
        return false;
      }
      edit.pendingDefaultReverts = {};
      this._rememberDraft(payload, saved);
      this._applyLayerMeta(edit, saved);
      return true;
    } catch (err) {
      if (this._settingsEdit === edit && this._sameSettingsPayload(edit, payload)) {
        edit.error = err?.message ?? String(err);
        this._render();
      }
      return false;
    }
  }

  async _openEditor(windowId) {
    if (!this._api || !this._entryId) {
      return;
    }
    if (!this._configData) {
      await this._loadConfig(this._entryId);
    }
    if (this._settingsEdit) {
      const flushed = await this._flushSettingsEditor();
      if (!flushed) {
        return;
      }
      this._settingsEdit = null;
      this._settingsSeq += 1;
    }
    if (this._editing) {
      const flushed = await this._flushWindowEditor();
      if (!flushed) {
        return;
      }
      this._editing = null;
    }
    if (this._settingsDebounceTimer !== null) {
      clearTimeout(this._settingsDebounceTimer);
      this._settingsDebounceTimer = null;
    }
    const hasDraft =
      this._configData?.draft !== null && this._configData?.draft !== undefined;
    const base = hasDraft ? this._configData.draft : this._configData?.config;
    if (!base) {
      return;
    }
    this._editSeq += 1;
    this._editing = {
      windowId,
      draftConfig: clonePlain(base),
      baseKind: hasDraft ? "draft" : "active",
      layerMeta: hasDraft
        ? (this._configData?.draftMeta ?? null)
        : this._activeLayerMeta(),
      baseRevision:
        typeof this._configRevision === "number"
          ? this._configRevision
          : (this._state?.revision ?? 0),
      preview: null,
      dayChart: null,
      error: null,
      notice: null,
      importError: null,
      importText: "",
      removeConfirm: false,
      reloadRequired: false,
      conflictRevision: null,
      thermal: { running: false, result: null, error: null },
    };
    this._highlightField = null;
    this._focusField = null;
    this._render();
    await this._refreshPreview();
  }


  async _openSettingsEditor() {
    if (!this._api || !this._entryId) {
      return;
    }
    if (this._settingsEdit) {
      this._render();
      return;
    }
    const edit = await this._ensureSettingsEdit();
    if (!edit) {
      return;
    }
    this._render();
    await this._refreshSettingsPreview();
  }

  async _openRoomEditor(roomId) {
    if (!this._api || !this._entryId) {
      return;
    }
    if (this._settingsEdit) {
      this._settingsEdit.selectedRoomId = roomId;
      this._settingsEdit.error = null;
      this._render();
      return;
    }
    const edit = await this._ensureSettingsEdit();
    if (!edit) {
      return;
    }
    edit.selectedRoomId = roomId;
    this._render();
    await this._refreshSettingsPreview();
  }

  async _addRoom() {
    if (!this._api || !this._entryId) {
      return;
    }
    const edit = await this._ensureSettingsEdit();
    if (!edit) {
      return;
    }
    if (!Array.isArray(edit.draftConfig.rooms)) {
      edit.draftConfig.rooms = [];
    }
    const id = this._nextRoomId(edit.draftConfig);
    const room = {
      id,
      name: "Neuer Raum",
      indoor_entity_id: null,
      overrides: {},
    };
    edit.draftConfig.rooms.push(room);
    edit.selectedRoomId = id;
    edit.error = null;
    this._markSettingsDraftEdited(edit);
    this._render();
    await this._refreshSettingsPreview();
  }

  _requestDeleteRoom(roomId) {
    const edit = this._settingsEdit;
    if (!edit || typeof roomId !== "string" || roomId === "") {
      return;
    }
    const rooms = Array.isArray(edit.draftConfig?.rooms) ? edit.draftConfig.rooms : [];
    if (!rooms.some((room) => room?.id === roomId)) {
      edit.error = `Raum „${roomId}“ ist im Entwurf nicht vorhanden.`;
      this._render();
      return;
    }
    edit.roomDeleteConfirmId = roomId;
    edit.error = null;
    this._render();
  }

  _cancelDeleteRoom() {
    const edit = this._settingsEdit;
    if (!edit) {
      return;
    }
    edit.roomDeleteConfirmId = null;
    this._render();
  }

  async _confirmDeleteRoom(roomId) {
    const edit = this._settingsEdit;
    if (!edit) {
      return;
    }
    if (edit.roomDeleteConfirmId !== roomId) {
      edit.error = "Bitte das Löschen des Raums zuerst bestätigen.";
      this._render();
      return;
    }
    const result = this._deps.deleteRoom(edit.draftConfig, roomId);
    if (!result.ok) {
      edit.error = result.error;
      edit.roomDeleteConfirmId = null;
      this._render();
      return;
    }
    edit.draftConfig = result.draft;
    edit.roomDeleteConfirmId = null;
    edit.error = null;
    if (edit.selectedRoomId === roomId) {
      edit.selectedRoomId = null;
    }
    if (edit.newWindow && edit.newWindow.roomId === roomId) {
      edit.newWindow.roomId = "";
    }
    edit.notice =
      `Raum „${roomId}“ gelöscht. Die Fenster dieses Raums bleiben mit ihren Daten erhalten ` +
      `und sind jetzt ohne Raumzuordnung.`;
    this._markSettingsDraftEdited(edit);
    this._render();
    await this._refreshSettingsPreview();
  }

  async _moveRoom(roomId, delta) {
    const edit = this._settingsEdit;
    if (!edit) {
      return;
    }
    const result = this._deps.moveRoom(edit.draftConfig, roomId, delta);
    if (!result.ok) {
      edit.error = result.error;
      this._render();
      return;
    }
    if (!result.moved) {
      return;
    }
    edit.draftConfig = result.draft;
    edit.error = null;
    this._markSettingsDraftEdited(edit);
    this._render();
    await this._refreshSettingsPreview();
  }

  _createNewWindowForm() {
    const form = {
      windowId: "",
      name: "",
      roomId: "",
      width: "",
      height: "",
      azimuth: "",
      tilt: "90",
      errors: {},
      error: null,
    };
    for (const descriptor of this._deps?.LAYERED_FIELDS ?? []) {
      form[descriptor.field] = "";
    }
    return form;
  }

  async _openNewWindowForm() {
    if (!this._api || !this._entryId) {
      return;
    }
    const edit = await this._ensureSettingsEdit();
    if (!edit) {
      return;
    }
    // Keep an already open form (and whatever the user typed) instead of
    // silently discarding it; Abbrechen is the explicit way to reset it.
    if (!edit.newWindow) {
      edit.newWindow = this._createNewWindowForm();
    }
    edit.error = null;
    edit.notice = null;
    this._render();
  }

  _cancelNewWindowForm() {
    if (!this._settingsEdit?.newWindow) {
      return;
    }
    this._settingsEdit.newWindow = null;
    this._settingsEdit.error = null;
    this._render();
  }

  _onNewWindowField(field, value) {
    const edit = this._settingsEdit;
    if (!edit?.newWindow || typeof field !== "string" || field === "") {
      return;
    }
    edit.newWindow[field] =
      value === null || value === undefined ? "" : String(value);
    let cleared = false;
    if (
      edit.newWindow.errors &&
      typeof edit.newWindow.errors === "object" &&
      Object.prototype.hasOwnProperty.call(edit.newWindow.errors, field)
    ) {
      delete edit.newWindow.errors[field];
      cleared = true;
    }
    if (edit.newWindow.error) {
      edit.newWindow.error = null;
      cleared = true;
    }
    // Re-render only when an error was actually on screen, so typing in a
    // clean form keeps its focus and does no per-keystroke DOM work.
    if (cleared) {
      this._render();
    }
  }

  async _submitNewWindow() {
    const edit = this._settingsEdit;
    const form = edit?.newWindow;
    if (!edit || !form || !this._api || !this._entryId) {
      return;
    }
    const fields = {};
    for (const key of [
      "windowId",
      "name",
      "roomId",
      "width",
      "height",
      "azimuth",
      "tilt",
      ...this._deps.LAYERED_FIELDS.map((descriptor) => descriptor.field),
    ]) {
      fields[key] = form[key] ?? "";
    }
    const existingWindowIds = Array.isArray(edit.draftConfig?.windows)
      ? edit.draftConfig.windows.map((win) => win?.window_id).filter(Boolean)
      : [];
    const validation = this._deps.validateNewWindow(fields, existingWindowIds);
    if (!validation.ok) {
      form.errors = validation.errors;
      form.error = null;
      this._render();
      return;
    }
    if (edit.newWindowInFlight) {
      return;
    }
    edit.newWindowInFlight = true;
    const candidate = this._deps.applyNewWindowToDraft(edit.draftConfig, fields);
    const addedWindow = candidate.windows[candidate.windows.length - 1];
    const payload = clonePlain(candidate) ?? {};
    delete payload.revision;
    // Remember whether a debounced save was pending: it is cancelled for the
    // submit, but must be rescheduled when the submit fails, or the edits made
    // before opening the form would never reach the backend draft.
    const hadPendingSettingsSave = this._settingsDebounceTimer !== null;
    if (hadPendingSettingsSave) {
      clearTimeout(this._settingsDebounceTimer);
      this._settingsDebounceTimer = null;
    }
    const seq = ++this._settingsSeq;
    try {
      const saved = await this._api.saveDraft(this._entryId, payload);
      if (this._settingsEdit !== edit || seq !== this._settingsSeq) {
        return;
      }
      if (saved?.error || saved?.saved === false) {
        const message =
          saved?.message ?? saved?.error ?? "Speichern des Entwurfs fehlgeschlagen.";
        this._revertUnresolvedDefaults(edit, message);
        form.error = message;
        form.errors = {};
        edit.error = null;
        if (hadPendingSettingsSave) {
          this._scheduleSettingsRefresh();
        }
        this._render();
        return;
      }
      edit.draftConfig = candidate;
      edit.pendingDefaultReverts = {};
      this._rememberDraft(payload, saved);
      if (!this._applyLayerMeta(edit, saved)) {
        edit.layerMeta = null;
      }
      edit.newWindow = null;
      edit.error = null;
      edit.notice =
        `Fenster „${addedWindow?.window_id ?? fields.windowId}“ zum Entwurf hinzugefügt. ` +
        `Das Hinzufügen ist eine strukturelle Änderung: Erst „Übernehmen“ macht den Entwurf aktiv; ` +
        `danach meldet das Backend reload_required und die Integration muss neu geladen werden (Entry-Reload).`;
      this._render();
      await this._refreshSettingsPreview();
    } catch (err) {
      if (this._settingsEdit === edit && edit.newWindow) {
        form.error = err?.message ?? String(err);
        if (hadPendingSettingsSave) {
          this._scheduleSettingsRefresh();
        }
        this._render();
      }
    } finally {
      edit.newWindowInFlight = false;
    }
  }

  async _applySettingsDraft() {
    const edit = this._settingsEdit;
    if (!edit || !this._api || !this._entryId) {
      return;
    }
    if (this._settingsDebounceTimer !== null) {
      clearTimeout(this._settingsDebounceTimer);
      this._settingsDebounceTimer = null;
    }
    this._settingsSeq += 1;
    const payload = clonePlain(edit.draftConfig) ?? {};
    delete payload.revision;
    try {
      const result = await this._api.applyDraft(
        this._entryId,
        edit.baseRevision,
        payload,
      );
      if (!this._settingsEdit) {
        return;
      }
      if (result?.error === "revision_conflict") {
        edit.conflictRevision = result.current_revision ?? null;
        edit.error =
          `Revisionkonflikt: Die aktive Konfiguration hat inzwischen die Revision ` +
          `${result.current_revision ?? "?"}. Der Entwurf wurde nicht übernommen. ` +
          `Bitte die Konfiguration neu laden.`;
        this._render();
        return;
      }
      if (result?.error || result?.applied !== true) {
        const message = result?.message ?? result?.error ?? "Übernehmen fehlgeschlagen.";
        this._revertUnresolvedDefaults(edit, message);
        edit.error = message;
        this._render();
        return;
      }
      edit.pendingDefaultReverts = {};
      edit.reloadRequired = result.reload_required === true;
      edit.conflictRevision = null;
      edit.error = null;
      if (typeof result.revision === "number") {
        edit.baseRevision = result.revision;
      }
      edit.notice = edit.reloadRequired
        ? "Entwurf übernommen. Für die strukturelle Änderung (reload_required) muss die Integration neu geladen werden."
        : "Entwurf übernommen.";
      await this._loadConfig(this._entryId);
      if (!edit.reloadRequired) {
        this._settingsEdit = null;
      }
      this._render();
    } catch (err) {
      if (this._settingsEdit) {
        const message = err?.message ?? String(err);
        this._revertUnresolvedDefaults(this._settingsEdit, message);
        this._settingsEdit.error = message;
        this._render();
      }
    }
  }

  async _discardSettingsDraft() {
    if (!this._api || !this._entryId) {
      return;
    }
    // Close the editor and cancel its pending save BEFORE awaiting the
    // discard response, so a debounced save or in-flight preview can
    // never recreate a draft after discard_draft ran on the backend.
    if (this._settingsDebounceTimer !== null) {
      clearTimeout(this._settingsDebounceTimer);
      this._settingsDebounceTimer = null;
    }
    this._settingsSeq += 1;
    this._settingsEdit = null;
    this._highlightField = null;
    this._focusField = null;
    try {
      await this._api.discardDraft(this._entryId);
    } catch {
      // Closing the editor restores the active view either way.
    }
    await this._loadConfig(this._entryId);
    if (this._state) {
      this._render();
    }
  }

  async _reloadSettingsConfig() {
    const edit = this._settingsEdit;
    if (!edit || !this._api || !this._entryId) {
      return;
    }
    await this._loadConfig(this._entryId);
    const active = this._configData?.config;
    if (!active) {
      edit.error = "Aktive Konfiguration konnte nicht geladen werden.";
      this._render();
      return;
    }
    if (this._settingsDebounceTimer !== null) {
      clearTimeout(this._settingsDebounceTimer);
      this._settingsDebounceTimer = null;
    }
    this._settingsSeq += 1;
    edit.draftConfig = clonePlain(active);
    edit.baseKind = "active";
    edit.layerMeta = this._activeLayerMeta();
    edit.pendingDefaultReverts = {};
    edit.baseRevision =
      typeof this._configRevision === "number"
        ? this._configRevision
        : (this._state?.revision ?? edit.baseRevision);
    edit.conflictRevision = null;
    edit.error = null;
    edit.notice = "Aktive Konfiguration neu geladen.";
    const rooms = Array.isArray(edit.draftConfig.rooms) ? edit.draftConfig.rooms : [];
    if (
      edit.selectedRoomId !== null &&
      !rooms.some((room) => room?.id === edit.selectedRoomId)
    ) {
      edit.selectedRoomId = null;
    }
    this._render();
    await this._refreshSettingsPreview();
  }

  async _refreshPreview() {
    const edit = this._editing;
    if (!edit || !this._api || !this._entryId) {
      return;
    }
    const seq = ++this._editSeq;
    const payload = this._draftPayload();
    try {
      const saved = await this._api.saveDraft(this._entryId, payload);
      if (
        seq !== this._editSeq ||
        !this._editing ||
        !this._sameWindowPayload(edit, payload)
      ) {
        return;
      }
      if (saved?.error) {
        edit.error = saved.message ?? saved.error;
        this._render();
        return;
      }
      this._rememberDraft(payload, saved);
      if (!this._applyLayerMeta(edit, saved)) {
        edit.layerMeta = null;
      }
      const preview = await this._api.previewCurrent(this._entryId, payload);
      if (
        seq !== this._editSeq ||
        !this._editing ||
        !this._sameWindowPayload(edit, payload)
      ) {
        return;
      }
      if (preview?.error) {
        edit.preview = null;
        edit.error = preview.message ?? preview.error;
        this._render();
        return;
      }
      edit.preview = preview;
      if (!this._applyLayerMeta(edit, preview)) {
        edit.layerMeta = null;
      }
      this._rememberDraft(payload, preview);
      const chart = await this._api.getDayChart(this._entryId, {
        window_id: edit.windowId,
        day: todayLocal(),
        source: "recorder",
        config_source: "draft",
      });
      if (
        seq !== this._editSeq ||
        !this._editing ||
        !this._sameWindowPayload(edit, payload)
      ) {
        return;
      }
      if (chart?.error) {
        edit.dayChart = null;
        edit.error = chart.message ?? chart.error;
      } else {
        edit.dayChart = chart;
        edit.error = null;
      }
      this._render();
    } catch (err) {
      if (seq === this._editSeq && this._editing && this._sameWindowPayload(edit, payload)) {
        this._editing.error = err?.message ?? String(err);
        this._render();
      }
    }
  }

  async _applyDraft() {
    const edit = this._editing;
    if (!edit || !this._api || !this._entryId) {
      return;
    }
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
    this._editSeq += 1;
    try {
      const result = await this._api.applyDraft(
        this._entryId,
        edit.baseRevision,
        this._draftPayload(),
      );
      if (!this._editing) {
        return;
      }
      if (result?.error === "revision_conflict") {
        edit.conflictRevision = result.current_revision ?? null;
        edit.error =
          `Revisionkonflikt: Die aktive Konfiguration hat inzwischen die Revision ` +
          `${result.current_revision ?? "?"}. Der Entwurf wurde nicht übernommen. ` +
          `Bitte die Konfiguration neu laden.`;
        this._render();
        return;
      }
      if (result?.error || result?.applied !== true) {
        edit.error = result?.message ?? result?.error ?? "Übernehmen fehlgeschlagen.";
        this._render();
        return;
      }
      edit.reloadRequired = result.reload_required === true;
      edit.conflictRevision = null;
      edit.error = null;
      if (typeof result.revision === "number") {
        edit.baseRevision = result.revision;
      }
      edit.notice = edit.reloadRequired
        ? "Entwurf übernommen. Für die strukturelle Änderung muss die Integration neu geladen werden."
        : "Entwurf übernommen.";
      await this._loadConfig(this._entryId);
      if (!edit.reloadRequired) {
        this._editing = null;
      }
      this._render();
    } catch (err) {
      if (this._editing) {
        this._editing.error = err?.message ?? String(err);
        this._render();
      }
    }
  }

  async _discardDraft() {
    if (!this._api || !this._entryId) {
      return;
    }
    // Close the editor and cancel its pending save BEFORE awaiting the
    // discard response, so a debounced save or in-flight preview can
    // never recreate a draft after discard_draft ran on the backend.
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
    this._editSeq += 1;
    this._editing = null;
    this._highlightField = null;
    this._focusField = null;
    try {
      await this._api.discardDraft(this._entryId);
    } catch {
      // Closing the editor restores the active view either way.
    }
    await this._loadConfig(this._entryId);
    if (this._state) {
      this._render();
    }
  }

  async _reloadConfigInEditor() {
    const edit = this._editing;
    if (!edit || !this._api || !this._entryId) {
      return;
    }
    await this._loadConfig(this._entryId);
    const active = this._configData?.config;
    if (!active) {
      edit.error = "Aktive Konfiguration konnte nicht geladen werden.";
      this._render();
      return;
    }
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
    this._editSeq += 1;
    edit.draftConfig = clonePlain(active);
    edit.baseKind = "active";
    edit.layerMeta = this._activeLayerMeta();
    edit.baseRevision =
      typeof this._configRevision === "number"
        ? this._configRevision
        : (this._state?.revision ?? edit.baseRevision);
    edit.conflictRevision = null;
    edit.error = null;
    edit.notice = "Aktive Konfiguration neu geladen.";
    const windowExists = (edit.draftConfig.windows ?? []).some(
      (w) => w.window_id === edit.windowId,
    );
    if (!windowExists && Array.isArray(edit.draftConfig.windows) && edit.draftConfig.windows.length > 0) {
      edit.windowId = edit.draftConfig.windows[0].window_id;
    }
    this._render();
    await this._refreshPreview();
  }

  async _reloadIntegration() {
    if (!this._api || !this._entryId) {
      return;
    }
    try {
      await this._api.reloadIntegration(this._entryId);
    } catch {
      // The reload outcome surfaces via the next poll/error banner.
    }
    if (this._debounceTimer !== null) {
      clearTimeout(this._debounceTimer);
      this._debounceTimer = null;
    }
    if (this._settingsDebounceTimer !== null) {
      clearTimeout(this._settingsDebounceTimer);
      this._settingsDebounceTimer = null;
    }
    this._editSeq += 1;
    this._settingsSeq += 1;
    this._editing = null;
    this._settingsEdit = null;
    this._firstImport = null;
    this._highlightField = null;
    this._focusField = null;
    await this._loadConfig(this._entryId);
    if (this._state) {
      this._render();
    }
  }

  _applyImport() {
    const edit = this._editing;
    if (!edit) {
      return;
    }
    const deps = this._deps;
    const textarea = this.shadowRoot.querySelector("textarea[data-import-text]");
    const text = textarea?.value ?? edit.importText ?? "";
    edit.importText = text;
    const result = deps.mergeImportDraft(edit.draftConfig, text);
    if (!result.ok) {
      edit.importError = result.error;
      edit.error = null;
      this._render();
      const restored = this.shadowRoot.querySelector("textarea[data-import-text]");
      if (restored) {
        restored.value = text;
        restored.focus();
      }
      return;
    }
    edit.draftConfig = result.config;
    edit.importError = null;
    const drafts = edit.draftConfig.windows ?? [];
    if (!drafts.some((w) => w.window_id === edit.windowId) && drafts.length > 0) {
      edit.windowId = drafts[0].window_id;
    }
    edit.layerMeta = null;
    edit.notice =
      "Import in den Entwurf übernommen – prüfen und dann „Übernehmen“ klicken. " +
      "Es erfolgt kein automatisches Übernehmen.";
    edit.error = null;
    this._render();
    void this._refreshPreview();
  }

  _ensureFirstImport() {
    if (!this._firstImport) {
      this._firstImport = {
        importText: "",
        importError: null,
        error: null,
        notice: null,
        draftConfig: null,
        deriveRooms: true,
        baseRevision: 0,
        reloadRequired: false,
        conflictRevision: null,
      };
    }
    return this._firstImport;
  }

  _firstImportBusy() {
    const fi = this._firstImport;
    return !!(
      fi &&
      (fi.importText?.trim?.() ||
        fi.importError ||
        fi.notice ||
        fi.error ||
        fi.draftConfig ||
        fi.reloadRequired)
    );
  }

  // Poll renders must not wipe an in-progress first import, exactly
  // like the per-window editor (Task 12 I4): while either is active,
  // polls only refresh this._state and skip the re-render.
  _renderBlocked() {
    return !!this._editing || !!this._settingsEdit || this._firstImportBusy();
  }

  _firstImportHtml(esc) {
    const fi = this._firstImport ?? {
      importText: "",
      importError: null,
      error: null,
      notice: null,
      draftConfig: null,
      deriveRooms: true,
      reloadRequired: false,
      conflictRevision: null,
    };
    let html = `<section class="window-card first-import-section">`;
    html += `<div class="window-title">Fenster importieren</div>`;
    html +=
      `<div class="edit-hint">Noch keine Fenster konfiguriert. Füge das Legacy-JSON aus ` +
      `<code>scripts/import_legacy_sun.py</code> ein und übernimm es in den Entwurf. ` +
      `Name, Standort, Engine, Entity-IDs und Thermik bleiben wie in der aktuellen Konfiguration. ` +
      `Kein automatisches Übernehmen: erst „Übernehmen“ macht den Entwurf aktiv; ` +
      `bei einer strukturellen Änderung (Fenster hinzugekommen) muss die Integration danach neu geladen werden.</div>`;
    if (fi.error) {
      html += `<div class="banner banner-error">${esc(fi.error)}</div>`;
    }
    if (fi.importError) {
      html += `<div class="banner banner-error">${esc(fi.importError)}</div>`;
    }
    if (fi.notice) {
      html += `<div class="banner">${esc(fi.notice)}</div>`;
    }
    if (fi.conflictRevision !== null && fi.conflictRevision !== undefined) {
      html +=
        `<div class="banner banner-problem">Aktuelle Revision: ${esc(fi.conflictRevision)}. ` +
        `Der gespeicherte Entwurf basiert auf Revision ${esc(fi.baseRevision)}.</div>` +
        `<button type="button" class="action-btn" data-first-reload-config>Konfiguration neu laden</button>`;
    }
    if (fi.reloadRequired) {
      html +=
        `<div class="banner banner-problem">Strukturelle Änderung übernommen: Die Integration muss neu geladen werden, damit sie aktiv wird.</div>` +
        `<button type="button" class="action-btn" data-reload-integration>Integration neu laden</button>`;
    }
    html +=
      `<label class="edit-field import-derive-option">` +
      `<span><input type="checkbox" data-import-derive-rooms${fi.deriveRooms !== false ? " checked" : ""}/> ` +
      `Räume aus Fensternamen ableiten (Präfix vor „ - “; Fenster ohne Trenner behalten ihre Raum-Zuordnung)</span></label>`;
    html +=
      `<textarea class="import-text" data-import-first-text rows="6" placeholder='{"windows": [...], "indoor_entity_ids": {...}}'>${esc(fi.importText ?? "")}</textarea>`;
    html += `<div><button type="button" class="action-btn" data-first-import-apply>Import in Entwurf übernehmen</button>`;
    if (fi.draftConfig && !fi.reloadRequired) {
      html +=
        `<button type="button" class="action-btn primary" data-first-apply>Übernehmen</button>` +
        `<button type="button" class="action-btn" data-first-discard>Verwerfen</button>`;
    }
    html += `</div></section>`;
    return html;
  }

  async _applyFirstImport() {
    if (!this._api || !this._entryId) {
      return;
    }
    if (!this._configData) {
      await this._loadConfig(this._entryId);
    }
    const fi = this._ensureFirstImport();
    const deps = this._deps;
    const textarea = this.shadowRoot.querySelector("textarea[data-import-first-text]");
    const text = textarea?.value ?? fi.importText ?? "";
    fi.importText = text;
    const base = this._configData?.draft ?? this._configData?.config;
    if (!base) {
      fi.error = "Aktive Konfiguration konnte nicht geladen werden.";
      this._render();
      return;
    }
    const result = deps.mergeImportDraft(base, text);
    if (!result.ok) {
      fi.importError = result.error;
      fi.error = null;
      this._render();
      const restored = this.shadowRoot.querySelector("textarea[data-import-first-text]");
      if (restored) {
        restored.value = text;
        restored.focus();
      }
      return;
    }
    let mergedConfig = result.config;
    let deriveWarnings = [];
    if (fi.deriveRooms !== false) {
      const derived = deps.deriveRoomsFromWindows(
        mergedConfig.windows ?? [],
        mergedConfig.rooms ?? [],
      );
      mergedConfig = {
        ...mergedConfig,
        rooms: derived.rooms,
        windows: derived.windows,
      };
      deriveWarnings = Array.isArray(derived.warnings) ? derived.warnings : [];
    }
    fi.draftConfig = mergedConfig;
    fi.importError = null;
    fi.error = null;
    fi.notice = null;
    fi.reloadRequired = false;
    fi.conflictRevision = null;
    fi.baseRevision =
      typeof this._configRevision === "number"
        ? this._configRevision
        : (this._state?.revision ?? 0);
    const payload = clonePlain(fi.draftConfig) ?? {};
    delete payload.revision;
    try {
      const saved = await this._api.saveDraft(this._entryId, payload);
      if (!this._firstImport) {
        return;
      }
      if (saved?.error) {
        fi.error = saved.message ?? saved.error;
        this._render();
        return;
      }
      this._rememberDraft(payload, saved);
      fi.notice =
        "Import in den Entwurf übernommen – prüfen und dann „Übernehmen“ klicken. " +
        "Es erfolgt kein automatisches Übernehmen." +
        (deriveWarnings.length > 0 ? ` Hinweise: ${deriveWarnings.join(" ")}` : "");
      this._render();
    } catch (err) {
      if (this._firstImport) {
        fi.error = err?.message ?? String(err);
        this._render();
      }
    }
  }

  async _applyFirstDraft() {
    const fi = this._firstImport;
    if (!fi?.draftConfig || !this._api || !this._entryId) {
      return;
    }
    const payload = clonePlain(fi.draftConfig) ?? {};
    delete payload.revision;
    try {
      const result = await this._api.applyDraft(
        this._entryId,
        fi.baseRevision,
        payload,
      );
      if (!this._firstImport) {
        return;
      }
      if (result?.error === "revision_conflict") {
        fi.conflictRevision = result.current_revision ?? null;
        fi.error =
          `Revisionkonflikt: Die aktive Konfiguration hat inzwischen die Revision ` +
          `${result.current_revision ?? "?"}. Der Entwurf wurde nicht übernommen. ` +
          `Bitte die Konfiguration neu laden.`;
        this._render();
        return;
      }
      if (result?.error || result?.applied !== true) {
        fi.error = result?.message ?? result?.error ?? "Übernehmen fehlgeschlagen.";
        this._render();
        return;
      }
      fi.reloadRequired = result.reload_required === true;
      fi.conflictRevision = null;
      fi.error = null;
      if (typeof result.revision === "number") {
        fi.baseRevision = result.revision;
      }
      fi.notice = fi.reloadRequired
        ? "Entwurf übernommen. Für die strukturelle Änderung muss die Integration neu geladen werden."
        : "Entwurf übernommen.";
      await this._loadConfig(this._entryId);
      if (!fi.reloadRequired) {
        this._firstImport = null;
      }
      this._render();
    } catch (err) {
      if (this._firstImport) {
        this._firstImport.error = err?.message ?? String(err);
        this._render();
      }
    }
  }

  async _discardFirstImport() {
    if (!this._api || !this._entryId) {
      return;
    }
    try {
      await this._api.discardDraft(this._entryId);
    } catch {
      // Closing the first-import section restores the active view either way.
    }
    this._firstImport = null;
    this._focusField = null;
    await this._loadConfig(this._entryId);
    if (this._state) {
      this._render();
    }
  }

  async _reloadFirstConfig() {
    const fi = this._ensureFirstImport();
    if (!this._api || !this._entryId) {
      return;
    }
    await this._loadConfig(this._entryId);
    fi.draftConfig = null;
    fi.conflictRevision = null;
    fi.error = null;
    fi.reloadRequired = false;
    fi.baseRevision =
      typeof this._configRevision === "number"
        ? this._configRevision
        : (this._state?.revision ?? fi.baseRevision);
    fi.notice = "Aktive Konfiguration neu geladen.";
    this._render();
  }
  async _runSimulation() {
    const sim = this._simulation;
    if (!sim || sim.running || !this._api || !this._entryId) {
      return;
    }
    const jobId = `sim-${Date.now()}-${Math.floor(Math.random() * 1000000)}`;
    sim.jobId = jobId;
    sim.fieldErrors = {};
    const built = this._deps.buildSimulationRequest({
      entryId: this._entryId,
      jobId,
      source: sim.source,
      configSource: sim.configSource,
      start: sim.start,
      end: sim.end,
      snapshotsText: sim.source === "manual" ? sim.manualText : undefined,
    });
    if (!built.ok) {
      sim.running = false;
      sim.status = "idle";
      sim.result = null;
      sim.fieldErrors = built.errors || {};
      this._render();
      return;
    }
    sim.running = true;
    sim.status = "running";
    sim.result = null;
    this._render();
    try {
      const result = await this._api.runSimulation(built.msg);
      sim.result = result ?? null;
      sim.status = result?.cancelled ? "cancelled" : result?.error ? "error" : "done";
    } catch (err) {
      sim.result = { error: "transport_error", message: String(err?.message ?? err) };
      sim.status = "error";
    } finally {
      sim.running = false;
    }
    if (this._state) {
      this._render();
    }
  }

  async _cancelSimulation() {
    const sim = this._simulation;
    if (!sim?.jobId || !this._api || !this._entryId) {
      return;
    }
    sim.status = "cancelling";
    this._render();
    try {
      await this._api.cancelSimulation(this._entryId, sim.jobId);
    } catch {
      // The running job settles cancelled/done via its own response.
    }
  }
  async _calibrateThermal() {
    const edit = this._editing;
    if (!edit || !this._api || !this._entryId) {
      return;
    }
    if (edit.thermal?.running) {
      return;
    }
    edit.thermal = { running: true, result: null, error: null, meta: null };
    edit.error = null;
    this._render();
    let result;
    try {
      result = await this._api.calibrateThermal(this._entryId, edit.windowId, 14);
    } catch (err) {
      result = {
        error: "transport_error",
        message: err?.message ?? String(err),
        feeds_rules: false,
      };
    }
    const thermal = edit.thermal && typeof edit.thermal === "object" ? edit.thermal : {};
    edit.thermal = thermal;
    thermal.running = false;
    if (result && result.error) {
      thermal.result = null;
      thermal.meta = result ?? null;
      thermal.error = result.message ? `${result.error}: ${result.message}` : result.error;
    } else {
      thermal.error = null;
      thermal.result = result ?? null;
      thermal.meta = result ?? null;
      if (result?.valid && result?.stored !== false) {
        // Refresh get_config so the persisted calibration becomes visible.
        await this._loadConfig(this._entryId);
      }
    }
    if (this._editing === edit) {
      this._render();
    }
  }

  async _toggleDayChart(windowId) {
    if (this._dayCharts[windowId]) {
      delete this._dayCharts[windowId];
      this._render();
      return;
    }
    if (!this._api || !this._entryId) {
      return;
    }
    try {
      const chart = await this._api.getDayChart(this._entryId, {
        window_id: windowId,
        day: todayLocal(),
        source: "recorder",
      });
      if (chart?.error) {
        delete this._dayCharts[windowId];
        this._dayChartErrors[windowId] = chart.message ?? chart.error;
      } else {
        this._dayCharts[windowId] = chart;
        delete this._dayChartErrors[windowId];
      }
    } catch (err) {
      delete this._dayCharts[windowId];
      this._dayChartErrors[windowId] = err?.message ?? String(err);
    }
    if (this._state) {
      this._render();
    }
  }

  // --- rendering ----------------------------------------------------

  _renderPlain(message, bannerClass) {
    // Deps may have failed to load: never interpolate raw text then.
    const esc = this._deps?.escapeHtml ?? escapeHtmlFallback;
    this.shadowRoot.innerHTML =
      `<style>${this._deps?.PANEL_CSS ?? ""}</style>` +
      `<div class="banner ${bannerClass}">${esc(message)}</div>`;
  }

  _renderNotConfigured() {
    this._renderPlain(
      "Solar Window System ist noch nicht konfiguriert: keine Eintrags-ID (entry_id) im Panel hinterlegt.",
      "not-configured",
    );
  }

  _renderError() {
    // I4: a poll transport error must not wipe the editor either;
    // this._error is shown in the banner once the editor closes.
    if (this._renderBlocked()) {
      return;
    }
    if (this._state) {
      this._render();
      return;
    }
    const message = this._error?.message ?? String(this._error ?? "unbekannter Fehler");
    this._renderPlain(
      `Verbindung zum Backend fehlgeschlagen: ${message} (erneuter Versuch in 5 Sekunden)`,
      "banner-error",
    );
  }

  _debugTraceHtml(rule, esc, windowId) {
    const deps = this._deps;
    const rows = deps.buildConditionRows(rule);
    let html = `<div class="debug-trace">`;
    html += `<div class="trace-meta">Roh-Entscheidung: ${esc(rule.rawState ?? "–")} · Grund: ${esc(rule.reason ?? "–")} (${esc(rule.reasonTextKey ?? "–")})${rule.mode !== null && rule.mode !== undefined ? ` · Modus ${esc(rule.mode)}` : ""}</div>`;
    if (rows.length === 0) {
      html += `<div>Keine Bedingungen übermittelt.</div>`;
    } else {
      const trace =
        this._traceWindow(windowId)?.rules?.[rule.kind] ?? {
          decision: rule.state,
          raw_decision: rule.rawState,
          mode: rule.mode,
          reason: rule.reason,
          reason_text_key: rule.reasonTextKey,
          conditions: rule.conditions,
        };
      html += `<div class="diagram-wrap">${deps.renderRuleDiagram(deps.buildRuleDiagram(trace, this._activeWindowConfig(windowId)))}</div>`;
      html +=
        `<table class="cond-table"><thead><tr><th></th><th>Bedingung</th><th>Status</th><th>Wert</th><th>Schwelle</th></tr></thead><tbody>`;
      for (const cond of rows) {
        html +=
          `<tr><td class="cond-${esc(cond.state)}">${esc(cond.stateSymbol)}</td>` +
          `<td>${esc(cond.key)}</td>` +
          `<td class="cond-${esc(cond.state)}">${esc(cond.label)}</td>` +
          `<td>${esc(deps.formatConditionValue(cond.value))}</td>` +
          `<td>${esc(deps.formatConditionValue(cond.threshold))}</td></tr>`;
      }
      html += `</tbody></table>`;
    }
    html += `</div>`;
    return html;
  }

  _facadeHtml(windowId, windowConfig, load) {
    const deps = this._deps;
    if (!windowConfig) {
      return "";
    }
    const model = deps.buildFacadeDiagram(
      windowConfig,
      this._state?.sun ?? null,
      load ?? null,
      this._highlightField,
    );
    return `<div class="diagram-wrap">${deps.renderFacadeDiagram(model)}</div>`;
  }

  _originBadgeHtml(origin, originLabel, esc, unknown = false) {
    const cls = origin ? `origin-${origin}` : "origin-none";
    const label = unknown ? `${originLabel} (unbekannt)` : originLabel;
    return `<span class="origin-badge ${cls}${unknown ? " origin-unknown" : ""}">${esc(label)}</span>`;
  }

  _roomEditorHtml(room, defaults, esc) {
    const deps = this._deps;
    const overrides =
      room.overrides && typeof room.overrides === "object" && !Array.isArray(room.overrides)
        ? room.overrides
        : {};
    let html = `<div class="room-editor">`;
    html +=
      `<div class="room-editor-title">Raum bearbeiten: ${esc(room.name)} ` +
      `<span class="window-id">${esc(room.id)}</span></div>`;
    html += `<div class="edit-grid">`;
    html +=
      `<label class="edit-field">Name` +
      `<input type="text" class="oc-input" data-room-field="name" value="${esc(room.name ?? "")}"/></label>`;
    html +=
      `<label class="edit-field">Innentemperatur (Entity-ID)` +
      `<input type="text" class="oc-input" data-room-field="indoor" placeholder="erben" ` +
      `value="${esc(room.indoor_entity_id ?? "")}"/></label>`;
    html += `</div>`;
    html += `<h4>Overrides (Fenster > Raum > Global)</h4>`;
    html += `<div class="layered-grid">`;
    for (const descriptor of deps.LAYERED_FIELDS) {
      const globalValue =
        defaults && Object.prototype.hasOwnProperty.call(defaults, descriptor.field)
          ? defaults[descriptor.field]
          : undefined;
      const overrideValue =
        Object.prototype.hasOwnProperty.call(overrides, descriptor.field)
          ? overrides[descriptor.field]
          : "";
      html +=
        `<div class="layered-row">` +
        `<div class="layered-head"><span class="layered-label">${esc(descriptor.label)}</span>` +
        `<span class="layered-global">Global: ${esc(globalValue === undefined ? "–" : globalValue)}</span></div>` +
        `<label class="edit-field layered-override">Override` +
        `<input type="number" step="any" class="oc-input" data-room-override="${esc(descriptor.field)}" ` +
        `placeholder="erben" value="${esc(overrideValue)}"/></label>` +
        `</div>`;
    }
    html += `</div>`;
    html += `</div>`;
    return html;
  }

  _newWindowFormHtml(edit, config, esc) {
    const deps = this._deps;
    const form = edit?.newWindow;
    if (!form) {
      return "";
    }
    const rooms = Array.isArray(config?.rooms) ? config.rooms : [];
    const roomOptions = deps.buildRoomOptions(rooms, form.roomId ?? "");
    const fieldError = (key) => {
      const message = form.errors?.[key];
      return message
        ? `<div class="field-error" data-new-window-error="${esc(key)}">${esc(message)}</div>`
        : "";
    };
    const input = (key, label, { type = "text", placeholder = "", value = form[key] ?? "", min = null, max = null } = {}) => {
      const bounds =
        (min === null ? "" : ` min="${esc(min)}"`) +
        (max === null ? "" : ` max="${esc(max)}"`);
      return (
        `<label class="edit-field">${esc(label)}` +
        `<input type="${esc(type)}" class="oc-input${form.errors?.[key] ? " field-invalid" : ""}" ` +
        `data-new-window-field="${esc(key)}" step="any"${bounds} ` +
        `placeholder="${esc(placeholder)}" value="${esc(value)}"/>` +
        `${fieldError(key)}</label>`
      );
    };
    let html = `<div class="new-window-form" data-new-window-form>`;
    html += `<h4>Fenster anlegen</h4>`;
    html +=
      `<div class="edit-hint">Hinzufügen ist eine strukturelle Änderung: Der Entwurf wird erst mit ` +
      `„Übernehmen“ aktiv; danach meldet das Backend reload_required und die Integration muss neu geladen ` +
      `werden (Entry-Reload). Geschichtete Regel- und Temperaturfelder leer lassen heißt „erben“ (Raum/Global).</div>`;
    if (form.error) {
      html += `<div class="banner banner-error" data-new-window-backend-error>${esc(form.error)}</div>`;
    }
    html += `<div class="edit-grid">`;
    html += input("windowId", "Fenster-ID (Pflicht)", {
      placeholder: "z. B. wohnzimmer_sued",
    });
    html += input("name", "Name (optional)", {
      placeholder: "Fällt auf Fenster-ID zurück",
    });
    html +=
      `<label class="edit-field">Raum` +
      `<select class="oc-input" data-new-window-field="roomId">` +
      roomOptions
        .map(
          (option) =>
            `<option value="${esc(option.value)}"${option.selected ? " selected" : ""}>${esc(option.label)}</option>`,
        )
        .join("") +
      `</select>` +
      `${fieldError("roomId")}</label>`;
    html += input("width", "Breite (m)", { type: "number", min: 0 });
    html += input("height", "Höhe (m)", { type: "number", min: 0 });
    html += input("azimuth", "Azimut (°)", { type: "number", min: 0, max: 360 });
    html += input("tilt", "Neigung (°, Standard 90)", {
      type: "number",
      min: 0,
      max: 90,
      value: form.tilt ?? "90",
    });
    html += `</div>`;
    html += `<h4>Regelwerte (optional, leer = erben)</h4>`;
    html += `<div class="layered-grid">`;
    for (const descriptor of deps.LAYERED_FIELDS) {
      html +=
        `<div class="layered-row">` +
        `<label class="edit-field layered-override">${esc(descriptor.label)}` +
        `<input type="number" step="any" class="oc-input${form.errors?.[descriptor.field] ? " field-invalid" : ""}" ` +
        `data-new-window-field="${esc(descriptor.field)}" placeholder="erben" ` +
        `value="${esc(form[descriptor.field] ?? "")}"/>` +
        `${fieldError(descriptor.field)}</label></div>`;
    }
    html += `</div>`;
    html +=
      `<div class="edit-actions">` +
      `<button type="button" class="action-btn primary" data-new-window-submit>Fenster hinzufügen</button>` +
      `<button type="button" class="action-btn" data-new-window-cancel>Abbrechen</button>` +
      `</div>`;
    html += `</div>`;
    return html;
  }

  _settingsHtml(esc) {
    const deps = this._deps;
    const edit = this._settingsEdit;
    const config = edit?.draftConfig ?? this._configData?.config ?? {};
    const defaults =
      config.defaults && typeof config.defaults === "object" && !Array.isArray(config.defaults)
        ? config.defaults
        : {};
    const roomRows = deps.buildRoomRows(config);
    const selectedRoom = edit ? this._selectedRoom(edit) : null;
    let html = `<section class="window-card settings-section">`;
    html += `<div class="window-title">Einstellungen</div>`;
    if (edit) {
      html += `<div class="preview-badge">Vorschau mit aktuellem Zustand</div>`;
    }
    html +=
      `<div class="edit-hint">Globale Standardwerte, Innentemperatur und Räume. ` +
      `Änderungen werden als Entwurf gespeichert und gegen eine Kopie des Live-Zustands geprüft; ` +
      `erst „Übernehmen“ macht sie aktiv. Kein automatisches Übernehmen.</div>`;
    if (edit?.error) {
      html += `<div class="banner banner-error">${esc(edit.error)}</div>`;
    }
    if (edit?.notice) {
      html += `<div class="banner">${esc(edit.notice)}</div>`;
    }
    if (edit && edit.conflictRevision !== null) {
      html +=
        `<div class="banner banner-problem">Aktuelle Revision: ${esc(edit.conflictRevision)}. ` +
        `Der gespeicherte Entwurf basiert auf Revision ${esc(edit.baseRevision)}.</div>` +
        `<button type="button" class="action-btn" data-settings-reload-config>Konfiguration neu laden</button>`;
    }
    if (edit?.reloadRequired) {
      html +=
        `<div class="banner banner-problem">Strukturelle Änderung übernommen (reload_required): Die Integration muss neu geladen werden, damit sie aktiv wird.</div>` +
        `<button type="button" class="action-btn" data-reload-integration>Integration neu laden</button>`;
    }
    html += `<h3>Globale Standardwerte</h3>`;
    html +=
      `<div class="edit-hint">Globale Regelwerte als Zahlen; leeren löscht den Eintrag. ` +
      `Wird ein Wert dadurch für ein Fenster unauflösbar, zeigt das Backend den Fehler und der Wert wird zurückgesetzt.</div>`;
    html += `<div class="layered-grid">`;
    for (const descriptor of deps.LAYERED_FIELDS) {
      const hasValue = Object.prototype.hasOwnProperty.call(defaults, descriptor.field);
      const value = hasValue ? defaults[descriptor.field] : "";
      const highlighted = this._highlightField === descriptor.highlight;
      html +=
        `<div class="layered-row settings-default-row">` +
        `<div class="layered-head"><span class="layered-label">${esc(descriptor.label)}</span></div>` +
        `<label class="edit-field layered-override">Global` +
        `<input type="number" step="any" class="oc-input${highlighted ? " field-highlighted" : ""}" ` +
        `data-default-field="${esc(descriptor.field)}" data-highlight="${esc(descriptor.highlight)}" ` +
        `placeholder="nicht gesetzt" value="${esc(value)}"/></label>` +
        `</div>`;
    }
    html += `</div>`;
    html += `<div class="edit-grid">`;
    html +=
      `<label class="edit-field">Innentemperatur (global)` +
      `<input type="text" class="oc-input" data-global-indoor placeholder="nicht gesetzt" ` +
      `value="${esc(defaults.indoor_entity_id ?? "")}"/></label>`;
    html += `</div>`;
    const bindingRows = deps.buildBindingRows(
      config.entity_ids,
      this._configData?.config?.entity_ids ?? {},
      this._hass?.states,
    );
    html += `<h3>Signal-Entitäten</h3>`;
    html +=
      `<div class="edit-hint">Globale Sensor-Bindungen der Signale. Die Quelle ist eine erwartete ` +
      `Angabe (nur Anzeige). Der Status stammt aus hass.states, sofern verfügbar. Leeren der ` +
      `Entity-ID entfernt die Bindung; das Backend behandelt das Signal dann als fehlend ` +
      `(betroffene Modi bleiben ggf. UNKNOWN).</div>`;
    html += `<div class="binding-list">`;
    for (const row of bindingRows) {
      const chipText =
        row.status === "ok"
          ? `ok · ${row.stateText}${row.ageText ? ` · ${row.ageText}` : ""}`
          : row.status === "missing"
            ? "fehlt"
            : "unbekannt";
      const pendingEntity = edit
        ? this._bindingPendingValue(edit, "entity", row.key)
        : null;
      const entityValue = pendingEntity !== null ? pendingEntity : row.entityId;
      const pendingAttribute = edit
        ? this._bindingPendingValue(edit, "attribute", row.key)
        : null;
      const attributeValue =
        pendingAttribute !== null ? pendingAttribute : row.attribute;
      html +=
        `<div class="binding-row" data-binding-row="${esc(row.key)}">` +
        `<div class="binding-head">` +
        `<span class="binding-label">${esc(row.label)}</span>` +
        `<span class="window-id">${esc(row.key)}</span>` +
        (row.sourceHint
          ? `<span class="binding-source" data-binding-source="${esc(row.key)}">Erwartet: ${esc(row.sourceHint)} (Anzeige)</span>`
          : "") +
        `<span class="binding-status binding-status-${esc(row.status)}" data-binding-status="${esc(row.key)}">${esc(chipText)}</span>` +
        `</div>` +
        `<label class="edit-field">Entity-ID` +
        `<input type="text" class="oc-input" data-binding-entity="${esc(row.key)}" ` +
        `placeholder="domain.entity" value="${esc(entityValue)}"/></label>`;
      if (row.hasAttribute) {
        html +=
          `<label class="edit-field">Attribut (optional)` +
          `<input type="text" class="oc-input" data-binding-attribute="${esc(row.key)}" ` +
          `placeholder="${esc(row.attributePlaceholder)}" value="${esc(attributeValue)}"/></label>`;
      }
      if (row.entityId === "" && entityValue === "") {
        html += row.optional
          ? `<div class="binding-hint">Optional: ohne Bindung wird das Signal nicht verwendet.</div>`
          : `<div class="binding-hint">Keine Bindung: Signal fehlt, betroffene Modi bleiben UNKNOWN.</div>`;
      }
      html += `</div>`;
    }
    html += `</div>`;
    html += `<h3>Räume</h3>`;
    if (roomRows.rooms.length === 0) {
      html += `<div class="empty">Keine Räume konfiguriert.</div>`;
    } else {
      html += `<div class="room-list">`;
      for (let index = 0; index < roomRows.rooms.length; index += 1) {
        const room = roomRows.rooms[index];
        const confirming = edit?.roomDeleteConfirmId === room.id;
        html +=
          `<div class="room-row">` +
          `<span class="room-name">${esc(room.name)} <span class="window-id">${esc(room.id)}</span></span>` +
          `<span class="room-indoor">${esc(room.indoorEntityId ?? "–")}</span>` +
          `<span class="room-counts">${esc(room.windowCount)} Fenster · ${esc(room.overrideCount)} Overrides</span>` +
          `<button type="button" class="action-btn" data-edit-room="${esc(room.id)}">Bearbeiten</button>`;
        if (edit) {
          html +=
            `<div class="room-row-actions">` +
            `<button type="button" class="action-btn" data-move-room-up="${esc(room.id)}"${index === 0 ? " disabled" : ""}>Hoch</button>` +
            `<button type="button" class="action-btn" data-move-room-down="${esc(room.id)}"${index === roomRows.rooms.length - 1 ? " disabled" : ""}>Runter</button>`;
          if (confirming) {
            html +=
              `<span class="inline-confirm">Raum „${esc(room.name)}“ löschen? Die ${esc(room.windowCount)} Fenster dieses Raums bleiben mit ihren Daten erhalten und werden aus der Raumzuordnung entfernt (ohne Raum).</span>` +
              `<button type="button" class="action-btn" data-confirm-delete-room="${esc(room.id)}">Löschen bestätigen</button>` +
              `<button type="button" class="action-btn" data-cancel-delete-room>Abbrechen</button>`;
          } else {
            html +=
              `<button type="button" class="action-btn" data-delete-room="${esc(room.id)}">Löschen</button>`;
          }
          html += `</div>`;
        }
        html += `</div>`;
      }
      html += `</div>`;
    }
    if (roomRows.unassignedWindowCount > 0) {
      html +=
        `<div class="edit-hint">${esc(roomRows.unassignedWindowCount)} Fenster ohne Raumzuordnung.</div>`;
    }
    html += `<div class="edit-actions">`;
    html += `<button type="button" class="action-btn" data-add-room>Raum hinzufügen</button>`;
    html += `<button type="button" class="action-btn" data-add-window>Fenster anlegen</button>`;
    if (!edit) {
      html += `<button type="button" class="action-btn" data-settings-edit>Einstellungen bearbeiten</button>`;
    }
    html += `</div>`;
    if (edit) {
      if (selectedRoom) {
        html += this._roomEditorHtml(selectedRoom, defaults, esc);
      }
      if (edit.newWindow) {
        html += this._newWindowFormHtml(edit, config, esc);
      }
      html +=
        `<div class="edit-actions">` +
        `<button type="button" class="action-btn primary" data-settings-apply>Übernehmen</button>` +
        `<button type="button" class="action-btn" data-settings-discard>Verwerfen</button>` +
        `</div>`;
    }
    html += `</section>`;
    return html;
  }

  _thermalHtml(edit, draftWindow, esc) {
    const thermal =
      edit?.thermal && typeof edit.thermal === "object"
        ? edit.thermal
        : { running: false, result: null, error: null, meta: null };
    const meta =
      thermal.meta && typeof thermal.meta === "object"
        ? thermal.meta
        : thermal.result && typeof thermal.result === "object"
          ? thermal.result
          : null;
    const roomKey =
      typeof draftWindow?.room_id === "string" && draftWindow.room_id
        ? draftWindow.room_id
        : edit.windowId;
    const storedRaw = this._configData?.config?.thermal?.[roomKey];
    const stored =
      storedRaw && typeof storedRaw === "object" && !Array.isArray(storedRaw)
        ? storedRaw
        : null;
    const numberText = (value) =>
      value === null || value === undefined ? "–" : String(value);
    const rmseText = (value) =>
      value === null || value === undefined ? "–" : `${value} °C`;
    let html = `<div class="thermal-calibration" data-thermal-calibration>`;
    html += `<h3>Thermik kalibrieren</h3>`;
    html +=
      `<div class="edit-hint">Kalibriert H und C des 1R1C-Wärmemodells aus bis zu 14 Tagen ` +
      `Recorder-Daten (Innentemperatur, Außentemperatur, GHI als Solar-Proxy) im Executor und ` +
      `speichert die Kalibrierung unter Raum-Schlüssel „${esc(roomKey)}“ in der Config Entry. ` +
      `Ungültige Ergebnisse überschreiben keine bestehende Kalibrierung.</div>`;
    html +=
      `<div class="edit-hint thermal-o4-note" data-thermal-o4-note>O4: Die Kalibrierung ist ` +
      `kein Regeleingang und wird von keiner Regel und keiner Policy (LIVE/REPLAY) gelesen.</div>`;
    if (stored) {
      html +=
        `<div class="thermal-stored" data-thermal-stored>Gespeicherte Kalibrierung (${esc(roomKey)}): ` +
        `H ${esc(numberText(stored.h_w_per_k))} W/K · C ${esc(numberText(stored.c_kwh_per_k))} kWh/K · ` +
        `RMSE ${esc(rmseText(stored.rmse_c))} · n=${esc(numberText(stored.n_samples))} · ` +
        `${stored.valid ? "gültig" : "ungültig"}</div>`;
    } else {
      html +=
        `<div class="thermal-stored thermal-empty" data-thermal-stored>Keine gespeicherte ` +
        `Kalibrierung (${esc(roomKey)}).</div>`;
    }
    if (meta) {
      const metaParts = [];
      if (typeof meta.source === "string" && meta.source !== "") {
        metaParts.push(`Quelle: ${esc(meta.source)}`);
      }
      if (meta.truncated === true) {
        metaParts.push("gekürzt/Statistik-Fallback");
      }
      if (meta.resolution_limited === true) {
        metaParts.push("reduzierte Auflösung (Stundengitter)");
      }
      if (Array.isArray(meta.warnings) && meta.warnings.length > 0) {
        metaParts.push(`Warnungen: ${esc(meta.warnings.join(", "))}`);
      }
      if (metaParts.length > 0) {
        html += `<div class="thermal-load-meta" data-thermal-meta>${metaParts.join(" · ")}</div>`;
      }
    }
    if (thermal.error) {
      html += `<div class="banner banner-error" data-thermal-error>${esc(thermal.error)}</div>`;
    }
    if (thermal.result && typeof thermal.result === "object") {
      const res = thermal.result;
      if (res.valid) {
        html +=
          `<div class="banner thermal-result" data-thermal-result>Kalibrierung ` +
          `${res.stored === false ? "nicht gespeichert" : "gespeichert"}: ` +
          `H ${esc(numberText(res.h_w_per_k))} W/K · C ${esc(numberText(res.c_kwh_per_k))} kWh/K · ` +
          `RMSE ${esc(rmseText(res.rmse_c))} · n=${esc(numberText(res.n_samples))}</div>`;
      } else {
        html +=
          `<div class="banner banner-problem" data-thermal-result>Kalibrierung ungültig ` +
          `(nicht gespeichert; bestehende Kalibrierung bleibt erhalten): ` +
          `H ${esc(numberText(res.h_w_per_k))} W/K · C ${esc(numberText(res.c_kwh_per_k))} kWh/K · ` +
          `RMSE ${esc(rmseText(res.rmse_c))} · n=${esc(numberText(res.n_samples))}</div>`;
      }
    }
    html += `<div class="edit-actions">`;
    if (thermal.running) {
      html += `<span class="thermal-spinner" data-thermal-spinner aria-hidden="true"></span>`;
    }
    html +=
      `<button type="button" class="action-btn" data-calibrate-thermal` +
      `${thermal.running ? " disabled" : ""}>` +
      `${thermal.running ? "Kalibriert…" : "Thermik kalibrieren"}</button>`;
    html += `</div></div>`;
    return html;
  }

  _editHtml(esc, topBanner = "") {
    const deps = this._deps;
    const edit = this._editing;
    const draftWindow = this._draftWindow();
    const displayName =
      this._windowNames[edit.windowId] ?? draftWindow?.name ?? edit.windowId;
    let html = `<section class="window-card edit-section">`;
    html +=
      `<div class="window-title">Fenster bearbeiten: ${esc(displayName)} ` +
      `<span class="window-id">${esc(edit.windowId)}</span></div>`;
    html += topBanner;
    html += `<div class="preview-badge">Vorschau mit aktuellem Zustand</div>`;
    html += `<div class="edit-hint">Änderungen werden als Entwurf gespeichert und sofort gegen eine Kopie des Live-Zustands geprüft (Backend-Vorschau). Erst „Übernehmen“ macht den Entwurf aktiv.</div>`;
    if (edit.error) {
      html += `<div class="banner banner-error">${esc(edit.error)}</div>`;
    }
    if (edit.notice) {
      html += `<div class="banner">${esc(edit.notice)}</div>`;
    }
    if (edit.conflictRevision !== null) {
      html +=
        `<div class="banner banner-problem">Aktuelle Revision: ${esc(edit.conflictRevision)}. ` +
        `Der gespeicherte Entwurf basiert auf Revision ${esc(edit.baseRevision)}.</div>` +
        `<button type="button" class="action-btn" data-reload-config>Konfiguration neu laden</button>`;
    }
    if (edit.reloadRequired) {
      html +=
        `<div class="banner banner-problem">Strukturelle Änderung übernommen: Die Integration muss neu geladen werden, damit sie aktiv wird.</div>` +
        `<button type="button" class="action-btn" data-reload-integration>Integration neu laden</button>`;
    }
    if (!draftWindow) {
      const noWindows =
        Array.isArray(edit.draftConfig?.windows) &&
        edit.draftConfig.windows.length === 0;
      html += `<div class="empty">${
        noWindows
          ? "Keine Fenster im Entwurf vorhanden."
          : "Dieses Fenster ist im Entwurf nicht vorhanden."
      }</div>`;
    } else {
      const layeredNames = new Set(deps.LAYERED_FIELDS.map((entry) => entry.field));
      const editRooms = Array.isArray(edit.draftConfig?.rooms)
        ? edit.draftConfig.rooms
        : [];
      const roomOptions = deps.buildRoomOptions(editRooms, draftWindow.room_id ?? "");
      html += `<div class="edit-grid">`;
      html +=
        `<label class="edit-field">Raum` +
        `<select class="oc-input" data-window-room>` +
        roomOptions
          .map(
            (option) =>
              `<option value="${esc(option.value)}"${option.selected ? " selected" : ""}>${esc(option.label)}</option>`,
          )
          .join("") +
        `</select></label>`;
      for (const descriptor of deps.EDITABLE_WINDOW_FIELDS) {
        if (layeredNames.has(descriptor.field)) {
          continue;
        }
        const value = deps.getWindowFieldValue(draftWindow, descriptor.field);
        const highlighted = this._highlightField === descriptor.highlight;
        html +=
          `<label class="edit-field">${esc(descriptor.label)}` +
          `<input type="number" step="any" class="oc-input${highlighted ? " field-highlighted" : ""}" ` +
          `data-edit-field="${esc(descriptor.field)}" data-highlight="${esc(descriptor.highlight)}" ` +
          `value="${esc(value === undefined ? "" : value)}"/></label>`;
      }
      html += `</div>`;

      const editDefaults =
        edit.draftConfig?.defaults &&
        typeof edit.draftConfig.defaults === "object" &&
        !Array.isArray(edit.draftConfig.defaults)
          ? edit.draftConfig.defaults
          : {};
      // Backend origins (get_config / save_draft / preview_current) are
      // authoritative; the local derivation is a clearly-labelled fallback
      // only when the backend response carried no origins.
      const originState = deps.resolveWindowOriginState(
        edit.windowId,
        edit.layerMeta,
        draftWindow,
        editRooms,
      );
      const origins = originState.origins;
      const indoorState = deps.resolveIndoorLevelState(
        edit.draftConfig,
        edit.windowId,
        edit.layerMeta,
      );
      const roomId = typeof draftWindow.room_id === "string" ? draftWindow.room_id : null;
      const room =
        roomId === null
          ? null
          : (editRooms.find((entry) => entry?.id === roomId) ?? null);
      const roomOverrides =
        room?.overrides && typeof room.overrides === "object" ? room.overrides : null;
      const layeredRows = deps.buildLayeredFieldRows(
        draftWindow,
        origins,
        editDefaults,
        roomOverrides,
      );
      html += `<h3>Regelwerte (Fenster &gt; Raum &gt; Global)</h3>`;
      html +=
        `<div class="edit-hint">Effektiver Wert und Herkunft kommen aus der geschichteten Konfiguration ` +
        `(Fenster schlägt Raum, Raum schlägt Global). Ein Override ersetzt den geerbten Wert; ` +
        `leeren heißt „erben“ und entfernt das Fenster-Override aus dem Entwurf.</div>`;
      if (originState.source === "fallback" || indoorState.source === "fallback") {
        html +=
          `<div class="banner banner-problem fallback-origin-note">` +
          `Herkunft clientseitig abgeleitet (Fallback): Das Backend hat keine Herkunftsdaten für diesen Entwurf geliefert.</div>`;
      }
      html += `<div class="layered-grid">`;
      for (const row of layeredRows) {
        const highlighted = this._highlightField === row.field;
        const descriptor = deps.LAYERED_FIELDS.find((entry) => entry.field === row.field);
        const highlight = descriptor?.highlight ?? row.field;
        const effectiveText =
          row.effectiveValue === null || row.effectiveValue === undefined
            ? "–"
            : String(row.effectiveValue);
        const overrideText =
          row.overrideValue === null || row.overrideValue === undefined
            ? ""
            : String(row.overrideValue);
        html +=
          `<div class="layered-row">` +
          `<div class="layered-head"><span class="layered-label">${esc(row.label)}</span>` +
          this._originBadgeHtml(row.origin, row.originLabel, esc, row.unknownOrigin) +
          `</div>` +
          `<div class="layered-effective">Effektiv: ${esc(effectiveText)}</div>` +
          `<label class="edit-field layered-override">Override` +
          `<input type="number" step="any" class="oc-input${highlighted ? " field-highlighted" : ""}" ` +
          `data-window-override="${esc(row.field)}" data-highlight="${esc(highlight)}" ` +
          `placeholder="erben" value="${esc(overrideText)}"/></label>` +
          `</div>`;
      }
      html += `</div>`;

      const indoor = indoorState;
      const indoorOriginLabel =
        indoor.origin !== null ? (deps.ORIGIN_LABELS[indoor.origin] ?? indoor.origin) : "nicht gesetzt";
      const indoorMap =
        edit.draftConfig?.indoor_entity_ids &&
        typeof edit.draftConfig.indoor_entity_ids === "object"
          ? edit.draftConfig.indoor_entity_ids
          : {};
      const windowIndoorValue =
        Object.prototype.hasOwnProperty.call(indoorMap, edit.windowId)
          ? indoorMap[edit.windowId]
          : "";
      html += `<h3>Innentemperatur (Fenster &gt; Raum &gt; Global)</h3>`;
      html += `<div class="indoor-levels">`;
      html +=
        `<div class="level-row"><span class="level-label">Global</span>` +
        `<span class="level-value">${esc(indoor.global ?? "–")}</span></div>`;
      html +=
        `<div class="level-row"><span class="level-label">Raum</span>` +
        `<span class="level-value">${esc(indoor.room ?? "–")}</span></div>`;
      html +=
        `<div class="level-row"><span class="level-label">Fenster</span>` +
        `<span class="level-value">${esc(indoor.window ?? "–")}</span></div>`;
      html +=
        `<div class="level-row level-effective"><span class="level-label">Effektiv</span>` +
        `<span class="level-value">${esc(indoor.effective ?? "–")}</span>` +
        this._originBadgeHtml(indoor.origin, indoorOriginLabel, esc, false) +
        `</div>`;
      html += `</div>`;
      html +=
        `<label class="edit-field layered-override">Fenster-Override (Innentemperatur)` +
        `<input type="text" class="oc-input" data-window-indoor placeholder="erben" ` +
        `value="${esc(windowIndoorValue)}"/></label>`;

      html += this._thermalHtml(edit, draftWindow, esc);

      const draftWindows = Array.isArray(edit.draftConfig?.windows)
        ? edit.draftConfig.windows
        : [];
      html += `<div class="window-remove-actions">`;
      if (edit.removeConfirm) {
        html +=
          `<span class="inline-confirm">Fenster „${esc(displayName)}“ wirklich aus dem Entwurf entfernen?</span>`;
        if (draftWindows.length <= 1) {
          html +=
            `<div class="banner banner-problem" data-remove-last-window-warning>` +
            `Achtung: Dies ist das letzte Fenster im Entwurf. Danach ist die Fensterliste leer; ` +
            `die Indoor-Bindung und die fensterspezifischen Werte dieses Fensters entfallen ` +
            `(globale Standardwerte bleiben erhalten). Beim Übernehmen prüft das Backend den Entwurf.` +
            `</div>`;
        }
        html +=
          `<button type="button" class="action-btn" data-remove-window-confirm>Entfernen bestätigen</button>` +
          `<button type="button" class="action-btn" data-remove-window-cancel>Abbrechen</button>`;
      } else {
        html +=
          `<button type="button" class="action-btn" data-remove-window>Fenster entfernen</button>`;
      }
      html += `</div>`;

      const previewWindow =
        edit.preview?.result?.windows?.[edit.windowId] ?? this._traceWindow(edit.windowId);
      html += `<h3>Konfigurationsgrafik (Entwurf)</h3>`;
      html += this._facadeHtml(edit.windowId, draftWindow, previewWindow?.load ?? null);

      const previewRules =
        previewWindow?.rules && typeof previewWindow.rules === "object"
          ? previewWindow.rules
          : {};
      const previewKinds = Object.keys(previewRules).sort();
      if (previewKinds.length > 0) {
        html += `<h3>Regelbilder (Entwurf)</h3>`;
        for (const kind of previewKinds) {
          html +=
            `<div class="preview-rule" data-preview-rule="${esc(kind)}">` +
            `<div class="edit-hint">${esc(kind)}</div>` +
            `<div class="diagram-wrap">${deps.renderRuleDiagram(deps.buildRuleDiagram(previewRules[kind], draftWindow))}</div>` +
            `</div>`;
        }
      }

      html += `<h3>Tagesverlauf (Entwurf)</h3>`;
      if (edit.dayChart) {
        const model = deps.buildDayChart(
          edit.dayChart,
          draftWindow,
          true,
          this._highlightField,
        );
        html += `<div class="diagram-wrap">${deps.renderDayChart(model)}</div>`;
        html += `<h3>Unterschiede aktiv ↔ Entwurf</h3>`;
        html += deps.renderComparisonHtml(deps.buildComparisonModel(edit.dayChart));
      } else {
        html += `<div class="empty">Tagesverlauf wird geladen…</div>`;
      }
    }

    html +=
      `<div class="edit-actions">` +
      `<button type="button" class="action-btn primary" data-apply-draft>Übernehmen</button>` +
      `<button type="button" class="action-btn" data-discard-draft>Verwerfen</button>` +
      `</div>`;

    html += `<h3>Legacy-Import einfügen</h3>`;
    if (edit.importError) {
      html += `<div class="banner banner-error">${esc(edit.importError)}</div>`;
    }
    html +=
      `<div class="edit-hint">Fügt windows und indoor_entity_ids aus dem eingefügten Legacy-JSON in den Entwurf ein. Name, Standort, Engine, Entity-IDs und Thermik der aktuellen Konfiguration bleiben erhalten. Kein automatisches Übernehmen.</div>` +
      `<textarea class="import-text" data-import-text rows="6" placeholder='{"windows": [...], "indoor_entity_ids": {...}}'>${esc(edit.importText ?? "")}</textarea>` +
      `<div><button type="button" class="action-btn" data-import-apply>Import in Entwurf übernehmen</button></div>`;
    html += `</section>`;
    return html;
  }

  _simulationHtml(esc) {
    const deps = this._deps;
    const sim = this._simulation;
    const hasDraft = this._configData?.draft !== null && this._configData?.draft !== undefined;
    const isManual = sim.source === "manual";
    const statusText =
      sim.status === "running"
        ? "Läuft…"
        : sim.status === "cancelling"
          ? "Wird abgebrochen…"
          : sim.status === "cancelled"
            ? "Abgebrochen"
            : sim.status === "done"
              ? "Fertig"
              : sim.status === "error"
                ? "Fehler"
                : "Bereit";
    let html = `<section class="window-card sim-section">`;
    html += `<div class="window-title">Simulation</div>`;
    html += `<div class="edit-hint">Zeitraum-Simulation gegen den Recorder oder das Archiv, oder ein manuelles (künstliches) Szenario. Läuft immer gegen eine Kopie mit frischem Zustand – der Entwurf wird nie automatisch übernommen.</div>`;
    const fieldErrors = Object.values(sim.fieldErrors ?? {});
    if (fieldErrors.length > 0) {
      html += `<div class="banner banner-error">`;
      for (const message of fieldErrors) {
        html += `<div>${esc(message)}</div>`;
      }
      html += `</div>`;
    }
    html += `<div class="sim-controls">`;
    html +=
      `<label class="edit-field">Quelle` +
      `<select data-sim-field="source" class="oc-input">` +
      `<option value="recorder"${sim.source === "recorder" ? " selected" : ""}>Recorder</option>` +
      `<option value="archive"${sim.source === "archive" ? " selected" : ""}>Archiv</option>` +
      `<option value="manual"${sim.source === "manual" ? " selected" : ""}>Manuell (künstlich)</option>` +
      `</select></label>`;
    const rangeDisabled = isManual ? " disabled" : "";
    html +=
      `<label class="edit-field">Start` +
      `<input type="datetime-local" class="oc-input" data-sim-field="start" value="${esc(sim.start ?? "")}"${rangeDisabled}/></label>`;
    html +=
      `<label class="edit-field">Ende` +
      `<input type="datetime-local" class="oc-input" data-sim-field="end" value="${esc(sim.end ?? "")}"${rangeDisabled}/></label>`;
    html +=
      `<label class="edit-field">Konfiguration` +
      `<select data-sim-field="configSource" class="oc-input">` +
      `<option value="active"${sim.configSource !== "draft" ? " selected" : ""}>Aktiv</option>` +
      `<option value="draft"${sim.configSource === "draft" ? " selected" : ""}${hasDraft ? "" : " disabled"}>Entwurf</option>` +
      `</select></label>`;
    if (!hasDraft) {
      html += `<div class="edit-hint">Kein Entwurf vorhanden – nur die aktive Konfiguration läuft.</div>`;
    } else if (sim.configSource !== "draft") {
      html += `<div class="edit-hint">Entwurf vorhanden – für einen Vergleich aktiv ↔ Entwurf „Entwurf“ als Konfiguration wählen. Mit „Aktiv“ läuft nur die aktive Konfiguration (kein Entwurf-Lauf, kein Diff).</div>`;
    }
    html += `</div>`;
    if (isManual) {
      html +=
        `<label class="edit-field">Künstliches Szenario (JSON-Snapshots)` +
        `<textarea class="import-text" data-sim-manual rows="6" placeholder='[{"taken_at": "2026-06-01T10:00:00+02:00", "readings": {}}]'>${esc(sim.manualText ?? "")}</textarea></label>`;
    }
    html +=
      `<div class="window-actions">` +
      `<button type="button" class="action-btn primary" data-sim-run${sim.running ? " disabled" : ""}>Simulation starten</button>` +
      `<button type="button" class="action-btn" data-sim-cancel${sim.running ? "" : " disabled"}>Abbrechen</button>` +
      `</div>`;
    html += `<div class="sim-status" data-sim-status>${esc(statusText)}</div>`;
    if (sim.result) {
      html += deps.renderSimulationResultHtml(deps.summarizeSimulationResult(sim.result));
    }
    html += `</section>`;
    return html;
  }
  _render() {
    const deps = this._deps;
    const esc = deps.escapeHtml;
    const preFocus = this._captureFocus();
    const state = this._state;
    let html = `<style>${deps.PANEL_CSS}</style>`;

    if (state?.error) {
      const errorBanner = `<div class="banner banner-error">Fehler vom Backend: ${esc(state.error)} (entry_id: ${esc(state.entry_id ?? "–")})</div>`;
      if (this._editing) {
        // A backend error payload must not detonate the editor (its
        // Apply/Discard controls included): render the normal editing
        // frame with the error as a banner inside it, restore focus.
        html += this._editHtml(esc, errorBanner);
        this.shadowRoot.innerHTML = html;
        this._restoreFocus(preFocus);
        return;
      }
      if (this._settingsEdit) {
        html += errorBanner;
        html += this._settingsHtml(esc);
        this.shadowRoot.innerHTML = html;
        this._restoreFocus(preFocus);
        return;
      }
      html += errorBanner;
      html += this._simulationHtml(esc);
      this.shadowRoot.innerHTML = html;
      return;
    }

    const quality = deps.qualityLabel(state);
    const rows = deps.buildWindowRows(state, this._windowNames);
    this._rows = rows;
    const takenAt = state?.last_result?.taken_at ?? "–";
    html +=
      `<div class="banner${quality.isProblem ? " banner-problem" : ""}">` +
      `Datenstatus: <span class="quality quality-${esc(quality.key)}">${esc(quality.label)}</span>` +
      ` · Revision ${esc(state?.revision ?? "–")} · Stand ${esc(takenAt)}</div>`;
    if (this._error) {
      html += `<div class="banner banner-error">Aktualisierung fehlgeschlagen: ${esc(this._error?.message ?? this._error)} (erneuter Versuch in 5 Sekunden)</div>`;
    }

    const reloadBanner =
      typeof deps.buildReloadRequiredBanner === "function"
        ? deps.buildReloadRequiredBanner(state)
        : { show: state?.reload_required === true };
    if (reloadBanner.show) {
      const bannerMessage =
        reloadBanner.message ??
        "Strukturelle Änderung übernommen: Die Integration muss neu geladen werden, damit sie aktiv wird.";
      const bannerButton = reloadBanner.buttonLabel ?? "Integration neu laden";
      html += `<div class="banner banner-problem">${esc(bannerMessage)}</div>`;
      html += `<button type="button" class="action-btn" data-reload-integration>${esc(bannerButton)}</button>`;
    }

    if (rows.length === 0) {
      html += `<div class="empty">Keine Fenster vorhanden.</div>`;
      if (!this._editing && deps.shouldShowImportSection(rows)) {
        html += this._firstImportHtml(esc);
      }
      html += this._settingsHtml(esc);
      html += this._simulationHtml(esc);
      if (this._editing) {
        html += this._editHtml(esc);
      }
      this.shadowRoot.innerHTML = html;
      this._restoreFocus(preFocus);
      return;
    }

    rows.forEach((row, windowIndex) => {
      const traceWindow = this._traceWindow(row.windowId);
      html += `<section class="window-card">`;
      html +=
        `<div class="window-title">${esc(row.name)} <span class="window-id">${esc(row.windowId)}</span>` +
        (row.dataProblem ? `<span class="data-problem">Datenproblem</span>` : "") +
        `</div>`;
      html += this._facadeHtml(row.windowId, this._activeWindowConfig(row.windowId), traceWindow?.load ?? null);
      html += `<div class="rules">`;
      row.rules.forEach((rule, ruleIndex) => {
        const key = `${windowIndex}:${ruleIndex}`;
        const expanded = this._expanded.has(key);
        html +=
          `<button type="button" class="rule-row" data-window-index="${windowIndex}" data-rule-index="${ruleIndex}" aria-expanded="${expanded}">` +
          `<span class="rule-label">${esc(rule.label)}</span>` +
          `<span class="rule-state state-${esc(rule.state)}">${esc(rule.stateLabel)}</span>` +
          (rule.mode !== null && rule.mode !== undefined
            ? `<span class="rule-mode">Modus ${esc(rule.mode)}</span>`
            : "") +
          (rule.reasonTextKey
            ? `<span class="rule-reason">${esc(rule.reasonTextKey)}</span>`
            : "") +
          `</button>`;
        if (expanded) {
          html += this._debugTraceHtml(rule, esc, row.windowId);
        }
      });
      html += `</div>`;
      html +=
        `<div class="window-actions">` +
        `<button type="button" class="action-btn" data-day-window="${esc(row.windowId)}">Tagesverlauf</button>` +
        `<button type="button" class="action-btn" data-edit-window="${esc(row.windowId)}">Bearbeiten</button>` +
        `</div>`;
      if (this._dayChartErrors[row.windowId]) {
        html += `<div class="banner banner-error">Tagesverlauf: ${esc(this._dayChartErrors[row.windowId])}</div>`;
      }
      const dayChart = this._dayCharts[row.windowId];
      if (dayChart) {
        const model = deps.buildDayChart(
          dayChart,
          this._activeWindowConfig(row.windowId),
          false,
          this._highlightField,
        );
        html += `<div class="diagram-wrap">${deps.renderDayChart(model)}</div>`;
      }
      html += `</section>`;
    });

    html += this._settingsHtml(esc);
    html += this._simulationHtml(esc);
    if (this._editing) {
      html += this._editHtml(esc);
    }
    this.shadowRoot.innerHTML = html;
    this._restoreFocus(preFocus);
  }

  _captureFocus() {
    const active = this.shadowRoot.activeElement;
    if (!active) {
      return null;
    }
    const simField = active.getAttribute?.("data-sim-field");
    if (simField) {
      return { kind: "sim-field", field: simField };
    }
    if (active.matches?.("textarea[data-sim-manual]")) {
      let selectionStart = null;
      let selectionEnd = null;
      try {
        selectionStart = active.selectionStart;
        selectionEnd = active.selectionEnd;
      } catch {
        selectionStart = null;
        selectionEnd = null;
      }
      return { kind: "sim-manual", selectionStart, selectionEnd };
    }
    if (active.matches?.("textarea[data-import-first-text]")) {
      let selectionStart = null;
      let selectionEnd = null;
      try {
        selectionStart = active.selectionStart;
        selectionEnd = active.selectionEnd;
      } catch {
        selectionStart = null;
        selectionEnd = null;
      }
      return { kind: "first-import", selectionStart, selectionEnd };
    }
    if (active.matches?.("textarea[data-import-text]")) {
      let selectionStart = null;
      let selectionEnd = null;
      try {
        selectionStart = active.selectionStart;
        selectionEnd = active.selectionEnd;
      } catch {
        selectionStart = null;
        selectionEnd = null;
      }
      return { kind: "import", selectionStart, selectionEnd };
    }
    const selector = this._focusSelectorFor(active);
    if (selector) {
      let selectionStart = null;
      let selectionEnd = null;
      try {
        selectionStart = active.selectionStart;
        selectionEnd = active.selectionEnd;
      } catch {
        selectionStart = null;
        selectionEnd = null;
      }
      return { kind: "selector", selector, selectionStart, selectionEnd };
    }
    const field = active.getAttribute?.("data-edit-field");
    return field ? { kind: "field", field } : null;
  }

  _focusSelectorFor(active) {
    if (!active?.matches) {
      return null;
    }
    const attr = (name) => {
      const value = active.getAttribute(name);
      return value === null ? null : `input[${name}="${CSS.escape(value)}"]`;
    };
    if (active.matches("select[data-window-room]")) {
      return "select[data-window-room]";
    }
    if (active.matches("select[data-new-window-field]")) {
      const value = active.getAttribute("data-new-window-field");
      return value === null
        ? null
        : `select[data-new-window-field="${CSS.escape(value)}"]`;
    }
    if (active.matches("input[data-new-window-field]")) {
      return attr("data-new-window-field");
    }
    if (active.matches("input[data-default-field]")) {
      return attr("data-default-field");
    }
    if (active.matches("input[data-global-indoor]")) {
      return "input[data-global-indoor]";
    }
    if (active.matches("input[data-binding-entity]")) {
      return attr("data-binding-entity");
    }
    if (active.matches("input[data-binding-attribute]")) {
      return attr("data-binding-attribute");
    }
    if (active.matches("input[data-room-field]")) {
      return attr("data-room-field");
    }
    if (active.matches("input[data-room-override]")) {
      return attr("data-room-override");
    }
    if (active.matches("input[data-window-override]")) {
      return attr("data-window-override");
    }
    if (active.matches("input[data-window-indoor]")) {
      return "input[data-window-indoor]";
    }
    return null;
  }

  _restoreFocus(preFocus) {
    // Whatever editor element was focused before the re-render (numeric
    // field or import textarea) gets focus back afterwards, so neither
    // a poll nor a preview refresh steals text focus. A successful
    // restore in ANY branch clears _focusField, so no stale numeric
    // fallback can steal focus on a later render (I4 hygiene).
    const deps = this._deps;
    try {
      if (preFocus?.kind === "selector") {
        const el = this.shadowRoot.querySelector(preFocus.selector);
        if (el) {
          el.focus();
          try {
            if (
              typeof preFocus.selectionStart === "number" &&
              typeof preFocus.selectionEnd === "number"
            ) {
              el.setSelectionRange?.(preFocus.selectionStart, preFocus.selectionEnd);
            } else {
              el.setSelectionRange?.(el.value.length, el.value.length);
            }
          } catch {
            // Selection restore is best-effort.
          }
        }
        return;
      }
      if (preFocus?.kind === "sim-manual") {
        try {
          const textarea = this.shadowRoot.querySelector("textarea[data-sim-manual]");
          if (textarea) {
            textarea.focus();
            try {
              textarea.setSelectionRange(preFocus.selectionStart, preFocus.selectionEnd);
            } catch {
              // Selection restore is best-effort.
            }
          }
        } finally {
          this._focusField = null;
        }
        return;
      }
      if (preFocus?.kind === "sim-field") {
        try {
          const el = this.shadowRoot.querySelector(
            `[data-sim-field="${CSS.escape(preFocus.field)}"]`,
          );
          if (el) {
            el.focus();
            try {
              el.setSelectionRange?.(el.value.length, el.value.length);
            } catch {
              // Selection restore is best-effort (guarded per ruling).
            }
          }
        } finally {
          this._focusField = null;
        }
        return;
      }
      if (preFocus?.kind === "first-import") {
        const textarea = this.shadowRoot.querySelector("textarea[data-import-first-text]");
        if (textarea) {
          textarea.focus();
          const [start, end] = deps.selectionRangeForRestore(
            textarea.value.length,
            preFocus.selectionStart,
            preFocus.selectionEnd,
          );
          try {
            textarea.setSelectionRange(start, end);
          } catch {
            // Selection restore is best-effort (guarded per ruling).
          }
          this._focusField = null;
        }
        return;
      }
      const target = deps.resolveFocusRestore(preFocus, this._focusField);
      if (!target) {
        return;
      }
      if (target.kind === "import") {
        const textarea = this.shadowRoot.querySelector("textarea[data-import-text]");
        if (textarea) {
          textarea.focus();
          const [start, end] = deps.selectionRangeForRestore(
            textarea.value.length,
            target.selectionStart,
            target.selectionEnd,
          );
          try {
            textarea.setSelectionRange(start, end);
          } catch {
            // Selection restore is best-effort (guarded per ruling).
          }
          this._focusField = null;
        }
        return;
      }
      const input = this.shadowRoot.querySelector(
        `input[data-edit-field="${CSS.escape(target.field)}"]`,
      );
      try {
        if (input) {
          input.focus();
          try {
            const len = input.value.length;
            input.setSelectionRange?.(len, len);
          } catch {
            // Number inputs do not support selection in Chromium
            // (InvalidStateError); selection is best-effort only.
          }
        }
      } finally {
        // Every exit path of this branch (restored, selection threw,
        // or target input not found) must leave _focusField cleared,
        // so no stale fallback can resurrect on a later render.
        this._focusField = null;
      }
    } catch {
      // Focus restore is a convenience only.
    }
  }
}

if (!customElements.get(PANEL_ELEMENT_NAME)) {
  customElements.define(PANEL_ELEMENT_NAME, SolarWindowSystemPanel);
}