import { resolveErpConfig } from "./pull.mjs";

/**
 * Telemetri event persisten ERP (webhook_events) untuk Webstore.
 *
 * Sumber utama adalah GET /api/webhooks/wms/telemetry di ERP dengan token
 * server-side OSR_ERP_TOKEN. Cache per-instance hanya berumur 30-60 detik dan
 * dipakai sebagai stale-if-error; bukan pengganti sumber persisten.
 */

export type ErpEventEntry = {
  id: number;
  event_id: string | null;
  event: string | null;
  timestamp: string;
  created_at: string;
  applied: boolean;
  status: string;
  reason: string | null;
};

export type ErpDailyPoint = {
  date: string;
  total_events: number;
  applied_events: number;
  defect_events: number;
  guard_rejected_events: number;
  unclassified_failed_events: number;
};

export type ErpEventTelemetryResult = {
  entries: ErpEventEntry[];
  daily_series: ErpDailyPoint[];
  entries_source: "erp_persistent" | "erp_persistent_stale_cache" | "erp_unavailable";
  entries_count: number;
  entries_window_limit: number;
  erp_total_events: number | null;
  erp_metadata: Record<string, unknown> | null;
  cached: boolean;
  stale: boolean;
  error: string | null;
};

type Loaded = {
  entries: ErpEventEntry[];
  daily_series: ErpDailyPoint[];
  metadata: Record<string, unknown> | null;
};

type Cache = {
  loaded: Loaded | null;
  fetchedAt: number;
  inflight: Promise<Loaded | null> | null;
  lastError: string | null;
};

const g = globalThis as unknown as { __osrErpEventTelemetry?: Cache };

function cache(): Cache {
  if (!g.__osrErpEventTelemetry) {
    g.__osrErpEventTelemetry = {
      loaded: null,
      fetchedAt: 0,
      inflight: null,
      lastError: null,
    };
  }
  return g.__osrErpEventTelemetry;
}

function ttlMs(): number {
  const n = Number(process.env.OSR_EVENT_TELEMETRY_TTL_MS ?? 30_000);
  if (!Number.isFinite(n)) return 30_000;
  return Math.min(60_000, Math.max(30_000, n));
}

const str = (v: unknown) => (typeof v === "string" ? v : v == null ? "" : String(v));
const num = (v: unknown) => {
  const n = Number(v ?? 0);
  return Number.isFinite(n) ? n : 0;
};

function sanitizeEntries(raw: unknown): ErpEventEntry[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((row) => {
    const r = (row ?? {}) as Record<string, unknown>;
    const created = str(r.created_at ?? r.timestamp);
    return {
      id: num(r.id),
      event_id: r.event_id == null ? null : str(r.event_id),
      event: r.event == null ? null : str(r.event),
      timestamp: str(r.timestamp ?? created),
      created_at: created,
      applied: Boolean(r.applied),
      status: str(r.status || (r.applied ? "applied" : "unclassified_failed")),
      reason: r.reason == null ? null : str(r.reason),
    };
  });
}

function sanitizeDaily(raw: unknown): ErpDailyPoint[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((row) => {
    const r = (row ?? {}) as Record<string, unknown>;
    return {
      date: str(r.date),
      total_events: num(r.total_events),
      applied_events: num(r.applied_events),
      defect_events: num(r.defect_events),
      guard_rejected_events: num(r.guard_rejected_events),
      unclassified_failed_events: num(r.unclassified_failed_events),
    };
  });
}

async function pull(limit: number): Promise<Loaded> {
  const cfg = resolveErpConfig();
  if (!cfg.token) throw new Error("ERP_TOKEN_MISSING");
  const timeout = Math.min(6_000, Math.max(1_000, cfg.timeoutMs));
  const res = await fetch(`${cfg.baseUrl}/api/webhooks/wms/telemetry?limit=${limit}`, {
    headers: { Authorization: `Bearer ${cfg.token}`, Accept: "application/json" },
    cache: "no-store",
    signal: AbortSignal.timeout(timeout),
  });
  if (!res.ok) throw new Error(`ERP_HTTP_${res.status}`);
  const json = await res.json();
  if (Number(json?.code ?? 0) !== 200) throw new Error(`ERP_CODE_${num(json?.code)}`);
  const data = (json?.data ?? {}) as Record<string, unknown>;
  const entries = sanitizeEntries(data.entries);
  const daily = sanitizeDaily(data.daily_series);
  if (!entries.length && !daily.length && !(json?.data && Array.isArray(data.entries))) {
    throw new Error("ERP_INVALID_RESPONSE");
  }
  return {
    entries,
    daily_series: daily,
    metadata: data.metadata && typeof data.metadata === "object"
      ? (data.metadata as Record<string, unknown>)
      : null,
  };
}

function errorCode(err: unknown): string {
  if (err instanceof Error) {
    if (err.name === "TimeoutError" || err.name === "AbortError") return "ERP_TIMEOUT";
    const msg = err.message || "";
    if (/^ERP_[A-Z0-9_]+$/.test(msg)) return msg;
  }
  return "ERP_UNAVAILABLE";
}

export async function erpEventTelemetry(limit = 200): Promise<ErpEventTelemetryResult> {
  const c = cache();
  const windowLimit = Math.max(1, Math.min(500, Math.floor(limit) || 200));
  const now = Date.now();
  if (c.loaded && now - c.fetchedAt <= ttlMs()) {
    return {
      entries: c.loaded.entries,
      daily_series: c.loaded.daily_series,
      entries_source: "erp_persistent",
      entries_count: c.loaded.entries.length,
      entries_window_limit: windowLimit,
      erp_total_events: num(c.loaded.metadata?.entries_total) || null,
      erp_metadata: c.loaded.metadata,
      cached: true,
      stale: false,
      error: null,
    };
  }

  if (!c.inflight) {
    c.inflight = pull(windowLimit)
      .then((loaded) => {
        c.loaded = loaded;
        c.fetchedAt = Date.now();
        c.lastError = null;
        return loaded;
      })
      .catch((err) => {
        c.lastError = errorCode(err);
        return null;
      })
      .finally(() => {
        c.inflight = null;
      });
  }
  const loaded = await c.inflight;
  if (loaded) {
    return {
      entries: loaded.entries,
      daily_series: loaded.daily_series,
      entries_source: "erp_persistent",
      entries_count: loaded.entries.length,
      entries_window_limit: windowLimit,
      erp_total_events: num(loaded.metadata?.entries_total) || null,
      erp_metadata: loaded.metadata,
      cached: false,
      stale: false,
      error: null,
    };
  }
  if (c.loaded) {
    return {
      entries: c.loaded.entries,
      daily_series: c.loaded.daily_series,
      entries_source: "erp_persistent_stale_cache",
      entries_count: c.loaded.entries.length,
      entries_window_limit: windowLimit,
      erp_total_events: num(c.loaded.metadata?.entries_total) || null,
      erp_metadata: c.loaded.metadata,
      cached: true,
      stale: true,
      error: c.lastError ?? "ERP_UNAVAILABLE",
    };
  }
  return {
    entries: [],
    daily_series: [],
    entries_source: "erp_unavailable",
    entries_count: 0,
    entries_window_limit: windowLimit,
    erp_total_events: null,
    erp_metadata: null,
    cached: false,
    stale: false,
    error: c.lastError ?? "ERP_UNAVAILABLE",
  };
}
