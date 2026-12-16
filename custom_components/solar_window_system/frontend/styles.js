// Panel styles. Home Assistant theme variables with literal fallbacks
// so the panel stays readable in any theme (and in the mock harness).
// Applied inside the panel's shadow root; no external resources.

export const PANEL_CSS = `
:host {
  display: block;
  padding: 16px;
  color: var(--primary-text-color, #212121);
  background: var(--background-color, #fafafa);
  font-family: var(--font-family, Roboto, sans-serif);
}

.banner {
  border-radius: 8px;
  padding: 10px 14px;
  margin-bottom: 12px;
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
}

.banner-problem {
  border-color: var(--warning-color, #ff9800);
  background: var(--warning-color-opacity, rgba(255, 152, 0, 0.12));
}

.banner-error {
  border-color: var(--error-color, #db4437);
  background: var(--error-color-opacity, rgba(219, 68, 55, 0.1));
}

.quality {
  font-weight: 600;
}

.quality-ok {
  color: var(--success-color, #4caf50);
}

.quality-degraded,
.quality-unknown {
  color: var(--warning-color, #ff9800);
}

.window-card {
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 8px;
  padding: 12px 14px;
  margin-bottom: 12px;
}

.window-title {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: baseline;
  font-size: 1.1em;
  font-weight: 600;
  margin-bottom: 8px;
}

.window-id {
  color: var(--secondary-text-color, #757575);
  font-size: 0.8em;
  font-weight: 400;
}

.data-problem {
  color: var(--warning-color, #ff9800);
  font-size: 0.85em;
  font-weight: 600;
}

.rules {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.rule-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: baseline;
  width: 100%;
  text-align: left;
  font: inherit;
  color: inherit;
  background: var(--secondary-background-color, #f5f5f5);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 8px 10px;
  cursor: pointer;
}

.rule-row:focus-visible {
  outline: 2px solid var(--primary-color, #03a9f4);
  outline-offset: 1px;
}

.rule-label {
  font-weight: 600;
  min-width: 130px;
}

.rule-state {
  font-weight: 600;
}

.state-on {
  color: var(--success-color, #4caf50);
}

.state-off {
  color: var(--secondary-text-color, #757575);
}

.state-unknown {
  color: var(--warning-color, #ff9800);
}

.rule-mode,
.rule-reason {
  color: var(--secondary-text-color, #757575);
  font-size: 0.85em;
}

.debug-trace {
  width: 100%;
  margin-top: 8px;
  padding: 8px;
  border-top: 1px dashed var(--divider-color, #e0e0e0);
  font-size: 0.9em;
}

.cond-table {
  border-collapse: collapse;
  width: 100%;
}

.cond-table th,
.cond-table td {
  text-align: left;
  padding: 2px 8px 2px 0;
  vertical-align: top;
  overflow-wrap: anywhere;
}

.cond-true {
  color: var(--success-color, #4caf50);
  font-weight: 600;
}

.cond-false {
  color: var(--secondary-text-color, #757575);
}

.cond-unknown {
  color: var(--warning-color, #ff9800);
  font-weight: 600;
}

.trace-meta {
  color: var(--secondary-text-color, #757575);
  margin-bottom: 6px;
  overflow-wrap: anywhere;
}

.empty,
.loading,
.not-configured {
  color: var(--secondary-text-color, #757575);
  padding: 12px 0;
}

.diagram-wrap {
  margin: 10px 0;
  overflow-x: auto;
}

.diagram-wrap svg {
  max-width: 100%;
  height: auto;
}

.dim-highlighted {
  font-weight: 700;
}

.window-actions,
.edit-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}

.action-btn {
  font: inherit;
  color: inherit;
  background: var(--secondary-background-color, #f5f5f5);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 6px 12px;
  cursor: pointer;
}

.action-btn.primary {
  border-color: var(--primary-color, #03a9f4);
  font-weight: 600;
}

.edit-section h3 {
  margin: 16px 0 6px;
  font-size: 1em;
}

.preview-badge {
  display: inline-block;
  border-radius: 999px;
  padding: 2px 10px;
  margin-bottom: 8px;
  font-size: 0.85em;
  font-weight: 600;
  color: var(--primary-text-color, #212121);
  background: var(--warning-color-opacity, rgba(255, 152, 0, 0.18));
  border: 1px solid var(--warning-color, #ff9800);
}

.edit-hint {
  color: var(--secondary-text-color, #757575);
  font-size: 0.9em;
  margin-bottom: 10px;
  overflow-wrap: anywhere;
}

.edit-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 8px 14px;
  margin: 8px 0 4px;
}

.edit-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 0.9em;
}

.edit-field input {
  font: inherit;
  color: inherit;
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 6px 8px;
}

.edit-field input.field-highlighted {
  outline: 2px solid var(--primary-color, #03a9f4);
  outline-offset: 1px;
}

.edit-field select {
  font: inherit;
  color: inherit;
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 6px 8px;
}

.edit-field input.field-invalid,
.edit-field select.field-invalid {
  border-color: var(--error-color, #db4437);
}

.field-error {
  color: var(--error-color, #db4437);
  font-size: 0.85em;
  overflow-wrap: anywhere;
}

.new-window-form {
  margin-top: 12px;
  padding: 10px;
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  background: var(--card-background-color, #ffffff);
}

.import-text {
  width: 100%;
  box-sizing: border-box;
  font-family: var(--font-family-monospace, monospace);
  font-size: 0.85em;
  color: inherit;
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 8px;
  margin-bottom: 8px;
}

.sim-table {
  border-collapse: collapse;
  width: 100%;
}

.sim-table th,
.sim-table td {
  text-align: left;
  padding: 2px 8px 2px 0;
  vertical-align: top;
}

.sim-intervals {
  margin: 2px 0;
  padding-left: 18px;
}

.sim-controls {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 8px 14px;
  margin: 8px 0 4px;
}

.sim-controls select,
.sim-section select {
  font: inherit;
  color: inherit;
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 6px 8px;
}

.sim-status {
  color: var(--secondary-text-color, #757575);
  margin: 8px 0;
}

.sim-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 8px 0;
}

.sim-warnings {
  margin: 4px 0;
  padding-left: 18px;
}

.sim-source-mix,
.sim-points {
  color: var(--secondary-text-color, #757575);
  margin: 4px 0;
}

.settings-section h3 {
  margin: 16px 0 6px;
  font-size: 1em;
}

.settings-section h4,
.room-editor h4 {
  margin: 14px 0 6px;
  font-size: 0.95em;
}

.layered-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 8px 14px;
  margin: 8px 0 10px;
}

.layered-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px;
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  background: var(--card-background-color, #ffffff);
  font-size: 0.9em;
}

.layered-head {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  justify-content: space-between;
}

.layered-label {
  font-weight: 600;
}

.layered-global,
.layered-effective {
  color: var(--secondary-text-color, #757575);
  font-size: 0.9em;
}

.layered-override input {
  font: inherit;
  color: inherit;
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 6px 8px;
}

.origin-badge {
  display: inline-block;
  border-radius: 999px;
  padding: 2px 8px;
  font-size: 0.8em;
  font-weight: 600;
  border: 1px solid var(--divider-color, #e0e0e0);
  white-space: nowrap;
}

.origin-default {
  background: var(--secondary-background-color, #f5f5f5);
  color: var(--secondary-text-color, #757575);
  border-color: var(--divider-color, #e0e0e0);
}

.origin-room {
  background: var(--primary-color-opacity, rgba(3, 169, 244, 0.14));
  color: var(--primary-text-color, #212121);
  border-color: var(--primary-color, #03a9f4);
}

.origin-window {
  background: var(--warning-color-opacity, rgba(255, 152, 0, 0.18));
  color: var(--primary-text-color, #212121);
  border-color: var(--warning-color, #ff9800);
}

.origin-none {
  background: transparent;
  color: var(--secondary-text-color, #757575);
  border-style: dashed;
}

.origin-unknown {
  border-style: dashed;
}

.room-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 8px 0;
}

.room-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  padding: 8px 10px;
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  background: var(--secondary-background-color, #f5f5f5);
}

.room-row-actions,
.window-remove-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 8px;
  align-items: center;
  margin-top: 8px;
}

.inline-confirm {
  flex: 1 1 100%;
  color: var(--warning-color, #ff9800);
  font-weight: 600;
  overflow-wrap: anywhere;
}

.action-btn:disabled {
  opacity: 0.5;
  cursor: default;
}

.import-derive-option {
  flex-direction: row;
  align-items: center;
  gap: 6px;
  margin: 8px 0;
}

.room-name {
  font-weight: 600;
}

.room-indoor,
.room-counts {
  color: var(--secondary-text-color, #757575);
  font-size: 0.85em;
  overflow-wrap: anywhere;
}

.room-editor {
  margin-top: 12px;
  padding: 10px;
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  background: var(--card-background-color, #ffffff);
}

.room-editor-title {
  font-weight: 600;
  margin-bottom: 6px;
}

.room-editor input,
.edit-field input[data-window-indoor],
.edit-field input[data-global-indoor],
.edit-field input[data-room-field] {
  font: inherit;
  color: inherit;
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 6px 8px;
}

.indoor-levels {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 8px 0;
  padding: 8px;
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  background: var(--secondary-background-color, #f5f5f5);
}

.level-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.level-label {
  min-width: 72px;
  font-weight: 600;
}

.level-value {
  overflow-wrap: anywhere;
}

.level-effective .level-label {
  color: var(--primary-text-color, #212121);
}

.binding-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 8px 0 12px;
}

.binding-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  background: var(--secondary-background-color, #f5f5f5);
}

.binding-head {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  align-items: center;
}

.binding-label {
  font-weight: 600;
}

.binding-source {
  color: var(--secondary-text-color, #757575);
  font-size: 0.85em;
}

.binding-status {
  display: inline-block;
  border-radius: 999px;
  padding: 2px 8px;
  font-size: 0.8em;
  font-weight: 600;
  border: 1px solid var(--divider-color, #e0e0e0);
  white-space: nowrap;
}

.binding-status-ok {
  background: var(--success-color-opacity, rgba(46, 125, 50, 0.14));
  border-color: var(--success-color, #2e7d32);
}

.binding-status-missing {
  background: var(--error-color-opacity, rgba(198, 40, 40, 0.14));
  border-color: var(--error-color, #c62828);
}

.binding-status-unknown {
  background: var(--secondary-background-color, #f5f5f5);
  color: var(--secondary-text-color, #757575);
  border-style: dashed;
}

.binding-hint {
  color: var(--warning-color, #ff9800);
  font-size: 0.85em;
}

.edit-field input[data-binding-entity],
.edit-field input[data-binding-attribute] {
  font: inherit;
  color: inherit;
  background: var(--card-background-color, #ffffff);
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 6px;
  padding: 6px 8px;
}

.thermal-calibration {
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px solid var(--divider-color, #e0e0e0);
  border-radius: 8px;
  background: var(--secondary-background-color, #f5f5f5);
}

.thermal-o4-note {
  font-weight: 600;
  color: var(--primary-text-color, #212121);
}

.thermal-stored {
  margin: 6px 0;
  font-size: 0.9em;
  color: var(--secondary-text-color, #757575);
}

.thermal-result {
  margin-top: 8px;
}

.thermal-load-meta {
  margin: 6px 0;
  font-size: 0.85em;
  color: var(--secondary-text-color, #757575);
  overflow-wrap: anywhere;
}

.thermal-spinner {
  display: inline-block;
  width: 14px;
  height: 14px;
  border: 2px solid var(--divider-color, #e0e0e0);
  border-top-color: var(--primary-color, #03a9f4);
  border-radius: 50%;
  animation: thermal-spin 0.8s linear infinite;
}

@keyframes thermal-spin {
  to {
    transform: rotate(360deg);
  }
}
`;
