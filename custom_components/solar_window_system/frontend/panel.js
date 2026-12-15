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
    this._firstImport = null;
    this._highlightField = null;
    this._focusField = null;
    this._debounceTimer = null;
    this._editSeq = 0;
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
    this._editing.error = null;
    this._scheduleRefresh();
  }

  _onChange(event) {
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

  async _openEditor(windowId) {
    if (!this._api || !this._entryId) {
      return;
    }
    if (!this._configData) {
      await this._loadConfig(this._entryId);
    }
    const base = this._configData?.draft ?? this._configData?.config;
    if (!base) {
      return;
    }
    this._editing = {
      windowId,
      draftConfig: clonePlain(base),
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
      reloadRequired: false,
      conflictRevision: null,
    };
    this._highlightField = null;
    this._focusField = null;
    this._render();
    await this._refreshPreview();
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
      if (seq !== this._editSeq || !this._editing) {
        return;
      }
      if (saved?.error) {
        edit.error = saved.message ?? saved.error;
        this._render();
        return;
      }
      const preview = await this._api.previewCurrent(this._entryId, payload);
      if (seq !== this._editSeq || !this._editing) {
        return;
      }
      if (preview?.error) {
        edit.error = preview.message ?? preview.error;
        this._render();
        return;
      }
      edit.preview = preview;
      const chart = await this._api.getDayChart(this._entryId, {
        window_id: edit.windowId,
        day: todayLocal(),
        source: "recorder",
        config_source: "draft",
      });
      if (seq !== this._editSeq || !this._editing) {
        return;
      }
      if (chart?.error) {
        edit.error = chart.message ?? chart.error;
      } else {
        edit.dayChart = chart;
        edit.error = null;
      }
      this._render();
    } catch (err) {
      if (seq === this._editSeq && this._editing) {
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
    try {
      await this._api.discardDraft(this._entryId);
    } catch {
      // Closing the editor restores the active view either way.
    }
    this._editing = null;
    this._highlightField = null;
    this._focusField = null;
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
    edit.draftConfig = clonePlain(active);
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
    this._editing = null;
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
    return !!this._editing || this._firstImportBusy();
  }

  _firstImportHtml(esc) {
    const fi = this._firstImport ?? {
      importText: "",
      importError: null,
      error: null,
      notice: null,
      draftConfig: null,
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
    fi.draftConfig = result.config;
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
      fi.notice =
        "Import in den Entwurf übernommen – prüfen und dann „Übernehmen“ klicken. " +
        "Es erfolgt kein automatisches Übernehmen.";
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
        this._dayChartErrors[windowId] = chart.message ?? chart.error;
      } else {
        this._dayCharts[windowId] = chart;
        delete this._dayChartErrors[windowId];
      }
    } catch (err) {
      this._dayChartErrors[windowId] = err?.message ?? String(err);
    }
    if (this._state) {
      this._render();
    }
  }

  // --- rendering ----------------------------------------------------

  _renderPlain(message, bannerClass) {
    const esc = this._deps?.escapeHtml ?? ((v) => String(v ?? ""));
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
      html += `<div class="empty">Dieses Fenster ist im Entwurf nicht vorhanden.</div>`;
    } else {
      html += `<div class="edit-grid">`;
      for (const descriptor of deps.EDITABLE_WINDOW_FIELDS) {
        const value = deps.getWindowFieldValue(draftWindow, descriptor.field);
        const highlighted = this._highlightField === descriptor.highlight;
        html +=
          `<label class="edit-field">${esc(descriptor.label)}` +
          `<input type="number" step="any" class="oc-input${highlighted ? " field-highlighted" : ""}" ` +
          `data-edit-field="${esc(descriptor.field)}" data-highlight="${esc(descriptor.highlight)}" ` +
          `value="${esc(value === undefined ? "" : value)}"/></label>`;
      }
      html += `</div>`;

      const previewWindow =
        edit.preview?.result?.windows?.[edit.windowId] ?? this._traceWindow(edit.windowId);
      html += `<h3>Konfigurationsgrafik (Entwurf)</h3>`;
      html += this._facadeHtml(edit.windowId, draftWindow, previewWindow?.load ?? null);

      const shadingTrace = previewWindow?.rules?.shading;
      if (shadingTrace) {
        html += `<h3>Regelbild (Entwurf)</h3>`;
        html += `<div class="diagram-wrap">${deps.renderRuleDiagram(deps.buildRuleDiagram(shadingTrace, draftWindow))}</div>`;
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
      html += errorBanner;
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
    const field = active.getAttribute?.("data-edit-field");
    return field ? { kind: "field", field } : null;
  }

  _restoreFocus(preFocus) {
    // Whatever editor element was focused before the re-render (numeric
    // field or import textarea) gets focus back afterwards, so neither
    // a poll nor a preview refresh steals text focus. A successful
    // restore in ANY branch clears _focusField, so no stale numeric
    // fallback can steal focus on a later render (I4 hygiene).
    const deps = this._deps;
    try {
      if (preFocus?.kind === "sim-manual") {
        const textarea = this.shadowRoot.querySelector("textarea[data-sim-manual]");
        if (textarea) {
          textarea.focus();
          try {
            textarea.setSelectionRange(preFocus.selectionStart, preFocus.selectionEnd);
          } catch {
            // Selection restore is best-effort.
          }
        }
        return;
      }
      if (preFocus?.kind === "sim-field") {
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