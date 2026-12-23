import { NextResponse } from "next/server";
import { applyErpLookup, recentOrders, rememberOrder } from "@/lib/orders";
import { fetchErpOrder, resolveErpOrderConfig } from "@/lib/erp/order.mjs";

export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** Interval fallback bila push webhook hilang/terputus. */
const FALLBACK_INTERVAL_MINUTES = 15;

async function run(request: Request) {
  const expected = process.env.CRON_SECRET || process.env.OSR_CART_REAP_TOKEN;
  if (!expected) {
    return NextResponse.json(
      { ok: false, error: "CRON_NOT_CONFIGURED", message: "CRON_SECRET belum diset di host ini." },
      { status: 503 },
    );
  }
  const header = request.headers.get("authorization") ?? "";
  const bearer = header.toLowerCase().startsWith("bearer ") ? header.slice(7).trim() : "";
  const alt = request.headers.get("x-osr-cron-token") ?? "";
  if (bearer !== expected && alt !== expected) {
    return NextResponse.json({ ok: false, error: "UNAUTHORIZED" }, { status: 401 });
  }

  const cfg = resolveErpOrderConfig();
  const orders = recentOrders(500);
  const results: Array<Record<string, unknown>> = [];
  let changed = 0;
  let checked = 0;
  for (const order of orders) {
    if (!order.erp?.orderRef && !order.ref) continue;
    checked += 1;
    const lookup = await fetchErpOrder(cfg, order.erp?.orderRef ?? order.ref);
    const applied = applyErpLookup(order, lookup);
    rememberOrder(order);
    if (applied.changed) changed += 1;
    results.push({
      ref: order.ref,
      ok: lookup.ok,
      found: lookup.found,
      status: order.status,
      tracking_no: order.trackingNo ?? null,
      changed: applied.changed,
      ignored: applied.ignored,
      error: lookup.error ?? null,
    });
  }
  return NextResponse.json({
    ok: true,
    mode: "fallback_pull",
    interval_minutes: FALLBACK_INTERVAL_MINUTES,
    checked,
    changed,
    results,
    fetched_at: new Date().toISOString(),
  });
}

export async function GET(request: Request) {
  return run(request);
}

export async function POST(request: Request) {
  return run(request);
}
