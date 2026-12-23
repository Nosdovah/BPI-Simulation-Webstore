import { ModulePanel } from "@/components/admin/ModulePanel";
import { requirePermissionPage } from "@/lib/auth/page-guard";

export const dynamic = "force-dynamic";

export default function AdminStokPage() {
  requirePermissionPage("stock:update");

  return (
    <ModulePanel
      title="Stok & Gudang"
      permission="stock:update"
      roleNote="Admin Katalog dan Admin Order hanya bisa membaca stok, tidak mengubahnya."
      description="Stok per gudang dan ketersediaan bundling. Angka jual bundle dihitung otomatis dari stok komponen BOM; kuota manual dinonaktifkan."
      items={[
        "Memutakhirkan stok per gudang dan per SKU",
        "Kuota bundling manual dinonaktifkan — stok bundle = MIN(stok komponen / multiplier)",
        "Memicu sinkronisasi stok ke ERP/WMS",
        "Melihat pesanan (baca saja — transisi status ada di menu Pesanan)",
      ]}
      links={[
        { href: "/shop", label: "Cek tampilan stok" },
        { href: "/api/catalog/stock", label: "API stok", external: true },
      ]}
    />
  );
}
