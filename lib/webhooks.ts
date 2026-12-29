import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { addSold } from "./state";
import { applyErpStatus, recallOrder, rememberOrder } from "./orders";
import { mapErpStatus } from "./erp/order.mjs";
import type { OrderStatus } from "./types";

/**
 * Webhook receiver untuk integrasi ERP → osr-core.
 *
 * Arah: ERP (WMS 4.1 / Order 4.2)  ──push──▶  core (repo ini)
 *
 * Kontrak minimal:
 *   POST /api/webhooks/wms
 *   Authorization: Bearer <OSR_WEBHOOK_TOKEN>
 *   X-OSR-Signature: sha256=<hmac(body, OSR_WEBHOOK_HMAC_SECRET)>   (opsional, wajib kalau secret diisi)
 *   Idempotency-Key: <string>                                        (opsional tapi disarankan)
 *
 * Body:
 *   { "event": "stock.updated", "event_id": "...", "occurred_at": 1699999999, "data": { ... } }
 *
 * Event yang punya efek samping di core:
 *   - stock.updated       → menambah "terjual" komponen sehingga stok bundle ikut turun
 *   - order.status_changed→ memperbarui status/tracking order yang dikenal core
 * Event lain (catalog.updated, shipment.updated, ping) hanya dicatat + di-ack.
 */

export type WebhookEvent = {
  event: string;
  event_id?: string;
  occurred_at?: number;
  timestamp?: string | number;
  delivery_timestamp?: string;
  source?: string;
  data?: Record<string, unknown>;
  // Format kanonik ERP BRP OSR v0.2 §6.1 (order.status_updated).
  order_ref?: string;
  wms_order_id?: number;
  channel?: string;
  previous_status?: string;
  current_status?: string;
  courier?: Record<string, unknown>;
  updated_by?: string;
};

export type StoredEvent = WebhookEvent & {
  received_at: number;
  dedupe_key: string;
  dedupe_keys?: string[];
  applied: boolean;
  apply_note: string | null;
  remote_ip: string | null;
  signature_verified?: boolean;
  receiver?: string;
};

type WebhookState = {
  events: StoredEvent[];
  seen: Map<string, number>;
  lastEventAt: Map<string, number>;
  statusByRef: Map<string, OrderStatus>;
  latencies: number[];
  counters: {
    received: number;
    accepted: number;
    duplicates: number;
    rejected: number;
    applied: number;
  };
  startedAt: number;
};

const MAX_EVENTS = 5000;
const DEDUPE_TTL_MS = 24 * 60 * 60 * 1000;
const DELIVERY_MAX_AGE_MS = 6 * 60 * 1000;

const globalRef = globalThis as unknown as {
  __osrWebhookStates?: Record<string, WebhookState>;
};

function state(receiver = "wms"): WebhookState {
  if (!globalRef.__osrWebhookStates) globalRef.__osrWebhookStates = {};
  if (!globalRef.__osrWebhookStates[receiver]) {
    const s: WebhookState = {
      events: [],
      seen: new Map(),
      lastEventAt: new Map(),
      statusByRef: new Map(),
      latencies: [],
      counters: {
        received: 0,
        accepted: 0,
        duplicates: 0,
        rejected: 0,
        applied: 0,
      },
      startedAt: Date.now(),
    };
    rehydrate(s, receiver);
    globalRef.__osrWebhookStates[receiver] = s;
  }
  return globalRef.__osrWebhookStates[receiver];
}

/**
 * Pulihkan state dedupe dari `.data/webhook-events.jsonl` setelah restart.
 *
 * Tanpa ini, `seen` kosong setiap proses baru → retry event yang dikirim
 * sebelum restart akan diterapkan dua kali (stok/status ter-dobel).
 */
function rehydrate(s: WebhookState, receiver: string) {
  try {
    const file = path.join(process.cwd(), ".data", "webhook-events.jsonl");
    if (!existsSync(file)) return;
    const lines = readFileSync(file, "utf8").split("\n").filter(Boolean);
    for (const line of lines) {
      let entry: StoredEvent;
      try {
        entry = JSON.parse(line) as StoredEvent;
      } catch {
        continue;
      }
      const entryReceiver = entry.receiver ?? "wms";
      if (entryReceiver !== receiver) continue;
      const at = typeof entry.received_at === "number" ? entry.received_at : Date.now();
      for (const k of entry.dedupe_keys ?? [entry.dedupe_key]) {
        if (typeof k === "string" && k) s.seen.set(k, at);
      }
      if (entry.event === "order.status_updated" && entry.order_ref) {
        const ts = parseEventTs(entry.timestamp);
        if (ts !== null) {
          const prev = s.lastEventAt.get(entry.order_ref) ?? 0;
          s.lastEventAt.set(entry.order_ref, Math.max(prev, ts));
        }
        const raw = String(entry.current_status ?? "").trim().toUpperCase() as OrderStatus;
        if (entry.applied && ORDER_STATUSES.includes(raw)) {
          s.statusByRef.set(entry.order_ref, raw);
        }
      }
      s.events.unshift(entry);
    }
    if (s.events.length > MAX_EVENTS) s.events.length = MAX_EVENTS;
  } catch {
    // Best-effort: kalau file tak terbaca, receiver tetap jalan.
  }
}

function parseEventTs(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim()) {
    const t = Date.parse(value);
    if (Number.isFinite(t)) return t;
  }
  return null;
}

/* ---------------------------------------------------------------- auth --- */

export function expectedToken(): string | null {
  const raw = process.env.OSR_WEBHOOK_TOKEN;
  return raw && raw.trim().length >= 16 ? raw.trim() : null;
}

function safeEqual(a: string, b: string): boolean {
  const ba = Buffer.from(a);
  const bb = Buffer.from(b);
  if (ba.length !== bb.length) return false;
  return timingSafeEqual(ba, bb);
}

export type AuthResult =
  | { ok: true; via: "bearer" | "header" | "query" | "hmac" | "unsigned" }
  | { ok: false; reason: string; status: number };

/**
 * Autentikasi receiver /api/webhooks/wms.
 *
 * Dua jalur yang diterima:
 *   1. HMAC-SHA256 atas raw body — X-Perpack-Signature (OSR v0.2 §6.1) atau
 *      X-OSR-Signature (format lama).
 *   2. Token lama — Authorization: Bearer / X-OSR-Webhook-Token / ?token=.
 *
 * Jalur token dipertahankan agar receiver lama tidak putus. Bila header
 * signature dikirim, signature diverifikasi terhadap raw body; token tidak
 * diperlukan pada jalur ini.
 */
export function authenticate(req: Request, rawBody?: string): AuthResult {
  const token = expectedToken();
  const signatureHeader =
    req.headers.get("x-perpack-signature") ?? req.headers.get("x-osr-signature");
  const hmacSecret = process.env.OSR_WEBHOOK_HMAC_SECRET?.trim();
  if (rawBody !== undefined && signatureHeader && hmacSecret) {
    return verifySignature(rawBody, signatureHeader);
  }
  const hmacMode = (process.env.OSR_WEBHOOK_HMAC_MODE ?? "enforce").trim().toLowerCase();
  if (rawBody !== undefined && hmacSecret && !signatureHeader && hmacMode !== "warn") {
    return verifySignature(rawBody, null);
  }
  if (!token) {
    return {
      ok: false,
      reason:
        "OSR_WEBHOOK_TOKEN belum diset di server. Isi .env.local lalu restart.",
      status: 503,
    };
  }

  const auth = req.headers.get("authorization");
  if (auth?.toLowerCase().startsWith("bearer ")) {
    return safeEqual(auth.slice(7).trim(), token)
      ? { ok: true, via: "bearer" }
      : { ok: false, reason: "Token bearer tidak valid.", status: 401 };
  }

  const headerToken = req.headers.get("x-osr-webhook-token");
  if (headerToken) {
    return safeEqual(headerToken.trim(), token)
      ? { ok: true, via: "header" }
      : { ok: false, reason: "Header X-OSR-Webhook-Token tidak valid.", status: 401 };
  }

  const queryToken = new URL(req.url).searchParams.get("token");
  if (queryToken) {
    return safeEqual(queryToken.trim(), token)
      ? { ok: true, via: "query" }
      : { ok: false, reason: "Query token tidak valid.", status: 401 };
  }

  return {
    ok: false,
    reason:
      "Kredensial webhook tidak ada. Kirim Authorization: Bearer <token>.",
    status: 401,
  };
}

export function verifySignature(rawBody: string, signature: string | null): AuthResult {
  const secret = process.env.OSR_WEBHOOK_HMAC_SECRET?.trim();
  if (!secret) return { ok: true, via: "bearer" };

  // Mode transisi: `warn` = secret sudah dipasang tapi signer di sisi ERP belum
  // deploy. Event tanpa signature tetap diterima, ditandai `unsigned` supaya
  // kelihatan di log/response. Setelah sender siap, ubah ke `enforce`.
  const mode = (process.env.OSR_WEBHOOK_HMAC_MODE ?? "enforce").trim().toLowerCase();

  if (!signature) {
    if (mode === "warn") {
      console.warn("[webhook] event tanpa X-OSR-Signature (mode=warn) — akan ditolak di mode enforce.");
      return { ok: true, via: "unsigned" };
    }
    return {
      ok: false,
      reason:
        "OSR_WEBHOOK_HMAC_SECRET aktif, tetapi header X-OSR-Signature tidak dikirim.",
      status: 401,
    };
  }

  // Header wajib memakai skema `sha256=<hex>`; hex tanpa prefix ditolak.
  if (!signature.startsWith("sha256=")) {
    return { ok: false, reason: "Signature harus berformat sha256=<hex>.", status: 401 };
  }
  const provided = signature.slice(7);
  const expected = createHmac("sha256", secret).update(rawBody).digest("hex");
  return safeEqual(provided.trim(), expected)
    ? { ok: true, via: "hmac" }
    : { ok: false, reason: "Signature HMAC tidak cocok.", status: 401 };
}

/* ------------------------------------------------------------ dedupe --- */

/**
 * Kunci dedupe.
 *
 * ATURAN KANONIK: `event_id` SELALU menang atas Idempotency-Key.
 * Alasannya: Idempotency-Key adalah header transport yang bisa hilang saat
 * retry (proxy, queue, library HTTP). Kalau header jadi prioritas, satu event
 * yang sama bisa masuk dua kali dengan key berbeda → double-apply.
 * Idempotency-Key hanya dipakai sebagai kunci tambahan (alias) supaya retry
 * yang membawa header tetap tertangkap.
 */
function dedupeKeys(body: WebhookEvent, idempotencyKey: string | null): string[] {
  const keys: string[] = [];
  const eventId = typeof body.event_id === "string" ? body.event_id.trim() : "";
  if (eventId) keys.push(`evt:${body.event}:${eventId}`);
  if (idempotencyKey) keys.push(`idem:${idempotencyKey.trim()}`);
  if (keys.length === 0) {
    keys.push(
      `hash:${createHash("sha256").update(JSON.stringify(body)).digest("hex").slice(0, 32)}`,
    );
  }
  return keys;
}

function pruneSeen(s: WebhookState) {
  const cutoff = Date.now() - DEDUPE_TTL_MS;
  for (const [key, at] of s.seen) {
    if (at < cutoff) s.seen.delete(key);
  }
}

/* ------------------------------------------------------------- apply --- */

/* Enum status = enum ERP replika Perpack (10 nilai), huruf besar.
 * Storefront tidak punya status sendiri di luar daftar ini. */
const ORDER_STATUSES: OrderStatus[] = [
  "PAID",
  "PROCESS",
  "PICKING",
  "PACKING",
  "PACKED",
  "READY_TO_PICKUP",
  "SENT",
  "COMPLETED",
  "CANCELLED",
  "RETURNED",
];

// Kode material = SKU master data ERP (mis. SKU-SP-FAN-017, PB-ARES-78X).
// Format lama M### tetap diterima supaya kontrak webhook lama tidak putus.
const MATERIAL_RE = /^(M\d{3,}|[A-Za-z0-9][A-Za-z0-9._-]{2,})$/;

/**
 * Adaptor format order.status_updated (ERP BRP OSR v0.2 §6.1).
 *
 * Field kanonik berada di root payload (order_ref, current_status, courier,
 * updated_by), sedangkan receiver lama membaca body.data. Adaptor ini memetakan
 * keduanya ke bentuk internal yang sama tanpa mengubah payload asli yang
 * disimpan untuk audit.
 */
function adaptOrderStatusUpdated(body: WebhookEvent): Record<string, unknown> | null {
  if (body.event !== "order.status_updated") return null;
  const courier =
    body.courier && typeof body.courier === "object" ? body.courier : undefined;
  const tracking = courier
    ? (courier.tracking_number ??
      courier.tracking_no ??
      courier.awb ??
      courier.airway_bill ??
      null)
    : null;
  return {
    ...(body.data ?? {}),
    ref: body.order_ref ?? body.data?.ref ?? body.data?.order_ref,
    status: body.current_status ?? body.data?.status,
    previous_status: body.previous_status ?? body.data?.previous_status,
    wms_order_id: body.wms_order_id ?? body.data?.wms_order_id,
    channel: body.channel ?? body.data?.channel,
    updated_by: body.updated_by ?? body.data?.updated_by,
    tracking_no: tracking ?? body.data?.tracking_no,
    courier: courier ?? body.data?.courier,
  };
}

function applyEvent(
  body: WebhookEvent,
  statusJournal?: Map<string, OrderStatus>,
): { applied: boolean; note: string | null } {
  const data = adaptOrderStatusUpdated(body) ?? body.data ?? {};

  if (body.event === "stock.updated" || body.event === "inventory.updated") {
    // Overlay stok: kalau checkout SUDAH mengirim `stock.updated` ke ERP
    // (`OSR_ERP_STOCK_OVERLAY=webhook`, default), event yang datang balik dari
    // ERP tidak boleh diterapkan lagi — kalau diterapkan, stok turun dua kali.
    // Event tetap dicatat untuk audit.
    if ((process.env.OSR_ERP_STOCK_OVERLAY ?? "webhook").toLowerCase() === "webhook") {
      return {
        applied: false,
        note:
          "stock.updated dicatat saja (OSR_ERP_STOCK_OVERLAY=webhook; pengurangan stok sudah dikirim storefront ke ERP saat checkout).",
      };
    }

    const materialCode = String(
      data.materialCode ?? data.material_code ?? data.sku ?? "",
    ).trim();
    if (!MATERIAL_RE.test(materialCode)) {
      return {
        applied: false,
        note: `materialCode "${materialCode}" tidak valid.`,
      };
    }
    const delta = Number(
      data.delta ?? data.qty_sold ?? data.quantity_sold ?? data.quantity ?? 0,
    );
    if (!Number.isFinite(delta) || delta === 0) {
      return { applied: false, note: "delta/quantity nol atau tidak numerik." };
    }
    addSold(materialCode, Math.trunc(delta));
    return {
      applied: true,
      note: `komponen ${materialCode} bertambah terjual ${Math.trunc(delta)} unit.`,
    };
  }

  if (
    body.event === "order.status_changed" ||
    body.event === "order.status_updated" ||
    body.event === "order.updated"
  ) {
    const ref = String(data.ref ?? data.order_ref ?? data.orderRef ?? "").trim();
    if (!ref) {
      return { applied: false, note: "ref order kosong (payload ERP cacat)." };
    }

    const rawStatus = String(data.status ?? data.current_status ?? "").trim();
    const mapped = mapErpStatus(rawStatus) as OrderStatus | null;
    if (!mapped || !ORDER_STATUSES.includes(mapped)) {
      return { applied: false, note: `status "${rawStatus}" bukan enum baku.` };
    }

    const order = recallOrder(ref);
    if (!order) {
      // Serverless dingin: full order tidak ada di memori instance ini. Event
      // tetap diterapkan ke jurnal status receiver agar outbox ERP tidak
      // menganggap push gagal; tampilan order tetap direkonsiliasi dari ERP.
      statusJournal?.set(ref, mapped);
      return {
        applied: true,
        note: `order ${ref} belum ada di cache instance; status ${mapped} dicatat di jurnal receiver dan akan direkonsiliasi dari ERP saat halaman dibuka.`,
      };
    }

    const tracking = data.tracking_no ?? data.trackingNo;
    const result = applyErpStatus(order, {
      status: mapped,
      rawStatus,
      trackingNo: typeof tracking === "string" && tracking.trim() ? tracking.trim() : null,
      actorLast:
        String(data.updated_by ?? data.actor ?? "").toUpperCase() === "STAFF"
          ? "STAFF"
          : "SYSTEM",
      source: "webhook",
      erpId: typeof data.wms_order_id === "number" ? data.wms_order_id : null,
    });
    rememberOrder(order);

    return {
      applied: !result.ignored,
      note: result.ignored
        ? `order ${ref}: status ${mapped} diabaikan (lebih awal dari status sekarang — anti-regresi).`
        : `order ${ref} → ${mapped}.`,
    };
  }

  if (body.event === "ping" || body.event === "health.check") {
    return { applied: true, note: "ping di-ack." };
  }

  return { applied: false, note: `event "${body.event}" dicatat tanpa handler.` };
}

/* ------------------------------------------------------------ ingest --- */

function persist(entry: StoredEvent) {
  try {
    const dir = path.join(process.cwd(), ".data");
    mkdirSync(dir, { recursive: true });
    appendFileSync(
      path.join(dir, "webhook-events.jsonl"),
      `${JSON.stringify(entry)}\n`,
      "utf8",
    );
  } catch {
    // Persistensi bersifat best-effort; receiver tetap jalan tanpa disk writable.
  }
}

export type IngestResult =
  | { ok: true; status: 200 | 202; body: Record<string, unknown> }
  | { ok: false; status: number; body: Record<string, unknown> };

export function ingest(
  rawBody: string,
  idempotencyKey: string | null,
  remoteIp: string | null,
  signatureVerified = true,
  receiver = "wms",
): IngestResult {
  const s = state(receiver);
  const started = performance.now();
  s.counters.received += 1;

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawBody);
  } catch {
    s.counters.rejected += 1;
    return {
      ok: false,
      status: 400,
      body: { ok: false, error: "INVALID_JSON", message: "Body bukan JSON valid." },
    };
  }

  const body = parsed as WebhookEvent;
  const reject = (status: number, error: string, message: string): IngestResult => {
    s.counters.rejected += 1;
    return { ok: false, status, body: { ok: false, error, message } };
  };
  if (!body || typeof body !== "object" || Array.isArray(body) || Object.keys(body).length === 0) {
    return reject(422, "NO_STATUS_ATTR", 'Payload tidak memuat atribut status ("current_status").');
  }
  if (typeof body.event !== "string" || !body.event.trim()) {
    return reject(
      422,
      body.current_status === undefined ? "NO_STATUS_ATTR" : "MISSING_EVENT",
      'Field "event" wajib ada dan berupa string.',
    );
  }
  body.event = body.event.trim();

  const isCanonical = body.event === "order.status_updated";
  let canonicalStatus: OrderStatus | null = null;
  if (isCanonical) {
    const rawStatus = String(body.current_status ?? "").trim();
    if (!rawStatus) {
      return reject(422, "NO_STATUS_ATTR", 'Field "current_status" wajib ada.');
    }
    // Kontrak v0.2 memakai enum ERP lowercase yang ketat (10 nilai).
    const candidate = rawStatus.toUpperCase() as OrderStatus;
    if (!ORDER_STATUSES.includes(candidate)) {
      return reject(422, "UNKNOWN_ENUM", `Status "${rawStatus}" bukan enum ERP yang dikenal.`);
    }
    canonicalStatus = candidate;
    if (body.delivery_timestamp !== undefined) {
      const deliveredAt = parseEventTs(body.delivery_timestamp);
      if (deliveredAt !== null && Date.now() - deliveredAt > DELIVERY_MAX_AGE_MS) {
        return reject(
          409,
          "STALE_DELIVERY",
          "delivery_timestamp melewati batas 6 menit; event dianggap kedaluwarsa.",
        );
      }
    }
  }

  const keys = dedupeKeys(body, idempotencyKey);
  const key = keys[0];
  pruneSeen(s);
  const hit = keys.find((k) => s.seen.has(k));
  if (hit) {
    s.counters.duplicates += 1;
    return {
      ok: true,
      status: 200,
      body: {
        ok: true,
        duplicate: true,
        dedupe_key: hit,
        canonical_key: key,
        message: "Event sudah pernah diterima; tidak diterapkan ulang.",
      },
    };
  }

  let eventTs: number | null = null;
  if (isCanonical && canonicalStatus) {
    const ref = String(body.order_ref ?? "").trim();
    const order = ref ? recallOrder(ref) : null;
    const current = order
      ? (String(order.erp?.status ?? order.status ?? "").toUpperCase() as OrderStatus)
      : ref
        ? s.statusByRef.get(ref)
        : undefined;
    if (ref && current) {
      const terminal = ["COMPLETED", "CANCELLED", "RETURNED"];
      if (terminal.includes(current) && canonicalStatus !== current) {
        return reject(
          409,
          "status_regression",
          `Status ${canonicalStatus} tidak boleh mundur dari status terminal ${current}.`,
        );
      }
    }
    eventTs = parseEventTs(body.timestamp);
    if (ref && eventTs !== null) {
      const last = s.lastEventAt.get(ref);
      if (last !== undefined && eventTs < last) {
        return reject(
          409,
          "out_of_order",
          "timestamp event lebih lama dari event terakhir untuk order ini.",
        );
      }
    }
    if (ref && current) {
      const forward: OrderStatus[] = ORDER_STATUSES.filter(
        (x) => x !== "CANCELLED" && x !== "RETURNED",
      );
      if (
        forward.includes(canonicalStatus) &&
        forward.indexOf(canonicalStatus) < forward.indexOf(current)
      ) {
        return reject(
          409,
          "status_regression",
          `Status ${canonicalStatus} tidak boleh mundur dari ${current}.`,
        );
      }
    }
  }

  const result = applyEvent(body, s.statusByRef);
  if (result.applied) {
    s.counters.applied += 1;
    if (isCanonical && canonicalStatus && body.order_ref) {
      s.statusByRef.set(String(body.order_ref).trim(), canonicalStatus);
    }
  }

  const entry: StoredEvent = {
    ...body,
    received_at: Date.now(),
    dedupe_key: key,
    dedupe_keys: keys,
    applied: result.applied,
    apply_note: result.note,
    remote_ip: remoteIp,
    signature_verified: signatureVerified,
    receiver,
  };
  if (isCanonical && body.order_ref && eventTs !== null) {
    const prev = s.lastEventAt.get(body.order_ref) ?? 0;
    s.lastEventAt.set(body.order_ref, Math.max(prev, eventTs));
  }

  for (const k of keys) s.seen.set(k, Date.now());
  s.events.unshift(entry);
  if (s.events.length > MAX_EVENTS) s.events.length = MAX_EVENTS;
  s.counters.accepted += 1;
  s.latencies.push(Math.max(0, performance.now() - started));
  if (s.latencies.length > 2000) s.latencies.splice(0, s.latencies.length - 2000);
  persist(entry);

  return {
    ok: true,
    status: 202,
    body: {
      ok: true,
      duplicate: false,
      event: body.event,
      dedupe_key: key,
      applied: result.applied,
      note: result.note,
      received_at: entry.received_at,
    },
  };
}

/* -------------------------------------------------------------- read --- */

export function latencySummary(receiver = "wms") {
  const s = state(receiver);
  const values = s.latencies.slice().sort((a, b) => a - b);
  const count = values.length;
  if (!count) return { count: 0, avg_ms: 0, p95_ms: 0, max_ms: 0 };
  const avg = values.reduce((a, b) => a + b, 0) / count;
  const p95 = values[Math.min(count - 1, Math.ceil(0.95 * count) - 1)];
  return {
    count,
    avg_ms: Math.round(avg * 100) / 100,
    p95_ms: Math.round(p95 * 100) / 100,
    max_ms: Math.round(values[count - 1] * 100) / 100,
  };
}

export function readEvents(limit = 50, receiver = "wms") {
  const s = state(receiver);
  return {
    ok: true,
    receiver,
    path: receiver === "erp" ? "/api/webhooks/erp/events" : "/api/webhooks/wms",
    uptime_ms: Date.now() - s.startedAt,
    counters: s.counters,
    latency: latencySummary(receiver),
    stored: s.events.length,
    events: s.events.slice(0, Math.max(1, Math.min(limit, MAX_EVENTS))),
  };
}

export function tokenFingerprint(): string | null {
  const token = expectedToken();
  if (!token) return null;
  return `…${token.slice(-4)}`;
}
