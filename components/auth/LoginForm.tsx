"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

/**
 * Form masuk. Setelah sukses, diarahkan ke `next` (kalau ada — mis. kembali ke
 * /checkout setelah keranjang tamu digabung), selain itu sesuai role
 * (admin → /admin, customer → /akun).
 */

export function LoginForm({ next }: { next?: string }) {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      const data = (await res.json()) as {
        ok: boolean;
        message?: string;
        redirectTo?: string;
        cart?: { mergedItems?: number };
      };
      if (!res.ok || !data.ok) {
        setError(data.message ?? "Gagal masuk.");
        return;
      }
      // `next` menang atas redirect bawaan role: pengguna yang datang dari
      // gerbang checkout harus kembali ke checkout, bukan ke /akun.
      const target =
        next && next.startsWith("/") && !next.startsWith("//")
          ? next
          : data.redirectTo ?? "/akun";
      router.push(target);
      router.refresh();
    } catch {
      setError("Tidak dapat menghubungi server.");
    } finally {
      setBusy(false);
    }
  }

  const inputCls =
    "w-full border border-ink/20 bg-white px-3 py-2 text-sm outline-none focus:border-ink";
  const labelCls = "mb-1 block text-[11px] uppercase tracking-widest2 text-smoke";

  return (
    <div className="mx-auto max-w-md">
      <form onSubmit={submit} className="space-y-4">
        <div>
          <label className={labelCls}>Email</label>
          <input
            className={inputCls}
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="email"
            placeholder="nama@domain.com"
          />
        </div>
        <div>
          <label className={labelCls}>Password</label>
          <input
            className={inputCls}
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
          />
        </div>

        {error && (
          <div className="border border-alert/30 bg-alert/5 px-4 py-3 text-[12px] text-alert">
            {error}
          </div>
        )}

        <button
          type="submit"
          disabled={busy}
          className="w-full bg-ink px-4 py-3 text-[12px] uppercase tracking-widest2 text-white transition hover:bg-charcoal disabled:opacity-50"
        >
          {busy ? "Memproses…" : "Masuk"}
        </button>
      </form>

      <p className="mt-6 text-center text-[12px] text-smoke">
        Belum punya akun?{" "}
        <Link href="/register" className="text-ink underline underline-offset-4">
          Daftar
        </Link>
      </p>

    </div>
  );
}
