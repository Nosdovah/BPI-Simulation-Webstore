#!/usr/bin/env node
/**
 * Uji UI admin ERP lokal: login lewat form, buka detail order, coba 5 lompatan
 * status yang tidak sah. Mengembalikan JSON hasil; tidak menyentuh produksi.
 *
 * Usage: node scripts/local-mvp-ui.mjs <baseUrl> <referenceNo> <comma-separated targets>
 */
import { chromium } from "playwright";

const [baseUrl, ref, targetsArg] = process.argv.slice(2);
const targets = (targetsArg || "packed,completed,sent,picking,ready_to_pickup").split(",");

if (!baseUrl || !ref) {
  console.error("usage: local-mvp-ui.mjs <baseUrl> <referenceNo> <targets>");
  process.exit(2);
}

const browser = await chromium.launch({ headless: true });
const erpPassword = process.env.OSR_ERP_ADMIN_PASSWORD || "";
if (!erpPassword) {
  console.error("OSR_ERP_ADMIN_PASSWORD wajib diisi");
  process.exit(2);
}
const page = await browser.newPage();
const out = { ok: false, ref, attempts: [], error: null };
try {
  await page.goto(baseUrl, { waitUntil: "networkidle", timeout: 30000 });
  await page.fill("#loginUser", "admin");
  await page.fill("#loginPass", erpPassword);
  await Promise.all([
    page.waitForResponse((r) => r.url().includes("/api/auth/login")),
    page.click("#loginCard button"),
  ]);
  await page.waitForTimeout(300);
  await page.goto(`${baseUrl}/#/outbound/sales`, { waitUntil: "networkidle", timeout: 30000 });
  await page.waitForSelector("table#orderTable tbody tr", { timeout: 15000 });
  const row = page.locator("table#orderTable tbody tr", { hasText: ref }).first();
  await row.waitFor({ state: "visible", timeout: 15000 });
  await row.locator("span.link", { hasText: "Detail" }).click();
  await page.waitForSelector("#statusSelect", { timeout: 10000 });
  for (const target of targets) {
    await page.selectOption("#statusSelect", target);
    const [resp] = await Promise.all([
      page.waitForResponse((r) => r.url().includes("/status"), { timeout: 10000 }),
      page.click("#statusApply"),
    ]);
    await page.waitForTimeout(120);
    const body = await resp.json().catch(() => null);
    const errText = await page.locator("#statusErr").textContent().catch(() => "");
    out.attempts.push({
      target,
      http: resp.status(),
      error_code: body?.data?.code ?? null,
      error: errText?.trim() || body?.msg?.id || null,
    });
  }
  out.ok = out.attempts.length === targets.length;
} catch (err) {
  out.error = err instanceof Error ? err.message : String(err);
} finally {
  await browser.close();
}
console.log(JSON.stringify(out));
process.exit(out.ok ? 0 : 1);
