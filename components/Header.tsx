"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCart } from "./CartProvider";

const NAV = [
  { href: "/shop", label: "Shop" },
  { href: "/collections", label: "Collections" },
  { href: "/promo", label: "Promo" },
  { href: "/blog", label: "Blog" },
];

export type HeaderAccount = { name: string; href: string; label: string } | null;

function Icon({ children }: { children: React.ReactNode }) {
  return (
    <svg
      width="24"
      height="24"
      viewBox="0 0 24 24"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className="h-6 w-6"
    >
      {children}
    </svg>
  );
}

const stroke = {
  stroke: "currentColor",
  strokeWidth: 2,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
};

const ICON_USER = (
  <Icon>
    <path
      d="M20 21V19C20 17.9391 19.5786 16.9217 18.8284 16.1716C18.0783 15.4214 17.0609 15 16 15H8C6.93913 15 5.92172 15.4214 5.17157 16.1716C4.42143 16.9217 4 17.9391 4 19V21"
      {...stroke}
    />
    <path
      d="M12 11C14.2091 11 16 9.20914 16 7C16 4.79086 14.2091 3 12 3C9.79086 3 8 4.79086 8 7C8 9.20914 9.79086 11 12 11Z"
      {...stroke}
    />
  </Icon>
);

const ICON_HEART = (
  <Icon>
    <path
      d="M20.8401 4.60987C20.3294 4.09888 19.7229 3.69352 19.0555 3.41696C18.388 3.14039 17.6726 2.99805 16.9501 2.99805C16.2276 2.99805 15.5122 3.14039 14.8448 3.41696C14.1773 3.69352 13.5709 4.09888 13.0601 4.60987L12.0001 5.66987L10.9401 4.60987C9.90843 3.57818 8.50915 2.99858 7.05012 2.99858C5.59109 2.99858 4.19181 3.57818 3.16012 4.60987C2.12843 5.64156 1.54883 7.04084 1.54883 8.49987C1.54883 9.95891 2.12843 11.3582 3.16012 12.3899L4.22012 13.4499L12.0001 21.2299L19.7801 13.4499L20.8401 12.3899C21.3511 11.8791 21.7565 11.2727 22.033 10.6052C22.3096 9.93777 22.4519 9.22236 22.4519 8.49987C22.4519 7.77738 22.3096 7.06198 22.033 6.39452C21.7565 5.72706 21.3511 5.12063 20.8401 4.60987Z"
      {...stroke}
    />
  </Icon>
);

const ICON_BAG = (
  <Icon>
    <path
      d="M16.5078 10.8734V6.36686C16.5078 5.17166 16.033 4.02541 15.1879 3.18028C14.3428 2.33514 13.1965 1.86035 12.0013 1.86035C10.8061 1.86035 9.65985 2.33514 8.81472 3.18028C7.96958 4.02541 7.49479 5.17166 7.49479 6.36686V10.8734M4.11491 8.62012H19.8877L21.0143 22.1396H2.98828L4.11491 8.62012Z"
      {...stroke}
    />
  </Icon>
);

const ICON_TRUCK = (
  <Icon>
    <path d="M3 7h11v9H3zM14 10h4l3 3v3h-7z" {...stroke} />
    <circle cx="7" cy="18" r="2" {...stroke} />
    <circle cx="18" cy="18" r="2" {...stroke} />
  </Icon>
);

const iconClass =
  "nav-icon-item relative inline-flex h-6 w-6 items-center justify-center text-ink transition-colors hover:text-smoke";

export function Header({ account = null }: { account?: HeaderAccount }) {
  const { count } = useCart();
  const pathname = usePathname();

  return (
    <header className="sticky top-0 z-[100] bg-white shadow-[0_1px_3px_rgba(0,0,0,0.1)]">
      <div className="mx-auto flex h-[57px] max-w-[1400px] items-center gap-4 px-4 md:px-6">
        <Link href="/" aria-label="Octarine — beranda" className="flex shrink-0 items-center">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/brand/octarine-logo.svg"
            alt="Octarine"
            width={140}
            height={32}
            className="h-[32px] w-[140px]"
          />
        </Link>

        <nav className="hidden flex-1 items-center justify-center gap-[35px] lg:flex" aria-label="Navigasi utama">
          {NAV.map((item) => {
            const active = pathname === item.href || pathname.startsWith(item.href + "/");
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`relative py-1 text-[16px] font-semibold uppercase leading-[26px] text-ink transition-colors hover:text-smoke after:absolute after:bottom-0 after:left-1/2 after:h-[2px] after:w-0 after:-translate-x-1/2 after:bg-ink after:transition-all after:duration-200 hover:after:w-full ${
                  active ? "after:w-full" : ""
                }`}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>

        <ul className="ml-auto flex items-center gap-[18px] md:gap-[25px] lg:ml-0">
          <li className="hidden sm:block">
            <Link href="/lacak-pesanan" className={iconClass} title="Lacak Pesanan" aria-label="Lacak Pesanan">
              {ICON_TRUCK}
            </Link>
          </li>
          <li className="hidden sm:block">
            <Link href="/wishlist" className={iconClass} title="Wishlist" aria-label="Wishlist">
              {ICON_HEART}
            </Link>
          </li>
          <li>
            <Link
              href={account ? account.href : "/login"}
              className={iconClass}
              title={account ? account.label : "Masuk"}
              aria-label={account ? account.label : "Masuk"}
            >
              {ICON_USER}
            </Link>
          </li>
          <li>
            <Link href="/cart" className={iconClass} title="Keranjang" aria-label="Keranjang">
              {ICON_BAG}
              <span className="absolute -right-[2px] -top-[2px] z-[2] block h-[14px] min-w-[14px] overflow-hidden rounded-full bg-alert px-[3px] text-center text-[10px] font-medium leading-[14px] text-white">
                {count}
              </span>
            </Link>
          </li>
        </ul>
      </div>

      {/* Navigasi mobile */}
      <nav
        className="flex items-center gap-6 overflow-x-auto border-t border-line px-4 py-2 lg:hidden"
        aria-label="Navigasi mobile"
      >
        {[...NAV, { href: "/lacak-pesanan", label: "Lacak Pesanan" }].map((item) => {
          const active = pathname === item.href || pathname.startsWith(item.href + "/");
          return (
            <Link
              key={item.href}
              href={item.href}
              className={`whitespace-nowrap text-[14px] font-semibold uppercase leading-[22px] ${
                active ? "text-ink underline underline-offset-4" : "text-smoke"
              }`}
            >
              {item.label}
            </Link>
          );
        })}
      </nav>
    </header>
  );
}
