import { NextResponse } from "next/server";
import { buildTelemetryView } from "@/lib/telemetry-view";

export const dynamic = "force-dynamic";

/** GET /api/controls/telemetry — alias kontrak yang sama dengan /api/telemetry. */
export async function GET(request: Request) {
  return NextResponse.json(await buildTelemetryView(request));
}
