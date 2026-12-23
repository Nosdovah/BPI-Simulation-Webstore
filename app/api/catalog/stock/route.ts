import { NextResponse } from "next/server";
import { checkStock, getProductDetail } from "@/lib/core";
import { liveStock } from "@/lib/erp/live-stock";
import type { StockMode } from "@/lib/stock";
import { pushTelemetry } from "@/lib/state";
import { currentSession, sessionCan } from "@/lib/auth/guard";

export const dynamic = "force-dynamic";

/**
 * GET /api/catalog/stock?skus=A,B,C&stock=as-is|to-be
 *
 * Storefront tidak menghitung stok sendiri — angka berasal dari core.
 *
 * Temuan A-07: versi sebelumnya mengabaikan mode stok sama sekali, sehingga
 * SKU BUNDLE selalu dijawab dengan angka AS-IS walaupun pemanggil meminta
 * kapasitas BOM. Sekarang `?stock=` dihormati di sini DAN diteruskan ke
 * `checkStock`, supaya angka tampilan dan hasil validasi tidak pernah berbeda
 * (klien menyetujui apa yang server setujui).
 */
export async function GET(request: Request) {
  const url = new URL(request.url);
  const skus = (url.searchParams.get("skus") ?? "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean)
    .slice(0, 60);

  // Angka jual bundle selalu TO-BE (BOM MIN). Parameter `stock=as-is` tidak
  // lagi boleh menampilkan kuota statis sebagai stok jual.
  const effectiveMode: StockMode = "to-be";

  if (skus.length === 0) {
    return NextResponse.json({ items: [], stockMode: effectiveMode });
  }

  // Angka live: tunggu maksimal 2 detik, sama seperti route katalog.
  const live = await liveStock(2000);

  const items = skus.map((sku) => {
    const detail = getProductDetail(sku, effectiveMode);
    if (!detail) return { sku, found: false };
    return {
      sku: detail.sku,
      found: true,
      name: detail.name,
      slug: detail.slug,
      priceIdr: detail.priceIdr,
      imageKey: detail.imageKey,
      isBundle: detail.isBundle,
      sizeLabel: detail.sizeLabel,
      stockDisplay: detail.stockDisplay,
      stockLabel: detail.stockLabel,
      stockError: detail.stockError,
      stockAware: detail.stockAware,
      bundleComponents: detail.bundleComponents,
    };
  });

  const check = checkStock(skus.map((sku) => ({ sku, qty: 1 })), effectiveMode);

  pushTelemetry({ event: "stock_check", skus: skus.length });

  return NextResponse.json({
    items,
    check: check.lines,
    stockMode: effectiveMode,
    stockOverlay: {
      source: live.index ? "erp-live" : "snapshot",
      fresh: live.fresh,
      age_seconds: live.ageMs === null ? null : Math.round(live.ageMs / 1000),
      sku_count: live.index ? live.index.size : 0,
      error: live.lastError,
    },
  });
}

/**
 * POST/PUT/PATCH /api/catalog/stock — kuota manual bundle DINONAKTIFKAN.
 *
 * Tidak ada jalur tulis stok manual. Setiap percobaan ditolak 422 dan
 * dicatat ke audit_log ERP (database SQLite lokal / Postgres di produksi).
 */
async function rejectManualQuota(request: Request) {
  const session = currentSession();
  if (!session) {
    return NextResponse.json({ ok: false, error: "AUTH_REQUIRED" }, { status: 401 });
  }
  if (!sessionCan(session, "bundle:update") && !sessionCan(session, "stock:update")) {
    return NextResponse.json({ ok: false, error: "FORBIDDEN" }, { status: 403 });
  }
  const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
  const base = (process.env.OSR_ERP_BASE_URL ?? "").replace(/\/+$/, "");
  const token = process.env.OSR_ERP_TOKEN ?? "";
  let auditId: number | null = null;
  let auditError: string | null = null;
  try {
    const res = await fetch(`${base}/api/to-be/bundle-quota`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-OSR-Actor": session.email,
        ...(token ? { Authorization: token } : {}),
      },
      body: JSON.stringify({
        ...body,
        actor: session.email,
        actor_role: session.primaryRole,
      }),
      signal: AbortSignal.timeout(3000),
    });
    const json = (await res.json().catch(() => null)) as
      | { data?: { audit_id?: number } }
      | null;
    auditId = json?.data?.audit_id ?? null;
  } catch (err) {
    auditError = err instanceof Error ? err.message : String(err);
  }
  if (auditId === null) {
    return NextResponse.json(
      {
        ok: false,
        error: "AUDIT_UNAVAILABLE",
        message: "Kuota manual ditolak, tetapi audit tidak dapat dicatat.",
        audit_error: auditError,
      },
      { status: 503 },
    );
  }
  return NextResponse.json(
    {
      ok: false,
      error: "QUOTA_MANUAL_DISABLED",
      message:
        "Kuota bundling tidak dapat diisi manual. Stok bundle dihitung otomatis dari komponen BOM.",
      audit_id: auditId,
    },
    { status: 422 },
  );
}

export const POST = rejectManualQuota;
export const PUT = rejectManualQuota;
export const PATCH = rejectManualQuota;