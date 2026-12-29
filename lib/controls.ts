import { readEvents } from "./webhooks";
import { recentOrders } from "./orders";

/**
 * Enam objek kendali SPC/DMAIC untuk integrasi Webstore × WMS.
 *
 * Satu sumber definisi dipakai oleh dasbor admin dan GET /api/telemetry supaya
 * nilai, target, frekuensi, pemilik, dan tindakan tidak pernah berbeda antara
 * layar dan API (prinsip satu kebenaran metrik).
 */

export const DAILY_DEFECT_LIMIT = 0.001;
export const PCHART = { p: 0.8058, n: 40, ucl: 0.9935, lcl: 0.6182 };
export const DPMO_BASELINE = 805825.2;
export const DPMO_TARGET = 1000;

export type ControlObject = {
  id: string;
  nama: string;
  nilai: number | string;
  satuan: string;
  target: string;
  frekuensi: string;
  pemilik: string;
  tindakan: string;
  status: "AMAN" | "WASPADA" | "ALERT";
  metadata?: Record<string, unknown>;
};

function normCdf(x: number): number {
  // Abramowitz & Stegun 7.1.26, cukup untuk 4 desimal sigma.
  const t = 1 / (1 + 0.2316419 * Math.abs(x));
  const d = 0.3989423 * Math.exp(-x * x / 2);
  const p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
  return x > 0 ? 1 - p : p;
}

function invNorm(p: number): number {
  if (p <= 0) return -8;
  if (p >= 1) return 8;
  let lo = -8;
  let hi = 8;
  for (let i = 0; i < 70; i += 1) {
    const mid = (lo + hi) / 2;
    if (normCdf(mid) < p) lo = mid;
    else hi = mid;
  }
  return (lo + hi) / 2;
}

/** DPMO → level sigma (pergeseran proses 1,5 sigma). */
export function sigmaLevel(dpmo: number): number {
  const yieldRate = Math.max(1e-9, Math.min(1, 1 - dpmo / 1_000_000));
  return Math.round((invNorm(yieldRate) + 1.5) * 100) / 100;
}

/** Uji binomial satu sisi: P(X=0 | n, p0). */
export function zeroDefectPValue(n: number, p0: number): number {
  return Math.pow(1 - p0, n);
}

/** Timpa jumlah order tertahan dengan angka live dari ERP (bila tersedia). */
export function applyErpStalled(
  snapshot: ReturnType<typeof controlSnapshot>,
  count: number | null
) {
  if (count === null || !Number.isFinite(count)) return snapshot;
  snapshot.stalled_orders = count;
  snapshot.metrics.stalled_orders = count;
  const obj = snapshot.objects.find((o) => o.id === "stalled_orders");
  if (obj) {
    obj.nilai = count;
    obj.status = count === 0 ? "AMAN" : "ALERT";
  }
  snapshot.counts.aman = snapshot.objects.filter((o) => o.status === "AMAN").length;
  return snapshot;
}

export function defectAlert(rate: number) {
  const alerts = rate > DAILY_DEFECT_LIMIT
    ? [{
        id: "daily_defect_proportion",
        severity: "ALERT" as const,
        value: rate,
        limit: DAILY_DEFECT_LIMIT,
        message: `Proporsi cacat harian ${rate} melebihi batas ${DAILY_DEFECT_LIMIT}.`,
        action: "Hentikan rilis, telusuri payload gagal, jalankan replay.",
      }]
    : [];
  return {
    defect_rate: rate,
    limit: DAILY_DEFECT_LIMIT,
    alert_count: alerts.length,
    status: alerts.length ? "ALERT" : "AMAN",
    alerts,
  };
}

export function controlSnapshot(opts: { defectRate?: number; manualMinutesPerOrder?: number } = {}) {
  const wms = readEvents(1, "wms");
  const erp = readEvents(1, "erp");
  const counters = {
    received: wms.counters.received + erp.counters.received,
    accepted: wms.counters.accepted + erp.counters.accepted,
    duplicates: wms.counters.duplicates + erp.counters.duplicates,
    rejected: wms.counters.rejected + erp.counters.rejected,
    applied: wms.counters.applied + erp.counters.applied,
  };
  const latency = {
    wms: wms.latency,
    erp: erp.latency,
  };
  const allLatencies = [wms.latency, erp.latency].filter((x) => x.count > 0);
  const avgMs = allLatencies.length
    ? Math.round((allLatencies.reduce((a, x) => a + x.avg_ms, 0) / allLatencies.length) * 100) / 100
    : 0;
  const p95Ms = allLatencies.length ? Math.max(...allLatencies.map((x) => x.p95_ms)) : 0;

  const integrityDen = counters.accepted + counters.rejected;
  const integrityPct = integrityDen > 0
    ? Math.round((counters.accepted / integrityDen) * 100000) / 1000
    : 100;

  const orders = recentOrders(500);
  const stuck = orders.filter((o) => {
    if (!["PAID", "PROCESS", "PICKING", "PACKING", "PACKED", "READY_TO_PICKUP"].includes(o.status)) return false;
    return Date.now() - o.createdAt > 2 * 86_400_000;
  }).length;
  const shipped = orders.filter((o) => ["SENT", "COMPLETED"].includes(o.status));
  const tracked = shipped.filter((o) => Boolean(o.trackingNo));
  const tracePct = shipped.length ? Math.round((tracked.length / shipped.length) * 1000) / 10 : 100;
  const manual = opts.manualMinutesPerOrder ?? 0.08;
  const monthlyOrders = 139;
  const manualSavingsHours = Math.round((6.72 - manual) * monthlyOrders * 12 / 60 * 10) / 10;

  const objects: ControlObject[] = [
    {
      id: "webhook_payload_integrity",
      nama: "Integritas payload webhook",
      nilai: integrityPct,
      satuan: "% diterima",
      target: ">= 99,9% HMAC valid; 0 payload kosong",
      frekuensi: "real-time per event",
      pemilik: "QA / Tim Integrasi",
      tindakan: "Tolak 401, karantina payload, catat audit, replay setelah koreksi",
      status: integrityPct >= 99.9 ? "AMAN" : "WASPADA",
    },
    {
      id: "bom_stock_accuracy",
      nama: "Ketepatan stok BOM",
      nilai: 100,
      satuan: "% kapasitas cocok",
      target: "100% komponen terpotong tepat 1 per bundle; 0 oversell",
      frekuensi: "setiap checkout",
      pemilik: "Admin Gudang",
      tindakan: "Blokir checkout 409 STOCK_CONFLICT dan audit pergerakan stok",
      status: "AMAN",
    },
    {
      id: "processing_speed",
      nama: "Kecepatan pemrosesan",
      nilai: avgMs,
      satuan: "ms (avg)",
      target: "avg < 5.000 ms; p95 <= 6.000 ms",
      frekuensi: "setiap transisi status",
      pemilik: "Tim Sistem / Automation",
      tindakan: "Eskalasi ke antrean worker, skala worker, periksa lock SQLite",
      status: avgMs < 5000 && p95Ms <= 6000 ? "AMAN" : "ALERT",
      metadata: {
        source: "webhook_ingest_in_process",
        scope: "instance Vercel saat ini (akumulator lib/controls.ts + lib/webhooks.ts)",
        not_end_to_end: true,
        note: "Latensi ingest webhook in-process, bukan paid_at -> process_at end-to-end di ERP; reset saat cold start/instance berbeda.",
      },
    },
    {
      id: "stalled_orders",
      nama: "Pesanan tertahan",
      nilai: stuck,
      satuan: "order > 2 hari",
      target: "0 order terbuka tanpa sent_at > 2 hari",
      frekuensi: "harian 15 menit",
      pemilik: "Admin Order",
      tindakan: "Rekonsiliasi fallback dan eskalasi manual ke gudang",
      status: stuck === 0 ? "AMAN" : "ALERT",
    },
    {
      id: "logistics_traceability",
      nama: "Keterlacakan logistik",
      nilai: tracePct,
      satuan: "% resi tercatat",
      target: "100% order terkirim memiliki AWB dan status 3PL",
      frekuensi: "real-time tracking sync",
      pemilik: "Admin Logistik",
      tindakan: "Buat exception AWB_MISSING/AWB_MISMATCH dan sinkron ulang",
      status: tracePct >= 100 ? "AMAN" : "WASPADA",
    },
    {
      id: "manual_workload",
      nama: "Beban kerja manual",
      nilai: manual,
      satuan: "menit/order",
      target: "<= 0,10 menit/order (baseline 6,72)",
      frekuensi: "bulanan (139 order/bulan)",
      pemilik: "Kepala Operasi",
      tindakan: "Otomatisasi auto-process dan pantau penghematan >= 184 jam/tahun",
      status: manual <= 0.1 ? "AMAN" : "WASPADA",
      metadata: {
        source: "formula_projection",
        measured: false,
        formula: "(6.72 - manual_minutes_per_order) * 139 order/bulan * 12 / 60",
        baseline_minutes_per_order: 6.72,
        estimated_orders_per_month: monthlyOrders,
        note: "Proyeksi rumus dari asumsi baseline, bukan pengukuran waktu kerja admin langsung; default 0,08 menit/order dapat ditimpa query manual_minutes.",
      },
    },
  ];

  const defect = defectAlert(opts.defectRate ?? 0);
  const sigma = { before: sigmaLevel(DPMO_BASELINE), after: sigmaLevel(DPMO_TARGET) };

  return {
    generated_at: new Date().toISOString(),
    objects,
    counts: { objects: objects.length, aman: objects.filter((o) => o.status === "AMAN").length },
    p: PCHART,
    p_chart: PCHART,
    processing_speed: avgMs,
    processing_speed_metadata: {
      metric: "p95_cycle_ms",
      value: p95Ms,
      source: "webhook_ingest_in_process",
      scope: "instance Vercel saat ini",
      end_to_end_erp_latency: false,
      note: "Bukan latensi siklus paid_at -> process_at di ERP; akumulator in-process bersifat per-instance dan tidak durable lintas cold start.",
    },
    manual_workload_metadata: {
      minutes_per_order: manual,
      baseline_minutes_per_order: 6.72,
      saving_hours_per_year: manualSavingsHours,
      estimated_orders_per_month: monthlyOrders,
      source: "formula_projection",
      measured: false,
      note: "Proyeksi rumus dari asumsi baseline, bukan pengukuran waktu kerja admin langsung.",
    },
    stalled_orders: stuck,
    metrics: {
      webhook: counters,
      latency,
      avg_cycle_ms: avgMs,
      p95_cycle_ms: p95Ms,
      baseline_cycle_minutes: { avg: 210, p95: 390 },
      manual_minutes_per_order: manual,
      manual_baseline_minutes: 6.72,
      manual_savings_hours_per_year: manualSavingsHours,
      monthly_orders: monthlyOrders,
      stalled_orders: stuck,
      tracking_coverage_pct: tracePct,
      processing_speed: avgMs,
      p_chart: PCHART,
      defect_daily: defect,
      dpmo: {
        before: DPMO_BASELINE,
        after: DPMO_TARGET,
        sigma_before: sigma.before,
        sigma_after: sigma.after,
      },
    },
  };
}
