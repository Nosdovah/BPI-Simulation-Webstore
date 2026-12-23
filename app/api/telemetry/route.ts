import { NextResponse } from "next/server";
import { pushTelemetry, readTelemetry } from "@/lib/state";
import { controlSnapshot } from "@/lib/controls";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const body = await request.json().catch(() => ({}));
  pushTelemetry({ event: "client_metric", ...body });
  return NextResponse.json({ ok: true });
}

/** GET /api/telemetry — entri telemetri + snapshot enam objek kendali. */
export async function GET(request: Request) {
  const url = new URL(request.url);
  const rawDefect = url.searchParams.get("defect_rate");
  const defectRate = rawDefect !== null && Number.isFinite(Number(rawDefect))
    ? Number(rawDefect)
    : undefined;
  const manualRaw = url.searchParams.get("manual_minutes");
  const manual = manualRaw !== null && Number.isFinite(Number(manualRaw))
    ? Number(manualRaw)
    : undefined;
  const snapshot = controlSnapshot({ defectRate, manualMinutesPerOrder: manual });
  return NextResponse.json({
    ok: true,
    entries: readTelemetry(),
    ...snapshot,
    controls: snapshot.objects,
  });
}