import { resolveErpConfig } from "./pull.mjs";

/**
 * Hitung order tertahan langsung dari ERP (sumber kebenaran order).
 * Mengembalikan null bila ERP tidak dapat dihubungi supaya pemanggil dapat
 * mempertahankan nilai lokal alih-alih menampilkan angka palsu.
 */
export async function erpStalledCount(): Promise<number | null> {
  const cfg = resolveErpConfig();
  if (!cfg.token) return null;
  try {
    const res = await fetch(`${cfg.baseUrl}/api/to-be/order-exceptions?limit=1000`, {
      headers: { Authorization: cfg.token, Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(2500),
    });
    if (!res.ok) return null;
    const json = await res.json();
    const rows = Array.isArray(json?.data) ? json.data : [];
    if (rows.length) {
      return rows.filter((r: { reason?: string }) =>
        String(r?.reason || "").startsWith("STALLED_")
      ).length;
    }
    const count = Number(json?.metadata?.count);
    return Number.isFinite(count) ? count : 0;
  } catch {
    return null;
  }
}
