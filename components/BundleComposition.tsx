import type { BundleComponent } from "@/lib/types";
import { formatNumber } from "@/lib/format";

export function BundleComposition({
  components,
}: {
  components: BundleComponent[];
}) {
  if (components.length === 0) {
    return (
      <div className="border border-alert/40 bg-alert/5 p-4">
        <p className="text-[10px] uppercase tracking-widest2 text-alert">
          Data komposisi tidak tersedia
        </p>
        <p className="mt-2 text-[13px] leading-relaxed text-smoke">
          SKU ditandai sebagai paket tetapi komponennya belum lengkap. Sesuai aturan
          katalog, pembelian paket diblokir sampai komposisinya tersedia.
        </p>
      </div>
    );
  }

  const capacities = components.map((c) => ({
    ...c,
    capacity: Math.floor(c.componentStock / c.multiplierQty),
  }));
  const bottleneck = Math.min(...capacities.map((c) => c.capacity));

  return (
    <div className="rounded-[4px] border border-line">
      <div className="flex items-center justify-between border-b border-line bg-bone px-4 py-2.5">
        <p className="text-[10px] uppercase tracking-widest2 text-ink">
          Komposisi paket
        </p>
        <p className="text-[10px] uppercase tracking-widest2 text-smoke">
          Stok = komponen terkecil
        </p>
      </div>
      <table className="w-full text-xs">
        <thead>
          <tr className="text-left text-[10px] uppercase tracking-widest2 text-smoke">
            <th className="px-4 py-2.5 font-normal">Komponen</th>
            <th className="px-2 py-2.5 font-normal">Qty</th>
            <th className="px-2 py-2.5 text-right font-normal">Stok</th>
            <th className="px-4 py-2.5 text-right font-normal">Kapasitas</th>
          </tr>
        </thead>
        <tbody>
          {capacities.map((c) => {
            const isBottleneck = c.capacity === bottleneck;
            return (
              <tr key={c.materialCode} className="border-t border-line">
                <td className="px-4 py-2.5">
                  <span className="block text-ink">{c.name}</span>
                  <span className="font-mono text-[10px] text-smoke">
                    {c.materialCode}
                  </span>
                </td>
                <td className="px-2 py-2 text-smoke">{c.multiplierQty}×</td>
                <td className="px-2 py-2 text-right">{formatNumber(c.componentStock)}</td>
                <td
                  className={`px-4 py-2 text-right ${
                    isBottleneck ? "font-semibold text-ink" : "text-smoke"
                  }`}
                >
                  {formatNumber(c.capacity)}
                  {isBottleneck ? (
                    <span className="ml-2 rounded-[4px] bg-bone px-1.5 py-0.5 text-[9px] font-normal uppercase tracking-widest2 text-smoke">
                      pembatas
                    </span>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="border-t border-line px-4 py-3 text-[11px] leading-relaxed text-muted">
        Kapasitas adalah jumlah paket yang bisa dirakit dari tiap komponen; angka terkecil
        dipakai sebagai stok paket.
      </p>
    </div>
  );
}