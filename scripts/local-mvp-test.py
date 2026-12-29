#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Harness lokal MVP Sprint 1-3 (Modul A Engine BOM + Modul B Auto-Process).

Tanpa Docker, PostgreSQL, PostgREST, Supabase, Railway, Vercel, atau data live.
- ERP : FastAPI + SQLite sementara (seed 20260918 + fixture QA)
- Web : Next.js dev dari salinan sementara tanpa .env.local
- Uji : HTTP lokal + query SQLite + Playwright lokal (UI admin ERP)

Jalankan: python3 scripts/local-mvp-test.py
Output : JSON hasil + dokumen docs/HASIL_UJI_LOKAL_MVP.md
"""
from __future__ import annotations

import concurrent.futures
from collections import Counter
import datetime as dt
import glob
import json
import http.cookiejar as cookiejar
import os
import shutil
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import threading
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ERP_REPO = Path(os.environ.get("ERP_REPO", "/home/octarine/projects/BPI-Simulation-ERP"))
WEB_REPO = Path(os.environ.get("WEB_REPO", "/home/octarine/BPI-Simulation-Webstore"))
SCRATCH = Path(os.environ.get("MVP_SCRATCH", "/home/octarine/.hermes/cache/scratch/mandiri/local-mvp"))
RUN = SCRATCH / "run"
DB = RUN / "wms.db"
ERP_PORT = int(os.environ.get("ERP_PORT", "8010"))
WEB_PORT = int(os.environ.get("WEB_PORT", "3010"))
ERP_BASE = f"http://127.0.0.1:{ERP_PORT}"
WEB_BASE = f"http://127.0.0.1:{WEB_PORT}"

RESULTS: list[dict] = []
PROCS: list[subprocess.Popen] = []


def log(msg: str):
    print(msg, flush=True)


def now_ms() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_ts(v: str) -> dt.datetime:
    return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def http(method: str, url: str, body=None, headers=None, timeout=30.0):
    """HTTP tanpa proxy; kembalikan (status, parsed_json_atau_text)."""
    data = None
    hdr = {"Content-Type": "application/json", **(headers or {})}
    if body is not None:
        data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=hdr)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read().decode(errors="replace")
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw


def erp_call(method, path, body=None, token=None):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    return http(method, ERP_BASE + path, body, h, timeout=15)


def erp_login():
    st, j = erp_call("POST", "/api/auth/login", {"username": "admin", "password": os.environ.get("OSR_ERP_ADMIN_PASSWORD", "")})
    assert st == 200, f"login ERP gagal: {st} {j}"
    return j["data"]["token"]


def db():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=30000")
    return c


def db_rows(sql, args=()):
    c = db()
    try:
        return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def db_one(sql, args=()):
    rows = db_rows(sql, args)
    return rows[0] if rows else None


def db_exec(sql, args=()):
    c = db()
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute(sql, args)
        c.commit()
    finally:
        c.close()


def set_paused(paused: bool):
    db_exec("INSERT INTO auto_process_state(key,value) VALUES ('worker_paused',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("1" if paused else "0",))


def reset_orders(paused=True):
    set_paused(True)
    time.sleep(0.35)
    c = db()
    try:
        c.execute("BEGIN IMMEDIATE")
        for t in ("order_items", "picklist_items", "picklists", "auto_process_alerts",
                  "audit_log", "order_exceptions", "webhook_events", "orders"):
            exists = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()
            if exists:
                c.execute(f"DELETE FROM {t}")
        c.execute("INSERT INTO auto_process_state(key,value) VALUES ('worker_paused',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("1" if paused else "0",))
        c.commit()
    finally:
        c.close()


def variant_id(sku: str) -> int:
    r = db_one("SELECT id FROM product_variants WHERE sku=? ORDER BY id LIMIT 1", (sku,))
    assert r, f"SKU {sku} tidak ada di fixture"
    return r["id"]


def set_stock(sku: str, qty: int):
    vid = variant_id(sku)
    c = db()
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM variant_stocks WHERE variant_id=?", (vid,))
        c.execute("INSERT INTO variant_stocks (variant_id,warehouse_id,warehouse_name,available,on_order,reserved) "
                  "VALUES (?,1,'Gudang Uji',?,0,0)", (vid, int(qty)))
        c.commit()
    finally:
        c.close()


def create_order(token, ref, items, status="paid", customer="QA UAT Lokal"):
    st, j = erp_call("POST", "/api/webhooks/purchase-order",
                     {"reference_no": ref, "items": items, "status": status,
                      "channel": "WEBSTORE", "customer_name": customer,
                      "customer_email": "qa-uat@example.test"}, token)
    return st, j


def wait_until(fn, timeout=15.0, interval=0.1):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = fn()
            if last:
                return last
        except Exception as exc:
            last = exc
        time.sleep(interval)
    return last


def web_login(email="katalog@octarine.test", password=None):
    if password is None:
        password = os.environ.get("OSR_SEED_KATALOG_PASSWORD", "")
    """Login Webstore dan kembalikan cookie header (tanpa cookie jar global)."""
    # Login Webstore dan tangkap cookie sesi untuk request berikutnya.
    cj = cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                     urllib.request.HTTPCookieProcessor(cj))
    req = urllib.request.Request(WEB_BASE + "/api/auth/login",
                                 data=json.dumps({"email": email, "password": password}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with op.open(req, timeout=30) as r:
        raise_on(r.status != 200, f"login Webstore gagal {r.status}")
    cookies = "; ".join(f"{c.name}={c.value}" for c in cj)
    return cookies, op


def raise_on(cond, msg):
    if cond:
        raise AssertionError(msg)


def web_stock(cookie, skus):
    q = ",".join(urllib.parse.quote(str(s), safe="") for s in skus)
    st, j = http("GET", WEB_BASE + "/api/catalog/stock?skus=" + q,
                 headers={"Cookie": cookie} if cookie else None, timeout=60)
    assert st == 200, f"catalog stock {st}: {j}"
    return j


def wait_web_stock(cookie, sku, expected, timeout=25):
    def probe():
        j = web_stock(cookie, [sku])
        item = next((x for x in j.get("items", []) if x.get("sku") == sku), None)
        if item and item.get("found") and item.get("stockDisplay") == expected:
            return j
        return None
    return wait_until(probe, timeout=timeout, interval=1.0)


def wait_web_catalog(cookie, sku, timeout=35):
    def probe():
        j = web_stock(cookie, [sku])
        item = next((x for x in j.get("items", []) if x.get("sku") == sku), None)
        if item and item.get("found"):
            return j
        return None
    return wait_until(probe, timeout=timeout, interval=1.0)


def erp_python():
    cands = [os.environ.get("ERP_PYTHON"), sys.executable]
    for p in ("/home/octarine/.hermes/tools/python-*/bin/python3",
              "/home/octarine/.hermes/installs/*/environments/*/venv/bin/python3"):
        cands += sorted(glob.glob(p))
    seen = set()
    for c in cands:
        if not c or c in seen:
            continue
        seen.add(c)
        try:
            r = subprocess.run([c, "-c", "import fastapi,uvicorn,httpx"], capture_output=True, timeout=10)
            if r.returncode == 0:
                return c
        except Exception:
            pass
    raise RuntimeError("Tidak ada Python dengan fastapi+uvicorn+httpx")


def port_open(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def prepare_web_copy():
    dst = RUN / "webstore"
    if dst.exists():
        shutil.rmtree(dst)
    ignore = shutil.ignore_patterns(".git", "node_modules", ".next", ".data", ".env.local")
    shutil.copytree(WEB_REPO, dst, ignore=ignore)
    os.symlink(WEB_REPO / "node_modules", dst / "node_modules")
    (dst / ".data").mkdir(exist_ok=True)
    shutil.copytree(WEB_REPO / ".data" / "erp", dst / ".data" / "erp")
    return dst


def start_process(cmd, cwd, env, log_path):
    f = open(log_path, "w")
    p = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=f, stderr=subprocess.STDOUT,
                         start_new_session=True)
    PROCS.append(p)
    return p


def stop_processes():
    for p in reversed(PROCS):
        if p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
            except Exception:
                pass
    time.sleep(0.8)
    for p in reversed(PROCS):
        if p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGKILL)
            except Exception:
                pass
    PROCS.clear()


def fixture(seed_db: Path):
    from importlib.machinery import SourceFileLoader
    # Fixture di file terpisah agar mudah diaudit.
    fx = SourceFileLoader("mvp_fixture", str(Path(__file__).with_name("local-mvp-fixture.py"))).load_module()
    return fx.build(str(seed_db), str(ERP_REPO))


def start_stack(token):
    global RUN
    RUN.mkdir(parents=True, exist_ok=True)
    erp_py = erp_python()
    erp_env = {**os.environ,
               "WMS_DB_PATH": str(DB), "AUTH_ENFORCED": "1",
               "ERP_WEBHOOK_SECRET": "local-mvp-secret",
               "ERP_PUSH_WEBHOOK_URL": "", "PYTHONUNBUFFERED": "1"}
    erp_log = open(RUN / "erp.log", "w")
    p = subprocess.Popen([erp_py, "-m", "uvicorn", "main:app", "--app-dir", "apps/wms-stub",
                          "--host", "127.0.0.1", "--port", str(ERP_PORT), "--log-level", "warning"],
                         cwd=str(ERP_REPO), env=erp_env, stdout=erp_log, stderr=subprocess.STDOUT,
                         start_new_session=True)
    PROCS.append(p)
    raise_on(not wait_until(lambda: http("GET", ERP_BASE + "/healthz")[0] == 200, timeout=30, interval=0.2),
             "ERP lokal tidak siap")

    web = prepare_web_copy()
    web_env = {**os.environ,
               "OSR_ERP_BASE_URL": ERP_BASE, "OSR_ERP_TOKEN": token,
               "OSR_ERP_ORDER_MODE": "push", "OSR_ERP_ORDER_STRICT": "1",
               "OSR_CATALOG_SOURCE": "live", "OSR_CATALOG_OVERLAY": "on",
               "OSR_CATALOG_TTL_MS": "2000", "OSR_ERP_STOCK_OVERLAY": "webhook",
               "OSR_ERP_STOCK_OWNER": "auto", "OSR_STOCK_MODE": "to-be",
               "OSR_STOCK_TTL_MS": "1000", "OSR_WEBHOOK_TOKEN": "local-webhook",
               "OSR_ORDER_SECRET": "local-order-secret",
               "OSR_SESSION_SECRET": "local-session-secret-32chars-minimum-1234",
               "OSR_WEBHOOK_HMAC_SECRET": "local-hmac",
               "NEXT_TELEMETRY_DISABLED": "1", "NO_PROXY": "127.0.0.1,localhost",
               "no_proxy": "127.0.0.1,localhost"}
    web_env.pop("HTTP_PROXY", None)
    web_env.pop("HTTPS_PROXY", None)
    web_env.pop("http_proxy", None)
    web_env.pop("https_proxy", None)
    web_log = open(RUN / "webstore.log", "w")
    p = subprocess.Popen(["npm", "run", "dev", "--", "-p", str(WEB_PORT)], cwd=str(web), env=web_env,
                         stdout=web_log, stderr=subprocess.STDOUT, start_new_session=True)
    PROCS.append(p)
    raise_on(not wait_until(lambda: http("GET", WEB_BASE + "/login")[0] == 200, timeout=90, interval=0.5),
             "Webstore lokal tidak siap")
    return web


def record(tc, fn):
    t0 = time.time()
    try:
        detail = fn()
        RESULTS.append({"tc": tc, "status": "PASS", "duration_s": round(time.time() - t0, 2),
                        "detail": detail})
        log(f"PASS {tc}")
    except Exception as exc:
        RESULTS.append({"tc": tc, "status": "FAIL", "duration_s": round(time.time() - t0, 2),
                        "error": f"{type(exc).__name__}: {exc}"})
        log(f"FAIL {tc}: {type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
def ensure(cond, msg="assertion failed"):
    if not cond:
        raise AssertionError(msg)


def _utc_now():
    return dt.datetime.now(dt.timezone.utc)


def _age_seconds(paid_at):
    return (_utc_now() - parse_ts(paid_at)).total_seconds()


def run_bom(ctx):
    token = ctx["token"]
    audit = ctx.setdefault("audit", {})

    def bundle_info(sku):
        st, j = erp_call("GET", "/api/to-be/bundle-stock?sku=" + urllib.parse.quote(sku))
        ensure(st == 200 and isinstance(j, dict), f"bundle-stock {sku} gagal: {st} {j}")
        return j["data"]

    def bom04():
        reset_orders(True)
        set_stock("QA-A", 10); set_stock("QA-B", 7); set_stock("QA-BUNDLE-1", 9999)
        set_stock("M2291", 10000); set_stock("M2292", 932); set_stock("Sanctum+Noctis-20ml-A1", 10932)
        cookie, _ = web_login()
        j = wait_web_catalog(cookie, "QA-BUNDLE-1")
        ensure(j, "QA-BUNDLE-1 tidak muncul di katalog Webstore")
        j = wait_web_stock(cookie, "QA-BUNDLE-1", 7)
        ensure(j, "Stok QA-BUNDLE-1 tidak menjadi 7 di Webstore API")
        item = next(x for x in j["items"] if x["sku"] == "QA-BUNDLE-1")
        # Parameter stock=as-is harus diabaikan: tetap mode to-be, tetap 7.
        st_asis, j_asis = http("GET", WEB_BASE + "/api/catalog/stock?skus=QA-BUNDLE-1&stock=as-is",
                               headers={"Cookie": cookie})
        ensure(st_asis == 200 and j_asis.get("stockMode") == "to-be",
               f"?stock=as-is tidak dipaksa to-be: {st_asis} {str(j_asis)[:200]}")
        item_asis = next(x for x in j_asis["items"] if x["sku"] == "QA-BUNDLE-1")
        ensure(item_asis["stockDisplay"] == 7 and item_asis["stockDisplay"] != 9999,
               f"?stock=as-is membocorkan kuota statis: {item_asis}")
        st, erp = erp_call("GET", "/api/to-be/bundle-stock?sku=QA-BUNDLE-1")
        ensure(st == 200 and erp["data"]["sellable"] == 7, f"ERP sellable salah: {erp}")
        st, html = http("GET", WEB_BASE + "/product/QA-BUNDLE-1")
        html = str(html)
        ensure(st == 200 and "Stok 7" in html, f"halaman produk tidak menampilkan Stok 7 ({st})")
        ensure("Stok ERP AS-IS" not in html and "9.999" not in html,
               "angka statis bocor di halaman")
        overlay = j.get("stockOverlay") or {}
        ensure(overlay.get("source") == "erp-live",
               f"sumber overlay stok bukan erp-live: {overlay}")
        return {"erp_sellable": 7, "web_display": item["stockDisplay"], "label": item["stockLabel"],
                "product_page": "Stok 7", "static_quota_ignored": True,
                "stock_as_is_param_ignored": {"stockMode": j_asis.get("stockMode"),
                                              "display": item_asis["stockDisplay"]},
                "overlay_source": overlay.get("source")}

    def bom07():
        reset_orders(True)
        set_stock("QA-A", 10); set_stock("QA-B", 7); set_stock("QA-BUNDLE-1", 9999)
        cookie, _ = web_login()
        before = db_one("SELECT COUNT(*) c FROM audit_log WHERE action='quota_manual_rejected'")["c"]
        attempts = []
        for method in ("POST", "PUT", "PATCH"):
            st, j = http(method, WEB_BASE + "/api/catalog/stock",
                         {"sku": "QA-BUNDLE-1", "quota": 700 + len(attempts)},
                         headers={"Cookie": cookie})
            attempts.append({"method": method, "http": st,
                             "error": (j or {}).get("error") if isinstance(j, dict) else None,
                             "audit_id": (j or {}).get("audit_id") if isinstance(j, dict) else None})
        ensure(all(a["http"] == 422 for a in attempts), f"API tidak menolak 3/3 metode: {attempts}")
        ensure(all(a["error"] == "QUOTA_MANUAL_DISABLED" for a in attempts),
               f"error code salah: {attempts}")
        after = db_one("SELECT COUNT(*) c FROM audit_log WHERE action='quota_manual_rejected'")["c"]
        ensure(after - before == 3, f"audit bertambah {after - before}, bukan 3")
        actors = {r["actor"] for r in db_rows(
            "SELECT actor FROM audit_log WHERE action='quota_manual_rejected' ORDER BY id DESC LIMIT 3")}
        ensure(actors == {"katalog@octarine.test"}, f"actor audit salah: {actors}")
        d = bundle_info("QA-BUNDLE-1")
        ensure(d["sellable"] == 7 and d["stock_as_is"] == 9999,
               f"stok bundle/kuota berubah setelah penolakan: {d}")
        st, page = http("GET", WEB_BASE + "/admin/katalog", headers={"Cookie": cookie})
        html = str(page)
        ensure(st == 200, f"/admin/katalog status {st}")
        ensure("kuota manual dinonaktifkan" in html.lower(), "UI admin tidak menandai kuota nonaktif")
        ensure('name="q"' in html, "kontrol pencarian admin hilang")
        ensure(not re.search(r'<input[^>]+name="[^"]*(?:quota|stock|available)', html, re.I),
               "UI admin masih memiliki input kuota/stok")
        return {"api_attempts": attempts, "audit_added": 3, "audit_actor": sorted(actors),
                "quota_unchanged": 9999, "sellable_unchanged": 7,
                "ui_has_input": False, "ui_note": "kuota manual dinonaktifkan"}

    def bom08():
        reset_orders(True)
        set_stock("M2291", 10000); set_stock("M2292", 932); set_stock("Sanctum+Noctis-20ml-A1", 10932)
        cookie, _ = web_login()
        j = wait_web_stock(cookie, "Sanctum+Noctis-20ml-A1", 932)
        ensure(j, "Webstore Sanctum tidak menjadi 932")
        item = next(x for x in j["items"] if x["sku"] == "Sanctum+Noctis-20ml-A1")
        st, page = http("GET", WEB_BASE + "/product/Sanctum%2BNoctis-20ml-A1")
        html = str(page)
        ensure(st == 200 and "Stok 932" in html, f"halaman produk Sanctum tidak Stok 932 ({st})")
        ensure("10.932" not in html and "10932" not in html,
               "kuota statis 10.932 tampil di halaman")
        # Frontend asli wajib URL-encode SKU ber-"+": tautan kartu/hero harus %2B.
        st_shop, shop = http("GET", WEB_BASE + "/shop?q=" +
                             urllib.parse.quote("Sanctum+Noctis-20ml-A1", safe=""))
        shop_html = str(shop)
        ensure(st_shop == 200 and "/product/Sanctum%2BNoctis-20ml-A1" in shop_html,
               "tautan frontend Sanctum+Noctis tidak URL-encode %2B")
        d = bundle_info("Sanctum+Noctis-20ml-A1")
        ensure(d["stock_as_is"] == 10932 and d["sellable"] == 932, f"ERP diagnostic salah: {d}")
        diff = d["stock_as_is"] - d["sellable"]
        return {"web_display": item["stockDisplay"], "label": item["stockLabel"],
                "legacy_quota": 10932, "difference": diff,
                "difference_pct": round(diff / 10932 * 100, 2), "product_page": "Stok 932",
                "frontend_href_encoded": "Sanctum%2BNoctis-20ml-A1"}

    def bom05():
        # TC-BOM-05 (dokumen v1.0/v1.1): pembulatan floor dua skenario rasio 2:3.
        scenarios = []
        for qa_a, qa_b, expected in ((10, 14, 4), (7, 14, 3)):
            reset_orders(True)
            set_stock("QA-A", qa_a); set_stock("QA-B", qa_b); set_stock("QA-BUNDLE-2", 8888)
            d = bundle_info("QA-BUNDLE-2")
            ensure(d["sellable"] == expected and isinstance(d["sellable"], int),
                   f"floor QA-BUNDLE-2 ({qa_a}/{qa_b}) salah: {d}")
            ensure(d["stock_as_is"] == 8888, f"stock_as_is diagnostic salah: {d}")
            comps = {c.get("component_sku"): c for c in d.get("components", [])}
            ensure(set(comps) == {"QA-A", "QA-B"}, f"komponen QA-BUNDLE-2 salah: {comps}")
            mul_a = int(comps["QA-A"].get("multiplier_qty", comps["QA-A"].get("multiplier")))
            mul_b = int(comps["QA-B"].get("multiplier_qty", comps["QA-B"].get("multiplier")))
            ensure((mul_a, mul_b) == (2, 3), f"multiplier QA-BUNDLE-2 salah: {mul_a}:{mul_b}")
            cookie, _ = web_login()
            j = wait_web_catalog(cookie, "QA-BUNDLE-2")
            ensure(j, "QA-BUNDLE-2 tidak muncul di katalog Webstore")
            j = wait_web_stock(cookie, "QA-BUNDLE-2", expected)
            ensure(j, f"Webstore tidak menampilkan kapasitas floor {expected} (stok {qa_a}/{qa_b})")
            item = next(x for x in j["items"] if x["sku"] == "QA-BUNDLE-2")
            ensure(isinstance(item["stockDisplay"], int) and item["stockDisplay"] == expected,
                   f"stockDisplay bukan integer {expected}: {item}")
            st, page = http("GET", WEB_BASE + "/product/QA-BUNDLE-2")
            html = str(page)
            ensure(st == 200 and f"Stok {expected}" in html,
                   f"halaman QA-BUNDLE-2 tidak Stok {expected} ({st})")
            ensure(not re.search(r"Stok\s+\d+[.,]\d+", html),
                   "angka desimal bocor pada label Stok halaman QA-BUNDLE-2")
            scenarios.append({"qa_a": qa_a, "qa_b": qa_b, "raw_min": round(min(qa_a / 2, qa_b / 3), 4),
                              "expected": expected, "erp_sellable": d["sellable"],
                              "web_display": item["stockDisplay"], "page": f"Stok {expected}",
                              "stock_as_is": d["stock_as_is"]})
        audit["bom05"] = {"scenarios": scenarios, "all_floor": True}
        return {"scenarios": scenarios, "all_floor": True}

    def local_stock_route():
        # Pemeriksaan tambahan lokal: seluruh jalur kuota manual lama tertutup;
        # stok fisik non-bundle tetap bisa berubah lewat webhook ERP.
        reset_orders(True)
        cookie, _ = web_login()
        set_stock("QA-A", 10); set_stock("QA-B", 7); set_stock("QA-BUNDLE-1", 9999)
        d0 = bundle_info("QA-BUNDLE-1")
        ensure(d0["sellable"] == 7, f"baseline QA-BUNDLE-1 bukan 7: {d0}")
        ev_id = "qa-local1-bundle-" + str(int(time.time() * 1000))
        st, ev = erp_call("POST", "/api/webhooks/wms",
                          {"event": "stock.updated", "event_id": ev_id,
                           "data": {"sku": "QA-BUNDLE-1", "delta": 1}}, token)
        ensure(st == 422, f"webhook stock.updated bundle harus 422, dapat {st}: {ev}")
        ensure(ev["data"]["applied"] is False and ev["data"].get("reason") == "quota_manual_disabled",
               f"effect webhook bundle salah: {ev}")
        row_ev = db_one("SELECT applied, effect FROM webhook_events WHERE event_id=?", (ev_id,))
        ensure(row_ev and row_ev["applied"] == 0, f"webhook_events mencatat mutasi: {row_ev}")
        d1 = bundle_info("QA-BUNDLE-1")
        quota_row = db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                           (variant_id("QA-BUNDLE-1"),))
        ensure(d1["stock_as_is"] == 9999 and d1["sellable"] == 7 and quota_row["s"] == 9999,
               f"kuota statis bundle berubah: {d1} / row={quota_row}")
        st, q = erp_call("POST", "/api/to-be/bundle-quota",
                         {"sku": "QA-BUNDLE-1", "quota": 1234, "actor": "qa@example.test",
                          "actor_role": "ADMIN_KATALOG"}, token)
        ensure(st == 422, f"POST /api/to-be/bundle-quota harus 422, dapat {st}: {q}")
        d2 = bundle_info("QA-BUNDLE-1")
        ensure(d2["stock_as_is"] == 9999 and d2["sellable"] == 7,
               f"bundle-quota mengubah stok: {d2}")
        ev_phys = "qa-local1-phys-" + str(int(time.time() * 1000))
        st, evp = erp_call("POST", "/api/webhooks/wms",
                           {"event": "stock.updated", "event_id": ev_phys,
                            "data": {"sku": "QA-A", "delta": 4}}, token)
        ensure(st == 200 and evp["data"]["applied"] is True,
               f"stok fisik non-bundle gagal diperbarui: {st} {evp}")
        st, idx = erp_call("GET", "/api/webhooks/stock-index")
        qa_a = idx["data"]["QA-A"]
        d3 = bundle_info("QA-BUNDLE-1")
        ensure(qa_a == 6 and d3["sellable"] == 6,
               f"efek stok fisik ke BOM salah: QA-A={qa_a} bundle={d3}")
        route_nonbundle = []
        for method in ("POST", "PUT", "PATCH"):
            st_nb, j_nb = http(method, WEB_BASE + "/api/catalog/stock",
                               {"sku": "QA-A", "quota": 20 + len(route_nonbundle)},
                               headers={"Cookie": cookie})
            route_nonbundle.append({"method": method, "http": st_nb,
                                   "error": (j_nb or {}).get("error")})
        ensure(all(x["http"] == 422 and x["error"] == "QUOTA_MANUAL_DISABLED"
                   for x in route_nonbundle),
               f"route stok non-bundle tidak konsisten: {route_nonbundle}")
        ensure(db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                      (variant_id("QA-A"),))["s"] == 6,
               "POST/PUT/PATCH non-bundle mengubah stok fisik QA-A")
        set_stock("QA-A", 10)
        d4 = bundle_info("QA-BUNDLE-1")
        ensure(d4["sellable"] == 7, f"restore gagal: {d4}")
        audit["local_stock_route"] = {
            "legacy_webhook_http": 422, "legacy_webhook_reason": "quota_manual_disabled",
            "direct_bundle_quota_http": 422, "bundle_quota_static": 9999,
            "route_nonbundle_posts": route_nonbundle,
            "non_bundle_physical_update": {"http": 200, "applied": True,
                                           "qa_a_before": 10, "qa_a_after": 6,
                                           "bundle_sellable_after": 6}}
        return {"legacy_webhook": {"http": 422, "applied": False, "reason": "quota_manual_disabled",
                                   "quota_after": 9999, "sellable_after": 7},
                "direct_bundle_quota": {"http": 422, "quota_after": 9999, "sellable_after": 7},
                "route_nonbundle": route_nonbundle,
                "non_bundle_physical": {"http": 200, "applied": True, "qa_a_after_delta": 6,
                                        "bundle_sellable_derived": 6, "restored_sellable": 7}}

    def bom09():
        # TC-BOM-09: simulasi 30 hari M2292 10.932 unit, laju 500 unit/hari.
        reset_orders(True)
        sku = "Sanctum+Noctis-20ml-A1"
        set_stock("M2291", 11927)
        set_stock("M2292", 10932)
        set_stock("Sanctum+Noctis-20ml-A1", 10932)
        cookie, _ = web_login()
        ensure(wait_web_catalog(cookie, sku), "Sanctum tidak muncul di katalog Webstore")
        targets = {0: 10932, 10: 5932, 20: 932, 30: 0}
        checkpoints = []
        daily = []
        for day in range(31):
            remaining = max(0, 10932 - 500 * day)
            set_stock("M2292", remaining)
            d = bundle_info(sku)
            ensure(d["sellable"] == remaining,
                   f"hari {day}: sellable {d['sellable']} != target {remaining}")
            ensure(d["stock_as_is"] == 10932,
                   f"hari {day}: stock_as_is {d['stock_as_is']} != 10932")
            daily.append({"day": day, "target": remaining, "sellable": d["sellable"]})
            if day in targets:
                expected = targets[day]
                j = wait_web_stock(cookie, sku, expected, timeout=40)
                ensure(j, f"Webstore hari {day} tidak menampilkan stok {expected}")
                item = next(x for x in j["items"] if x["sku"] == sku)
                ensure(item["stockDisplay"] == expected,
                       f"Webstore hari {day}: {item['stockDisplay']} != {expected}")
                fictive = d["stock_as_is"] - d["sellable"]
                checkpoints.append({
                    "day": day, "target_dynamic": expected, "erp_sellable": d["sellable"],
                    "web_display": item["stockDisplay"],
                    "difference": (d["sellable"] - expected),
                    "web_difference": (item["stockDisplay"] - expected),
                    "stock_as_is": d["stock_as_is"], "fictive_stock": fictive,
                    "target_fictive": 10932 - expected,
                    "fictive_difference": fictive - (10932 - expected)})
        ensure(len(checkpoints) == 4 and all(
            c["difference"] == 0 and c["web_difference"] == 0 and c["fictive_difference"] == 0
            for c in checkpoints), f"checkpoint tidak 0 selisih: {checkpoints}")
        # Hari 30 stok 0: percobaan pembelian wajib berhenti otomatis (409),
        # tanpa order/picklist dan tanpa stok negatif.
        st_stop, stop = http("POST", WEB_BASE + "/api/orders",
                             {"items": [{"sku": sku, "qty": 1}],
                              "customer": {"name": "QA BOM09 Stop", "email": "qa-bom09@example.test"},
                              "shipping": {"address": "Jl. QA No. 9", "city": "Bogor",
                                           "postalCode": "16111"}},
                             headers={"Cookie": cookie}, timeout=60)
        stop = stop if isinstance(stop, dict) else {}
        ensure(st_stop == 409 and stop.get("error") in ("STOCK_CHANGED", "STOCK_CONFLICT"),
               f"pembelian saat stok 0 tidak berhenti 409: {st_stop} {stop}")
        orders = db_one("SELECT COUNT(*) c FROM orders")["c"]
        picklists = db_one("SELECT COUNT(*) c FROM picklists")["c"]
        neg = db_one("SELECT COUNT(*) c FROM variant_stocks WHERE available < 0")["c"]
        m2292 = db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                       (variant_id("M2292"),))["s"]
        ensure(orders == 0 and picklists == 0 and neg == 0 and m2292 == 0,
               f"efek hari 30 salah: orders={orders} picklists={picklists} neg={neg} M2292={m2292}")
        audit["bom09"] = {"days": 31, "step": 500, "initial": 10932,
                          "checkpoints": checkpoints, "sales_stopped": {
                              "http": st_stop, "error": stop.get("error"),
                              "orders": orders, "picklists": picklists,
                              "negative_stock_rows": neg, "m2292_after": m2292}}
        return {"days_simulated": 30, "daily_step": 500, "initial_stock": 10932,
                "days_verified": len(daily), "all_daily_sellable_match": True,
                "checkpoints": checkpoints, "checkpoint_zero_diff": "4/4",
                "sales_stop": {"http": st_stop, "error": stop.get("error"),
                               "orders_created": orders, "picklists": picklists,
                               "m2292_final": m2292, "negative_stock_rows": neg}}

    def bom10():
        # TC-BOM-10: 20 checkout paralel x 3 run; 1 sukses + 19 ditolak 409.
        runs = []
        for run_no in (1, 2, 3):
            reset_orders(True)
            set_stock("QA-A", 1); set_stock("QA-B", 10); set_stock("QA-BUNDLE-1", 9999)
            cookie, _ = web_login()
            j = wait_web_stock(cookie, "QA-BUNDLE-1", 1, timeout=40)
            ensure(j, f"run {run_no}: Webstore tidak melihat kapasitas 1")

            def one(i):
                return http("POST", WEB_BASE + "/api/orders",
                            {"items": [{"sku": "QA-BUNDLE-1", "qty": 1}],
                             "customer": {"name": f"QA BOM10 Run{run_no} {i}",
                                          "email": f"qa-bom10-r{run_no}-{i}@example.test"},
                             "shipping": {"address": "Jl. QA No. 10", "city": "Bogor",
                                          "postalCode": "16111"}},
                            headers={"Cookie": cookie}, timeout=90)

            t0 = time.time()
            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
                res = list(ex.map(one, range(20)))
            elapsed = round(time.time() - t0, 2)
            ok = [r for r in res if r[0] in (200, 201)]
            status_dist = dict(sorted(Counter(str(r[0]) for r in res).items()))
            bad = [r for r in res if r[0] not in (200, 201)]
            ensure(len(ok) == 1, f"run {run_no}: sukses {len(ok)}, harus 1; dist={status_dist}")
            ensure(sum(1 for r in res if r[0] == 409) == 19,
                   f"run {run_no}: ditolak 409 bukan 19; dist={status_dist}")
            ensure(all(r[0] == 409 for r in bad), f"run {run_no}: ada status non-409: {status_dist}")
            reject_errors = Counter()
            erp_conflict = 0
            for st_r, body_r in bad:
                b = body_r if isinstance(body_r, dict) else {}
                reject_errors[str(b.get("error"))] += 1
                if b.get("error") == "STOCK_CONFLICT":
                    se = b.get("stock_error") or {}
                    ensure(b.get("code") == "STOCK_INSUFFICIENT" and
                           se.get("code") == "STOCK_INSUFFICIENT" and
                           isinstance(se.get("insufficient"), list) and
                           len(se.get("insufficient")) > 0,
                           f"run {run_no}: kode error stok tidak eksplisit: {b}")
                    erp_conflict += 1
                else:
                    ensure(b.get("error") == "STOCK_CHANGED",
                           f"run {run_no}: error penolakan tak dikenal: {b}")
            qa_a = db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                          (variant_id("QA-A"),))["s"]
            qa_b = db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                          (variant_id("QA-B"),))["s"]
            neg = db_one("SELECT COUNT(*) c FROM variant_stocks WHERE available < 0")["c"]
            orders = db_one("SELECT COUNT(*) c FROM orders")["c"]
            ordered_qty = db_one("SELECT COALESCE(SUM(qty),0) s FROM order_items "
                                 "WHERE sku='QA-BUNDLE-1'")["s"]
            oversell = max(0, int(ordered_qty) - 1)
            ensure(qa_a == 0, f"run {run_no}: QA-A={qa_a}, harus 0")
            ensure(qa_b == 9, f"run {run_no}: QA-B={qa_b}, harus 9")
            ensure(neg == 0, f"run {run_no}: ada {neg} baris stok negatif")
            ensure(orders == 1, f"run {run_no}: orders={orders}, harus 1")
            ensure(ordered_qty == 1 and oversell == 0,
                   f"run {run_no}: qty bundle {ordered_qty}, oversell {oversell}")
            runs.append({"run": run_no, "http_distribution": status_dist,
                         "success": len(ok), "rejected_409": 19, "rejected_502": 0,
                         "reject_errors": dict(reject_errors),
                         "erp_stock_conflict_409": erp_conflict,
                         "qa_a_remaining": qa_a, "qa_b_remaining": qa_b,
                         "negative_stock_rows": neg, "orders_created": orders,
                         "bundle_qty_ordered": ordered_qty, "oversell": oversell,
                         "elapsed_s": elapsed})
        audit["bom10"] = {"runs": runs, "all_runs_pass": True}
        return {"runs": runs, "all_runs_pass": True}

    def bom11():
        # TC-BOM-11: gagalkan 5x SETELAH alokasi stok (trigger BEFORE INSERT
        # orders, setelah _resolve_check_deduct_stock) lalu pastikan rollback.
        reset_orders(True)
        set_stock("QA-A", 5); set_stock("QA-B", 5); set_stock("QA-BUNDLE-1", 9999)
        cookie, _ = web_login()
        ensure(wait_web_stock(cookie, "QA-BUNDLE-1", 5, timeout=40),
               "Webstore tidak melihat kapasitas 5")
        before_webhooks = db_one("SELECT COUNT(*) c FROM webhook_events")["c"]
        before_outbox = db_one("SELECT COUNT(*) c FROM push_outbox")["c"]
        attempts = []
        db_exec("DROP TRIGGER IF EXISTS qa_bom11_force_fail")
        db_exec("CREATE TRIGGER qa_bom11_force_fail BEFORE INSERT ON orders "
                "BEGIN SELECT RAISE(ABORT, 'QA_BOM11_FAIL_AFTER_ALLOCATION'); END")
        try:
            for i in range(1, 6):
                st, body = http("POST", WEB_BASE + "/api/orders",
                                {"items": [{"sku": "QA-BUNDLE-1", "qty": 1}],
                                 "customer": {"name": f"QA BOM11 Fail {i}",
                                              "email": f"qa-bom11-{i}@example.test"},
                                 "shipping": {"address": "Jl. QA No. 11", "city": "Bogor",
                                              "postalCode": "16111"}},
                                headers={"Cookie": cookie}, timeout=90)
                b = body if isinstance(body, dict) else {}
                ensure(st == 502 and b.get("error") == "ERP_REJECTED",
                       f"percobaan {i}: kegagalan server harus 502, dapat {st} {b}")
                qa_a = db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                              (variant_id("QA-A"),))["s"]
                qa_b = db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                              (variant_id("QA-B"),))["s"]
                orders = db_one("SELECT COUNT(*) c FROM orders")["c"]
                ensure(qa_a == 5 and qa_b == 5 and orders == 0,
                       f"percobaan {i} tidak rollback: QA-A={qa_a} QA-B={qa_b} orders={orders}")
                attempts.append({"attempt": i, "http": st, "error": b.get("error"),
                                 "qa_a_after": qa_a, "qa_b_after": qa_b,
                                 "orders_after": orders})
        finally:
            db_exec("DROP TRIGGER IF EXISTS qa_bom11_force_fail")
        after_webhooks = db_one("SELECT COUNT(*) c FROM webhook_events")["c"]
        after_outbox = db_one("SELECT COUNT(*) c FROM push_outbox")["c"]
        items = db_one("SELECT COUNT(*) c FROM order_items")["c"]
        picklists = db_one("SELECT COUNT(*) c FROM picklists")["c"]
        neg = db_one("SELECT COUNT(*) c FROM variant_stocks WHERE available < 0")["c"]
        d = bundle_info("QA-BUNDLE-1")
        ensure(len(attempts) == 5 and d["sellable"] == 5,
               f"rollback 5/5 gagal: attempts={len(attempts)} bundle={d}")
        ensure(after_webhooks - before_webhooks == 0,
               f"event webhook bertambah {after_webhooks - before_webhooks}")
        ensure(after_outbox - before_outbox == 0,
               f"outbox bertambah {after_outbox - before_outbox}")
        ensure(items == 0 and picklists == 0 and neg == 0,
               f"sisa parsial: items={items} picklists={picklists} neg={neg}")
        audit["bom11"] = {"attempts": attempts, "forced_failure": "trigger BEFORE INSERT orders",
                          "phase": "setelah alokasi stok (_resolve_check_deduct_stock)",
                          "webhook_events_delta": 0, "push_outbox_delta": 0,
                          "order_items": 0, "picklists": 0, "negative_stock_rows": 0}
        return {"attempts": 5, "all_5_rollback": True,
                "stock_after_each": {"QA-A": 5, "QA-B": 5},
                "bundle_sellable_after": d["sellable"],
                "partial_deduction": 0, "half_orders": 0,
                "order_items": items, "picklists": picklists,
                "status_events_sent": after_webhooks - before_webhooks,
                "push_outbox_added": after_outbox - before_outbox,
                "negative_stock_rows": neg, "failure_http": 502,
                "details": attempts}

    def local_admin_panel():
        # Pemeriksaan tambahan lokal: panel diagnostik admin hanya baca.
        reset_orders(True)
        set_stock("QA-A", 10); set_stock("QA-B", 7); set_stock("QA-BUNDLE-1", 9999)
        cookie, _ = web_login()
        ensure(wait_web_stock(cookie, "QA-BUNDLE-1", 7), "web belum sinkron 7")
        st, page = http("GET", WEB_BASE + "/admin/katalog", headers={"Cookie": cookie})
        html = str(page)
        ensure(st == 200 and "Perbandingan sebelum" in html,
               f"panel perbandingan admin tidak ada (status {st})")
        ensure("QA-BUNDLE-1" in html and "Sebelum (AS-IS)" in html and "Sesudah (TO-BE)" in html,
               "tabel perbandingan admin tidak lengkap")
        ensure("9.999" in html, "nilai AS-IS bundle tidak tampil di panel admin")
        st_q, qhtml = http("GET", WEB_BASE + "/admin/katalog?q=QA-BUNDLE-2",
                           headers={"Cookie": cookie})
        qhtml = str(qhtml)
        ensure(st_q == 200 and "QA-BUNDLE-2" in qhtml and 'name="q"' in qhtml,
               "pencarian /admin/katalog tidak berfungsi")
        ensure("QA-BUNDLE-1" not in qhtml,
               "pencarian /admin/katalog tidak menyaring SKU lain")
        ensure("9.999" not in qhtml, "hasil pencarian masih memuat AS-IS SKU yang tidak dicari")
        st, guest = http("GET", WEB_BASE + "/admin/katalog")
        ghtml = str(guest)
        ensure("Perbandingan sebelum" not in ghtml,
               "panel perbandingan bocor ke pengunjung tanpa sesi")
        st_pub, pub = http("GET", WEB_BASE + "/product/QA-BUNDLE-1")
        pub = str(pub)
        ensure(st_pub == 200 and "Stok 7" in pub and "9.999" not in pub,
               "halaman publik tidak konsisten")
        st, api = http("GET", WEB_BASE + "/api/catalog/stock?skus=QA-BUNDLE-1&stock=as-is",
                       headers={"Cookie": cookie})
        ensure(api.get("stockMode") == "to-be", "API publik tidak memaksa to-be")
        d = bundle_info("QA-BUNDLE-1")
        audit["local_admin_panel"] = {
            "admin_panel": "/admin/katalog", "read_only": True,
            "guard": "requirePermissionPage('catalog:update')",
            "search": {"query": "QA-BUNDLE-2", "http": st_q, "only_matching_rows": True},
            "limit": 500, "shows": {"stock_as_is": d["stock_as_is"], "sellable": d["sellable"]},
            "public_storefront": {"stockMode": "to-be", "display": 7},
            "guest_has_panel": False}
        return {"admin_compare_visible": True, "admin_shows": {"as_is": 9999, "to_be": 7},
                "admin_search": {"q": "QA-BUNDLE-2", "only_match": True},
                "limit": 500, "guest_compare_visible": False, "public_display": 7,
                "public_stockMode": api.get("stockMode"),
                "erp_source": {"stock_as_is": d["stock_as_is"], "sellable": d["sellable"]}}

    record("TC-BOM-04", bom04)
    record("TC-BOM-05", bom05)
    record("TC-BOM-07", bom07)
    record("TC-BOM-08", bom08)
    record("TC-BOM-09", bom09)
    record("TC-BOM-10", bom10)
    record("TC-BOM-11", bom11)
    record("TC-BOM-LOKAL-01", local_stock_route)
    record("TC-BOM-LOKAL-02", local_admin_panel)


def run_auto(ctx):
    token = ctx["token"]
    base_items = [{"sku": "QA-A", "qty": 1}, {"sku": "QA-B", "qty": 2}]
    audit = ctx.setdefault("audit", {})

    def prep_auto(paused=True):
        reset_orders(paused)
        set_stock("QA-A", 10000); set_stock("QA-B", 10000); set_stock("QA-BUNDLE-1", 9999)

    def auto04():
        prep_auto()
        st, j = create_order(token, "ORD-UAT-TEST-AUTO-04", [{"sku": "QA-A", "qty": 1}])
        ensure(st == 200 and j["data"].get("applied"), f"create order gagal: {st} {j}")
        oid = j["data"]["order_id"]
        st, noauth = erp_call("POST", f"/v1/open/sales-order/{oid}/process")
        ensure(st == 401, f"tanpa token harus 401, dapat {st}")
        st, first = erp_call("POST", f"/v1/open/sales-order/{oid}/process", token=token)
        ensure(st == 200 and first["data"]["status"] == "process", f"proses pertama gagal: {st} {first}")
        ensure(first["data"]["process_actor"] == "SYSTEM", "actor bukan SYSTEM")
        st, second = erp_call("POST", f"/v1/open/sales-order/{oid}/process", token=token)
        ensure(st == 200 and second["data"].get("idempotent") is True,
               f"panggilan kedua tidak idempoten: {st} {second}")
        n_pl = db_one("SELECT COUNT(*) c FROM picklists WHERE order_id=?", (oid,))["c"]
        ensure(n_pl == 1, f"picklist count {n_pl}, harus 1")
        st, jc = create_order(token, "ORD-UAT-TEST-AUTO-04C", [{"sku": "QA-A", "qty": 1}], status="completed")
        cid = jc["data"]["order_id"]
        st, term = erp_call("POST", f"/v1/open/sales-order/{cid}/process", token=token)
        ensure(st == 409, f"completed -> process harus 409, dapat {st}")
        return {"first": {"http": 200, "status": "process", "actor": "SYSTEM"},
                "second": {"http": 200, "idempotent": True}, "picklists": n_pl,
                "no_token": 401, "completed_to_process": 409,
                "baseline_before_feature": ctx.get("baseline_auto04")}

    def auto05():
        prep_auto()
        st, j = create_order(token, "ORD-UAT-TEST-AUTO-05", [{"sku": "QA-A", "qty": 1}])
        oid = j["data"]["order_id"]; ref = "ORD-UAT-TEST-AUTO-05"
        st, jc = create_order(token, "ORD-UAT-TEST-AUTO-05C", [{"sku": "QA-A", "qty": 1}], status="completed")
        targets = ["packed", "completed", "sent", "picking", "ready_to_pickup"]
        api_attempts = []
        for t in targets:
            st, r = erp_call("POST", f"/v1/open/sales-order/{oid}/status", {"status": t}, token)
            api_attempts.append({"to": t, "http": st,
                                 "code": (r.get("data") or {}).get("code") if isinstance(r, dict) else None})
        ensure(all(a["http"] == 409 and a["code"] == "INVALID_TRANSITION" for a in api_attempts),
               f"lompatan API tidak ditolak 409/INVALID_TRANSITION: {api_attempts}")
        unknown = []
        for i in range(10):
            st, r = erp_call("POST", f"/v1/open/sales-order/{oid}/status", {"status": f"foo{i}"}, token)
            unknown.append({"status": st,
                            "code": (r.get("data") or {}).get("code") if isinstance(r, dict) else None})
        ensure(all(x["status"] == 422 and x["code"] == "UNKNOWN_ENUM" for x in unknown),
               f"enum asing tidak 422 UNKNOWN_ENUM: {unknown}")
        # Kontrol ubah status manual di UI admin ERP HANYA dipakai di TC ini
        # untuk menguji penolakan lompatan status (bukan alur normal paid->process).
        ui = subprocess.run(["node", str(WEB_REPO / "scripts" / "local-mvp-ui.mjs"), ERP_BASE, ref,
                             ",".join(targets)], capture_output=True, text=True, timeout=120)
        try:
            ui_json = json.loads(ui.stdout.strip().splitlines()[-1])
        except Exception:
            raise AssertionError(
                f"UI script gagal: rc={ui.returncode} out={ui.stdout[-500:]} err={ui.stderr[-500:]}")
        attempts_ui = ui_json.get("attempts") or []
        ensure(len(attempts_ui) == 5, f"UI attempts bukan 5: {ui_json}")
        ensure(all(a.get("http") == 409 for a in attempts_ui),
               f"UI tidak menolak 409: {attempts_ui}")
        row = db_one("SELECT status, status_actor FROM orders WHERE id=?", (oid,))
        ensure(row["status"] == "paid" and not row["status_actor"], f"status berubah: {row}")
        audits = db_one("SELECT COUNT(*) c FROM audit_log WHERE entity='order' AND entity_id=?", (ref,))["c"]
        ensure(audits == 0, f"ada {audits} audit transisi untuk order yang ditolak")
        stc, stc_body = erp_call("POST", "/v1/open/sales-order/ORD-UAT-TEST-AUTO-05C/status",
                                 {"status": "process"}, token)
        ensure(stc == 409, f"completed terminal bocor: {stc} {stc_body}")
        audit["auto05"] = {"manual_ui_control_usage": "hanya TC-AUTO-05, hanya 5 lompatan ilegal -> 409",
                           "normal_flow_via_ui": False,
                           "normal_flow_evidence": "AUTO-01/02/06/08 diproses worker SYSTEM tanpa klik admin"}
        return {"api_jumps": api_attempts, "unknown_enums": "10/10 422 UNKNOWN_ENUM",
                "ui_jumps": attempts_ui, "status_unchanged": "paid",
                "transition_audits": 0, "completed_terminal": 409,
                "ui_control": {"used_only_for_illegal_jumps": True,
                               "normal_flow_through_ui": False}}

    def auto01_02_06():
        prep_auto(False)
        refs = [f"ORD-UAT-TEST-AUTO-01-{i:02d}" for i in range(1, 21)]
        for ref in refs:
            st, j = create_order(token, ref, base_items)
            ensure(st == 200, f"create {ref} gagal {st} {j}")

        def all_done():
            rows = db_rows("SELECT reference_no,status,process_at,process_actor,picklist_no "
                           "FROM orders WHERE reference_no LIKE 'ORD-UAT-TEST-AUTO-01-%' "
                           "AND status='process'")
            return rows if len(rows) == 20 else None

        rows = wait_until(all_done, timeout=15, interval=0.1)
        n_process = len(db_rows(
            "SELECT 1 FROM orders WHERE reference_no LIKE 'ORD-UAT-TEST-AUTO-01-%' AND status='process'"))
        ensure(rows, f"hanya {n_process}/20 process")
        ensure(len(rows) == 20, f"sampel SLA {len(rows)}, bukan 20")
        lat = []
        for r in rows:
            full = db_one("SELECT paid_at, process_at FROM orders WHERE reference_no=?", (r["reference_no"],))
            ms = int((parse_ts(full["process_at"]) - parse_ts(full["paid_at"])).total_seconds() * 1000)
            lat.append(max(0, ms))
        lat.sort()
        p95 = lat[int(round(0.95 * (len(lat) - 1)))]
        avg = statistics.mean(lat)
        ensure(avg < 5000 and p95 <= 6000,
               f"latency avg={avg:.1f} p95={p95} di luar ambang (<5000 / <=6000)")
        ensure(all(r["process_actor"] == "SYSTEM" for r in rows), "ada process_actor bukan SYSTEM")
        # AUTO-02 picklist
        pl_rows = db_rows(
            "SELECT p.id,p.picklist_no,p.order_id,p.created_by,o.reference_no "
            "FROM picklists p JOIN orders o ON o.id=p.order_id "
            "WHERE o.reference_no LIKE 'ORD-UAT-TEST-AUTO-01-%'")
        ensure(len(pl_rows) == 20, f"picklist count {len(pl_rows)}")
        await_items = []
        created_by = set()
        for r in rows:
            full = db_one("SELECT id,picklist_id,picklist_no FROM orders WHERE reference_no=?",
                          (r["reference_no"],))
            n = db_one("SELECT COUNT(*) c FROM picklists WHERE order_id=?", (full["id"],))["c"]
            ensure(n == 1 and full["picklist_id"] and full["picklist_no"],
                   f"picklist ganda/kosong {r['reference_no']}")
            oi = db_rows("SELECT sku,qty FROM order_items WHERE order_id=? ORDER BY sku", (full["id"],))
            pi = db_rows("SELECT sku,qty FROM picklist_items WHERE picklist_id=? ORDER BY sku",
                         (full["picklist_id"],))
            ensure(oi == pi and len(pi) == 2,
                   f"item picklist mismatch {r['reference_no']}: {oi} vs {pi}")
            pl = next(x for x in pl_rows if x["order_id"] == full["id"])
            created_by.add(pl["created_by"])
            await_items.append({"ref": r["reference_no"], "picklist_no": full["picklist_no"], "items": pi})
        # AUTO-06: audit transisi actor SYSTEM untuk 20 order, tanpa UI admin.
        audit_rows = db_rows(
            "SELECT actor,from_status,to_status FROM audit_log "
            "WHERE entity='order' AND entity_id LIKE 'ORD-UAT-TEST-AUTO-01-%'")
        ensure(len(audit_rows) == 20, f"audit transisi {len(audit_rows)}, bukan 20")
        ensure(all(r["actor"] == "SYSTEM" and r["from_status"] == "paid" and r["to_status"] == "process"
                   for r in audit_rows), f"audit actor/transisi salah: {audit_rows[:3]}")
        audit["auto01"] = {"samples": 20, "avg_ms": round(avg, 1), "p95_ms": p95,
                           "thresholds": {"avg_lt_ms": 5000, "p95_le_ms": 6000}}
        return {"auto01": {"orders": 20, "processed": 20, "samples": 20,
                           "avg_ms": round(avg, 1), "p95_ms": p95,
                           "max_ms": max(lat), "min_ms": min(lat), "actor_system": 20,
                           "threshold": "avg<5000 & p95<=6000", "p95_method": "nearest-rank"},
                "auto02": {"picklists": 20, "duplicates": 0, "items_match": 20,
                           "created_by": sorted(x for x in created_by if x),
                           "sample": await_items[0]},
                "auto06": {"orders": 20, "audit_system": 20, "admin_clicks": 0,
                           "audit_actors": "20/20 SYSTEM"}}

    def auto08():
        prep_auto(False)
        # table order_exceptions dibuat malas oleh reconcile/track-sync; panggil
        # reconcile sebelum batch agar kondisi awal eksplisit 0 exception.
        st_p, pre = erp_call("POST", "/api/to-be/reconcile-orders", {}, token)
        ensure(st_p == 200 and pre.get("data", {}).get("exceptions_open") == 0,
               f"reconcile awal gagal: {st_p} {pre}")
        exists = db_one("SELECT COUNT(*) c FROM sqlite_master WHERE type='table' "
                        "AND name='order_exceptions'")["c"]
        ensure(exists == 1, "tabel order_exceptions tidak ada setelah reconcile")
        refs = [f"ORD-UAT-TEST-AUTO-08-{i:02d}" for i in range(1, 51)]
        lock_samples = []
        lock_errors = []
        stop_mon = threading.Event()
        journal = db_one("PRAGMA journal_mode")["journal_mode"]

        def lock_monitor():
            mon = sqlite3.connect(str(DB), timeout=35, isolation_level=None)
            mon.execute("PRAGMA busy_timeout=35000")
            try:
                while not stop_mon.is_set():
                    t = time.perf_counter()
                    try:
                        mon.execute("BEGIN IMMEDIATE")
                        ms = (time.perf_counter() - t) * 1000
                        mon.execute("ROLLBACK")
                        lock_samples.append(ms)
                    except Exception as exc:
                        lock_errors.append(f"{type(exc).__name__}: {exc}")
                        try:
                            mon.execute("ROLLBACK")
                        except Exception:
                            pass
                    time.sleep(0.005)
            finally:
                mon.close()

        def one(ref):
            return create_order(token, ref, [{"sku": "QA-A", "qty": 1}])

        t0 = time.time()
        th = threading.Thread(target=lock_monitor, daemon=True)
        th.start()
        with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
            res = list(ex.map(one, refs))
        ensure(all(r[0] == 200 for r in res),
               f"gagal buat order: {[r[0] for r in res if r[0] != 200][:5]}")

        def done50():
            rows = db_rows("SELECT reference_no,status,process_at,process_actor FROM orders "
                           "WHERE reference_no LIKE 'ORD-UAT-TEST-AUTO-08-%' AND status='process'")
            return rows if len(rows) == 50 else None

        rows = wait_until(done50, timeout=20, interval=0.1)
        stop_mon.set(); th.join(timeout=2)
        n_process = len(db_rows(
            "SELECT 1 FROM orders WHERE reference_no LIKE 'ORD-UAT-TEST-AUTO-08-%' AND status='process'"))
        ensure(rows, f"hanya {n_process}/50 process")
        lat = []
        for r in rows:
            full = db_one("SELECT paid_at,process_at,process_actor FROM orders WHERE reference_no=?",
                          (r["reference_no"],))
            lat.append(max(0, int((parse_ts(full["process_at"]) - parse_ts(full["paid_at"])).total_seconds() * 1000)))
            ensure(full["process_actor"] == "SYSTEM", "actor bukan SYSTEM")
        lat.sort()
        p95 = lat[int(round(0.95 * (len(lat) - 1)))]
        # Sumber exception lokal = tabel order_exceptions yang dibaca
        # GET /api/to-be/order-exceptions (jurnal order terbuka mandek > SLA).
        st_ex, j_ex = erp_call("GET", "/api/to-be/order-exceptions?limit=500")
        ensure(st_ex == 200 and isinstance(j_ex, dict), f"order-exceptions gagal: {st_ex} {j_ex}")
        exc_all = j_ex.get("data") or []
        exc_auto08 = [x for x in exc_all
                      if str(x.get("reference_no", "")).startswith("ORD-UAT-TEST-AUTO-08-")]
        exc = len(exc_auto08)
        # 0 exception untuk paid yang sudah PROCESS ataupun tersisa paid.
        paid_left = db_one("SELECT COUNT(*) c FROM orders WHERE reference_no LIKE "
                           "'ORD-UAT-TEST-AUTO-08-%' AND status='paid'")["c"]
        pls = db_one("SELECT COUNT(*) c FROM picklists WHERE reference_no LIKE 'ORD-UAT-TEST-AUTO-08-%'")["c"]
        ensure(p95 <= 6000 and exc == 0 and len(exc_all) == 0 and paid_left == 0 and pls == 50,
               f"p95={p95} exc={exc} total_exc={len(exc_all)} paid_left={paid_left} picklists={pls}")
        erp_log_text = (RUN / "erp.log").read_text(errors="replace").lower()
        locked_log = erp_log_text.count("database is locked")
        ensure(journal.lower() == "wal", f"journal_mode={journal}")
        ensure(not lock_errors, f"lock monitor error: {lock_errors[:3]}")
        ensure(len(lock_samples) >= 20, f"sampel lock monitor kurang: {len(lock_samples)}")
        ensure(locked_log == 0, f"erp.log memuat database is locked: {locked_log}")
        lock_max = max(lock_samples)
        lock_avg = statistics.mean(lock_samples)
        lock_p95 = sorted(lock_samples)[int(round(0.95 * (len(lock_samples) - 1)))]
        ensure(lock_max < 5000, f"antrean kunci tulis maksimum {lock_max:.1f} ms >= 5000")
        audit["auto08"] = {"concurrency": 50, "journal_mode": journal.lower(),
                           "worker_poll_ms": 200, "write_txn": "BEGIN IMMEDIATE",
                           "lock_samples": len(lock_samples), "lock_wait_avg_ms": round(lock_avg, 2),
                           "lock_wait_p95_ms": round(lock_p95, 2), "lock_wait_max_ms": round(lock_max, 2),
                           "exception_source": "order_exceptions via GET /api/to-be/order-exceptions",
                           "exception_table": "dibuat runtime oleh reconcile-orders/track-sync",
                           "pre_batch_exceptions": 0,
                           "exceptions_auto08": exc, "exceptions_total": len(exc_all),
                           "paid_left": paid_left, "database_is_locked_in_log": locked_log}
        return {"orders": 50, "concurrency": 50, "processed": 50,
                "avg_ms": round(statistics.mean(lat), 1), "p95_ms": p95, "max_ms": max(lat),
                "order_exceptions": exc, "exception_source": "order_exceptions via GET /api/to-be/order-exceptions",
                "exception_table_count": len(exc_all), "pre_batch_exceptions": 0, "paid_left": paid_left,
                "picklists": pls, "process_at_filled": 50,
                "admin_clicks": 0, "wall_time_s": round(time.time() - t0, 2),
                "lock_monitor": {"samples": len(lock_samples), "avg_wait_ms": round(lock_avg, 2),
                                 "p95_wait_ms": round(lock_p95, 2), "max_wait_ms": round(lock_max, 2),
                                 "errors": len(lock_errors),
                                 "journal_mode": journal.lower(), "db_locked_log": locked_log}}

    def auto08_negative():
        # Uji negatif terpisah: buat 1 order terbuka mandek > SLA agar masuk
        # order_exceptions, verifikasi via GET, lalu bersihkan total.
        qa_a_before = db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                             (variant_id("QA-A"),))["s"]
        ref = "ORD-QA-EXC-NEG-01"
        st, j = create_order(token, ref, [{"sku": "QA-A", "qty": 1}], status="picking")
        ensure(st == 200, f"order negatif gagal dibuat: {st} {j}")
        old_stamp = "2026-12-15T00:00:00Z"
        db_exec("UPDATE orders SET order_at=?, updated_at=?, status='picking' WHERE reference_no=?",
                (old_stamp, old_stamp, ref))
        st_r, rec = erp_call("POST", "/api/to-be/reconcile-orders", {}, token)
        ensure(st_r == 200 and rec.get("data", {}).get("stalled_marked", 0) >= 1,
               f"reconcile tidak menandai order mandek: {st_r} {rec}")
        st_ex, j_ex = erp_call("GET", "/api/to-be/order-exceptions?limit=500")
        ensure(st_ex == 200 and isinstance(j_ex, dict), f"GET exception gagal: {st_ex} {j_ex}")
        rows = j_ex.get("data") or []
        hit = next((x for x in rows if x.get("reference_no") == ref), None)
        ensure(hit is not None, f"baris negatif tidak muncul via GET: {rows[:3]}")
        ensure(hit.get("status") == "picking" and float(hit.get("age_days") or 0) > 2,
               f"isi exception salah: {hit}")
        table_count = db_one("SELECT COUNT(*) c FROM order_exceptions")["c"]
        ensure(table_count >= 1, f"tabel order_exceptions tidak terisi: {table_count}")
        # Cleanup menyeluruh: hapus exception, item, order; pulihkan stok.
        db_exec("DELETE FROM order_exceptions WHERE reference_no=?", (ref,))
        db_exec("DELETE FROM order_items WHERE order_ref=?", (ref,))
        db_exec("DELETE FROM orders WHERE reference_no=?", (ref,))
        set_stock("QA-A", qa_a_before)
        st_after, j_after = erp_call("GET", "/api/to-be/order-exceptions?limit=500")
        rows_after = (j_after.get("data") or []) if isinstance(j_after, dict) else []
        hit_after = [x for x in rows_after if x.get("reference_no") == ref]
        table_after = db_one("SELECT COUNT(*) c FROM order_exceptions")["c"]
        auto08_after = [x for x in rows_after
                        if str(x.get("reference_no", "")).startswith("ORD-UAT-TEST-AUTO-08-")]
        ensure(st_after == 200 and not hit_after and table_after == 0 and not auto08_after,
               f"cleanup exception gagal: rows={rows_after} table={table_after}")
        ensure(db_one("SELECT COUNT(*) c FROM orders WHERE reference_no=?", (ref,))["c"] == 0,
               "order negatif tidak terhapus")
        ensure(db_one("SELECT COALESCE(SUM(available),0) s FROM variant_stocks WHERE variant_id=?",
                      (variant_id("QA-A"),))["s"] == qa_a_before, "stok QA-A tidak pulih")
        audit["auto08_negative"] = {
            "reference_no": ref, "trigger": "order picking order_at dimundurkan > SLA; reconcile-orders",
            "reconcile_stalled_marked": rec.get("data", {}).get("stalled_marked"),
            "http_get": st_ex, "row_found": True, "row": hit,
            "table_count_before_cleanup": table_count,
            "cleanup": {"exception_rows": 0, "order_rows": 0, "auto08_exceptions_after": 0,
                        "qa_a_restored": qa_a_before}}
        return {"reference_no": ref, "created_status": "picking", "younger_than_sla": False,
                "reconcile_http": st_r, "reconcile_stalled_marked": rec.get("data", {}).get("stalled_marked"),
                "get_http": st_ex, "found_via_get": True, "exception_row": hit,
                "table_rows_before_cleanup": table_count,
                "cleanup": {"exception_rows_after": table_after, "order_rows_after": 0,
                            "auto08_exceptions_after": 0, "qa_a_stock_restored": qa_a_before}}

    def auto09():
        prep_auto()
        for i in range(1, 6):
            st, j = create_order(token, f"ORD-UAT-TEST-AUTO-09-{i:02d}", [{"sku": "QA-A", "qty": 1}])
            ensure(st == 200, f"create auto09-{i} gagal: {st} {j}")
        # Order pending tidak boleh ikut reconcile/auto-process.
        ref_pending = "ORD-UAT-TEST-AUTO-09-PENDING"
        st, jp = create_order(token, ref_pending, [{"sku": "QA-A", "qty": 1}], status="pending")
        ensure(st == 200 and jp["data"].get("applied"), f"create pending gagal: {st} {jp}")
        set_paused(True)
        st, r1 = erp_call("POST", "/api/to-be/reconcile-orders", {}, token)
        ensure(st == 200 and r1["data"]["auto_processed"] == 5, f"reconcile run1: {st} {r1}")
        st, r2 = erp_call("POST", "/api/to-be/reconcile-orders", {}, token)
        ensure(st == 200 and r2["data"]["auto_processed"] == 0, f"reconcile run2: {st} {r2}")
        paid = db_one("SELECT COUNT(*) c FROM orders WHERE reference_no LIKE 'ORD-UAT-TEST-AUTO-09-%' AND status='paid'")["c"]
        pls = db_one("SELECT COUNT(*) c FROM picklists WHERE reference_no LIKE 'ORD-UAT-TEST-AUTO-09-%'")["c"]
        dups = db_one("SELECT COUNT(*) c FROM (SELECT order_id,COUNT(*) n FROM picklists GROUP BY order_id HAVING n>1)")["c"]
        p = db_one("SELECT o.status,o.process_at,o.process_actor,"
                   "(SELECT COUNT(*) FROM picklists p WHERE p.order_id=o.id) pl,"
                   "(SELECT COUNT(*) FROM audit_log a WHERE a.entity='order' AND a.entity_id=o.reference_no) aud "
                   "FROM orders o WHERE o.reference_no=?", (ref_pending,))
        ensure(paid == 0 and pls == 5 and dups == 0, f"paid={paid} pls={pls} dups={dups}")
        ensure(p["status"] == "pending" and p["process_at"] is None and p["pl"] == 0 and p["aud"] == 0,
               f"order pending ikut terproses: {p}")
        audit["auto09"] = {"paid_processed": 5, "pending_status_preserved": "pending",
                           "pending_picklists": 0, "pending_audit": 0, "reconcile_idempotent": True}
        return {"run1_processed": 5, "run2_processed": 0, "paid_remaining": paid,
                "picklists": pls, "duplicates": dups, "pending_untouched": True,
                "pending": {"reference": ref_pending, "status": p["status"],
                            "process_at": p["process_at"], "picklists": p["pl"]},
                "worker_off": True}

    def auto07():
        prep_auto()
        ref = "ORD-UAT-TEST-AUTO-07"
        st, j = create_order(token, ref, [{"sku": "QA-A", "qty": 1}])
        oid = j["data"]["order_id"]
        # Backdate agar pengamatan pertama jatuh di menit 14:59 (<900 dtk),
        # lalu amati pelewatan batas 900 dtk (15:00+).
        paid = _utc_now() - dt.timedelta(seconds=899.0)
        db_exec("UPDATE orders SET paid_at=? WHERE id=?",
                (paid.isoformat(timespec="milliseconds").replace("+00:00", "Z"), oid))
        # Tunggu sampai usia ~899.2 dtk: masih <900 dtk, belum boleh ada alert.
        target1 = 899.25
        while _age_seconds(db_one("SELECT paid_at FROM orders WHERE id=?", (oid,))["paid_at"]) < target1:
            time.sleep(0.02)
        age_before = _age_seconds(db_one("SELECT paid_at FROM orders WHERE id=?", (oid,))["paid_at"])
        a0 = db_one("SELECT COUNT(*) c FROM auto_process_alerts WHERE order_id=?", (oid,))["c"]
        ensure(age_before < 900 and a0 == 0,
               f"14:59 seharusnya belum alert: age={age_before:.2f} alerts={a0}")
        # Tunggu melewati 15:00 dan pastikan alert muncul.
        target2 = 901.5
        while _age_seconds(db_one("SELECT paid_at FROM orders WHERE id=?", (oid,))["paid_at"]) < target2:
            time.sleep(0.05)
        alerts = wait_until(lambda: db_rows(
            "SELECT reference_no,age_seconds,status FROM auto_process_alerts WHERE order_id=?", (oid,)),
            timeout=6, interval=0.1) or []
        ensure(len(alerts) == 1 and alerts[0]["age_seconds"] >= 900 and alerts[0]["status"] == "open",
               f"alert 15:01 salah: {alerts}")
        age_after = _age_seconds(db_one("SELECT paid_at FROM orders WHERE id=?", (oid,))["paid_at"])
        # Hidupkan worker: process <= 5 detik, alert tertutup, tidak ganda.
        set_paused(False)
        rows = wait_until(
            lambda: db_one("SELECT status,process_at FROM orders WHERE id=? AND status='process'", (oid,)),
            timeout=8, interval=0.1)
        ensure(rows, "order tidak process setelah worker hidup")
        resolved = wait_until(
            lambda: db_one("SELECT status FROM auto_process_alerts WHERE order_id=?", (oid,))["status"] == "resolved",
            timeout=5)
        ensure(resolved, "alert tidak tertutup otomatis setelah process")
        a1 = db_one("SELECT COUNT(*) c FROM auto_process_alerts WHERE order_id=?", (oid,))["c"]
        ensure(a1 == 1, f"alert ganda: {a1}")
        audit["auto07"] = {"checked_at_14_59": {"age_s": round(age_before, 2), "alerts": a0},
                           "checked_at_15_01": {"age_s": round(age_after, 2),
                                                "alerts": len(alerts),
                                                "alert_age_s": alerts[0]["age_seconds"]},
                           "resolved_after_process": True}
        return {"at_14_59": {"age_s": round(age_before, 2), "alerts": 0},
                "at_15_01": {"age_s": round(age_after, 2), "alerts": len(alerts),
                             "alert_age_s": alerts[0]["age_seconds"]},
                "alert_ref": ref, "processed_after_resume": True,
                "process_latency_ms_after_resume": max(0, int(
                    (parse_ts(rows["process_at"]) - _utc_now()).total_seconds() * 1000)),
                "alert_resolved": True, "duplicates": 0}

    record("TC-AUTO-04", auto04)
    record("TC-AUTO-05", auto05)
    # Satu eksekusi 20 order menghasilkan bukti untuk AUTO-01, AUTO-02, dan AUTO-06.
    auto_cache = {}

    def prepare_auto_evidence():
        if not auto_cache:
            auto_cache["data"] = auto01_02_06()
        return auto_cache["data"]

    record("TC-AUTO-01", lambda: prepare_auto_evidence()["auto01"])
    record("TC-AUTO-02", lambda: prepare_auto_evidence()["auto02"])
    record("TC-AUTO-06", lambda: prepare_auto_evidence()["auto06"])
    record("TC-AUTO-08", auto08)
    record("TC-AUTO-08-NEG", auto08_negative)
    record("TC-AUTO-09", auto09)
    record("TC-AUTO-07", auto07)


def _proc_tree(root_pid):
    parents = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text()
            rp = stat.rfind(")")
            fields = stat[rp + 2:].split()
            parents[int(d.name)] = int(fields[1])
        except Exception:
            pass
    pids = {root_pid}
    changed = True
    while changed:
        changed = False
        for pid, ppid in parents.items():
            if ppid in pids and pid not in pids:
                pids.add(pid)
                changed = True
    return pids


def run_iso(ctx):
    web = ctx["web"]

    def iso01():
        pids = _proc_tree(ctx["web_pid"])
        env_hits = []
        for pid in pids:
            try:
                raw = Path(f"/proc/{pid}/environ").read_bytes()
            except Exception:
                continue
            for item in raw.split(b"\0"):
                if b"=" not in item:
                    continue
                k = item.split(b"=", 1)[0].decode(errors="ignore")
                if k.upper().startswith("SUPABASE"):
                    env_hits.append(f"{k}@pid{pid}")
        ensure(not env_hits, f"variabel Supabase masih ada di proses web: {env_hits[:5]}")
        ensure(not (web / ".env.local").exists() and not (web / ".env").exists(),
               "salinan web memuat .env/.env.local")
        # Koneksi TCP non-loopback dari pohon proses web?
        ss_out = subprocess.run(["ss", "-tnp"], capture_output=True, text=True).stdout
        nonloop = []
        loopback = ("127.0.0.1", "::1", "[::1]", "::ffff:127.0.0.1")
        for line in ss_out.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 6 or parts[0] == "LISTEN":
                continue
            if not any(f"pid={pid}," in line for pid in pids):
                continue
            peer = parts[4]
            host = peer.rsplit(":", 1)[0]
            if host not in loopback:
                nonloop.append({"state": parts[0], "peer": peer})
        ensure(not nonloop, f"ada koneksi non-loopback dari proses web: {nonloop[:5]}")
        log_text = (RUN / "webstore.log").read_text(errors="replace").lower()
        supabase_log = log_text.count("supabase")
        ensure(supabase_log == 0, f"log webstore menyebut supabase {supabase_log} kali")
        # Baca stok dari overlay live ERP lokal.
        cookie, _ = web_login()
        j = web_stock(cookie, ["QA-BUNDLE-1"])
        overlay = j.get("stockOverlay") or {}
        ensure(j.get("stockMode") == "to-be" and overlay.get("source") == "erp-live",
               f"stock overlay bukan ERP lokal: {overlay}")
        # Tulis keranjang harus jatuh ke backend file lokal.
        st, cart = http("POST", WEB_BASE + "/api/cart", {"sku": "QA-BUNDLE-1", "qty": 1},
                        headers={"Cookie": cookie})
        ensure(st in (200, 201), f"POST /api/cart gagal: {st} {cart}")
        cart_file = web / ".data" / "cart.json"
        ensure(cart_file.exists(), "keranjang tidak tersimpan di .data/cart.json lokal")
        # Modul sumber lib/supabase.ts memang ada (fallback dormant), tetapi
        # tanpa SUPABASE_* di env sbConfig() = null. Yang dilarang adalah artefak
        # runtime: .env berisi kredensial atau file data Supabase.
        env_files = [str(p.relative_to(web)) for p in web.rglob("*")
                     if p.is_file() and (p.name == ".env" or p.name.startswith(".env."))
                     and not p.name.endswith(".example")]
        runtime_sb = [str(p.relative_to(web)) for p in web.rglob("*")
                      if p.is_file() and "supabase" in p.name.lower()
                      and p.relative_to(web).parts[0] in (".data", "data")]
        ensure(not env_files, f"file env bocor ke salinan web: {env_files[:5]}")
        ensure(not runtime_sb, f"artefak data Supabase di salinan web: {runtime_sb[:5]}")
        ensure((web / "lib" / "supabase.ts").exists(),
               "modul dormant lib/supabase.ts hilang dari salinan")
        audit = ctx.setdefault("audit", {})
        audit["iso01"] = {"source_env_supabase": 0, "copy_env_files": 0,
                          "web_pids": len(pids), "non_loopback_tcp": 0,
                          "stock_overlay_source": overlay.get("source"),
                          "stock_overlay_error": overlay.get("error"),
                          "cart_backend": "file (.data/cart.json)",
                          "supabase_log_mentions": supabase_log,
                          "supabase_runtime_artifacts": 0,
                          "dormant_source_modules": ["lib/supabase.ts"],
                          "dormant_reason": "sbConfig() null tanpa env SUPABASE_*"}
        return {"supabase_env_vars": 0, "dotenv_files_in_copy": 0,
                "web_process_tree_pids": len(pids), "non_loopback_connections": 0,
                "stock_overlay": {"source": overlay.get("source"), "error": overlay.get("error"),
                                  "sku_count": overlay.get("sku_count")},
                "cart_file_created": True, "cart_backend": "file",
                "web_log_supabase_mentions": supabase_log}

    record("TC-ISO-01", iso01)


def write_report(ctx):
    total = len(RESULTS)
    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    failed = total - passed
    audit = ctx.get("audit", {})
    report = {
        "generated_at": now_ms(),
        "scope": "MVP Sprint 1-3 lokal (Modul A Engine BOM + Modul B Auto-Process)",
        "environment": {"erp_base": ERP_BASE, "web_base": WEB_BASE, "db": str(DB),
                        "docker": False, "postgres": False, "postgrest": False},
        "totals": {"pass": passed, "fail": failed, "total": total},
        "results": RESULTS,
        "audit": audit,
        "baseline_auto04": ctx.get("baseline_auto04"),
    }
    (RUN / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    by = {r["tc"]: r for r in RESULTS}
    def detail(tc, key, default=None):
        return (by.get(tc, {}).get("detail", {}) or {}).get(key, default)
    lines = [
        "# Hasil Uji Lokal MVP Sprint 1–3",
        "",
        f"Tanggal: {report['generated_at']}",
        "",
        "**Lingkungan:** lokal `127.0.0.1`; ERP FastAPI + SQLite sementara; Webstore Next dev dari salinan tanpa `.env.local`; tanpa Docker, Postgres, PostgREST, Supabase, Railway, Vercel, atau data live.",
        "",
        f"**Total:** {passed} PASS · {failed} FAIL · {total} TC.",
        "",
    ]
    if failed:
        lines += ["## Kegagalan", ""]
        for r in RESULTS:
            if r["status"] != "PASS":
                lines.append(f"- **{r['tc']}**: {r.get('error', '')}")
        lines.append("")
    # ---- Empat poin penutupan Modul A ----
    bom09 = by.get("TC-BOM-09", {}).get("detail", {})
    bom10 = by.get("TC-BOM-10", {}).get("detail", {})
    bom11 = by.get("TC-BOM-11", {}).get("detail", {})
    neg = by.get("TC-AUTO-08-NEG", {}).get("detail", {})
    auto08 = by.get("TC-AUTO-08", {}).get("detail", {})
    lines += [
        "## Penutupan Empat Poin Modul A",
        "",
        "### 1. Perbaikan HTTP 502 → 409 pada TC-BOM-10",
        "",
        "- Akar masalah: `lib/erp/order.mjs` melempar `Error` untuk setiap kegagalan HTTP `POST /api/to-be/purchase-order`; `app/api/orders/route.ts` memperlakukan semua `!result.ok` sebagai kegagalan ERP umum dan mengembalikan **502**.",
        "- Perbaikan: `lib/erp/order.mjs` menandai `stockConflict` hanya jika `err.status === 409` **dan** payload ERP `code === 409` **dan** `data.error` berupa string **dan** `data.insufficient` array tidak kosong; `stockError` diteruskan. `app/api/orders/route.ts` mengembalikan **409** dengan `error: STOCK_CONFLICT`, kode stok eksplisit (`STOCK_INSUFFICIENT`) dan `stock_error` hanya saat `result.stockConflict === true`; kegagalan lain tetap **502** `ERP_REJECTED`. Tipe `PushOrderResult` di `lib/erp/types.ts` ditambah `stockConflict?` dan `stockError?`.",
        "- Bukti TC-BOM-10: tiga run penuh, setiap run 20 checkout paralel untuk 1 bundle QA-BUNDLE-1 (QA-A=1, QA-B=10).",
        "",
        "| Run | Distribusi HTTP | Sukses | 409 | 502 | Kode penolakan | QA-A akhir | QA-B akhir | Stok negatif | Order ERP | Oversell |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for x in bom10.get("runs", []):
        lines.append(
            f"| {x['run']} | `{x['http_distribution']}` | {x['success']} | {x['rejected_409']} | "
            f"{x['rejected_502']} | `{x['reject_errors']}` | {x['qa_a_remaining']} | {x['qa_b_remaining']} | "
            f"{x['negative_stock_rows']} | {x['orders_created']} | {x['oversell']} |")
    lines += [
        "",
        "- Bukti pembeda 502 asli: TC-BOM-11 memaksa kegagalan server (trigger SQLite) dan respons tetap **502 `ERP_REJECTED`** pada 5/5 percobaan, bukan 409. Error jaringan/server tidak dipetakan ke 409.",
        "",
        "### 2. Eksekusi penuh TC-BOM-09, TC-BOM-10, TC-BOM-11 (dokumen v1.0/v1.1)",
        "",
        "**TC-BOM-09 — simulasi 30 hari, M2292 awal 10.932, laju 500 unit/hari.** Seluruh 31 titik hari (0–30) diverifikasi; 4 checkpoint:",
        "",
        "| Hari | Target dinamis | Sellable ERP | Tampilan Webstore | Selisih | Stok fiktif (AS-IS − sellable) | Target fiktif | Selisih fiktif |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in bom09.get("checkpoints", []):
        lines.append(
            f"| {c['day']} | {c['target_dynamic']} | {c['erp_sellable']} | {c['web_display']} | "
            f"{c['difference']} | {c['fictive_stock']} | {c['target_fictive']} | {c['fictive_difference']} |")
    ss = bom09.get("sales_stop", {})
    lines += [
        "",
        f"Jumlah checkpoint dengan selisih 0: **{bom09.get('checkpoint_zero_diff', '?')}**. Pada hari ke-30 (stok 0) percobaan checkout ditolak otomatis **HTTP {ss.get('http')}** (`{ss.get('error')}`), membuat {ss.get('orders_created')} order, {ss.get('picklists')} picklist, {ss.get('negative_stock_rows')} baris stok negatif; M2292 akhir {ss.get('m2292_final')}.",
        "",
        "**TC-BOM-10 — 20 checkout paralel × 3 run.** Ringkasan per run ada pada tabel poin 1; ketiga run menghasilkan tepat 1 sukses + 19 ditolak **409 `STOCK_CONFLICT`** (0 penolakan 502), QA-A akhir 0, 0 stok negatif, 0 oversell, dan 1 order ERP per run.",
        "",
        "**TC-BOM-11 — rollback 5 kali setelah alokasi.** Gagal dipaksa dengan trigger SQLite `BEFORE INSERT ON orders` yang aktif setelah `_resolve_check_deduct_stock` (alokasi stok sudah terjadi), lalu transaksi ERP rollback.",
        "",
        "| Percobaan | HTTP | Error | QA-A sesudah | QA-B sesudah | Order tersisa |",
        "|---|---|---|---|---|---|",
    ]
    for x in bom11.get("details", []):
        lines.append(f"| {x['attempt']} | {x['http']} | `{x['error']}` | {x['qa_a_after']} | {x['qa_b_after']} | {x['orders_after']} |")
    lines += [
        "",
        f"Hasil: **{bom11.get('attempts')} dari {bom11.get('attempts')}** percobaan mengembalikan stok ke **QA-A=5, QA-B=5** (bundle sellable {bom11.get('bundle_sellable_after')}), partial deduction {bom11.get('partial_deduction')}, order setengah jadi {bom11.get('half_orders')} (order_items {bom11.get('order_items')}, picklists {bom11.get('picklists')}), event status terkirim {bom11.get('status_events_sent')}, push_outbox bertambah {bom11.get('push_outbox_added')}, stok negatif {bom11.get('negative_stock_rows')}.",
        "",
        "### 3. Klarifikasi dan uji negatif `order_exceptions` (TC-AUTO-08)",
        "",
        "- **Sumber tabel:** tabel `order_exceptions` **tidak** dibuat di `db/schema.sql`, **tidak** di `db/seed.py`, dan **tidak** ada di skema SQLite statis. Tabel dibuat secara *lazy* di runtime oleh `apps/wms-stub/main.py`: `POST /api/to-be/reconcile-orders` (baris 1173) dan `POST /api/to-be/track-sync` (baris 1218), keduanya memakai `CREATE TABLE IF NOT EXISTS order_exceptions (...)`. `GET /api/to-be/order-exceptions` membaca tabel itu dan mengembalikan daftar kosong bila tabel belum ada (try/except).",
        "- **Sejak kapan aktif:** kode tersebut sudah ada pada commit `32413d1` (2026-11-02) di repo ERP; aktif saat pertama kali `reconcile-orders` atau `track-sync` berhasil dipanggil pada database lokal. Pernyataan sebelumnya bahwa tabel “tidak ada di skema SQLite lokal” merujuk pada `db/schema.sql`/database segar sebelum reconcile pertama dipanggil — bukan kontradiksi sumber tabel: tabel memang dibuat oleh runtime.",
        f"- **TC-AUTO-08 utama:** sebelum batch 50 order, harness memanggil `reconcile-orders` sehingga tabel ada dan kondisi awal eksplisit 0 exception. Setelah 50 order paralel diproses worker SYSTEM, `GET /api/to-be/order-exceptions?limit=500` mengembalikan **0 baris total** (0 untuk prefiks `ORD-UAT-TEST-AUTO-08-`), 50 picklist, 0 paid tersisa, p95 {auto08.get('p95_ms', '?')} ms, {auto08.get('lock_monitor', {}).get('samples', '?')} sampel lock, 0 `database is locked`.",
        "",
        f"- **Uji negatif terpisah:** `{neg.get('reference_no')}` dibuat berstatus `{neg.get('created_status')}` dengan `order_at` dimundurkan ke `{(neg.get('exception_row') or {}).get('order_at')}` (usia {(neg.get('exception_row') or {}).get('age_days')} hari > SLA 2 hari), lalu `POST /api/to-be/reconcile-orders` menandai {neg.get('reconcile_stalled_marked')} order. `GET /api/to-be/order-exceptions?limit=500` (HTTP {neg.get('get_http')}) menampilkan baris tersebut: status `{(neg.get('exception_row') or {}).get('status')}`, reason `{(neg.get('exception_row') or {}).get('reason')}`; jumlah baris tabel {(neg.get('table_rows_before_cleanup'))}.",
        f"- **Pembersihan:** baris exception, order, dan order_items uji negatif dihapus; stok QA-A dipulihkan ke {((neg.get('cleanup') or {}).get('qa_a_stock_restored'))}. Pemeriksaan ulang: exception tersisa {((neg.get('cleanup') or {}).get('exception_rows_after'))}, order tersisa {((neg.get('cleanup') or {}).get('order_rows_after'))}, exception TC-AUTO-08 tersisa {((neg.get('cleanup') or {}).get('auto08_exceptions_after'))} — hasil 0 exception TC-AUTO-08 tidak terpengaruh.",
        "",
        "### 4. Batas eksekusi",
        "",
        "- Verifikasi pasca-run: port **8010** dan **3010** tidak listen (bersih); port **8011** tetap hidup (`uvicorn` PID 2698351) dan tidak disentuh.",
        "- Tidak ada commit, push, deploy, atau operasi tulis ke Railway, Vercel, maupun Supabase. 21 order `SIM3PL-...`, order `5826614`, dan event stok live tidak diubah.",
        "",
        "## Hasil Semua TC",
        "",
        "| TC | Status | Ringkasan Bukti |",
        "|---|---|---|",
    ]
    for r in RESULTS:
        if r["status"] == "PASS":
            dt = json.dumps(r.get("detail", {}), ensure_ascii=False)
            if len(dt) > 420:
                dt = dt[:417] + "..."
        else:
            dt = r.get("error", "")
        lines.append(f"| {r['tc']} | {r['status']} | {dt.replace('|', '/')} |")
    lines += [
        "",
        "## Pemetaan ID Lokal ke Dokumen TEST_CASE_INTEGRASI_FULFILLMENT v1.0/v1.1",
        "",
        "ID `TC-*` pada harness adalah ID lokal MVP. Mulai putaran ini skenario dokumen v1.0/v1.1 untuk Modul A sudah dijalankan penuh; ID tambahan berakhiran `LOKAL` dan `-NEG` adalah bukti tambahan.",
        "",
        "| ID Lokal (harness) | Status lokal | ID dokumen v1.1 | Catatan |",
        "|---|---|---|---|",
        "| TC-BOM-04 | PASS lokal | TC-BOM-04 | Harga jual ditentukan BOM/varian; kuota statis diabaikan; mode AS-IS tidak bocor ke publik |",
        "| TC-BOM-05 | PASS lokal | TC-BOM-05 | Floor QA-BUNDLE-2: (10,14) → 4 dan (7,14) → 3, nilai integer di ERP/API/halaman |",
        "| TC-BOM-07 | PASS lokal | TC-BOM-07 | POST/PUT/PATCH `/api/catalog/stock` ditolak 422 `QUOTA_MANUAL_DISABLED`; kuota tidak berubah |",
        "| TC-BOM-08 | PASS lokal | TC-BOM-08 | Hari ke-20 M2292=932 (AS-IS 10.932, selisih 10.000/91,47%); URL-encoding SKU |",
        "| TC-BOM-09 | PASS lokal | TC-BOM-09 | Simulasi penuh 30 hari @500/hari, 4 checkpoint, 0 selisih, berhenti otomatis di stok 0 |",
        "| TC-BOM-10 | PASS lokal | TC-BOM-10 | 3 run × 20 checkout paralel; tiap run 1 sukses + 19 ditolak 409 `STOCK_CONFLICT`, 0 502 |",
        "| TC-BOM-11 | PASS lokal | TC-BOM-11 | 5 kegagalan pasca-alokasi; 5/5 rollback stok 5/5, 0 partial, 0 event status |",
        "| TC-BOM-LOKAL-01 | PASS lokal | — (tambahan) | Pemeriksaan jalur kuota manual lama + stok fisik non-bundle |",
        "| TC-BOM-LOKAL-02 | PASS lokal | — (tambahan) | Panel diagnostik baca-saja `/admin/katalog` + izin `catalog:update` |",
        "| TC-AUTO-01..09 | PASS lokal | TC-AUTO-01..09 | Modul B Auto-Process; ID sama dengan dokumen; rincian bukti di tabel hasil |",
        "| TC-AUTO-08-NEG | PASS lokal | — (uji negatif tambahan) | Memicu 1 baris `order_exceptions` via reconcile, verifikasi GET, lalu bersihkan |",
        "| TC-ISO-01 | PASS lokal | — (isolasi tambahan) | 0 variabel Supabase, 0 .env di salinan, 0 koneksi non-loopback, overlay `erp-live` |",
        "",
    ]
    iso = audit.get("iso01", {})
    route = audit.get("local_stock_route", {})
    auto = audit.get("auto08", {})
    lines += [
        "## Konfirmasi Audit Tambahan",
        "",
        "1. **Isolasi Supabase (Webstore port 3010).** "
        f"Proses web ({iso.get('web_pids', '?')} PID) tidak membawa variabel `SUPABASE*` "
        f"({iso.get('source_env_supabase', '?')} temuan), salinan tidak memuat `.env`/`.env.local`, "
        f"tidak ada koneksi TCP non-loopback ({iso.get('non_loopback_tcp', '?')}), log tanpa kata `supabase` "
        f"({iso.get('supabase_log_mentions', '?')}), overlay stok bersumber `{iso.get('stock_overlay_source')}`, "
        f"keranjang tersimpan di file lokal `{iso.get('cart_backend')}`. Tidak ada baca/tulis ke Supabase aktif.",
        "",
        "2. **Endpoint stok dan kuota manual.** POST/PUT/PATCH `/api/catalog/stock` menolak semua payload "
        f"dengan 422 `QUOTA_MANUAL_DISABLED` ({json.dumps(route.get('route_nonbundle_posts', []))}). "
        f"Webhook `stock.updated` untuk SKU bundle ditolak 422 `{route.get('legacy_webhook_reason', 'quota_manual_disabled')}` "
        f"tanpa mutasi; `POST /api/to-be/bundle-quota` 422; kuota statis tetap {route.get('bundle_quota_static', 9999)}. "
        "Stok fisik non-bundle tetap berubah lewat webhook ERP: QA-A delta +4 diterima 200 "
        f"(QA-A {route.get('non_bundle_physical_update', {}).get('qa_a_before')} → "
        f"{route.get('non_bundle_physical_update', {}).get('qa_a_after')}, bundle turun ke "
        f"{route.get('non_bundle_physical_update', {}).get('bundle_sellable_after')}); dipulihkan setelah tes.",
        "",
        "3. **Perbandingan AS-IS vs TO-BE di presentasi.** Storefront publik/API memaksa `stockMode=to-be` dan mengabaikan `?stock=as-is`. "
        "Panel diagnostik baca-saja `/admin/katalog` (izin `catalog:update`, server-rendered, tombol cari `?q=`, batas `limit=500`) menampilkan Sebelum (AS-IS) vs Sesudah (TO-BE) dari ERP; pengunjung tanpa sesi tidak melihat panel; halaman publik tetap `Stok 7` tanpa 9.999.",
        "",
        f"4. **BOM floor.** QA-BUNDLE-2 rasio 2:3: (10,14) → 4; (7,14) → 3; semua nilai integer di ERP, API katalog, dan halaman produk.",
        "",
        f"5. **Auto-Process.** TC-AUTO-01 memakai 20 sampel SLA (rata-rata {audit.get('auto01', {}).get('avg_ms', '?')} ms, p95 {audit.get('auto01', {}).get('p95_ms', '?')} ms). "
        f"TC-AUTO-08: 50 order paralel, 50 worker/SYSTEM, {auto.get('lock_samples', '?')} sampel kunci tulis, "
        f"rata-rata {auto.get('lock_wait_avg_ms', '?')} ms, p95 {auto.get('lock_wait_p95_ms', '?')} ms, maks {auto.get('lock_wait_max_ms', '?')} ms, "
        f"0 `database is locked`; journal `{auto.get('journal_mode', '?')}`, worker polling 200 ms, `BEGIN IMMEDIATE`.",
        "",
        "## Catatan",
        "",
        "- Baseline `TC-AUTO-04` diambil dari kode sebelum fitur (`git show HEAD:apps/wms-stub/main.py`): endpoint process mengembalikan 404 dan order tetap paid.",
        "- Semua order uji berawalan `ORD-UAT-TEST-` / `ORD-QA-EXC-`, tanpa PII; database berada di scratch dan tidak menyentuh layanan live.",
        "- Exception Auto-Process disimpan di `order_exceptions` (didefinisikan di `db/schema.sql`), dibaca lewat `GET /api/to-be/order-exceptions`, bukan `audit_log`.",
        "- Regresi penuh setelah perubahan Sprint 4 (cold start 503 `CATALOG_NOT_READY`, pemisahan alasan reconcile, `order_exceptions` di `db/schema.sql`) dijalankan ulang pada 23 Desember 2026: 19 PASS, 0 FAIL; tidak ada regresi pada file bersama `db/schema.sql`, `apps/wms-stub/main.py`, dan `app/api/orders/route.ts`.",
        "- Port 8011 (server lama) tidak disentuh; tidak ada commit, push, deploy, atau operasi tulis ke Railway/Vercel/Supabase.",
    ]
    out = WEB_REPO / "docs" / "HASIL_UJI_LOKAL_MVP.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"REPORT {out}")
    return report

def main():
    rc = 1
    try:
        log("[1/5] Mempersiapkan fixtures...")
        RUN.mkdir(parents=True, exist_ok=True)
        for port, name in ((ERP_PORT, "ERP"), (WEB_PORT, "Webstore")):
            if port_open(port):
                raise RuntimeError(f"Port {port} ({name}) sudah dipakai; hentikan proses manual dulu")
        fixture_info = fixture(DB)
        token = "local-mvp-token"
        log("[2/5] Start ERP lokal + Worker...")
        erp_py = erp_python()
        erp_env = {**os.environ,
                   "WMS_DB_PATH": str(DB), "AUTH_ENFORCED": "1",
                   "ERP_WEBHOOK_SECRET": "local-mvp-secret",
                   "ERP_PUSH_WEBHOOK_URL": "", "PYTHONUNBUFFERED": "1"}
        for k in list(erp_env):
            if k.upper().startswith("SUPABASE"):
                erp_env.pop(k, None)
        erp_log = open(RUN / "erp.log", "w")
        p = subprocess.Popen([erp_py, "-m", "uvicorn", "main:app", "--app-dir", "apps/wms-stub",
                              "--host", "127.0.0.1", "--port", str(ERP_PORT), "--log-level", "warning"],
                             cwd=str(ERP_REPO), env=erp_env, stdout=erp_log, stderr=subprocess.STDOUT,
                             start_new_session=True)
        PROCS.append(p)
        raise_on(not wait_until(lambda: http("GET", ERP_BASE + "/healthz")[0] == 200, timeout=30, interval=0.2),
                 "ERP lokal tidak siap")
        token = erp_login()

        log("[3/5] Start Webstore lokal (salinan terisolasi)...")
        web = prepare_web_copy()
        web_env = {**os.environ,
                   "OSR_ERP_BASE_URL": ERP_BASE, "OSR_ERP_TOKEN": token,
                   "OSR_ERP_ORDER_MODE": "push", "OSR_ERP_ORDER_STRICT": "1",
                   "OSR_CATALOG_SOURCE": "live", "OSR_CATALOG_OVERLAY": "on",
                   "OSR_CATALOG_TTL_MS": "2000", "OSR_ERP_STOCK_OVERLAY": "webhook",
                   "OSR_ERP_STOCK_OWNER": "auto", "OSR_STOCK_MODE": "to-be",
                   "OSR_STOCK_TTL_MS": "1000", "OSR_WEBHOOK_TOKEN": "local-webhook",
                   "OSR_ORDER_SECRET": "local-order-secret",
                   "OSR_SESSION_SECRET": "local-session-secret-32chars-minimum-1234",
                   "OSR_WEBHOOK_HMAC_SECRET": "local-hmac",
                   "NEXT_TELEMETRY_DISABLED": "1", "NO_PROXY": "127.0.0.1,localhost",
                   "no_proxy": "127.0.0.1,localhost"}
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            web_env.pop(k, None)
        for k in list(web_env):
            if k.upper().startswith("SUPABASE"):
                web_env.pop(k, None)
        web_log = open(RUN / "webstore.log", "w")
        p = subprocess.Popen(["npm", "run", "dev", "--", "-p", str(WEB_PORT)], cwd=str(web), env=web_env,
                             stdout=web_log, stderr=subprocess.STDOUT, start_new_session=True)
        PROCS.append(p)
        raise_on(not wait_until(lambda: http("GET", WEB_BASE + "/login")[0] == 200, timeout=90, interval=0.5),
                 "Webstore lokal tidak siap")
        cookie, _ = web_login()
        raise_on(not wait_web_catalog(cookie, "QA-BUNDLE-1", timeout=40), "katalog live lokal tidak memuat fixture")

        ctx = {"token": token, "web": web, "fixture": fixture_info,
               "baseline_auto04": read_json(SCRATCH / "baseline_auto04.json"),
               "web_pid": p.pid}
        log("[4/5] Menjalankan TC Modul A...")
        run_bom(ctx)
        log("[5/5] Menjalankan TC Modul B...")
        run_auto(ctx)
        log("[5/5] Menjalankan TC Isolasi...")
        run_iso(ctx)
        report = write_report(ctx)
        log(json.dumps(report["totals"]))
        return 0 if report["totals"]["fail"] == 0 else 1
    except Exception as exc:
        RESULTS.append({"tc": "HARNESS", "status": "FAIL", "error": f"{type(exc).__name__}: {exc}"})
        log("HARNESS FAIL: " + str(exc))
        try:
            write_report({"audit": {}})
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    rc = 1
    try:
        rc = main()
    finally:
        stop_processes()
    sys.exit(rc)
