import type { Product } from "./types";
import { getSold } from "./state";

export type ResolvedStock = {
  value: number | null;
  label: string | null;
  aware: boolean;
  error: string | null;
  /** true kalau angka ini dihitung dari komponen, bukan stok SKU itu sendiri */
  computed: boolean;
};

/** Stok komponen mentah (materialCode -> unit tersedia), sudah dikurangi penjualan. */
export type ComponentStockMap = Map<string, number>;

/**
 * Mode tampilan stok bundling: TO-BE adalah satu-satunya mode angka jual.
 * Kuota statis ERP (`stock_available` bundle) tidak pernah ditampilkan sebagai
 * stok jual; angka bundle selalu MIN(⌊stok komponen / multiplier⌋).
 */
export type StockMode = "as-is" | "to-be";

export function stockMode(_env = process.env): StockMode {
  return "to-be";
}

/**
 * Satu-satunya tempat logika tampilan stok hidup di sisi UI.
 *
 *  - SKU satuan  : stok `stock_available` dikurangi penjualan sesi
 *  - SKU rakitan : selalu komponen pembatas (BOM MIN); kuota statis hanya
 *                  diagnostik di ERP dan tidak pernah menjadi angka jual
 *
 * `soldLookup` bisa diganti pemanggil. Saat overlay stok live dari ERP aktif,
 * penjualan SUDAH dipotong oleh ERP (`stock_deducted`), jadi pemanggil mengirim
 * `() => 0` — kalau tidak, satu penjualan memotong tampilan dua kali.
 */
export function resolveStockDisplay(
  p: Product,
  componentStocks: ComponentStockMap,
  mode: StockMode = stockMode(),
  soldLookup: (key: string) => number = getSold,
): ResolvedStock {
  if (!p.isBundle) {
    const sold = p.materialCode ? soldLookup(p.materialCode) : 0;
    return {
      value: Math.max(0, p.stockOnHand - sold),
      label: null,
      aware: false,
      error: null,
      computed: false,
    };
  }

  if (p.components.length === 0) {
    return {
      value: null,
      label: null,
      aware: true,
      error: "Data komposisi tidak tersedia",
      computed: false,
    };
  }

  void mode; // kuota statis tidak pernah menjadi angka jual bundle
  const perComponent = p.components.map((c) => {
    const stock = componentStocks.get(c.materialCode) ?? 0;
    return {
      stock,
      multiplierQty: c.multiplierQty,
      capacity: Math.floor(stock / c.multiplierQty),
    };
  });

  const bottleneck = perComponent.reduce((min, c) =>
    c.capacity < min.capacity ? c : min,
  );

  return {
    value: Math.max(0, bottleneck.capacity),
    label: `BOM MIN ${p.components.length} komponen`,
    aware: true,
    error: null,
    computed: true,
  };
}

/** Versi murni yang dipakai core setelah stok komponen diketahui. */
export function resolveBundleStock(
  components: Array<{ componentStock: number; multiplierQty: number }>,
): number {
  if (components.length === 0) return 0;
  return Math.max(
    0,
    Math.min(
      ...components.map((c) => Math.floor(c.componentStock / c.multiplierQty)),
    ),
  );
}