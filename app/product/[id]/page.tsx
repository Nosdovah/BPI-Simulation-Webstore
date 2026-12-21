import Link from "next/link";
import { notFound } from "next/navigation";
import { getProductDetail } from "@/lib/core";
import { formatIdr, formatNumber } from "@/lib/format";
import { ProductImage } from "@/components/ProductImage";
import { StockBadge } from "@/components/StockBadge";
import { AddToCart } from "@/components/AddToCart";
import { BundleComposition } from "@/components/BundleComposition";

function Section({
  title,
  defaultOpen = false,
  children,
}: {
  title: string;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  return (
    <details className="group border-b border-line py-4" open={defaultOpen}>
      <summary className="flex cursor-pointer list-none items-center justify-between text-[14px] font-semibold uppercase tracking-widest2 text-ink [&::-webkit-details-marker]:hidden">
        {title}
        <span className="text-[18px] font-normal leading-none text-smoke">
          <span className="group-open:hidden">+</span>
          <span className="hidden group-open:inline">−</span>
        </span>
      </summary>
      <div className="pt-3">{children}</div>
    </details>
  );
}

export default function ProductPage({ params }: { params: { id: string } }) {
  const product = getProductDetail(decodeURIComponent(params.id));
  if (!product) notFound();

  const soldOut = product.stockError !== null || (product.stockDisplay ?? 0) <= 0;
  const discount =
    product.compareAtIdr && product.compareAtIdr > product.priceIdr
      ? Math.round((1 - product.priceIdr / product.compareAtIdr) * 100)
      : null;

  return (
    <div className="py-6 md:py-8">
      <nav className="text-[12px] uppercase tracking-widest2 text-smoke" aria-label="Breadcrumb">
        <Link href="/" className="transition-colors hover:text-ink">
          Home
        </Link>
        <span className="px-2 text-muted">/</span>
        <Link href="/shop" className="transition-colors hover:text-ink">
          Shop
        </Link>
        <span className="px-2 text-muted">/</span>
        <Link
          href={`/collections/${product.collection}`}
          className="transition-colors hover:text-ink"
        >
          {String(product.collection).replace(/-/g, " ")}
        </Link>
        <span className="px-2 text-muted">/</span>
        <span className="line-clamp-1 max-w-[320px] align-bottom text-ink">{product.name}</span>
      </nav>

      <div className="mt-6 grid gap-10 lg:grid-cols-[1.05fr_0.95fr] lg:gap-14">
        {/* GALERI */}
        <div>
          <div className="relative">
            <ProductImage
              imageKey={product.imageKey}
              name={product.name}
              isBundle={product.isBundle}
              size="lg"
              className="aspect-[4/5] w-full rounded-[4px]"
            />
            {discount ? (
              <span className="absolute left-4 top-4 rounded-[4px] bg-alert px-2.5 py-1.5 text-[11px] font-semibold uppercase leading-none tracking-widest2 text-white">
                -{discount}%
              </span>
            ) : null}
          </div>
          <div className="mt-4 grid grid-cols-4 gap-3">
            {[0, 1, 2, 3].map((i) => (
              <ProductImage
                key={i}
                imageKey={`${product.imageKey}-${i}`}
                name={product.name}
                className={`aspect-square w-full rounded-[4px] ${
                  i === 0 ? "ring-1 ring-ink" : "opacity-80 transition-opacity hover:opacity-100"
                }`}
                size="sm"
              />
            ))}
          </div>
        </div>

        {/* DETAIL */}
        <div>
          <p className="text-[12px] uppercase tracking-widest2 text-smoke">
            {String(product.collection).replace(/-/g, " ")} · {product.sizeLabel}
          </p>
          <h1 className="mt-3 text-[26px] font-medium leading-[1.3] tracking-[-0.01em] text-ink md:text-[30px]">
            {product.name}
          </h1>

          <div className="mt-4 flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="text-[26px] font-semibold text-ink">
              {formatIdr(product.priceIdr)}
            </span>
            {product.compareAtIdr ? (
              <span className="text-[15px] text-muted line-through">
                {formatIdr(product.compareAtIdr)}
              </span>
            ) : null}
            {product.isBundle ? (
              <span className="rounded-[4px] bg-bone px-2 py-1 text-[11px] font-semibold uppercase leading-none tracking-widest2 text-smoke">
                Paket bundling
              </span>
            ) : null}
          </div>

          <div className="mt-4">
            <StockBadge
              value={product.stockDisplay}
              label={product.stockLabel}
              error={product.stockError}
              aware={product.stockAware}
            />
          </div>

          <div className="mt-6 border-t border-line pt-6">
            <AddToCart
              sku={product.sku}
              disabled={soldOut}
              disabledReason={product.stockError ? "Komposisi tidak tersedia" : "Habis"}
              maxQty={product.stockDisplay}
            />
          </div>

          {product.isBundle ? (
            <div className="mt-6">
              <BundleComposition components={product.bundleComponents} />
            </div>
          ) : null}

          <div className="mt-6">
            <Section title="Deskripsi" defaultOpen>
              <p className="text-[14px] leading-[1.75] text-smoke">{product.description}</p>
            </Section>

            <Section title="Atribut produk">
              <dl className="grid grid-cols-3 gap-4 text-[13px]">
                <div>
                  <dt className="text-muted">Brand</dt>
                  <dd className="mt-1 text-ink">{product.notes.top.join(", ")}</dd>
                </div>
                <div>
                  <dt className="text-muted">Kategori</dt>
                  <dd className="mt-1 text-ink">{product.notes.heart.join(", ")}</dd>
                </div>
                <div>
                  <dt className="text-muted">Garansi</dt>
                  <dd className="mt-1 text-ink">{product.notes.base.join(", ")}</dd>
                </div>
              </dl>
            </Section>

            <Section title="Ketersediaan">
              <p className="text-[14px] leading-[1.75] text-smoke">
                {product.isBundle
                  ? "Stok paket dihitung dari komponen yang paling terbatas dan ikut turun setiap komponen terjual, sehingga jumlah yang bisa dipesan selalu sesuai sisa bahan."
                  : "Stok satuan mengikuti sisa persediaan yang tercatat di sistem inventori dan diperbarui setiap ada penjualan."}
              </p>
            </Section>

            {product.stockPerWarehouse.length > 0 ? (
              <Section title="Stok per gudang">
                <table className="w-full text-[13px]">
                  <tbody>
                    {product.stockPerWarehouse.map((w) => (
                      <tr key={w.warehouseId} className="border-b border-line last:border-0">
                        <td className="py-2.5 text-smoke">{w.warehouseName}</td>
                        <td className="py-2.5 text-right text-ink">{formatNumber(w.available)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className="mt-3 text-[12px] leading-relaxed text-muted">
                  Angka per gudang adalah jumlah tersedia setelah dikurangi pesanan yang
                  sedang diproses.
                </p>
              </Section>
            ) : null}
          </div>

          <ul className="mt-6 grid gap-3 border-t border-line pt-6 text-[13px] text-smoke sm:grid-cols-3">
            <li className="flex items-center gap-2">
              <span className="inline-block h-1.5 w-1.5 rounded-full bg-ink" />
              Pengiriman terlacak
            </li>
            <li className="flex items-center gap-2">
              <span className="inline-block h-1.5 w-1.5 rounded-full bg-ink" />
              Stok akurat per komponen
            </li>
            <li className="flex items-center gap-2">
              <span className="inline-block h-1.5 w-1.5 rounded-full bg-ink" />
              Pembayaran aman
            </li>
          </ul>
        </div>
      </div>
    </div>
  );
}
