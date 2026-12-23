import Link from "next/link";
import type { ProductCard as ProductCardType } from "@/lib/types";
import { formatIdr } from "@/lib/format";
import { ProductImage } from "./ProductImage";
import { StockBadge } from "./StockBadge";

export function ProductCard({ product }: { product: ProductCardType }) {
  return (
    <Link href={`/product/${encodeURIComponent(product.sku)}`} className="group block">
      <div className="relative overflow-hidden rounded-[4px]">
        <ProductImage
          imageKey={product.imageKey}
          name={product.name}
          isBundle={product.isBundle}
          className="aspect-[4/5] w-full transition-transform duration-500 group-hover:scale-[1.03]"
        />
        {product.compareAtIdr ? (
          <span className="absolute right-3 top-3 rounded-[4px] bg-alert px-2 py-1 text-[10px] font-semibold uppercase leading-none tracking-widest2 text-white">
            Sale
          </span>
        ) : null}
        <span className="pointer-events-none absolute inset-x-0 bottom-0 hidden translate-y-3 justify-center bg-gradient-to-t from-ink/25 to-transparent pb-4 pt-10 opacity-0 transition-all duration-300 group-hover:translate-y-0 group-hover:opacity-100 md:flex">
          <span className="rounded-[4px] bg-white px-5 py-3 text-[12px] font-semibold uppercase leading-none tracking-widest2 text-ink">
            Lihat Detail
          </span>
        </span>
      </div>

      <div className="mt-3 space-y-1">
        <p className="text-[11px] uppercase tracking-widest2 text-muted">
          {String(product.collection).replace(/-/g, " ")} · {product.sizeLabel}
        </p>
        <h3 className="line-clamp-2 text-[15px] font-medium leading-[1.4] text-ink transition-colors group-hover:text-smoke">
          {product.name}
        </h3>
        <div className="flex items-baseline gap-2 pt-0.5">
          <span className="text-[15px] font-semibold text-ink">{formatIdr(product.priceIdr)}</span>
          {product.compareAtIdr ? (
            <span className="text-[13px] text-muted line-through">
              {formatIdr(product.compareAtIdr)}
            </span>
          ) : null}
        </div>
        <div className="pt-1">
          <StockBadge
            value={product.stockDisplay}
            label={product.stockLabel}
            error={product.stockError}
            aware={product.stockAware}
          />
        </div>
      </div>
    </Link>
  );
}

export function ProductGrid({ products }: { products: ProductCardType[] }) {
  return (
    <div className="grid grid-cols-2 gap-x-4 gap-y-10 md:grid-cols-3 md:gap-x-6 lg:grid-cols-4">
      {products.map((p) => (
        <ProductCard key={p.sku} product={p} />
      ))}
    </div>
  );
}
