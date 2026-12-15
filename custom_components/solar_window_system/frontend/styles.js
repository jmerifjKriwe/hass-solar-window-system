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
`;
