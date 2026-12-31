import { NextResponse } from "next/server";
import { pushTelemetry } from "@/lib/state";
import { buildTelemetryView } from "@/lib/telemetry-view";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const body = await request.json().catch(() => ({}));
  pushTelemetry({ event: "client_metric", ...body });
  return NextResponse.json({ ok: true });
}

/** GET /api/telemetry — entri persisten ERP + snapshot enam objek kendali. */
export async function GET(request: Request) {
  return NextResponse.json(await buildTelemetryView(request));
}
