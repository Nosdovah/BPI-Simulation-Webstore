import { createHmac, timingSafeEqual } from "node:crypto";
import { NextResponse } from "next/server";
import { ingest, readEvents } from "@/lib/webhooks";

export const dynamic = "force-dynamic";

/**
 * Jalur C-push: ERP → storefront.
 *
 *   POST /api/webhooks/erp/events
 *   Header  : X-Perpack-Signature: <hex hmac-sha256(body, secret)>
 *             X-Perpack-Event-Id  : <id unik event>
 *             X-Perpack-Event     : order.status_changed | stock.updated | push.test
 *   Body    : {"event","event_id","timestamp","data":{...}}
 *
 * KENAPA ROUTE BARU, BUKAN `/api/webhooks/wms`
 *   `/api/webhooks/wms` adalah arah storefront → ERP (kita yang mengirim).
 *   Endpoint ini arah sebaliknya. Menggabungkan keduanya membuat arah event
 *   tidak bisa dibedakan dari log, dan itu sudah pernah menimbulkan salah baca
 *   di audit (A-11: "20 event di log ERP semuanya INBOUND").
 *
 * PARITAS SIGNATURE (A-12)
 *   ERP menandatangani body MENTAH dengan HMAC-SHA256 dan mengirim hex di
 *   `X-Perpack-Signature`. Verifikasi dilakukan terhadap byte yang benar-benar
 *   diterima (`request.text()`), bukan hasil `JSON.stringify` ulang — urutan
 *   kunci & spasi akan berbeda dan setiap push akan gagal.
 *
 *   Secret dicari berurutan: OSR_ERP_PUSH_SECRET → OSR_WEBHOOK_HMAC_SECRET.
 *   Satu secret dipakai dua arah, jadi tidak ada dua sumber kebenaran.
 *   `OSR_ERP_PUSH_MODE=warn` menerima event tak bertanda tangan tetapi
 *   menandainya `signature_ok:false` (masa transisi); `enforce` (default)
 *   menolak 401.
 */

const MAX_SKEW_MS = Number(process.env.OSR_ERP_PUSH_MAX_SKEW_MS ?? 5 * 60 * 1000);

function secret(): string | null {
  const s =
    process.env.OSR_ERP_PUSH_SECRET?.trim() ||
    process.env.OSR_WEBHOOK_HMAC_SECRET?.trim() ||
    "";
  return s || null;
}

function mode(): "enforce" | "warn" {
  return (process.env.OSR_ERP_PUSH_MODE ?? "enforce").trim().toLowerCase() === "warn" ? "warn" : "enforce";
}

type SigResult = { ok: boolean; via: "hmac" | "unsigned" | "none"; reason?: string; status?: number };

function verify(rawBody: string, header: string | null): SigResult {
  const key = secret();
  if (!key) {
    // Belum ada secret sama sekali: terima tetapi tandai, supaya demo tidak
    // mati — dan status ini terlihat jelas di GET (secret_set:false).
    return { ok: true, via: "none" };
  }
  if (!header) {
    if (mode() === "warn") return { ok: true, via: "unsigned" };
    return { ok: false, via: "none", reason: "Signature tidak dikirim.", status: 401 };
  }
  if (!header.startsWith("sha256=")) {
    return { ok: false, via: "none", reason: "Signature harus berformat sha256=<hex>.", status: 401 };
  }
  const provided = header.slice(7);
  const expected = createHmac("sha256", key).update(rawBody, "utf8").digest("hex");
  const a = Buffer.from(provided.trim(), "utf8");
  const b = Buffer.from(expected, "utf8");
  if (a.length !== b.length || !timingSafeEqual(a, b)) {
    return { ok: false, via: "none", reason: "Signature HMAC tidak cocok.", status: 401 };
  }
  return { ok: true, via: "hmac" };
}

/** GET — probe + daftar event yang benar-benar tersimpan. */
export async function GET(request: Request) {
  const url = new URL(request.url);
  const limit = Number(url.searchParams.get("limit") ?? "25") || 25;
  const feed = readEvents(limit, "erp");
  return NextResponse.json({
    ok: true,
    receiver: "osr-webstore / erp-push",
    path: "/api/webhooks/erp/events",
    backend: "local-webhooks",
    secret_set: secret() !== null,
    mode: mode(),
    signature_header: "X-Perpack-Signature",
    counter: feed.counters,
    returned: feed.events.length,
    events: feed.events,
  });
}

/** POST — terima event dari ERP. */
export async function POST(request: Request) {
  const rawBody = await request.text();
  if (!rawBody.trim()) {
    return NextResponse.json(
      { ok: false, error: "EMPTY_BODY", message: "Body webhook kosong." },
      { status: 400 },
    );
  }

  const sig = verify(rawBody, request.headers.get("x-perpack-signature"));
  if (!sig.ok) {
    return NextResponse.json(
      { ok: false, error: "BAD_SIGNATURE", message: sig.reason },
      { status: sig.status ?? 401 },
    );
  }

  // Batas skew hanya untuk header transport X-Perpack-Timestamp. Umur payload
  // diuji terpisah pada delivery_timestamp (6 menit) di lib/webhooks.
  const headerTs = request.headers.get("x-perpack-timestamp");
  if (headerTs) {
    const t = Date.parse(headerTs);
    if (Number.isFinite(t) && Math.abs(Date.now() - t) > MAX_SKEW_MS) {
      return NextResponse.json(
        {
          ok: false,
          error: "TIMESTAMP_SKEW",
          message: `Selisih timestamp ${Math.round(Math.abs(Date.now() - t) / 1000)} dtk melebihi batas ${MAX_SKEW_MS / 1000} dtk.`,
          timestamp: headerTs,
        },
        { status: 409 },
      );
    }
  }

  const result = ingest(
    rawBody,
    request.headers.get("x-perpack-event-id"),
    request.headers.get("x-forwarded-for")?.split(",")[0]?.trim() ?? null,
    sig.via === "hmac",
    "erp",
  );
  const body = result.body as Record<string, unknown>;
  if (!result.ok) {
    return NextResponse.json(
      { ...body, signature_via: sig.via },
      { status: result.status },
    );
  }
  return NextResponse.json(
    {
      ...body,
      duplicate: body.duplicate === true,
      applied: body.applied === true,
      status: result.status,
      signature_via: sig.via,
      backend: "local-webhooks",
    },
    { status: result.status },
  );
}
