import Link from "next/link";
import { ModulePanel } from "@/components/admin/ModulePanel";
import { requirePermissionPage } from "@/lib/auth/page-guard";
import { ERP_ENDPOINTS, getJson, normalizeBundleStock, resolveErpConfig } from "@/lib/erp/pull.mjs";
import { formatNumber } from "@/lib/format";

export const dynamic = "force-dynamic";

type BundleRow = {
  sku: string;
  stock_as_is: number;
  stock_to_be: number;
  sellable: number;
  phantom: number;
  components?: Array<{ component_sku: string; multiplier: number; stock: number }>;
};

/**
 * Diagnostik perbandingan AS-IS vs TO-BE untuk presentasi.
 *
 * Hanya dirender di halaman admin (wajib izin `catalog:update`), satu arah
 * baca dari ERP. Storefront publik tetap memakai angka TO-BE; parameter
 * `?stock=as-is` sengaja tidak dihidupkan lagi di sana.
 */
async function loadBundleComparison(q = ""): Promise<BundleRow[]> {
  try {
    const cfg = resolveErpConfig();
    const raw = (await getJson(cfg, `${ERP_ENDPOINTS.bundleStock}?limit=500`)) as {
      data?: unknown;
    };
    const { bundles } = normalizeBundleStock(raw?.data);
    const rows = bundles as BundleRow[];
    const needle = q.trim().toLowerCase();
    if (!needle) return rows;
    return rows.filter((b) =>
      b.sku.toLowerCase().includes(needle) ||
      (b.components ?? []).some((c) => c.component_sku.toLowerCase().includes(needle)),
    );
  } catch (err) {
    console.error("[admin/katalog] bundle-stock gagal:", err);
    return [];
  }
}

export default async function AdminKatalogPage({
  searchParams,
}: {
  searchParams?: { q?: string | string[] };
}) {
  requirePermissionPage("catalog:update");
  const rawQ = searchParams?.q;
  const q = (Array.isArray(rawQ) ? rawQ[0] : rawQ ?? "").trim();
  const bundles = await loadBundleComparison(q);

  return (
    <div className="space-y-6">
      <ModulePanel
        title="Katalog & Bundling"
        permission="catalog:update"
        roleNote="Admin Order dan Admin Gudang hanya bisa melihat katalog, tidak mengubahnya."
        description="Master produk, varian, harga, dan komposisi bundling bersumber dari ERP (Modul 4.1). Storefront membaca data itu, tidak menyimpannya sendiri."
        items={[
          "Menambah, mengubah, dan menonaktifkan produk serta varian",
          "Menetapkan harga jual dan harga coret",
          "Mengelola komposisi bundling: daftar komponen dan multiplier",
          "Melihat stok tersedia (baca saja — stok bundle dihitung dari BOM; kuota manual dinonaktifkan)",
        ]}
        links={[
          { href: "/shop", label: "Lihat storefront" },
          { href: "/api/catalog/products", label: "API katalog", external: true },
        ]}
      />

      <div className="border border-ink/10 bg-bone p-4">
        <p className="text-[10px] uppercase tracking-widest2 text-smoke">
          Perbandingan sebelum → sesudah (diagnostik)
        </p>
        <p className="mt-1 max-w-2xl text-[11px] leading-relaxed text-ink/75">
          Sebelum = kuota statis AS-IS di ERP. Sesudah = kapasitas BOM TO-BE
          (MIN ⌊stok komponen / multiplier⌋). Panel ini hanya baca dan hanya
          untuk admin; storefront publik tidak pernah menampilkan angka AS-IS.
        </p>
        <form method="get" action="/admin/katalog" className="mt-3 flex flex-wrap items-center gap-2">
          <input
            type="search"
            name="q"
            defaultValue={q}
            placeholder="Cari SKU bundle atau komponen…"
            aria-label="Cari SKU bundle"
            className="w-64 border border-ink/15 bg-white px-2 py-1 text-[12px]"
          />
          <button type="submit" className="border border-ink/20 px-3 py-1 text-[11px] uppercase tracking-wider">
            Cari
          </button>
          {q && (
            <Link href="/admin/katalog" className="text-[11px] underline text-smoke">
              Reset
            </Link>
          )}
          <span className="text-[11px] text-smoke">
            {bundles.length} SKU{q ? ` cocok dengan “${q}”` : " (limit 500)"}
          </span>
        </form>
        {bundles.length === 0 ? (
          <p className="mt-3 text-[12px] text-smoke">
            {q ? `Tidak ada SKU yang cocok dengan “${q}”.` : "Data diagnostik bundle belum tersedia."}
          </p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-[12px]">
              <thead className="text-[10px] uppercase tracking-widest2 text-smoke">
                <tr>
                  <th className="py-1 pr-4">SKU</th>
                  <th className="py-1 pr-4">Sebelum (AS-IS)</th>
                  <th className="py-1 pr-4">Sesudah (TO-BE)</th>
                  <th className="py-1 pr-4">Selisih</th>
                  <th className="py-1">Komponen</th>
                </tr>
              </thead>
              <tbody className="text-ink">
                {bundles.map((b) => (
                  <tr key={b.sku} className="border-t border-ink/10">
                    <td className="py-1 pr-4 font-mono">{b.sku}</td>
                    <td className="py-1 pr-4">{formatNumber(b.stock_as_is)}</td>
                    <td className="py-1 pr-4">{formatNumber(b.stock_to_be)}</td>
                    <td className="py-1 pr-4">{formatNumber(b.phantom)}</td>
                    <td className="py-1 font-mono text-[11px] text-ink/75">
                      {(b.components ?? [])
                        .map((c) => `${c.component_sku}×${c.multiplier} (${formatNumber(c.stock)})`)
                        .join(" · ") || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
