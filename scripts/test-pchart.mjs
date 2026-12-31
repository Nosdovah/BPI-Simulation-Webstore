import assert from "node:assert/strict";
import { computePChart, PCHART_BASELINE, PCHART_BASELINE_SOURCE } from "../lib/pchart.mjs";

assert.deepEqual(PCHART_BASELINE, { p: 0.8058, n: 40, ucl: 0.9935, lcl: 0.6182 });
assert.equal(PCHART_BASELINE_SOURCE, "frozen_baseline_2026_09_18");

const chart = computePChart([
  { date: "2026-12-30", total_events: 0, defect_events: 0 },
  { date: "2026-12-31", total_events: 100, defect_events: 10 },
  { date: "2027-01-01", total_events: 100, defect_events: 90 },
]);

const zero = chart.points[0];
assert.equal(zero.p, null);
assert.equal(zero.ucl, null);
assert.equal(zero.lcl, null);
assert.equal(zero.special_cause, false);
assert.equal(zero.signal_type, "none");

const low = chart.points[1];
assert.equal(low.p, 0.1);
assert.equal(low.special_cause, true);
assert.equal(low.signal_type, "below_lcl");
assert.ok(low.p < low.lcl);

const high = chart.points[2];
assert.equal(high.p, 0.9);
assert.ok(high.lcl <= high.p && high.p <= high.ucl);
assert.equal(high.special_cause, false);

assert.equal(chart.metadata.p_bar_basis, "fase_1_frozen_baseline");
assert.equal(chart.metadata.p_bar, 0.8058);
assert.equal(chart.metadata.phase2_total_n, 200);
assert.equal(chart.metadata.phase2_total_d, 100);
assert.equal(chart.metadata.phase2_running_p_bar, 0.5);
assert.match(JSON.stringify(chart), /"p":null/);
assert.ok(!/NaN|Infinity/.test(JSON.stringify(chart)), "NaN/Infinity bocor");

console.log("PASS test-pchart: n=0 p=null; low special_cause; baseline compatibility; no NaN/Infinity");
