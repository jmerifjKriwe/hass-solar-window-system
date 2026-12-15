// Solar Window System sidebar panel element (vanilla, no framework).
//
// Home Assistant creates this element for the registered sidebar panel
// and hands it the `hass` object (property setter) plus the panel
// config registered in panel.py (property `config`, carrying the
// entry_id). The element polls the backend get_state command through
// api.js over hass.connection.sendMessagePromise and renders the live
// window overview plus an expandable per-rule debug trace (condition
// chain). Every decision shown here comes from the backend; this file
// only maps backend results to display text. No CDN, no build step.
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
    depsPromise = Promise.all([
      import(versioned("api.js")),
      import(versioned("window-view.js")),
      import(versioned("debug-view.js")),
      import(versioned("styles.js")),
    ]).then(([api, windowView, debugView, styles]) => ({
      createApi: api.createApi,
      buildWindowRows: windowView.buildWindowRows,
      qualityLabel: windowView.qualityLabel,
      escapeHtml: windowView.escapeHtml,
      buildConditionRows: debugView.buildConditionRows,
      formatConditionValue: debugView.formatConditionValue,
      PANEL_CSS: styles.PANEL_CSS,
    }));
  }
  return depsPromise;
}

class SolarWindowSystemPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._config = null;
    this._deps = null;
    this._api = null;
    this._state = null;
    this._error = null;
    this._rows = [];
    this._expanded = new Set();
    this._connected = false;
    this._started = false;
    this.shadowRoot.addEventListener("click", (event) => this._onClick(event));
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
  }

  // Entry resolution: panel config first (set by Home Assistant from
  // panel.py registration), then the mock-harness global override,
  // then a mock-only field on a fake hass object. Pure display/test
  // affordances -- production panels always carry the config entry_id.
  _resolveEntryId() {
    const fromConfig = this._config?.entry_id;
    if (typeof fromConfig === "string" && fromConfig !== "") {
      return fromConfig;
    }
    const fromGlobal = globalThis.__solarWindowMockEntryId;
    if (typeof fromGlobal === "string" && fromGlobal !== "") {
      return fromGlobal;
    }
    const fromHass = this._hass?.solarWindowEntryId;
    if (typeof fromHass === "string" && fromHass !== "") {
      return fromHass;
    }
    return null;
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
    const esc = this._deps.escapeHtml;
    this.shadowRoot.innerHTML = `<style>${this._deps.PANEL_CSS}</style><div class="loading">Wird geladen…</div>`;
    this._api = this._deps.createApi((msg) => {
      const hass = this._hass;
      if (!hass?.connection?.sendMessagePromise) {
        return Promise.reject(new Error("Keine HA-Verbindung verfügbar"));
      }
      return hass.connection.sendMessagePromise(msg);
    });
    this._api.startPolling(
      entryId,
      (state) => {
        this._state = state;
        this._error = null;
        this._render();
      },
      {
        onError: (err) => {
          this._error = err;
          this._renderError();
        },
      },
    );
  }

  _onClick(event) {
    const button = event.target?.closest?.("button[data-window-index]");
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

  _debugTraceHtml(rule, esc) {
    const rows = this._deps.buildConditionRows(rule);
    let html = `<div class="debug-trace">`;
    html += `<div class="trace-meta">Roh-Entscheidung: ${esc(rule.rawState ?? "–")} · Grund: ${esc(rule.reason ?? "–")} (${esc(rule.reasonTextKey ?? "–")})${rule.mode !== null && rule.mode !== undefined ? ` · Modus ${esc(rule.mode)}` : ""}</div>`;
    if (rows.length === 0) {
      html += `<div>Keine Bedingungen übermittelt.</div>`;
    } else {
      html +=
        `<table class="cond-table"><thead><tr><th></th><th>Bedingung</th><th>Status</th><th>Wert</th><th>Schwelle</th></tr></thead><tbody>`;
      for (const cond of rows) {
        html +=
          `<tr><td class="cond-${esc(cond.state)}">${esc(cond.stateSymbol)}</td>` +
          `<td>${esc(cond.key)}</td>` +
          `<td class="cond-${esc(cond.state)}">${esc(cond.label)}</td>` +
          `<td>${esc(this._deps.formatConditionValue(cond.value))}</td>` +
          `<td>${esc(this._deps.formatConditionValue(cond.threshold))}</td></tr>`;
      }
      html += `</tbody></table>`;
    }
    html += `</div>`;
    return html;
  }

  _render() {
    const deps = this._deps;
    const esc = deps.escapeHtml;
    const state = this._state;
    let html = `<style>${deps.PANEL_CSS}</style>`;

    if (state?.error) {
      html += `<div class="banner banner-error">Fehler vom Backend: ${esc(state.error)} (entry_id: ${esc(state.entry_id ?? "–")})</div>`;
      this.shadowRoot.innerHTML = html;
      return;
    }

    const quality = deps.qualityLabel(state);
    const rows = deps.buildWindowRows(state);
    this._rows = rows;
    const takenAt = state?.last_result?.taken_at ?? "–";
    html +=
      `<div class="banner${quality.isProblem ? " banner-problem" : ""}">` +
      `Datenstatus: <span class="quality quality-${esc(quality.key)}">${esc(quality.label)}</span>` +
      ` · Revision ${esc(state?.revision ?? "–")} · Stand ${esc(takenAt)}</div>`;
    if (this._error) {
      html += `<div class="banner banner-error">Aktualisierung fehlgeschlagen: ${esc(this._error?.message ?? this._error)} (erneuter Versuch in 5 Sekunden)</div>`;
    }

    if (rows.length === 0) {
      html += `<div class="empty">Keine Fenster vorhanden.</div>`;
      this.shadowRoot.innerHTML = html;
      return;
    }

    rows.forEach((row, windowIndex) => {
      html += `<section class="window-card">`;
      html +=
        `<div class="window-title">${esc(row.name)} <span class="window-id">${esc(row.windowId)}</span>` +
        (row.dataProblem ? `<span class="data-problem">Datenproblem</span>` : "") +
        `</div><div class="rules">`;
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
          html += this._debugTraceHtml(rule, esc);
        }
      });
      html += `</div></section>`;
    });
    this.shadowRoot.innerHTML = html;
  }
}

if (!customElements.get(PANEL_ELEMENT_NAME)) {
  customElements.define(PANEL_ELEMENT_NAME, SolarWindowSystemPanel);
}
