import Link from "next/link";
import { featuredProducts, catalogStats, getProductDetail } from "@/lib/core";
import { getCatalogMeta, getCollections, flagshipSku } from "@/lib/catalog";
import { ProductGrid } from "@/components/ProductCard";
import { BottleArt, accentOf } from "@/components/ProductImage";
import { Marquee } from "@/components/Chrome";
import { formatIdr, formatNumber } from "@/lib/format";

export const dynamic = "force-dynamic";

const COLLECTION_HUES: Record<string, number> = {
  bundling: 26,
  piece: 200,
  satuan: 292,
};

export default function HomePage() {
  const featured = featuredProducts(8);
  const stats = catalogStats();

  // Semua teks hero & kategori diturunkan dari master data ERP — tidak ada
  // nama produk / kategori yang dipaku di kode.
  const meta = getCatalogMeta();
  const collections = getCollections();
  const heroSku = flagshipSku();
  const hero = heroSku ? getProductDetail(heroSku) : null;
  const [heroHue, heroSat] = hero ? accentOf(hero.imageKey) : [26, 62];

  const marquee = [
    "Koleksi Terbaru",
    ...collections.slice(0, 3).map((c) => `${c.title} · ${formatNumber(c.total)} SKU`),
    "Stok Diperbarui Otomatis",
    "Bundling Hemat",
  ];

  return (
    <div>
      {/* HERO */}
      <section className="relative left-1/2 w-screen -translate-x-1/2 overflow-hidden bg-[linear-gradient(87deg,#FBF1F1_3.59%,#F4F1FA_95.02%)]">
        <div className="mx-auto grid max-w-[1400px] items-center gap-2 px-4 pb-10 pt-12 md:px-8 md:pb-0 md:pt-16 lg:min-h-[560px] lg:grid-cols-[1.05fr_0.95fr] lg:gap-8 lg:py-0">
          <div className="relative z-10 max-w-[560px]">
            <p className="text-[12px] font-medium uppercase tracking-widest2 text-smoke">
              New Arrivals · {formatNumber(meta.counts.products)} produk
            </p>
            <h1 className="mt-4 text-[40px] font-medium leading-[1.06] tracking-[-0.02em] text-ink md:text-[62px] md:leading-[1.04]">
              Find Your Signature Scent
            </h1>
            <p className="mt-5 max-w-[440px] text-[15px] leading-[1.75] text-smoke">
              Katalog, harga, dan ketersediaan stok diperbarui otomatis dari sistem
              inventori. Setiap paket bundling dihitung dari ketersediaan komponennya, jadi
              jumlah yang tampil selalu bisa dikirim.
            </p>
            {hero ? (
              <p className="mt-6 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="text-[22px] font-semibold text-ink">
                  {formatIdr(hero.priceIdr)}
                </span>
                <span className="text-[13px] uppercase tracking-widest2 text-smoke">
                  {hero.sizeLabel}
                </span>
                <span className="max-w-[300px] truncate text-[13px] text-smoke">
                  {hero.name}
                </span>
              </p>
            ) : null}
            <div className="mt-7 flex flex-wrap items-center gap-3">
              <Link href="/shop" className="btn-primary">
                Shop Now
              </Link>
              {hero ? (
                <Link href={`/product/${encodeURIComponent(hero.sku)}`} className="btn-ghost">
                  Lihat Produk
                </Link>
              ) : null}
            </div>
          </div>

          {/* Komposisi botol — murni dekoratif, warna diturunkan dari SKU unggulan */}
          <div className="relative flex h-[340px] items-center justify-center md:h-[440px] lg:h-[560px]">
            <div
              className="pointer-events-none absolute h-[86%] w-[86%] rounded-full"
              style={{
                background: `radial-gradient(circle at 50% 45%, hsl(${heroHue} ${heroSat}% 82% / 0.55), rgba(255,255,255,0) 70%)`,
              }}
            />
            <BottleArt
              hue={(heroHue + 300) % 360}
              sat={Math.max(30, heroSat - 18)}
              label="OC"
              uid="hero-l"
              className="absolute left-[6%] bottom-[8%] hidden h-[68%] w-auto -rotate-[9deg] opacity-70 blur-[0.4px] md:block"
            />
            <BottleArt
              hue={heroHue}
              sat={heroSat}
              label="OCT"
              uid="hero-c"
              className="relative h-[94%] w-auto drop-shadow-[0_26px_30px_rgba(24,24,24,0.16)]"
            />
            <BottleArt
              hue={(heroHue + 24) % 360}
              sat={Math.max(30, heroSat - 10)}
              label="AR"
              uid="hero-r"
              className="absolute right-[6%] bottom-[10%] hidden h-[72%] w-auto rotate-[8deg] opacity-80 md:block"
            />
          </div>
        </div>
      </section>

      {/* FEATURE STRIP */}
      <section className="relative left-1/2 w-screen -translate-x-1/2 border-b border-line">
        <div className="mx-auto grid max-w-[1400px] gap-6 px-4 py-8 sm:grid-cols-3 md:px-8 md:py-10">
          {[
            {
              title: "Pengiriman Terlacak",
              body: "Nomor resi terbit saat paket diserahkan ke kurir.",
              icon: (
                <>
                  <path d="M3 7h11v9H3zM14 10h4l3 3v3h-7z" />
                  <circle cx="7" cy="18" r="2" />
                  <circle cx="18" cy="18" r="2" />
                </>
              ),
            },
            {
              title: "Stok Akurat",
              body: "Ketersediaan mengikuti sisa komponen nyata, bukan kuota manual.",
              icon: (
                <>
                  <path d="M12 3 4 7v10l8 4 8-4V7l-8-4Z" />
                  <path d="m4 7 8 4 8-4M12 11v10" />
                </>
              ),
            },
            {
              title: "Pembayaran Aman",
              body: "Pesanan diverifikasi otomatis sebelum masuk antrean gudang.",
              icon: (
                <>
                  <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z" />
                  <path d="m9 12 2 2 4-4" />
                </>
              ),
            },
          ].map((f) => (
            <div key={f.title} className="flex items-start gap-4">
              <svg
                width="28"
                height="28"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth={1.6}
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                className="mt-0.5 h-7 w-7 shrink-0 text-ink"
              >
                {f.icon}
              </svg>
              <div>
                <p className="text-[15px] font-semibold text-ink">{f.title}</p>
                <p className="mt-1 text-[14px] leading-relaxed text-smoke">{f.body}</p>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* EXPLORE COLLECTIONS */}
      <section className="mt-16 md:mt-24">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h2 className="h-page">Explore Collections</h2>
            <p className="mt-2 max-w-[520px] text-[15px] leading-relaxed text-smoke">
              Pilih kategori sesuai kebutuhan. Jumlah SKU dihitung langsung dari master data
              ERP.
            </p>
          </div>
          <Link href="/collections" className="nav-link underline underline-offset-8">
            View all collections
          </Link>
        </div>

        <div className="mt-8 grid gap-4 sm:grid-cols-3">
          {collections.slice(0, 3).map((c) => {
            const hue = COLLECTION_HUES[String(c.slug)] ?? 26;
            return (
              <Link
                key={c.slug}
                href={`/collections/${c.slug}`}
                className="group relative flex aspect-[4/5] items-center justify-center overflow-hidden rounded-[4px] sm:aspect-[3/4]"
                style={{
                  background: `linear-gradient(160deg, hsl(${hue} 34% 90%) 0%, hsl(${hue} 26% 78%) 100%)`,
                }}
              >
                <BottleArt
                  hue={hue}
                  sat={52}
                  label={c.title.slice(0, 2).toUpperCase()}
                  uid={`coll-${c.slug}`}
                  className="absolute -right-6 bottom-[-6%] h-[76%] w-auto opacity-40 transition-transform duration-700 group-hover:scale-[1.04]"
                />
                <div className="relative z-10 flex flex-col items-center px-6 text-center">
                  <span className="text-[24px] font-medium uppercase leading-[1.2] tracking-widest2 text-ink md:text-[28px]">
                    {c.title}
                  </span>
                  <span className="mt-2 text-[12px] uppercase tracking-widest2 text-smoke">
                    {formatNumber(c.total)} SKU
                  </span>
                  <span className="mt-5 inline-block border-b border-ink pb-1 text-[12px] font-semibold uppercase tracking-widest2 text-ink">
                    Lihat Koleksi
                  </span>
                </div>
              </Link>
            );
          })}
        </div>
      </section>

      {/* BEST SELLERS */}
      <section className="mt-16 md:mt-24">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="eyebrow">Pilihan katalog</p>
            <h2 className="mt-2 h-page">Best Sellers</h2>
            <p className="mt-2 text-[15px] text-smoke">
              {formatNumber(stats.totalSkus)} SKU · {formatNumber(stats.singles)} satuan ·{" "}
              {formatNumber(stats.bundles)} paket
            </p>
          </div>
          <Link href="/shop" className="nav-link underline underline-offset-8">
            View all products
          </Link>
        </div>

        <div className="mt-8">
          <ProductGrid products={featured} />
        </div>
      </section>

      {/* BUNDLE PROMO BANNER */}
      <section className="relative left-1/2 mt-16 w-screen -translate-x-1/2 overflow-hidden bg-bone md:mt-24">
        <div className="mx-auto grid max-w-[1400px] items-center gap-8 px-4 py-14 md:px-8 md:py-20 lg:grid-cols-[1fr_0.8fr]">
          <div className="max-w-[560px]">
            <p className="eyebrow">Bundling Hemat</p>
            <h2 className="mt-3 text-[32px] font-medium leading-[1.15] tracking-[-0.01em] text-ink md:text-[44px] md:leading-[52px]">
              Paket bundling dihitung dari ketersediaan komponennya
            </h2>
            <p className="mt-4 text-[15px] leading-[1.75] text-smoke">
              Tidak ada pesanan yang dibatalkan karena stok kosong. Begitu salah satu komponen
              habis, paket otomatis tidak bisa dipesan.
            </p>
            <div className="mt-7">
              <Link href="/promo" className="btn-primary">
                Lihat Promo
              </Link>
            </div>
          </div>
          <div className="relative flex h-[260px] items-end justify-center md:h-[330px]">
            <BottleArt
              hue={8}
              sat={60}
              label="BD"
              uid="ban-1"
              className="relative z-10 h-[86%] w-auto -rotate-[6deg] drop-shadow-[0_18px_22px_rgba(24,24,24,0.12)]"
            />
            <BottleArt
              hue={26}
              sat={62}
              label="SL"
              uid="ban-2"
              className="relative z-20 -ml-10 h-[96%] w-auto drop-shadow-[0_18px_22px_rgba(24,24,24,0.14)]"
            />
            <BottleArt
              hue={200}
              sat={45}
              label="MS"
              uid="ban-3"
              className="relative z-10 -ml-8 h-[82%] w-auto rotate-[7deg] opacity-90"
            />
          </div>
        </div>
      </section>

      {/* MARQUEE */}
      <section className="relative left-1/2 mt-16 w-screen -translate-x-1/2 md:mt-24">
        <Marquee items={marquee} />
      </section>

      {/* VALUE PROPS */}
      <section className="mt-16 grid gap-10 md:mt-24 md:grid-cols-3">
        {[
          {
            no: "01",
            title: "Stok akurat",
            body: "Angka ketersediaan mengikuti sisa komponen nyata, bukan kuota manual — tidak ada pesanan yang batal karena oversold.",
          },
          {
            no: "02",
            title: "Status transparan",
            body: "Sepuluh tahap status pesanan diperbarui otomatis dari gudang sampai diterima.",
          },
          {
            no: "03",
            title: "Pengiriman terlacak",
            body: "Nomor resi terbit begitu paket diserahkan ke kurir dan bisa dilacak kapan saja.",
          },
        ].map((item) => (
          <div key={item.no} className="border-t border-line pt-5">
            <p className="text-[12px] font-medium tracking-widest2 text-muted">{item.no}</p>
            <p className="mt-3 text-[20px] font-medium text-ink">{item.title}</p>
            <p className="mt-2 text-[14px] leading-[1.75] text-smoke">{item.body}</p>
          </div>
        ))}
      </section>
    </div>
  );
}
