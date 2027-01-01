import { NextResponse } from "next/server";
import { addSold, pushTelemetry } from "@/lib/state";
import { findProductsBySkus, findProduct } from "@/lib/catalog";
import { checkStock } from "@/lib/core";
import { liveStockSync, stockOverlayEnabled } from "@/lib/erp/live-stock";
import { currentSession } from "@/lib/auth/guard";
import { consumeCart, readCart } from "@/lib/cart-server";
import {
  applyErpPush,
  buildOrder,
  findIdempotencyRecord,
  idempotencyPayloadHash,
  nextOrderRef,
  rememberIdempotencyRecord,
  rememberOrder,
  signOrder,
} from "@/lib/orders";
import { pushOrder, pushStockUpdated, resolveErpOrderConfig } from "@/lib/erp/order.mjs";
import type { OrderItem } from "@/lib/types";

type Payload = {
  customer?: { name?: string; phone?: string; email?: string };
  shipping?: {
    address?: string;
    city?: string;
    postalCode?: string;
    courier?: string;
    service?: string;
    costIdr?: number;
  };
  items?: Array<{ sku?: string; qty?: number }>;
  client_ref?: string;
  idempotency_key?: string;
};

const COURIER_COST: Record<string, number> = {
  sicepat: 18000,
  jnt: 16000,
  anteraja: 15000,
  instant: 32000,
};

function normalizeItems(items: Payload["items"]): Array<{ sku: string; qty: number }> {
  return (items ?? []).filter(
    (i): i is { sku: string; qty: number } =>
      typeof i?.sku === "string" && Number(i?.qty) > 0,
  );
}

export async function POST(request: Request) {
  const body = (await request.json().catch(() => ({}))) as Payload;

  /* --------------------------------------------------------- gerbang ---
   * Checkout WAJIB masuk. Tamu boleh mengisi keranjang, tetapi pesanan hanya
   * dibuat untuk pemilik akun: ini yang membuat riwayat pesanan bisa dilacak
   * dan retur/komplain punya pemilik yang jelas.
   */
  const session = currentSession();
  if (!session) {
    return NextResponse.json(
      {
        error: "AUTH_REQUIRED",
        message: "Masuk dulu untuk menyelesaikan pesanan. Keranjangmu tetap tersimpan.",
      },
      { status: 401 },
    );
  }

  const userId = session.uid;
  const idempotencyKey =
    typeof body.idempotency_key === "string" && body.idempotency_key.trim()
      ? body.idempotency_key.trim()
      : null;

  /* Idempotensi per (user_id dari sesi, key):
   * - user sama + key sama + payload sama  → order lama, idempotent:true
   * - user sama + key sama + payload beda  → 409 IDEMPOTENCY_PAYLOAD_MISMATCH
   * - user beda + key sama                 → independen (tidak melihat order user lain)
   */
  if (idempotencyKey) {
    const existingRecord = await findIdempotencyRecord(userId, idempotencyKey);
    if (existingRecord) {
      let comparisonItems = normalizeItems(body.items);
      if (comparisonItems.length === 0) {
        try {
          const serverLines = await readCart(userId);
          if (serverLines.length > 0) comparisonItems = normalizeItems(serverLines);
        } catch {
          // Retry idempotent dengan body tanpa item tetap boleh selama key cocok.
        }
      }
      if (
        comparisonItems.length > 0 &&
        idempotencyPayloadHash(comparisonItems) !== existingRecord.payloadHash
      ) {
        return NextResponse.json(
          {
            error: "IDEMPOTENCY_PAYLOAD_MISMATCH",
            message:
              "Idempotency key sudah pernah dipakai dengan SKU/qty yang berbeda. Gunakan key baru untuk keranjang yang berubah.",
          },
          { status: 409 },
        );
      }

      const existing = existingRecord.order;
      const erpCfg = resolveErpOrderConfig();
      return NextResponse.json(
        {
          ok: true,
          ref: existing.ref,
          token: signOrder(existing),
          order: existing,
          integration: {
            lane: "4.2",
            mode: erpCfg.mode,
            synced: Boolean(existing.erp?.erpId),
            contract: existing.erp?.contract ?? null,
            erp_id: existing.erp?.erpId ?? null,
            erp_status: existing.erp?.rawStatus ?? null,
            erp_status_source: "purchase-order",
            erp_status_initial: true,
            erp_status_note: "Status awal pra-worker auto-process; status terbaru dapat sudah process/completed di ERP.",
            error: null,
            degraded: false,
            stock_overlay: erpCfg.stockOverlay,
            stock_events: [],
          },
          idempotent: true,
          note: "Idempotensi: mengembalikan order yang sudah dibuat untuk key ini.",
        },
        { status: 200 },
      );
    }
  }

  /* Isi keranjang dibaca dari SERVER, bukan dari body. Body hanya dipakai
   * sebagai cadangan kalau keranjang server kosong (mis. pemanggilan API
   * langsung untuk pengujian kontrak). */
  let rawItems: Array<{ sku: string; qty: number }>;
  try {
    const serverLines = await readCart(userId);
    const source = serverLines.length > 0 ? serverLines : (body.items ?? []);
    rawItems = normalizeItems(source);
  } catch (err) {
    pushTelemetry({ event: "cart_read_failed", stage: "checkout", error: String(err) });
    return NextResponse.json(
      { error: "CART_BACKEND_ERROR", message: "Keranjang tidak bisa dibaca." },
      { status: 503 },
    );
  }

  if (rawItems.length === 0) {
    return NextResponse.json(
      { error: "EMPTY_CART", message: "Keranjang kosong." },
      { status: 400 },
    );
  }

  /* Kesiapan katalog live dipisahkan dari validasi stok. Jika overlay ERP
   * belum pernah selesai dimuat, `checkStock` akan melihat katalog kosong dan
   * keliru melaporkan SKU valid sebagai "tidak ditemukan" (409 STOCK_CHANGED).
   * Kondisi ini adalah gangguan ketersediaan sementara, bukan perubahan stok,
   * sehingga checkout mengembalikan 503 + Retry-After dan memicu refresh di
   * latar. Setelah overlay siap, validasi stok/ERP kembali memakai jalur 409. */
  const liveState = liveStockSync();
  if (stockOverlayEnabled() && (!liveState.index || liveState.index.size === 0)) {
    const retryAfterSeconds = 2;
    pushTelemetry({ event: "catalog_not_ready", stage: "checkout" });
    return NextResponse.json(
      {
        error: "CATALOG_NOT_READY",
        message: "Katalog stok live belum selesai dimuat. Coba lagi sebentar lagi.",
        retry_after_seconds: retryAfterSeconds,
      },
      { status: 503, headers: { "Retry-After": String(retryAfterSeconds) } },
    );
  }

  // Validasi ulang stok di core — bukan di UI
  const check = checkStock(rawItems);
  if (!check.ok) {
    const failed = check.lines.filter((l) => !l.ok);
    pushTelemetry({
      event: "stock_reject",
      code: failed.some((f) => f.error === "Data komposisi tidak tersedia")
        ? "COMPOSITION_MISSING"
        : "STOCK_CHANGED",
      skus: failed.map((f) => f.sku),
    });
    return NextResponse.json(
      {
        error: failed.some((f) => f.error === "Data komposisi tidak tersedia")
          ? "COMPOSITION_MISSING"
          : "STOCK_CHANGED",
        lines: check.lines,
      },
      { status: 409 },
    );
  }

  const products = findProductsBySkus(rawItems.map((i) => i.sku));
  const items: OrderItem[] = rawItems.map((line) => {
    const product = products.find((p) => p.sku === line.sku)!;
    return {
      sku: product.sku,
      name: product.name,
      qty: line.qty,
      priceIdr: product.priceIdr,
    };
  });

  const courier = body.shipping?.courier ?? "sicepat";
  const costIdr =
    typeof body.shipping?.costIdr === "number"
      ? body.shipping.costIdr
      : COURIER_COST[courier] ?? 18000;

  const ref = nextOrderRef();
  const order = buildOrder({
    ref,
    customer: {
      name: body.customer?.name?.trim() || "Pelanggan",
      phone: body.customer?.phone?.trim() || "+62 812 0000 0000",
      email: body.customer?.email?.trim() || "pelanggan@example.test",
    },
    shipping: {
      address: body.shipping?.address?.trim() || "Jl. Contoh No. 1",
      city: body.shipping?.city?.trim() || "Bogor",
      postalCode: body.shipping?.postalCode?.trim() || "16111",
      courier,
      service: body.shipping?.service ?? "REG",
      costIdr,
    },
    items,
  });

  /* ------------------------------------------------------------- Jalur B ---
   * Order dikirim ke ERP (Modul 4.2 Order & Status) SEBELUM diumumkan sukses.
   * Urutannya disengaja: kalau ERP menolak, pelanggan tidak pernah menerima
   * nomor pesanan yang tidak ada di sistem gudang.
   */
  const erp = resolveErpOrderConfig();
  let erpSynced = false;
  /* Stok yang SUDAH dipotong ERP saat purchase-order diterima. Kosong = ERP
   * tidak memotong, jadi storefront yang jadi pemilik pengurangan stok. */
  let erpDeducted: Record<string, number> | null = null;

  if (erp.mode === "push") {
    const result = await pushOrder(erp, order);
    applyErpPush(order, result);
    erpSynced = result.ok;
    erpDeducted = result.stockDeducted ?? null;

    pushTelemetry({
      event: result.ok ? "erp_order_pushed" : "erp_order_failed",
      ref: order.ref,
      contract: result.contract ?? null,
      erp_id: result.erpId ?? null,
      status: result.rawStatus ?? null,
      error: result.error ?? null,
    });

    if (!result.ok && erp.strict) {
      const stockConflict = result.stockConflict === true;
      return NextResponse.json(
        {
          error: stockConflict ? "STOCK_CONFLICT" : "ERP_REJECTED",
          message: stockConflict
            ? "Stok tidak cukup untuk memproses pesanan, jadi checkout dibatalkan. " +
              "Tidak ada nomor pesanan yang dibuat."
            : "Pesanan tidak bisa dicatat di ERP, jadi checkout dibatalkan. " +
              "Tidak ada nomor pesanan yang dibuat.",
          ...(stockConflict && result.stockError
            ? {
                code: result.stockError.code,
                stock_error: result.stockError,
              }
            : {}),
          contract: result.contract ?? null,
          erp: {
            base_url: erp.baseUrl,
            error: result.error ?? null,
            http_status: result.httpStatus ?? null,
          },
        },
        { status: stockConflict ? 409 : 502 },
      );
    }
  }

  /* Penjualan mengurangi stok. Dua jalur, dipilih lewat OSR_ERP_STOCK_OVERLAY:
   *
   *   webhook (default) → kirim `stock.updated` ke ERP
   *                       (`POST /api/webhooks/wms`), ERP yang mengurangi stok
   *                       sehingga angka di ERP tetap sumber kebenaran.
   *   local             → ERP tidak disentuh; storefront menyimpan overlay
   *                       "terjual" in-memory di atas snapshot (dipakai kalau
   *                       webhook ERP dimatikan).
   *
   * Overlay lokal tetap dicatat untuk tampilan supaya angka langsung turun
   * tanpa menunggu `erp:sync` berikutnya.
   */
  const stockEvents: Array<{
    sku: string;
    delta: number;
    ok: boolean;
    skipped?: boolean;
    reason?: string | null;
    error: string | null;
  }> = [];

  /**
   * Siapa yang memotong stok untuk order ini.
   *
   *   auto (default) → ERP kalau ia melaporkan `stock_deducted`; kalau tidak,
   *                    storefront yang mengirim `stock.updated`.
   *   erp            → selalu percaya ERP (storefront tidak pernah mengirim).
   *   storefront     → selalu kirim sendiri (ERP yang memotong akan diabaikan;
   *                    hanya benar untuk ERP generasi lama yang tidak memotong).
   *
   * Tanpa aturan ini, checkout memotong stok DUA KALI pada ERP generasi baru:
   * jual 2 unit → stok turun 4. Terverifikasi live 31 Okt 2026.
   */
  const stockOwner = String(process.env.OSR_ERP_STOCK_OWNER ?? "auto").trim().toLowerCase();

  for (const item of items) {
    const product = findProduct(item.sku);
    if (!product) continue;

    const lines = product.isBundle
      ? product.components.map((c) => ({
          sku: c.materialCode,
          delta: c.multiplierQty * item.qty,
        }))
      : [{ sku: product.materialCode ?? product.sku, delta: item.qty }];

    for (const line of lines) {
      addSold(line.sku, line.delta);

      // ERP sudah memotong stok komponen bundle secara atomik di dalam
      // transaksi purchase-order. Mengirim stock.updated untuk SKU bundle
      // (termasuk bundle yang mereferensikan dirinya sendiri / bundle induk)
      // memicu 422 "Kuota manual bundle dinonaktifkan; pakai BOM".
      const lineProduct = findProduct(line.sku);
      if (lineProduct?.isBundle) {
        if (erp.mode === "push" && erpSynced && erp.stockOverlay === "webhook" && stockOwner !== "erp") {
          stockEvents.push({
            sku: line.sku,
            delta: line.delta,
            ok: true,
            skipped: true,
            reason: "bundle_erp_bom",
            error: null,
          });
        }
        continue;
      }

      const deductedByErp = Number(erpDeducted?.[line.sku] ?? 0);
      const owesPush =
        erp.mode === "push" &&
        erpSynced &&
        erp.stockOverlay === "webhook" &&
        stockOwner !== "erp" &&
        (stockOwner === "storefront" ? true : deductedByErp < line.delta);

      if (!owesPush) {
        if (deductedByErp > 0) {
          stockEvents.push({
            sku: line.sku,
            delta: line.delta,
            ok: true,
            skipped: true,
            reason: "erp_already_deducted",
            error: null,
          });
        }
        continue;
      }

      const res = await pushStockUpdated(erp, line.sku, line.delta);
      stockEvents.push({
        sku: line.sku,
        delta: line.delta,
        ok: res.ok && res.applied !== false,
        error: res.error ?? null,
      });
    }

    /* Bundle juga punya overlay sendiri (kunci = SKU bundle) untuk mode AS-IS. */
    if (product.isBundle) addSold(product.sku, item.qty);
  }

  rememberOrder(order);
  if (idempotencyKey) {
    await rememberIdempotencyRecord(userId, idempotencyKey, idempotencyPayloadHash(rawItems), order);
  }

  /* Keranjang server-side dikosongkan setelah order benar-benar tercatat.
   * Pemiliknya sudah pasti sesi (gerbang di atas), jadi tidak ada cabang
   * "tamu" di sini. Kegagalan di sini tidak membatalkan order — order sudah
   * sah, keranjang hanya perlu dibersihkan. */
  try {
    await consumeCart(userId);
  } catch (err) {
    pushTelemetry({ event: "cart_consume_failed", ref: order.ref, error: String(err) });
  }

  pushTelemetry({
    event: "order_created",
    ref: order.ref,
    total: order.totalIdr,
    items: items.length,
    idempotency_key: idempotencyKey,
    erp_synced: erpSynced,
  });

  return NextResponse.json({
    ok: true,
    ref: order.ref,
    token: signOrder(order),
    order,
    integration: {
      lane: "4.2",
      mode: erp.mode,
      synced: erpSynced,
      contract: order.erp?.contract ?? null,
      erp_id: order.erp?.erpId ?? null,
      erp_status: order.erp?.rawStatus ?? null,
      erp_status_source: "purchase-order",
      erp_status_initial: true,
      erp_status_note: "Status awal pra-worker auto-process; status terbaru dapat sudah process/completed di ERP.",
      error: order.erp?.error ?? null,
      // Order tetap diterima walau ERP down selama mode tidak strict.
      degraded: erp.mode === "push" && !erpSynced,
      stock_overlay: erp.stockOverlay,
      stock_events: stockEvents,
    },
  });
}