import { describe, test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";

import {
  buildSimulationRequest,
  formatHours,
  formatInterval,
  formatUnknownShare,
  renderSimulationResultHtml,
  summarizeSimulationResult,
} from "../../custom_components/solar_window_system/frontend/simulation-view.js";

const ENTRY = "entry-1";

function recorderResult(overrides = {}) {
  return {
    job_id: "job-1",
    cancelled: false,
    source: "recorder",
    artificial: false,
    not_live_equivalent: true,
    resolution_limited: true,
    load_source: "recorder",
    warnings: ["use_statistics"],
    points: 96,
    source_mix: { MEASURED: 120, ARCHIVE: 0, FORECAST: 40, EXTERNAL: 10, MODEL: 0 },
    runs: {
      active: {
        w1: {
          shading: {
            on_hours: 5.5,
            unknown_share: 0.125,
            intervals: [
              {
                start: "2026-06-01T10:00:00+02:00",
                end: "2026-06-01T12:00:00+02:00",
                decision: "on",
                mode: 4,
                reason: "solar_direct",
                reason_text_key: "reason.solar_direct",
              },
            ],
          },
        },
      },
      draft: {
        w1: {
          shading: {
            on_hours: 4,
            unknown_share: 0.25,
            intervals: [],
          },
        },
      },
    },
    diff: {
      w1: {
        shading: {
          window_id: "w1",
          rule: "shading",
          on_seconds_before: 19800,
          on_seconds_after: 14400,
          truncated: false,
          intervals: [
            {
              start: "2026-06-01T11:00:00+02:00",
              end: "2026-06-01T13:00:00+02:00",
              before: "on",
              after: "off",
              after_mode: 5,
              after_reason: "heat_release",
              after_reason_text_key: "reason.heat_release",
            },
            {
              start: "2026-06-01T14:00:00+02:00",
              end: "2026-06-01T15:00:00+02:00",
              before: "unknown",
              after: "off",
              after_mode: null,
              after_reason_text_key: null,
            },
          ],
        },
      },
    },
    ...overrides,
  };
}

describe("buildSimulationRequest", () => {
  test("builds a recorder request with ISO range and config_source", () => {
    const built = buildSimulationRequest({
      entryId: ENTRY,
      jobId: "job-42",
      source: "recorder",
      configSource: "draft",
      start: "2026-06-01T00:00",
      end: "2026-06-02T00:00",
    });
    assert.equal(built.ok, true);
    assert.deepEqual(built.msg, {
      type: "solar_window_system/run_simulation",
      entry_id: ENTRY,
      job_id: "job-42",
      source: "recorder",
      config_source: "draft",
      start: new Date("2026-06-01T00:00").toISOString(),
      end: new Date("2026-06-02T00:00").toISOString(),
    });
    assert.equal(built.request, built.msg);
  });

  test("defaults config_source to active for archive", () => {
    const built = buildSimulationRequest({
      entry_id: ENTRY,
      job_id: "j2",
      source: "archive",
      start: "2026-06-01T00:00:00+02:00",
      end: "2026-06-03T00:00:00+02:00",
    });
    assert.equal(built.ok, true);
    assert.equal(built.msg.config_source, "active");
    assert.equal(built.msg.source, "archive");
    assert.equal(built.msg.start, "2026-05-31T22:00:00.000Z");
    assert.equal(built.msg.end, "2026-06-02T22:00:00.000Z");
  });

  test("rejects inverted ranges and missing start/end for recorder/archive", () => {
    const inverted = buildSimulationRequest({
      entryId: ENTRY, jobId: "j", source: "recorder",
      start: "2026-06-02T00:00", end: "2026-06-01T00:00",
    });
    assert.equal(inverted.ok, false);
    assert.equal(inverted.msg, null);
    assert.ok(inverted.errors.end || inverted.errors.start);
    assert.match(String(inverted.errors.end ?? inverted.errors.start), /vor|after|Ende|Start/i);

    const missing = buildSimulationRequest({
      entryId: ENTRY, jobId: "j", source: "archive", start: "2026-06-01T00:00",
    });
    assert.equal(missing.ok, false);
    assert.ok(missing.errors.end);

    const badDate = buildSimulationRequest({
      entryId: ENTRY, jobId: "j", source: "recorder",
      start: "kein-datum", end: "2026-06-02T00:00",
    });
    assert.equal(badDate.ok, false);
    assert.ok(badDate.errors.start);
  });

  test("rejects unknown source and invalid config_source and missing ids", () => {
    const built = buildSimulationRequest({
      source: "bogus", configSource: "nope", start: "2026-06-01T00:00", end: "2026-06-02T00:00",
    });
    assert.equal(built.ok, false);
    assert.ok(built.errors.source);
    assert.ok(built.errors.config_source);
    assert.ok(built.errors.entry_id);
    assert.ok(built.errors.job_id);
  });

  test("manual source parses snapshot JSON and omits start/end", () => {
    const snapshots = [{ taken_at: "2026-06-01T10:00:00+02:00", readings: {} }];
    const built = buildSimulationRequest({
      entryId: ENTRY, jobId: "jm", source: "manual",
      snapshotsText: JSON.stringify(snapshots),
    });
    assert.equal(built.ok, true);
    assert.deepEqual(built.msg.snapshots, snapshots);
    assert.equal(built.msg.start, undefined);
    assert.equal(built.msg.end, undefined);
    assert.equal(built.msg.config_source, "active");
  });

  test("manual source accepts snapshot arrays and reports JSON parse errors without throwing", () => {
    const fromArray = buildSimulationRequest({
      entryId: ENTRY, jobId: "jm", source: "manual", snapshots: [{ taken_at: "x" }],
    });
    assert.equal(fromArray.ok, true);

    const badJson = buildSimulationRequest({
      entryId: ENTRY, jobId: "jm", source: "manual", snapshotsText: "{nope",
    });
    assert.equal(badJson.ok, false);
    assert.ok(badJson.errors.snapshots);
    assert.match(badJson.errors.snapshots, /JSON/);

    const notArray = buildSimulationRequest({
      entryId: ENTRY, jobId: "jm", source: "manual", snapshotsText: "{}",
    });
    assert.equal(notArray.ok, false);
    assert.ok(notArray.errors.snapshots);

    const missing = buildSimulationRequest({ entryId: ENTRY, jobId: "jm", source: "manual" });
    assert.equal(missing.ok, false);
    assert.ok(missing.errors.snapshots);
  });
});

describe("summarizeSimulationResult", () => {
  test("builds rows with hours, delta, UNKNOWN share, reasons and badges", () => {
    const model = summarizeSimulationResult(recorderResult());
    assert.equal(model.cancelled, false);
    assert.equal(model.error, null);
    assert.equal(model.source, "recorder");
    assert.equal(model.notLiveEquivalent, true);
    assert.equal(model.resolutionLimited, true);
    assert.equal(model.artificial, false);
    assert.equal(model.points, 96);
    assert.deepEqual(model.warnings, ["use_statistics"]);
    assert.ok(model.badges.some((b) => b.key === "not_live_equivalent"));
    assert.ok(model.badges.some((b) => b.key === "resolution_limited"));
    assert.ok(!model.badges.some((b) => b.key === "artificial"));

    assert.equal(model.rows.length, 1);
    const row = model.rows[0];
    assert.equal(row.windowId, "w1");
    assert.equal(row.rule, "shading");
    assert.equal(row.onHoursBefore, 5.5);
    assert.equal(row.onHoursAfter, 4);
    assert.equal(row.deltaHours, -1.5);
    assert.equal(row.unknownShareBefore, 0.125);
    assert.equal(row.unknownShareAfter, 0.25);
    // Gaps/UNKNOWN intervals are carried verbatim; no duration is invented.
    assert.equal(row.intervals.length, 2);
    assert.equal(row.intervals[0].before, "on");
    assert.equal(row.intervals[0].after, "off");
    assert.equal(row.intervals[0].mode, 5);
    assert.equal(row.intervals[0].reasonTextKey, "reason.heat_release");
    assert.equal(row.intervals[1].before, "unknown");
    assert.equal(row.intervals[1].mode, null);
    assert.equal(row.intervals[1].reasonTextKey, null);
  });

  test("renders the backend load source line", () => {
    const model = summarizeSimulationResult(recorderResult());
    assert.equal(model.loadSource, "recorder");
    assert.match(renderSimulationResultHtml(model), /Ladequelle: recorder/);
  });

  test("source mix gets per-source labels and keeps zero counts from backend", () => {
    const model = summarizeSimulationResult(recorderResult());
    const bySource = Object.fromEntries(model.sourceMix.map((s) => [s.source, s]));
    assert.equal(bySource.MEASURED.count, 120);
    assert.match(bySource.MEASURED.label, /Gemessen|MEASURED/);
    assert.match(bySource.ARCHIVE.label, /Archiv|ARCHIVE/);
    assert.match(bySource.FORECAST.label, /Prognose|FORECAST/);
    assert.match(bySource.EXTERNAL.label, /Extern|EXTERNAL/);
    assert.match(bySource.MODEL.label, /Modell|MODEL/);
    assert.equal(bySource.ARCHIVE.count, 0);
  });

  test("manual results get the artificial badge", () => {
    const model = summarizeSimulationResult(recorderResult({
      source: "manual", artificial: true, warnings: [], points: 3,
    }));
    assert.equal(model.artificial, true);
    assert.ok(model.badges.some((b) => b.key === "artificial"));
    assert.match(model.badges.find((b) => b.key === "artificial").label, /künstlich|artificial/i);
  });

  test("active-only results (diff null) show active hours without an invented delta", () => {
    const result = recorderResult();
    result.diff = null;
    result.runs = { active: result.runs.active, draft: null };
    const model = summarizeSimulationResult(result);
    assert.equal(model.rows.length, 1);
    assert.equal(model.rows[0].onHoursBefore, 5.5);
    assert.equal(model.rows[0].onHoursAfter, null);
    assert.equal(model.rows[0].deltaHours, null);
    assert.equal(model.rows[0].unknownShare, 0.125);
  });

  test("cancelled and error results do not crash and carry no rows", () => {
    const cancelled = summarizeSimulationResult({ job_id: "j", cancelled: true, source: "recorder" });
    assert.equal(cancelled.cancelled, true);
    assert.deepEqual(cancelled.rows, []);

    const errored = summarizeSimulationResult({
      job_id: "j", cancelled: false, source: "recorder",
      error: "too_large", message: "zu gross",
    });
    assert.equal(errored.error, "too_large");
    assert.equal(errored.message, "zu gross");
    assert.deepEqual(errored.rows, []);

    const empty = summarizeSimulationResult(null);
    assert.equal(empty.error, null);
    assert.deepEqual(empty.rows, []);
    assert.deepEqual(empty.sourceMix, []);
  });

  test("runs-only on_hours are used when diff lacks seconds", () => {
    const result = recorderResult();
    result.diff.w1.shading = {
      window_id: "w1", rule: "shading",
      intervals: [], truncated: false,
    };
    const model = summarizeSimulationResult(result);
    assert.equal(model.rows[0].onHoursBefore, 5.5);
    assert.equal(model.rows[0].onHoursAfter, 4);
    assert.equal(model.rows[0].deltaHours, -1.5);
  });
});

describe("format helpers", () => {
  test("formatHours renders backend hours, null as dash", () => {
    assert.equal(formatHours(1.5), "1,5");
    assert.equal(formatHours(0), "0");
    assert.equal(formatHours(null), "–");
    assert.equal(formatHours(undefined), "–");
    assert.equal(formatHours(Number.NaN), "–");
  });

  test("formatInterval joins backend timestamps without computing a duration", () => {
    assert.equal(
      formatInterval({ start: "2026-06-01T10:00:00", end: "2026-06-01T13:00:00" }),
      "2026-06-01T10:00:00 – 2026-06-01T13:00:00",
    );
    assert.equal(formatInterval({ start: "2026-06-01T10:00:00", end: "" }), "2026-06-01T10:00:00");
    assert.equal(formatInterval({}), "");
    assert.equal(formatInterval(null), "");
  });

  test("formatUnknownShare renders percent from backend share only", () => {
    assert.equal(formatUnknownShare(0.125), "12,5 %");
    assert.equal(formatUnknownShare(0), "0 %");
    assert.equal(formatUnknownShare(null), "–");
    assert.equal(formatUnknownShare(undefined), "–");
  });
});

describe("renderSimulationResultHtml", () => {
  test("renders badges, warnings, source mix, diff table, UNKNOWN and reasons escaped", () => {
    const result = recorderResult();
    result.warnings = ["use_statistics", "<script>alert(1)</script>"];
    const html = renderSimulationResultHtml(summarizeSimulationResult(result));
    assert.match(html, /Nicht live-äquivalent/);
    assert.match(html, /use_statistics/);
    assert.match(html, /Gemessen/);
    assert.match(html, /MEASURED|120/);
    assert.match(html, /UNKNOWN/);
    assert.match(html, /12,5 %/);
    assert.match(html, /reason.heat_release/);
    assert.match(html, /2026-06-01T11:00:00/);
    assert.ok(!html.includes("<script>alert(1)</script>"), "warning must be escaped");
    assert.match(html, /<table/);
  });

  test("renders cancelled state without a diff table", () => {
    const html = renderSimulationResultHtml(
      summarizeSimulationResult({ cancelled: true, source: "recorder", job_id: "j" }),
    );
    assert.match(html, /abgebrochen/i);
    assert.ok(!html.includes("<table"));
  });

  test("renders error results without crashing", () => {
    const html = renderSimulationResultHtml(
      summarizeSimulationResult({ error: "too_large", message: "zu gross", job_id: "j" }),
    );
    assert.match(html, /too_large|zu gross/);
  });
});

describe("fix round 1 regressions (I3/I4)", () => {
  test("I4: naive local picker times convert to aware UTC ISO instants", () => {
    const built = buildSimulationRequest({
      entryId: ENTRY,
      jobId: "jtz",
      source: "recorder",
      start: "2026-06-01T00:00",
      end: "2026-06-01T23:59",
    });
    assert.equal(built.ok, true);
    assert.match(built.msg.start, /Z$/);
    assert.match(built.msg.end, /Z$/);
    assert.equal(built.msg.start, new Date("2026-06-01T00:00").toISOString());
    assert.equal(built.msg.end, new Date("2026-06-01T23:59").toISOString());
    const aware = buildSimulationRequest({
      entryId: ENTRY,
      jobId: "jtz2",
      source: "recorder",
      start: "2026-06-01T00:00:00+02:00",
      end: "2026-06-02T00:00:00+02:00",
    });
    assert.equal(aware.ok, true);
    assert.equal(aware.msg.start, "2026-05-31T22:00:00.000Z");
    assert.equal(aware.msg.end, "2026-06-01T22:00:00.000Z");
  });

  test("I4: non-UTC picker times convert as local instants in a fixed TZ", () => {
    // The host TZ must not decide whether this assertion runs: a child
    // process with TZ=Europe/Berlin pins the non-UTC conversion.
    const moduleUrl = new URL(
      "../../custom_components/solar_window_system/frontend/simulation-view.js",
      import.meta.url,
    ).href;
    const script = `
      import { buildSimulationRequest } from ${JSON.stringify(moduleUrl)};
      const built = buildSimulationRequest({ entryId: "e", jobId: "j", source: "recorder",
        start: "2026-06-01T00:00", end: "2026-06-01T23:59" });
      console.log(built.msg.start, built.msg.end);
    `;
    const out = execFileSync(process.execPath, ["--input-type=module", "-e", script], {
      env: { ...process.env, TZ: "Europe/Berlin" },
      encoding: "utf8",
    }).trim();
    assert.equal(out, "2026-05-31T22:00:00.000Z 2026-06-01T21:59:00.000Z");
  });

  test("I3: active-only run intervals render single-sided from their real decision", () => {
    const result = recorderResult();
    result.diff = null;
    result.runs = {
      active: {
        w1: {
          shading: {
            on_hours: 5.5,
            unknown_share: 0.125,
            intervals: [
              {
                start: "2026-06-01T10:00:00+02:00",
                end: "2026-06-01T12:00:00+02:00",
                decision: "on",
                mode: 4,
                reason: "solar_direct",
                reason_text_key: "reason.solar_direct",
              },
            ],
          },
        },
      },
      draft: null,
    };
    const model = summarizeSimulationResult(result);
    assert.equal(model.rows.length, 1);
    const interval = model.rows[0].intervals[0];
    assert.equal(interval.singleSided, true);
    assert.equal(interval.decision, "on");
    assert.equal(interval.before, "on");
    assert.equal(interval.after, null);
    const html = renderSimulationResultHtml(model);
    assert.match(html, /on \(Modus 4, reason\.solar_direct\)/);
    assert.ok(!html.includes("unknown → unknown"), "run-only ON must not render unknown -> unknown");
  });

  test("I3: null diff sides render as em dash, genuine UNKNOWN stays unknown", () => {
    const result = recorderResult();
    result.diff.w1.shading.intervals = [
      {
        start: "2026-06-01T08:00:00+02:00",
        end: "2026-06-01T09:00:00+02:00",
        before: null,
        after: "off",
        after_mode: 0,
        after_reason_text_key: "reason.none",
      },
      {
        start: "2026-06-01T14:00:00+02:00",
        end: "2026-06-01T15:00:00+02:00",
        before: "unknown",
        after: "off",
      },
    ];
    const model = summarizeSimulationResult(result);
    assert.equal(model.rows[0].intervals[0].before, "—");
    assert.equal(model.rows[0].intervals[0].after, "off");
    assert.equal(model.rows[0].intervals[0].singleSided, false);
    assert.equal(model.rows[0].intervals[1].before, "unknown");
    const html = renderSimulationResultHtml(model);
    assert.match(html, /— → off/);
    assert.match(html, /unknown → off/);
  });

  test("single-sided interval escapes the when timestamp", () => {
    const result = recorderResult();
    result.diff = null;
    result.runs = {
      active: {
        w1: {
          shading: {
            on_hours: 1,
            unknown_share: 0,
            intervals: [
              {
                start: "<script>alert(1)</script>",
                end: "<script>alert(1)</script>",
                decision: "on",
                mode: null,
                reason: null,
                reason_text_key: null,
              },
            ],
          },
        },
      },
      draft: null,
    };
    const html = renderSimulationResultHtml(summarizeSimulationResult(result));
    assert.equal(html.includes("<script>alert(1)</script>"), false);
    assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  });
});