import Link from "next/link";

export function Marquee({ items }: { items: string[] }) {
  const row = [...items, ...items];
  return (
    <div className="overflow-hidden border-y border-line py-4">
      <div className="marquee-track">
        {[0, 1].map((dup) => (
          <div key={dup} className="flex shrink-0 items-center">
            {row.map((text, i) => (
              <span
                key={`${dup}-${i}`}
                className="flex items-center whitespace-nowrap pl-6 text-[26px] font-semibold uppercase leading-[1.15] tracking-[-0.01em] text-ink md:pl-8 md:text-[40px]"
              >
                {text}
                <span className="ml-6 inline-block h-[7px] w-[7px] rounded-full bg-ink md:ml-8 md:h-[10px] md:w-[10px]" />
              </span>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

const INFO_LINKS = [
  { href: "/shop", label: "Shop" },
  { href: "/lacak-pesanan", label: "Lacak Pesanan" },
  { href: "/collections", label: "Collections" },
  { href: "/promo", label: "Promo" },
  { href: "/blog", label: "Blog" },
];

const SERVICE_LINKS = [
  { href: "/cart", label: "Keranjang" },
  { href: "/wishlist", label: "Wishlist" },
  { href: "/akun", label: "Akun Saya" },
  { href: "/login", label: "Masuk" },
];

function FooterIcon({ children }: { children: React.ReactNode }) {
  return (
    <svg
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="h-5 w-5 shrink-0"
    >
      {children}
    </svg>
  );
}

export function Footer() {
  return (
    <footer className="mt-20 bg-ink text-white">
      <div className="mx-auto grid max-w-[1400px] gap-10 px-4 py-14 md:px-6 lg:grid-cols-12 lg:py-20">
        <div className="lg:col-span-8">
          <Link href="/" aria-label="Octarine — beranda" className="inline-flex">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/brand/octarine-wordmark-white.png"
              alt="Octarine"
              width={150}
              height={29}
              className="h-auto w-[150px]"
            />
          </Link>

          <ul className="mt-4 space-y-2 text-[15px] text-[#a0a0a0]">
            <li className="flex items-center gap-3">
              <FooterIcon>
                <rect x="3" y="5" width="18" height="14" rx="2" />
                <path d="m3 7 9 6 9-6" />
              </FooterIcon>
              <a
                href="mailto:customercare@octarine.co.id"
                className="transition-colors hover:text-white"
              >
                customercare@octarine.co.id
              </a>
            </li>
            <li className="flex items-center gap-3">
              <FooterIcon>
                <path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 21l2.3-5.6A8.4 8.4 0 1 1 21 11.5Z" />
              </FooterIcon>
              <a
                href="https://wa.me/6285123300738"
                target="_blank"
                rel="noopener noreferrer"
                className="transition-colors hover:text-white"
              >
                +62 851-2330-0738
              </a>
            </li>
          </ul>

          <div className="mt-4 flex items-center gap-3">
            <a
              href="https://www.instagram.com/octarine.official"
              target="_blank"
              rel="noreferrer"
              aria-label="Instagram Octarine"
              className="inline-flex h-11 w-11 items-center justify-center rounded-full border border-white/20 text-white transition-colors hover:border-white hover:bg-white hover:text-ink"
            >
              <FooterIcon>
                <rect x="3" y="3" width="18" height="18" rx="5" />
                <circle cx="12" cy="12" r="4" />
                <circle cx="17.2" cy="6.8" r="0.8" fill="currentColor" />
              </FooterIcon>
            </a>
            <a
              href="https://www.tiktok.com/@octarine.official"
              target="_blank"
              rel="noreferrer"
              aria-label="TikTok Octarine"
              className="inline-flex h-11 w-11 items-center justify-center rounded-full border border-white/20 text-white transition-colors hover:border-white hover:bg-white hover:text-ink"
            >
              <FooterIcon>
                <path d="M14 4v10.2a3.4 3.4 0 1 1-3-3.4" />
                <path d="M14 4c.4 2.4 2 4 4.4 4.3" />
              </FooterIcon>
            </a>
          </div>

          <Link
            href="/register"
            className="mt-5 inline-flex items-center justify-center rounded-[4px] border border-white bg-white px-5 py-3 text-[13px] font-semibold uppercase leading-[22px] tracking-widest2 text-ink transition-colors hover:border-white hover:bg-ink hover:text-white"
          >
            Subscribe to Newsletter
          </Link>
        </div>

        <div className="lg:col-span-4">
          <div className="flex gap-10 md:gap-16">
            <div>
              <p className="mb-3 text-[16px] font-semibold text-white">Information</p>
              <ul className="space-y-2 text-[15px]">
                {INFO_LINKS.map((l) => (
                  <li key={l.href}>
                    <Link href={l.href} className="text-[#a0a0a0] transition-colors hover:text-white">
                      {l.label}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <p className="mb-3 text-[16px] font-semibold text-white">Customer Services</p>
              <ul className="space-y-2 text-[15px]">
                {SERVICE_LINKS.map((l) => (
                  <li key={l.href}>
                    <Link href={l.href} className="text-[#a0a0a0] transition-colors hover:text-white">
                      {l.label}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      </div>

      <div className="border-t border-white/10">
        <div className="mx-auto flex max-w-[1400px] flex-wrap items-center justify-between gap-2 px-4 py-[14px] text-[14px] text-[#a0a0a0] md:px-6">
          <p>© 2026 PT. Octarine Creativescent Indonesia</p>
          <p>BPI Simulation Webstore</p>
        </div>
      </div>
    </footer>
  );
}
