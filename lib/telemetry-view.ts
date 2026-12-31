import { applyErpStalled, controlSnapshot, DPMO_BASELINE, DPMO_TARGET, PCHART } from "./controls";
import { erpStalledCount } from "./erp/order-exceptions";
import { erpEventTelemetry } from "./erp/event-telemetry";
import { readTelemetry } from "./state";
import { computePChart, PCHART_BASELINE_SOURCE } from "./pchart.mjs";

/**
 * Satu pembentuk respons untuk GET /api/telemetry dan
 * GET /api/controls/telemetry. Baseline Fase I dipertahankan apa adanya;
 * Fase II membaca entries[]/daily_series[] persisten dari ERP.
 */
export async function buildTelemetryView(request: Request) {
  const url = new URL(request.url);
  const rawDefect = url.searchParams.get("defect_rate");
  const defectRate = rawDefect !== null && Number.isFinite(Number(rawDefect))
    ? Number(rawDefect)
    : undefined;
  const manualRaw = url.searchParams.get("manual_minutes");
  const manual = manualRaw !== null && Number.isFinite(Number(manualRaw))
    ? Number(manualRaw)
    : undefined;

  const baseSnapshot = controlSnapshot({ defectRate, manualMinutesPerOrder: manual });
  const [stalled, persistent] = await Promise.all([
    erpStalledCount(),
    erpEventTelemetry(200),
  ]);
  const snapshot = applyErpStalled(baseSnapshot, stalled);
  const chart = computePChart(persistent.daily_series, { baselineP: PCHART.p });
  const pDaily = chart.points;
  const pChartMetadata = {
    ...chart.metadata,
    entries_source: persistent.entries_source,
    entries_count: persistent.entries_count,
    entries_window_limit: persistent.entries_window_limit,
    daily_series_source: persistent.entries_source.startsWith("erp_persistent")
      ? "erp_persistent"
      : persistent.entries_source,
  };
  const entriesMetadata = {
    source: persistent.entries_source,
    entries_count: persistent.entries_count,
    window_limit: persistent.entries_window_limit,
    erp_total_events: persistent.erp_total_events,
    cached: persistent.cached,
    stale: persistent.stale,
    error: persistent.error,
    erp_metadata: persistent.erp_metadata,
  };
  const baselinePhase1 = {
    source: PCHART_BASELINE_SOURCE,
    p_chart: PCHART,
    dpmo_before: DPMO_BASELINE,
    dpmo_after: DPMO_TARGET,
    yield_before_pct: 19.42,
    yield_after_pct: 99.9,
    sigma_before: 0.64,
    sigma_after: 4.59,
  };

  const metrics = snapshot.metrics as unknown as Record<string, unknown>;
  metrics.p_chart = PCHART;
  metrics.p_chart_baseline_source = PCHART_BASELINE_SOURCE;
  metrics.p_daily = pDaily;
  metrics.p_chart_live = pDaily;
  metrics.p_chart_live_metadata = pChartMetadata;
  metrics.daily_series = persistent.daily_series;
  metrics.baseline_phase1 = baselinePhase1;
  metrics.entries_source = persistent.entries_source;
  metrics.entries_count = persistent.entries_count;
  const dpmo = metrics.dpmo as Record<string, unknown>;
  dpmo.yield_before_pct = 19.42;
  dpmo.yield_after_pct = 99.9;
  dpmo.source = PCHART_BASELINE_SOURCE;

  const localEntries = readTelemetry();
  return {
    ok: true,
    entries: persistent.entries,
    entries_source: persistent.entries_source,
    entries_count: persistent.entries_count,
    entries_window_limit: persistent.entries_window_limit,
    entries_metadata: entriesMetadata,
    daily_series: persistent.daily_series,
    p_daily: pDaily,
    p_chart_live: pDaily,
    p_chart_live_metadata: pChartMetadata,
    baseline_phase1: baselinePhase1,
    baseline_phase1_metadata: { source: PCHART_BASELINE_SOURCE },
    local_telemetry_entries: localEntries,
    local_telemetry_count: localEntries.length,
    ...snapshot,
    controls: snapshot.objects,
  };
}
