# Panduan QA Run 3 — retry checkout saat `503 CATALOG_NOT_READY`

Di Vercel, katalog live dimuat per instance. Request pertama setelah cold
start dapat menerima:

```http
HTTP/1.1 503 Service Unavailable
Retry-After: 2
Content-Type: application/json

{"error":"CATALOG_NOT_READY","message":"Katalog stok live belum selesai dimuat. Coba lagi sebentar lagi.","retry_after_seconds":2}
```

`503 CATALOG_NOT_READY` **bukan** kegagalan fungsional TC-BOM-10 dan bukan
bukti oversell. Klien uji wajib mengulang request yang sama setelah jeda
`Retry-After` (maksimal 3 percobaan). Jangan memanaskan satu instance lalu
menganggap semua instance Vercel sudah hangat.

## Pola retry yang dipakai skrip uji

```js
async function postWithRetry(url, init, maxAttempts = 3) {
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    const res = await fetch(url, init);
    if (res.status !== 503) return res;
    const body = await res.clone().json().catch(() => ({}));
    if (body?.error !== "CATALOG_NOT_READY" || attempt === maxAttempts) return res;
    const retryAfter = Number(res.headers.get("retry-after") ?? body.retry_after_seconds ?? 2);
    await new Promise((r) => setTimeout(r, Math.max(1, retryAfter) * 1000));
  }
}
```

## Kriteria lulus TC-BOM-10

- Semua respons akhir (setelah retry) hanya `200` (tepat satu sukses per
  kapasitas) atau `409 STOCK_CONFLICT` / `409 STOCK_CHANGED`.
- `503 CATALOG_NOT_READY` yang tersisa setelah 3 percobaan dicatat sebagai
  `BLOCKED/retry-exhausted`, bukan `PASS` atau `FAIL` oversell.
- Tidak ada stok negatif dan tidak ada order ganda untuk `idempotency_key`
  yang sama.
