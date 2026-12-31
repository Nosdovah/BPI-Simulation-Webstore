/**
 * Peta kendali p Fase II dari daily_series[] ERP.
 *
 * Batas kendali memakai p_bar baseline Fase I yang dibekukan (0.8058) supaya
 * sinyal special cause dibandingkan terhadap baseline tesis. Rata-rata
 * berjalan Fase II tetap dilaporkan untuk audit, tetapi tidak dipakai untuk
 * UCL/LCL pada implementasi ini.
 */

export const PCHART_BASELINE = { p: 0.8058, n: 40, ucl: 0.9935, lcl: 0.6182 };
export const PCHART_BASELINE_SOURCE = "frozen_baseline_2026_09_18";

const round6 = (v) => Math.round(v * 1_000_000) / 1_000_000;

export function computePChart(dailySeries = [], options = {}) {
  const baselineP = Number(options.baselineP ?? PCHART_BASELINE.p);
  const pBar = Number.isFinite(baselineP) && baselineP > 0 && baselineP < 1
    ? baselineP
    : PCHART_BASELINE.p;
  const rows = Array.isArray(dailySeries) ? dailySeries : [];

  let sumD = 0;
  let sumN = 0;
  for (const row of rows) {
    const n = Number(row?.total_events ?? 0);
    const d = Number(row?.defect_events ?? 0);
    if (Number.isFinite(n) && n > 0) sumN += n;
    if (Number.isFinite(d) && d > 0) sumD += d;
  }
  const phase2PBar = sumN > 0 ? sumD / sumN : null;

  const points = rows.map((row) => {
    const date = String(row?.date ?? "");
    const n = Number(row?.total_events ?? 0);
    const d = Number(row?.defect_events ?? 0);
    const safeN = Number.isFinite(n) && n > 0 ? n : 0;
    const safeD = Number.isFinite(d) && d >= 0 ? d : 0;
    if (safeN === 0) {
      return {
        date,
        n: 0,
        d: safeD,
        p: null,
        ucl: null,
        lcl: null,
        special_cause: false,
        signal_type: "none",
      };
    }
    const p = safeD / safeN;
    const spread = 3 * Math.sqrt(pBar * (1 - pBar) / safeN);
    const ucl = Math.min(1, pBar + spread);
    const lcl = Math.max(0, pBar - spread);
    let signalType = "none";
    if (p > ucl) signalType = "above_ucl";
    else if (p < lcl) signalType = "below_lcl";
    return {
      date,
      n: safeN,
      d: safeD,
      p: round6(p),
      ucl: round6(ucl),
      lcl: round6(lcl),
      special_cause: signalType !== "none",
      signal_type: signalType,
    };
  });

  return {
    points,
    metadata: {
      source: PCHART_BASELINE_SOURCE,
      p_bar_basis: "fase_1_frozen_baseline",
      p_bar: pBar,
      phase2_running_p_bar: phase2PBar === null ? null : round6(phase2PBar),
      phase2_total_n: sumN,
      phase2_total_d: sumD,
      ucl_formula: "min(1, p_bar + 3 * sqrt(p_bar * (1 - p_bar) / n))",
      lcl_formula: "max(0, p_bar - 3 * sqrt(p_bar * (1 - p_bar) / n))",
      special_cause_rule: "p > ucl OR p < lcl",
      signal_types: ["above_ucl", "below_lcl", "none"],
      n_zero_rule: "n == 0 -> p = null, ucl = null, lcl = null, special_cause = false",
      point_count: points.length,
    },
  };
}
