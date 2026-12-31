#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Harness lokal Increment Sprint 4 (webhook HMAC, resi 3PL, enam objek kendali).

Hanya loopback 127.0.0.1: ERP 8010 + Webstore 3010, SQLite sementara, tanpa
Docker/Postgres/PostgREST/Supabase dan tanpa koneksi jaringan keluar.
Output: JSON hasil di scratch + snake_case detail untuk disusun ke laporan.
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import glob
import hashlib
import hmac
import http.cookiejar as cookiejar
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ERP_REPO = Path("/home/octarine/projects/BPI-Simulation-ERP")
WEB_REPO = Path("/home/octarine/BPI-Simulation-Webstore")
SCRATCH = Path("/home/octarine/.hermes/cache/scratch/mandiri/local-sprint4")
RUN = SCRATCH / "run"
DB = RUN / "wms.db"
ERP_PORT, WEB_PORT = 8010, 3010
ERP_BASE, WEB_BASE = f"http://127.0.0.1:{ERP_PORT}", f"http://127.0.0.1:{WEB_PORT}"
HMAC_SECRET = "local-sprint4-hmac-secret"
WEBHOOK_TOKEN = "local-sprint4-webhook-token"
CRON_SECRET = "local-sprint4-cron-secret"
PROCS: list[subprocess.Popen] = []
RESULTS: list[dict] = []
OBSERVATIONS: dict = {}


def log(msg):
    print(msg, flush=True)


def now_iso(offset_s=0.0):
    t = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=offset_s)
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def ensure(cond, msg="assertion failed"):
    if not cond:
        raise AssertionError(msg)


def http_raw(method, url, raw=None, headers=None, timeout=30.0):
    req = urllib.request.Request(url, data=raw, method=method,
                                 headers=headers or {"Content-Type": "application/json"})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(req, timeout=timeout) as r:
            txt = r.read().decode(errors="replace")
            try:
                return r.status, json.loads(txt)
            except Exception:
                return r.status, txt
    except urllib.error.HTTPError as e:
        txt = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(txt)
        except Exception:
            return e.code, txt


def http(method, url, body=None, headers=None, timeout=30.0):
    raw = json.dumps(body).encode() if body is not None else None
    return http_raw(method, url, raw, {"Content-Type": "application/json", **(headers or {})}, timeout)


def http_full(method, url, body=None, headers=None, timeout=30.0):
    """Seperti http(), tetapi juga mengembalikan header respons (kunci huruf kecil)."""
    raw = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=raw, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(req, timeout=timeout) as r:
            status, hdrs, txt = r.status, r.headers, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        status, hdrs, txt = e.code, e.headers, e.read().decode(errors="replace")
    try:
        parsed = json.loads(txt)
    except Exception:
        parsed = txt
    return status, parsed, {str(k).lower(): str(v) for k, v in hdrs.items()}


def erp_call(method, path, body=None, token=None):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    return http(method, ERP_BASE + path, body, h, timeout=30)


def erp_login():
    st, j = erp_call("POST", "/api/auth/login", {"username": "admin", "password": os.environ.get("OSR_ERP_ADMIN_PASSWORD", "")})
    ensure(st == 200 and j.get("data", {}).get("token"), f"login ERP gagal {st} {j}")
    return j["data"]["token"]


def web_login():
    cj = cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                     urllib.request.HTTPCookieProcessor(cj))
    req = urllib.request.Request(WEB_BASE + "/api/auth/login",
                                 data=json.dumps({"email": "katalog@octarine.test",
                                                  "password": os.environ.get("OSR_SEED_KATALOG_PASSWORD", "")}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with op.open(req, timeout=30) as r:
        ensure(r.status == 200, f"login Webstore gagal {r.status}")
    cookie = "; ".join(f"{c.name}={c.value}" for c in cj)
    return cookie, op


def erp_python():
    cands = [sys.executable]
    for pat in ("/home/octarine/.hermes/tools/python-*/bin/python3",
                "/home/octarine/.hermes/installs/*/environments/*/venv/bin/python3"):
        cands += sorted(glob.glob(pat))
    for c in cands:
        try:
            if subprocess.run([c, "-c", "import fastapi,uvicorn,httpx"],
                              capture_output=True, timeout=10).returncode == 0:
                return c
        except Exception:
            pass
    raise RuntimeError("Python fastapi+uvicorn+httpx tidak ditemukan")


def port_open(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def clean_child_env(extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SUPABASE")}
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env.pop(k, None)
    env.update({"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"})
    env.update(extra)
    return env


def wait_until(fn, timeout=30, interval=0.2):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception as exc:
            last = exc
        time.sleep(interval)
    if last:
        raise last
    return None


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


def start_stack():
    RUN.mkdir(parents=True, exist_ok=True)
    # seed fresh SQLite + fixture (fixture mematikan worker auto-process)
    seed_py = erp_python()
    r = subprocess.run([seed_py, "db/seed.py", str(DB)], cwd=str(ERP_REPO),
                       capture_output=True, text=True, timeout=120)
    ensure(r.returncode == 0, f"seed gagal: {r.stderr[-500:]}")
    from importlib.machinery import SourceFileLoader
    fx = SourceFileLoader("mvp_fixture", str(WEB_REPO / "scripts" / "local-mvp-fixture.py")).load_module()
    fx.build(str(DB), str(ERP_REPO))

    erp_env = clean_child_env({
        "WMS_DB_PATH": str(DB), "AUTH_ENFORCED": "1",
        "ERP_WEBHOOK_SECRET": HMAC_SECRET, "ERP_PUSH_WEBHOOK_SECRET": HMAC_SECRET,
        "ERP_PUSH_WEBHOOK_URL": f"{WEB_BASE}/api/webhooks/wms",
        "ERP_PUSH_TOKEN": WEBHOOK_TOKEN, "PYTHONUNBUFFERED": "1",
    })
    erp_log = open(RUN / "erp.log", "w")
    p = subprocess.Popen([seed_py, "-m", "uvicorn", "main:app", "--app-dir", "apps/wms-stub",
                          "--host", "127.0.0.1", "--port", str(ERP_PORT), "--log-level", "warning"],
                         cwd=str(ERP_REPO), env=erp_env, stdout=erp_log,
                         stderr=subprocess.STDOUT, start_new_session=True)
    PROCS.append(p)
    ensure(wait_until(lambda: http("GET", ERP_BASE + "/healthz")[0] == 200, 40, 0.2),
           "ERP lokal tidak siap")

    token = erp_login()
    web = prepare_web_copy()
    web_env = clean_child_env({
        "OSR_ERP_BASE_URL": ERP_BASE, "OSR_ERP_TOKEN": token,
        "OSR_ERP_ORDER_MODE": "push", "OSR_ERP_ORDER_STRICT": "1",
        "OSR_CATALOG_SOURCE": "live", "OSR_CATALOG_OVERLAY": "on",
        "OSR_CATALOG_TTL_MS": "2000", "OSR_ERP_STOCK_OVERLAY": "webhook",
        "OSR_ERP_STOCK_OWNER": "auto", "OSR_STOCK_MODE": "to-be",
        "OSR_STOCK_TTL_MS": "1000", "OSR_ERP_STATUS_TTL_MS": "0",
        "OSR_WEBHOOK_TOKEN": WEBHOOK_TOKEN, "OSR_ORDER_SECRET": "local-order-secret",
        "OSR_SESSION_SECRET": "local-session-secret-32chars-minimum-1234",
        "OSR_WEBHOOK_HMAC_SECRET": HMAC_SECRET, "OSR_WEBHOOK_HMAC_MODE": "enforce",
        "OSR_CART_REAP_TOKEN": CRON_SECRET, "CRON_SECRET": CRON_SECRET,
        "NEXT_TELEMETRY_DISABLED": "1",
    })
    web_log = open(RUN / "webstore.log", "w")
    wp = subprocess.Popen(["npm", "run", "dev", "--", "-p", str(WEB_PORT)], cwd=str(web),
                          env=web_env, stdout=web_log, stderr=subprocess.STDOUT,
                          start_new_session=True)
    PROCS.append(wp)
    ensure(wait_until(lambda: http("GET", WEB_BASE + "/login")[0] == 200, 120, 0.5),
           "Webstore lokal tidak siap")
    return token, web


def stop_stack():
    for p in reversed(PROCS):
        if p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
            except Exception:
                pass
    time.sleep(1)
    for p in reversed(PROCS):
        if p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGKILL)
            except Exception:
                pass
    PROCS.clear()


# ---------------------------------------------------------------- DB helpers
def db_conn():
    c = sqlite3.connect(str(DB), timeout=30)
    c.row_factory = sqlite3.Row
    return c


def db_one(sql, args=()):
    c = db_conn()
    try:
        return c.execute(sql, args).fetchone()
    finally:
        c.close()


def db_all(sql, args=()):
    c = db_conn()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def db_exec(sql, args=()):
    c = db_conn()
    try:
        c.execute(sql, args)
        c.commit()
    finally:
        c.close()


def set_stock(a=100, b=100):
    for sku, qty in (("QA-A", a), ("QA-B", b)):
        db_exec("UPDATE variant_stocks SET available=? WHERE variant_id IN "
                "(SELECT id FROM product_variants WHERE sku=?)", (qty, sku))


def stock_of(sku):
    r = db_one("SELECT COALESCE(SUM(vs.available),0) q FROM variant_stocks vs "
               "JOIN product_variants pv ON pv.id=vs.variant_id WHERE pv.sku=?", (sku,))
    return int(r["q"])


def insert_order(ref, status="sent", awb="", order_at=None, sent_at=None,
                 actor="QA", qty_bundle=1):
    order_at = order_at or now_iso()
    c = db_conn()
    try:
        c.execute("INSERT INTO orders (reference_no, status, order_at, updated_at, awb, sent_at, "
                  "status_actor, created_at, channel_id, customer_name) "
                  "VALUES (?,?,?,?,?,?,?,?,1,?)",
                  (ref, status, order_at, order_at, awb, sent_at, actor, order_at, "QA Sprint4"))
        c.commit()
    finally:
        c.close()


def order_row(ref):
    return db_one("SELECT * FROM orders WHERE reference_no=?", (ref,))


# ------------------------------------------------------------ webhook helpers
def canonical(event_id, ref, prev, curr, ts=None, delivery=None, awb=None, updated_by="qa-sprint4"):
    return {
        "event_id": event_id, "event": "order.status_updated",
        "timestamp": ts or now_iso(), "delivery_timestamp": delivery or now_iso(),
        "order_ref": ref, "wms_order_id": "WMS-" + ref, "channel": "webstore",
        "previous_status": prev, "current_status": curr,
        "courier": {"name": "SICEPAT", "service": "REG", "tracking_number": awb or ""},
        "updated_by": updated_by,
    }


def sign_raw(raw, secret=HMAC_SECRET):
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def raw_of(payload, separators=(",", ":")):
    return json.dumps(payload, ensure_ascii=False, separators=separators).encode()


def post_hook(payload_or_raw, receiver="erp", secret=HMAC_SECRET, signature=None,
              with_header=True, raw=None):
    rawb = raw if raw is not None else raw_of(payload_or_raw)
    path = "/api/webhooks/erp/events" if receiver == "erp" else "/api/webhooks/wms"
    headers = {"Content-Type": "application/json"}
    if with_header:
        headers["X-Perpack-Signature"] = signature if signature is not None else sign_raw(rawb, secret)
    st, j = http_raw("POST", WEB_BASE + path, rawb, headers, timeout=30)
    body = j if isinstance(j, dict) else {"text": str(j)[:200]}
    body["_http"] = st
    return st, body


def hook_code(body):
    msg = body.get("msg") if isinstance(body, dict) else None
    if isinstance(msg, dict):
        return msg.get("id") or msg.get("en") or ""
    return body.get("error") or body.get("code") or ""


def get_events(receiver="erp", limit=5000):
    if receiver == "erp":
        st, j = http("GET", WEB_BASE + f"/api/webhooks/erp/events?limit={limit}")
        ensure(st == 200, f"GET events erp {st} {j}")
        return j.get("events", []), j
    st, j = http("GET", WEB_BASE + f"/api/webhooks/wms?limit={limit}",
                 headers={"Authorization": f"Bearer {WEBHOOK_TOKEN}"})
    ensure(st == 200, f"GET events wms {st} {j}")
    return j.get("events", []), j


def checkout(cookie, qty=1, ref_hint=""):
    set_stock(100, 100)
    st, j = http("POST", WEB_BASE + "/api/orders", {
        "items": [{"sku": "QA-BUNDLE-1", "qty": qty}],
        "customer": {"name": "QA Sprint4", "phone": "081200000004", "address": "Jl. Loopback 4"},
        "shipping": {"courier": "SICEPAT", "service": "REG"},
        "idempotency_key": f"sp4-{ref_hint or ref_hint}-{time.time_ns()}",
    }, headers={"Cookie": cookie}, timeout=40)
    ensure(st == 200 and j.get("ref"), f"checkout gagal {st} {j}")
    return j["ref"], j.get("token", ""), j


def web_order(cookie, ref, token=""):
    q = f"?k={urllib.parse.quote(token)}" if token else ""
    st, j = http("GET", WEB_BASE + f"/api/orders/{urllib.parse.quote(ref)}{q}",
                 headers={"Cookie": cookie}, timeout=30)
    return st, j


def tracking_http(cookie, ref, token=""):
    q = f"?k={urllib.parse.quote(token)}" if token else ""
    st, j = http_raw("GET", WEB_BASE + f"/order/{urllib.parse.quote(ref)}/track{q}", None,
                     {"Cookie": cookie}, timeout=30)
    return st, j if isinstance(j, str) else json.dumps(j)


def record(tc, title, fn):
    t0 = time.time()
    try:
        detail = fn()
        RESULTS.append({"tc": tc, "title": title, "status": "PASS",
                        "duration_s": round(time.time() - t0, 2), "detail": detail})
        log(f"PASS {tc}")
    except Exception as exc:
        RESULTS.append({"tc": tc, "title": title, "status": "FAIL",
                        "duration_s": round(time.time() - t0, 2),
                        "error": f"{type(exc).__name__}: {exc}"})
        log(f"FAIL {tc}: {type(exc).__name__}: {exc}")


# ------------------------------------------------------------------- tests
def run_tests(ctx):
    token, cookie, op = ctx["token"], ctx["cookie"], ctx["op"]

    def tc_clean():
        fresh = RUN / "fresh-schema.db"
        if fresh.exists():
            fresh.unlink()
        c = sqlite3.connect(str(fresh))
        c.executescript((ERP_REPO / "db" / "schema.sql").read_text())
        c.commit()
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        c.close()
        st, j = erp_call("GET", "/api/to-be/order-exceptions", token=token)
        ensure(st == 200, f"order-exceptions clean DB {st} {j}")
        ensure("order_exceptions" in tables, "order_exceptions tidak ada di schema.sql")
        ensure("shipment_exceptions" in tables and "shipment_alerts" in tables,
               "tabel shipment tidak lengkap di schema.sql")
        return {"fresh_schema_has_order_exceptions": True,
                "order_exceptions_http": st,
                "note": "GET order-exceptions berhasil sebelum rekonsiliasi pertama"}
    record("TC-CLEAN-01", "order_exceptions tersedia dari db/schema.sql", tc_clean)

    def tc_wh01():
        payload = canonical("WH01-ERP", "WH01-ERP-1", "paid", "process")
        st1, j1 = post_hook(payload, "erp")
        payload2 = canonical("WH01-WMS", "WH01-WMS-1", "paid", "process")
        st2, j2 = post_hook(payload2, "wms")
        ensure(st1 in (200, 202), f"ERP valid {st1} {j1}")
        ensure(st2 in (200, 202), f"WMS valid {st2} {j2}")
        ev, _ = get_events("erp")
        stored = next((e for e in ev if e.get("event_id") == "WH01-ERP"), None)
        ensure(stored and stored.get("signature_verified") is True, "signature_verified tidak true")
        return {"erp_http": st1, "wms_http": st2, "signature_verified": True}
    record("TC-WH-01", "Payload valid bertanda tangan diterima 200/202 di dua receiver", tc_wh01)

    def tc_wh02():
        result = []
        for i in range(3):
            p = canonical(f"WH02-{i}", f"WH02-{i}", "paid", "process")
            st, j = post_hook(p, "erp", with_header=False)
            ensure(st == 401, f"ERP tanpa signature #{i} -> {st} {j}")
            st2, j2 = post_hook(canonical(f"WH02-W{i}", f"WH02-W{i}", "paid", "process"),
                                "wms", with_header=False)
            ensure(st2 == 401, f"WMS tanpa signature #{i} -> {st2} {j2}")
            result.append({"erp": st, "wms": st2})
        return {"attempts": result, "all_401": True, "total": 6}
    record("TC-WH-02", "Tolak permintaan tanpa signature (401)", tc_wh02)

    def tc_wh03():
        base = canonical("WH03-BASE", "WH03-BASE", "paid", "process")
        rawb = raw_of(base)
        good = sign_raw(rawb)
        variants = [
            ("wrong_digest", {"signature": "sha256=" + "0" * 64}),
            ("malformed", {"signature": "sha256=not-hex"}),
            ("truncated", {"signature": good[:-8]}),
            ("body_tampered", {"raw": rawb[:-2] + b' }', "signature": good}),
            ("wrong_secret", {"secret": "secret-salah"}),
            ("prefix_missing", {"signature": good.split("=", 1)[1]}),
            ("base64", {"signature": "sha256=" + __import__("base64").b64encode(bytes.fromhex(good.split("=", 1)[1])).decode()}),
            ("uppercase", {"signature": "sha256=" + good.split("=", 1)[1].upper()}),
            ("signed_other_body", {"raw": raw_of({**base, "order_ref": "WH03-OTHER"})}),
        ]
        got = []
        for name, spec in variants:
            raw = spec.get("raw", rawb)
            sig = spec.get("signature")
            if sig is None:
                sig = sign_raw(raw, spec.get("secret", HMAC_SECRET))
                if name == "signed_other_body":
                    sig = good
            st, j = post_hook(None, "erp", raw=raw, signature=sig)
            ensure(st == 401, f"variasi {name} -> {st} {j}")
            got.append({"case": name, "http": st})
        return {"variations": got, "count": len(got), "all_401": True}
    record("TC-WH-03", "Tolak 9 variasi signature/body/secret salah", tc_wh03)

    def tc_wh04():
        payload = canonical("WH04-RAW", "WH04-RAW", "paid", "process")
        rawb = json.dumps(payload, indent=2).encode()
        st, j = post_hook(None, "erp", raw=rawb, signature=sign_raw(rawb))
        ensure(st in (200, 202), f"raw asli ditolak {st} {j}")
        reser = json.dumps(payload, separators=(",", ":")).encode()
        st2, j2 = post_hook(None, "erp", raw=reser, signature=sign_raw(rawb))
        ensure(st2 == 401, f"re-serialisasi diterima {st2} {j2}")
        stale = canonical("WH04-STALE", "WH04-STALE", "paid", "process", ts=now_iso(), delivery=now_iso(-420))
        st3, j3 = post_hook(stale, "erp")
        ensure(st3 == 409 and "STALE_DELIVERY" in str(j3), f"stale delivery {st3} {j3}")
        retry = canonical("WH04-RETRY", "WH04-RETRY", "paid", "process",
                          ts=now_iso(-380), delivery=now_iso())
        st4, j4 = post_hook(retry, "erp")
        ensure(st4 in (200, 202), f"retry timestamp lama ditolak {st4} {j4}")
        return {"raw_accepted": st, "reserialized_rejected": st2,
                "stale_delivery": st3, "old_timestamp_retry_accepted": st4}
    record("TC-WH-04", "HMAC atas raw body dan batas 6 menit hanya delivery_timestamp", tc_wh04)

    def tc_wh05():
        p = canonical("WH05-IDEM", "WH05-IDEM", "paid", "process")
        rawb = raw_of(p)
        codes = []
        for _ in range(5):
            st, j = post_hook(None, "erp", raw=rawb, signature=sign_raw(rawb))
            codes.append(st)
            ensure(st in (200, 202), f"idempoten status {st} {j}")
        evs, probe = get_events("erp")
        hits = [e for e in evs if e.get("event_id") == "WH05-IDEM"]
        ensure(len(hits) == 1, f"event tersimpan {len(hits)}")
        ensure(codes[0] == 202 and codes[1:] == [200, 200, 200, 200], f"codes {codes}")
        return {"http_codes": codes, "stored_count": len(hits),
                "duplicates": probe.get("counter", {}).get("duplicates")}
    record("TC-WH-05", "Idempotensi 5x event_id sama", tc_wh05)

    def tc_wh06():
        bad = ["unknown", "shipped", "in_transit", "returned_to_sender", "cancelled_by_buyer",
               "done", "delivering", "picked", "waiting", "created"]
        got = []
        for i, val in enumerate(bad):
            st, j = post_hook(canonical(f"WH06-{i}", f"WH06-{i}", "paid", val), "erp")
            ensure(st == 422 and hook_code(j) == "UNKNOWN_ENUM", f"{val} -> {st} {j}")
            got.append(st)
        st2, j2 = post_hook({}, "erp")
        ensure(st2 == 422 and hook_code(j2) == "NO_STATUS_ATTR", f"{{}} -> {st2} {j2}")
        return {"invalid_enums": bad, "all_422_unknown_enum": True, "empty_payload": st2}
    record("TC-WH-06", "Tolak 10 enum tidak sah dan payload kosong", tc_wh06)

    def tc_wh07():
        st1, j1 = post_hook(canonical("WH07-NEW", "WH07-ORD", "paid", "packing", ts=now_iso()), "erp")
        ensure(st1 in (200, 202), f"first {st1} {j1}")
        st2, j2 = post_hook(canonical("WH07-OLD", "WH07-ORD", "process", "picking",
                                      ts=now_iso(-300)), "erp")
        ensure(st2 == 409 and "out_of_order" in json.dumps(j2).lower(), f"old {st2} {j2}")
        return {"new_http": st1, "old_http": st2, "code": hook_code(j2)}
    record("TC-WH-07", "Event lama ditolak 409 out_of_order", tc_wh07)

    def advance_ref(ref, statuses):
        prev = "paid"
        codes = []
        for i, s in enumerate(statuses):
            p = canonical(f"WH08-{ref}-{i}", ref, prev, s,
                          ts=now_iso() + "", awb="SICEPAT-QA-00X" if s in ("sent", "completed") else None)
            st, j = post_hook(p, "erp")
            ensure(st in (200, 202), f"advance {ref} {s} {st} {j}")
            codes.append(st)
            prev = s
        return codes

    def tc_wh08():
        out = {}
        for terminal, setup in (
            ("completed", ["process", "picking", "packing", "packed", "ready_to_pickup", "sent", "completed"]),
            ("cancelled", ["cancelled"]),
            ("returned", ["returned"]),
        ):
            ref, _, _ = checkout(cookie, ref_hint=f"wh08-{terminal}")
            advance_ref(ref, setup)
            st, j = post_hook(canonical(f"WH08-REG-{terminal}", ref, terminal, "process"), "erp")
            ensure(st == 409 and "status_regression" in json.dumps(j).lower(),
                   f"{terminal} regression {st} {j}")
            out[terminal] = {"http": st, "code": hook_code(j)}
        return out
    record("TC-WH-08", "Regresi status terminal completed/cancelled/returned ditolak", tc_wh08)

    def tc_wh09():
        def per_order(oi):
            ref = f"WH09-{oi:03d}"
            prev = "paid"
            base = dt.datetime.now(dt.timezone.utc)
            out = []
            for si, s in enumerate(["process", "picking", "packing", "packed", "ready_to_pickup"]):
                ts = (base + dt.timedelta(seconds=si)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                p = canonical(f"WH09-{oi:03d}-{si}", ref, prev, s, ts=ts)
                out.append(post_hook(p, "erp"))
                prev = s
            return out
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
            res = [x for group in ex.map(per_order, range(20)) for x in group]
        bad = [(st, j) for st, j in res if st not in (200, 202)]
        ensure(not bad, f"gagal {len(bad)}: {bad[:2]}")
        evs, _ = get_events("erp", 5000)
        hits = [e for e in evs if str(e.get("order_ref", "")).startswith("WH09-")]
        ensure(len(hits) == 100, f"events WH09 {len(hits)}")
        empty = [e for e in hits if not e.get("order_ref") or not e.get("current_status")]
        ensure(not empty, "ada payload kosong")
        st_unauth, _ = erp_call("GET", "/api/webhooks/wms/telemetry?limit=200")
        ensure(st_unauth == 401, f"telemetry ERP tanpa token {st_unauth}")
        st_persist, jt = erp_call("GET", "/api/webhooks/wms/telemetry?limit=200", token=token)
        ensure(st_persist == 200 and isinstance(jt, dict), f"telemetry ERP ber-token {st_persist} {jt}")
        tdata = jt.get("data") or {}
        tentries = tdata.get("entries") or []
        ensure(len(tentries) > 0, f"entries persist kosong: {tentries}")
        ensure(tdata.get("metadata", {}).get("entries_total", 0) >= len(tentries),
               f"metadata entries_total {tdata.get('metadata')}")
        ensure(all("payload" not in e and "effect" not in e for e in tentries),
               "payload/effect mentah bocor di entries")
        pval = (1 - 0.8058) ** 100
        ensure(pval <= 0.001, f"p={pval}")
        defect_count = len(empty)
        defect_prop = defect_count / len(hits)
        return {"events": len(hits), "orders": 20, "empty_payloads": defect_count,
                "actual_defect_count": defect_count,
                "actual_defect_proportion": round(defect_prop, 3),
                "p_value": float(f"{pval:.3e}"),
                "p_value_is_binomial_test_statistic": True,
                "p_value_note": "p-value uji binomial (probabilitas 0 cacat di bawah asumsi cacat 0,1942), bukan proporsi cacat harian p",
                "p_le_0_001": True,
                "persistent_entries": len(tentries),
                "erp_telemetry_unauth_http": st_unauth,
                "erp_telemetry_auth_http": st_persist}
    record("TC-WH-09", "100 event dari 20 order tanpa payload kosong (p <= 0,001)", tc_wh09)

    def tc_wh10():
        seq = ["process", "picking", "packing", "packed", "ready_to_pickup", "sent", "completed"]
        ref, _, _ = checkout(cookie, ref_hint="wh10-full")
        codes = advance_ref(ref, seq)
        res = {"full": {"http": codes, "steps": seq}}
        for terminal in ("cancelled", "returned"):
            r2, _, _ = checkout(cookie, ref_hint=f"wh10-{terminal}")
            st, j = post_hook(canonical(f"WH10-{terminal}", r2, "paid", terminal), "erp")
            ensure(st in (200, 202), f"{terminal} {st} {j}")
            res[terminal] = st
        evs, _ = get_events("erp", 5000)
        seq_events = [e for e in evs if str(e.get("event_id", "")).startswith(f"WH08-{ref}-")]
        ensure(len(seq_events) == 7, f"sequence events {len(seq_events)}")
        return res
    record("TC-WH-10", "Urutan lengkap process sampai completed = 7 event", tc_wh10)

    def tc_wh11():
        req_keys = ["event_id", "event", "timestamp", "delivery_timestamp", "order_ref",
                    "wms_order_id", "channel", "previous_status", "current_status",
                    "courier", "updated_by"]
        p1 = canonical("WH11-ERP", "WH11-1", "paid", "process")
        p2 = canonical("WH11-WMS", "WH11-2", "paid", "process")
        st1, j1 = post_hook(p1, "erp")
        st2, j2 = post_hook(p2, "wms")
        ensure(st1 in (200, 202) and st2 in (200, 202), f"{st1} {st2}")
        ev1, _ = get_events("erp", 5000)
        ev2, _ = get_events("wms", 5000)
        e1 = next(e for e in ev1 if e.get("event_id") == "WH11-ERP")
        e2 = next(e for e in ev2 if e.get("event_id") == "WH11-WMS")
        for e in (e1, e2):
            missing = [k for k in req_keys if k not in e.get("payload", e)]
            # payload stored may be canonical raw object; also inspect nested
            body = e.get("payload") if isinstance(e.get("payload"), dict) else e
            missing = [k for k in req_keys if k not in body]
            ensure(not missing, f"field hilang {missing}")
        return {"erp_http": st1, "wms_http": st2, "fields": req_keys, "complete": True}
    record("TC-WH-11", "Format payload Lampiran 1 diterima kedua receiver lokal", tc_wh11)

    def tc_wh12():
        ids = []
        c = db_conn()
        try:
            for i in range(10):
                payload = canonical(f"WH12-{i}", f"WH12-{i}", "paid", "process")
                raw = raw_of(payload).decode()
                cur = c.execute("INSERT INTO push_outbox (event_id, event, payload, status, attempts, note) "
                                "VALUES (?,?,?,?,0,?)",
                                (f"WH12-{i}", "order.status_updated", raw, "failed", "initial failure"))
                ids.append(cur.lastrowid)
            c.commit()
        finally:
            c.close()
        st, j = erp_call("POST", "/api/push-outbox/replay", {"ids": ids}, token=token)
        ensure(st == 200, f"replay http {st} {j}")
        data = j.get("data") or j
        res = data.get("results", [])
        ensure(len(res) == 10 and all(r.get("ok") and r.get("http") in (200, 202) for r in res),
               f"replay results {res}")
        rows = db_all("SELECT status, attempts FROM push_outbox WHERE id IN (%s)" %
                      ",".join("?" * len(ids)), ids)
        ensure(all(r["status"] == "sent" and r["attempts"] == 1 for r in rows), "outbox tidak sent")
        return {"replayed": len(res), "http_each": [r["http"] for r in res],
                "outbox_sent": len(rows)}
    record("TC-WH-12", "Replay 10 event gagal via POST /api/push-outbox/replay", tc_wh12)

    def tc_wh13():
        def one(i):
            p = canonical(f"WH13-{i:04d}", f"WH13-{i:04d}", "paid", "process")
            st, j = post_hook(p, "erp")
            return st
        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
            codes = list(ex.map(one, range(1000)))
        first_ok = sum(1 for c in codes if c in (200, 202))
        success_rate = first_ok / 1000 * 100
        dpmo = (1000 - first_ok) / 1000 * 1_000_000
        ensure(success_rate >= 99.9, f"success rate {success_rate}")
        ensure(dpmo <= 1000, f"DPMO {dpmo}")
        return {"events": 1000, "first_delivery_success": first_ok,
                "success_rate_pct": success_rate, "dpmo": round(dpmo, 1),
                "measurement_scope": "loopback 127.0.0.1 tanpa gangguan jaringan nyata",
                "interpretation": "memenuhi target lokal DPMO <= 1.000; bukan jaminan DPMO jaringan produksi",
                "http_distribution": {str(k): codes.count(k) for k in sorted(set(codes))}}
    record("TC-WH-13", "1.000 event bertanda tangan: sukses >= 99,9%, DPMO <= 1.000", tc_wh13)

    def tc_wh14():
        ref, tok, _ = checkout(cookie, ref_hint="wh14-fallback")
        # Push dimatikan: status ERP diubah langsung (tanpa webhook/outbox), lalu pull fallback.
        db_exec("UPDATE orders SET status='process', updated_at=? WHERE reference_no=?",
                (now_iso(), ref))
        st, j = http("POST", WEB_BASE + "/api/cron/order-fallback",
                     headers={"Authorization": f"Bearer {CRON_SECRET}"}, timeout=30)
        ensure(st == 200, f"fallback http {st} {j}")
        st2, o2 = web_order(cookie, ref, tok)
        ensure(st2 == 200, f"order after fallback {st2} {o2}")
        order2 = o2.get("order", o2)
        ensure(str(order2.get("status", "")).upper() == "PROCESS", f"fallback status {order2.get('status')}")
        fb_info = j.get("fallback") or j.get("data") or j
        ensure(fb_info.get("interval_minutes") == 15, f"interval {fb_info}")
        # Push kembali aktif: ERP maju ke picking, webhook bertanda tangan diterima.
        db_exec("UPDATE orders SET status='picking', updated_at=? WHERE reference_no=?",
                (now_iso(), ref))
        st3, j3 = post_hook(canonical("WH14-PUSH", ref, "process", "picking"), "erp")
        ensure(st3 in (200, 202), f"push return {st3} {j3}")
        evs, _ = get_events("erp", 5000)
        e = next(e for e in evs if e.get("event_id") == "WH14-PUSH")
        ensure(e.get("applied") is True, "push event not applied")
        st4, o4 = web_order(cookie, ref, tok)
        order4 = o4.get("order", o4)
        ensure(str(order4.get("status", "")).upper() == "PICKING", f"push status {order4.get('status')}")
        return {"fallback_interval_minutes": 15, "fallback_status": order2.get("status"),
                "fallback_mode": fb_info.get("mode"), "push_return_http": st3,
                "push_applied": True, "final_status": order4.get("status")}
    record("TC-WH-14", "Fallback rekonsiliasi 15 menit lalu kembali ke push", tc_wh14)

    def tc_wh15():
        jobs = [canonical(f"WH15-{i:02d}", f"WH15-{i:02d}", "paid", "process") for i in range(50)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
            res = list(ex.map(lambda p: post_hook(p, "erp"), jobs))
        ensure(all(st in (200, 202) for st, _ in res), "50 timestamp gagal")
        evs, _ = get_events("erp", 5000)
        own = [e for e in evs if str(e.get("event_id", "")).startswith("WH15-")]
        ensure(len(own) == 50, f"50 events {len(own)}")
        stamp_vals = []
        for e in own:
            body = e.get("payload", e)
            stamp_vals.append(str(body.get("timestamp", "")))
        ensure(all(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", x) for x in stamp_vals),
               f"non-Z timestamp: {stamp_vals[:3]}")
        st, j = erp_call("GET", "/api/push-health", token=token)
        ensure(st == 200, f"push-health {st} {j}")
        blob = json.dumps(j)
        for secret in (HMAC_SECRET, WEBHOOK_TOKEN, token, CRON_SECRET):
            ensure(secret not in blob, "secret bocor di push-health")
        return {"timestamps_Z": len(stamp_vals), "push_health_http": st,
                "secret_leaks": 0, "push_health_keys": sorted(j.keys())}
    record("TC-WH-15", "50 timestamp RFC3339 Z dan push-health tanpa bocor secret", tc_wh15)

    # --------------------------------------------------------------- 3PL
    def tc_3pl01():
        ref, tok, _ = checkout(cookie, ref_hint="3pl01")
        ensure(order_row(ref) is not None, "order tidak ada di ERP")
        db_exec("UPDATE orders SET status='sent', awb='SICEPAT-QA-001', sent_at=?, updated_at=?, "
                "status_actor='QA' WHERE reference_no=?", (now_iso(), now_iso(), ref))
        t0 = time.time()
        seen = None
        while time.time() - t0 <= 10:
            st, j = web_order(cookie, ref, tok)
            body = j.get("order", j) if isinstance(j, dict) else {}
            blob = json.dumps(body)
            if "SICEPAT-QA-001" in blob:
                seen = (st, body.get("trackingNo") or body.get("awb"),
                        body.get("status"))
                break
            time.sleep(0.3)
        ensure(seen is not None, "AWB tidak tampil di API dalam 10 detik")
        stp, html = tracking_http(cookie, ref, tok)
        ensure(stp == 200 and "SICEPAT-QA-001" in html, f"track page {stp} tidak memuat AWB")
        return {"awb": "SICEPAT-QA-001", "api_latency_s": round(time.time() - t0, 2),
                "api_status": seen[2], "api_tracking": seen[1], "track_page_http": stp,
                "track_page_has_awb": True}
    record("TC-3PL-01", "AWB SICEPAT-QA-001 tampil di API dan halaman track <= 10 detik", tc_3pl01)

    def tc_3pl02():
        ref = "3PL02-001"
        insert_order(ref, "sent", "SICEPAT-QA-002", order_at=now_iso(-3600), sent_at=now_iso(-3600))
        st, j = erp_call("POST", "/api/to-be/track-sync",
                         {"updates": [{"order_ref": ref, "awb": "SICEPAT-QA-002",
                                       "status": "delivered"}]}, token=token)
        ensure(st == 200, f"track-sync {st} {j}")
        r = order_row(ref)
        ensure(r["status"] == "completed" and r["status_actor"] == "SYSTEM",
               f"row {dict(r)}")
        return {"order_ref": ref, "from": "sent", "to": r["status"],
                "actor": r["status_actor"]}
    record("TC-3PL-02", "Track-sync 1 order delivered menjadi completed", tc_3pl02)

    def tc_3pl03():
        updates = []
        for i in range(20):
            ref = f"3PL03-{i:03d}"
            awb = f"SICEPAT-QA-03-{i:03d}"
            insert_order(ref, "sent", awb, order_at=now_iso(-3 * 86400),
                         sent_at=now_iso(-3 * 86400))
            updates.append({"order_ref": ref, "awb": awb, "status": "delivered"})
        st, j = erp_call("POST", "/api/to-be/track-sync", {"updates": updates}, token=token)
        ensure(st == 200, f"batch {st} {j}")
        data = j.get("data") or j
        ensure(data.get("applied_count") == 20, f"applied {data.get('applied_count')}")
        rows = db_all("SELECT reference_no,status,status_actor FROM orders WHERE reference_no LIKE '3PL03-%'")
        done = [r for r in rows if r["status"] == "completed" and r["status_actor"] == "SYSTEM"]
        ensure(len(done) == 20, f"completed {len(done)}")
        stalled = db_one("SELECT COUNT(*) c FROM orders WHERE reference_no LIKE '3PL03-%' "
                         "AND status<>'completed'")["c"]
        stuck = db_one("SELECT COUNT(*) c FROM order_exceptions WHERE reference_no LIKE '3PL03-%'")["c"]
        ensure(stalled == 0 and stuck == 0, f"tertahan {stalled}, exc {stuck}")
        return {"batch": 20, "completed": len(done), "actor": "SYSTEM",
                "stalled": stalled, "exceptions": stuck}
    record("TC-3PL-03", "Batch 20 order sent 3 hari -> 20/20 completed, 0 tertahan", tc_3pl03)

    def tc_3pl04():
        ref = "3PL04-HELD"
        insert_order(ref, "sent", "SICEPAT-QA-004", order_at=now_iso(-3600), sent_at=now_iso(-3600))
        st, j = erp_call("POST", "/api/to-be/track-sync",
                         {"updates": [{"order_ref": ref, "awb": "SICEPAT-QA-004",
                                       "status": "held_customs"}]}, token=token)
        data = j.get("data") or j
        r = order_row(ref)
        ensure(r["status"] == "sent", f"status berubah {r['status']}")
        ensure(data.get("exceptions_created") == 1 and data.get("alerts_created") == 1,
               f"exception/alert {data}")
        st2, exc = erp_call("GET", "/api/to-be/shipment-exceptions?ref=" + ref)
        e2 = exc.get("data") or exc
        ensure(len(e2.get("exceptions", [])) >= 1 and len(e2.get("alerts", [])) >= 1,
               f"list exception {e2}")
        return {"order_ref": ref, "status_unchanged": r["status"],
                "exceptions_created": data.get("exceptions_created"),
                "alerts_created": data.get("alerts_created")}
    record("TC-3PL-04", "Status asing held_customs -> exception+alert tanpa ubah status", tc_3pl04)

    def tc_3pl05():
        ref = "3PL05-IDEM"
        insert_order(ref, "sent", "SICEPAT-QA-005", order_at=now_iso(-3600), sent_at=now_iso(-3600))
        body = {"updates": [{"order_ref": ref, "awb": "SICEPAT-QA-005", "status": "delivered"}]}
        st1, j1 = erp_call("POST", "/api/to-be/track-sync", body, token=token)
        before = db_one("SELECT COUNT(*) c FROM audit_log WHERE entity_id=?", (ref,))["c"]
        st2, j2 = erp_call("POST", "/api/to-be/track-sync", body, token=token)
        after = db_one("SELECT COUNT(*) c FROM audit_log WHERE entity_id=?", (ref,))["c"]
        r = order_row(ref)
        d2 = j2.get("data") or j2
        ensure(st1 == 200 and st2 == 200, f"http {st1} {st2}")
        ensure(r["status"] == "completed" and d2.get("applied_count") == 0, f"second {d2}")
        ensure(before == after, f"audit bertambah {before}->{after}")
        return {"first_http": st1, "second_http": st2, "status": r["status"],
                "second_applied_count": d2.get("applied_count"),
                "audit_entries": after, "idempotent": True}
    record("TC-3PL-05", "delivered dua kali idempoten", tc_3pl05)

    def tc_3pl06():
        r1, r2 = "3PL06-A", "3PL06-B"
        insert_order(r1, "sent", "SICEPAT-QA-006", order_at=now_iso(-3600), sent_at=now_iso(-3600))
        insert_order(r2, "sent", "SICEPAT-QA-007", order_at=now_iso(-3600), sent_at=now_iso(-3600))
        st, j = erp_call("POST", "/api/to-be/track-sync",
                         {"updates": [{"order_ref": r1, "awb": "SICEPAT-QA-007",
                                       "status": "delivered"}]}, token=token)
        data = j.get("data") or j
        ensure(st in (409, 200), f"http {st} {j}")
        res0 = data.get("results", [{}])[0]
        ensure(res0.get("http") == 409 and res0.get("reason") == "AWB_MISMATCH",
               f"mismatch result {res0}")
        a, b = order_row(r1), order_row(r2)
        ensure(a["status"] == "sent" and b["status"] == "sent", "kedua order berubah")
        ensure(a["awb"] == "SICEPAT-QA-006" and b["awb"] == "SICEPAT-QA-007", "AWB berubah")
        return {"http": res0.get("http"), "reason": res0.get("reason"),
                "order_a_status": a["status"], "order_b_status": b["status"],
                "both_unchanged": True}
    record("TC-3PL-06", "Pasangan order ref dan AWB mismatch ditolak tanpa mutasi", tc_3pl06)

    def tc_3pl07():
        ref = "3PL07-NOAWB"
        # Tahap 1: order masuk `sent` dengan AWB kosong -> exception + alert, belum selesai.
        insert_order(ref, "ready_to_pickup", "", order_at=now_iso(-3600), sent_at=None)
        st0, j0 = erp_call("POST", f"/v1/open/sales-order/{ref}/status",
                           {"status": "sent"}, token=token)
        ensure(st0 in (200, 202), f"stage1 sent tanpa AWB {st0} {j0}")
        r1 = order_row(ref)
        ensure(r1["status"] == "sent" and not (r1["awb"] or "").strip(),
               f"stage1 row {dict(r1)}")
        st2, exc = erp_call("GET", "/api/to-be/shipment-exceptions?ref=" + ref)
        e2 = exc.get("data") or exc
        open_exc = [x for x in e2.get("exceptions", [])
                    if x.get("status") == "open" and x.get("reason") == "AWB_MISSING"]
        open_alert = [x for x in e2.get("alerts", [])
                      if x.get("status") == "open" and x.get("reason") == "AWB_MISSING"]
        ensure(len(open_exc) == 1 and len(open_alert) == 1,
               f"stage1 exception/alert {len(open_exc)}/{len(open_alert)} {e2}")
        # Tahap 2: AWB dilengkapi lewat track-sync delivered -> completed, exception selesai.
        st4, j4 = erp_call("POST", "/api/to-be/track-sync",
                           {"updates": [{"order_ref": ref, "awb": "SICEPAT-QA-005B",
                                         "status": "delivered"}]}, token=token)
        ensure(st4 == 200, f"deliver after awb {st4} {j4}")
        fin = order_row(ref)
        st5, exc5 = erp_call("GET", "/api/to-be/shipment-exceptions?ref=" + ref)
        e5 = exc5.get("data") or exc5
        open_left = [x for x in e5.get("exceptions", []) if x.get("status") == "open"]
        alert_left = [x for x in e5.get("alerts", []) if x.get("status") == "open"]
        stalled = db_one("SELECT COUNT(*) c FROM order_exceptions WHERE reference_no=?", (ref,))["c"]
        ensure(fin["status"] == "completed" and fin["awb"] == "SICEPAT-QA-005B",
               f"stage2 row {dict(fin)}")
        ensure(not open_left and not alert_left and stalled == 0,
               f"stage2 open {open_left} alert {alert_left} stalled {stalled}")
        return {"stage1_http": st0, "stage1_status": r1["status"],
                "stage1_awb": r1["awb"] or "",
                "stage1_exceptions_open": len(open_exc),
                "stage1_alerts_open": len(open_alert),
                "stage2_http": st4, "stage2_status": fin["status"],
                "stage2_awb": fin["awb"], "stage2_exceptions_open": len(open_left),
                "stage2_alerts_open": len(alert_left), "stalled": stalled,
                "completed": 1, "total": 1}
    record("TC-3PL-07", "Order sent tanpa AWB -> exception lalu selesai setelah AWB dilengkapi", tc_3pl07)

    def tc_3pl08():
        ref = "3PL08-OLD"
        insert_order(ref, "completed", "SICEPAT-QA-008", order_at=now_iso(-4 * 86400),
                     sent_at=now_iso(-4 * 86400))
        codes = []
        for i in range(5):
            st, j = erp_call("POST", "/api/to-be/track-sync",
                             {"updates": [{"order_ref": ref, "awb": "SICEPAT-QA-008",
                                           "status": "in_transit"}]}, token=token)
            codes.append(st)
            ensure(st == 409, f"in_transit lama #{i} {st} {j}")
        r = order_row(ref)
        ensure(r["status"] == "completed", f"status {r['status']}")
        return {"attempts": 5, "http_codes": codes, "status_unchanged": r["status"]}
    record("TC-3PL-08", "Event in_transit lama 5x pada order completed ditolak", tc_3pl08)

    def tc_3pl09():
        ref, tok, _ = checkout(cookie, ref_hint="3pl09")
        checkpoints = [("packed", "SICEPAT-QA-009"), ("sent", "SICEPAT-QA-009"),
                       ("completed", "SICEPAT-QA-009")]
        out = []
        for status, awb in checkpoints:
            db_exec("UPDATE orders SET status=?, awb=?, sent_at=COALESCE(sent_at,?), updated_at=?, "
                    "status_actor='SYSTEM' WHERE reference_no=?",
                    (status, awb, now_iso(), now_iso(), ref))
            st, j = web_order(cookie, ref, tok)
            body = j.get("order", j) if isinstance(j, dict) else {}
            stp, html = tracking_http(cookie, ref, tok)
            ensure(st == 200 and str(body.get("status", "")).upper() == status.upper(),
                   f"API {status}: {st} {body.get('status')}")
            ensure(awb in html or status.upper() in html.upper(),
                   f"halaman track tidak memuat status/resi {status}")
            out.append({"status": body.get("status"), "tracking": body.get("trackingNo") or body.get("awb"),
                        "api_http": st, "page_http": stp,
                        "page_current": (awb in html) or (status.upper() in html.upper())})
        return {"checkpoints": out, "always_current": True}
    record("TC-3PL-09", "Halaman lacak mutakhir pada setiap titik status", tc_3pl09)

    # ------------------------------------------------------------- controls
    def telemetry(q=""):
        st, j = http("GET", WEB_BASE + "/api/telemetry" + q)
        ensure(st == 200 and isinstance(j, dict), f"telemetry {st} {j}")
        return j

    def tc_ctrl01():
        j = telemetry()
        objs = j.get("controls") or (j.get("snapshot") or {}).get("objects") or []
        ensure(len(objs) == 6, f"objects {len(objs)}")
        need = ["nama", "nilai", "target", "frekuensi", "pemilik", "tindakan"]
        for o in objs:
            missing = [k for k in need if o.get(k) in (None, "")]
            ensure(not missing, f"{o.get('id')} missing {missing}")
        st, html = http_raw("GET", WEB_BASE + "/admin", None,
                            {"Cookie": cookie}, timeout=30)
        ensure(st == 200, f"admin page {st}")
        for label in ["Integritas payload webhook", "Ketepatan stok BOM", "Kecepatan pemrosesan",
                      "Pesanan tertahan", "Keterlacakan logistik", "Beban kerja manual"]:
            ensure(label in html, f"label admin hilang: {label}")
        return {"object_count": len(objs), "ids": [o.get("id") for o in objs],
                "admin_http": st, "fields_complete": True}
    record("TC-CTRL-01", "6 objek kendali lengkap di dasbor dan API telemetri", tc_ctrl01)

    def tc_ctrl02():
        j1 = telemetry("?defect_rate=0.001")
        j2 = telemetry("?defect_rate=0.002")
        m1 = (j1.get("snapshot") or j1).get("metrics", {}).get("defect_daily", {})
        m2 = (j2.get("snapshot") or j2).get("metrics", {}).get("defect_daily", {})
        ensure(m1.get("alert_count") == 0, f"0.001 alerts {m1}")
        ensure(m2.get("alert_count") == 1, f"0.002 alerts {m2}")
        j = telemetry()
        ents = j.get("entries") or []
        ensure(j.get("entries_source") == "erp_persistent", f"entries_source {j.get('entries_source')}")
        ensure(j.get("entries_count") == len(ents) and len(ents) > 0,
               f"entries_count {j.get('entries_count')} len {len(ents)}")
        series = j.get("daily_series") or []
        points = j.get("p_chart_live") or []
        ensure(isinstance(points, list) and len(points) == len(series) and points,
               f"p_chart_live {len(points)} series {len(series)}")
        ensure(j.get("p_daily") == points, "p_daily != p_chart_live")
        meta = j.get("p_chart_live_metadata") or {}
        ensure(meta.get("p_bar_basis") == "fase_1_frozen_baseline", f"p_bar_basis {meta}")
        for pt in points:
            need = {"date", "n", "d", "p", "ucl", "lcl", "special_cause", "signal_type"}
            ensure(need.issubset(pt.keys()), f"field p chart kurang: {pt}")
            if pt["n"] == 0:
                ensure(pt["p"] is None and pt["special_cause"] is False, f"n=0 salah: {pt}")
            else:
                ensure(abs(pt["p"] - pt["d"] / pt["n"]) < 1e-6, f"p != d/n: {pt}")
                want = pt["p"] > pt["ucl"] or pt["p"] < pt["lcl"]
                ensure(pt["special_cause"] == want, f"special_cause salah: {pt}")
        blob = json.dumps(j)
        ensure("NaN" not in blob and "Infinity" not in blob, "NaN/Infinity di telemetry")
        db_exec("INSERT INTO webhook_events (event_id, event, payload, applied, effect) "
                "VALUES (?,?,?,?,?)",
                ("CTRL02-GUARD-OOO", "order.status_updated", "{}", 0,
                 json.dumps({"applied": False, "reason": "out_of_order"})))
        db_exec("INSERT INTO webhook_events (event_id, event, payload, applied, effect) "
                "VALUES (?,?,?,?,?)",
                ("CTRL02-GUARD-REG", "order.status_updated", "{}", 0,
                 json.dumps({"applied": False, "reason": "status_regression"})))
        stg, jg = erp_call("GET", "/api/webhooks/wms/telemetry?limit=200", token=token)
        ensure(stg == 200 and isinstance(jg, dict), f"telemetry guard ERP {stg} {jg}")
        gd = (jg.get("data") or {}) if isinstance(jg, dict) else {}
        gm = gd.get("metadata") or {}
        guard_rows = [e for e in (gd.get("entries") or []) if e.get("status") == "guard_rejected"]
        guard_reasons = {e.get("reason") for e in guard_rows}
        ensure(gm.get("guard_rejected_events", 0) >= 2, f"guard count {gm}")
        ensure({"out_of_order", "status_regression"}.issubset(guard_reasons),
               f"guard reasons {guard_reasons}")
        ensure(gm.get("total_unfiltered_events") == gm.get("applied_events", 0)
               + gm.get("defect_events", 0) + gm.get("guard_rejected_events", 0)
               + gm.get("unclassified_failed_events", 0), f"audit total {gm}")
        return {"rate_0001_alert_count": m1.get("alert_count"),
                "rate_0002_alert_count": m2.get("alert_count"),
                "entries_source": j.get("entries_source"),
                "entries_count": j.get("entries_count"),
                "daily_points": len(points),
                "p_bar_basis": meta.get("p_bar_basis"),
                "guard_rejected_events": gm.get("guard_rejected_events"),
                "guard_reasons_seen": sorted(guard_reasons)}
    record("TC-CTRL-02", "Alert proporsi cacat 0,001 tanpa alert dan 0,002 satu alert", tc_ctrl02)

    def tc_ctrl03():
        j = telemetry()
        p = (j.get("snapshot") or j).get("metrics", {}).get("p_chart", {})
        ensure(abs(p.get("p", 0) - 0.8058) < 1e-9 and p.get("n") == 40, f"p/n {p}")
        ensure(abs(p.get("ucl", 0) - 0.9935) < 1e-9 and abs(p.get("lcl", 0) - 0.6182) < 1e-9, f"limit {p}")
        return p
    record("TC-CTRL-03", "Peta kendali p=0,8058 n=40 UCL=0,9935 LCL=0,6182", tc_ctrl03)

    def tc_ctrl04():
        j = telemetry()
        d = (j.get("snapshot") or j).get("metrics", {}).get("dpmo", {})
        ensure(abs(d.get("before", 0) - 805825.2) < 0.1, f"before {d}")
        ensure(abs(d.get("after", 0) - 1000) < 0.1, f"after {d}")
        ensure(abs(d.get("sigma_before", 0) - 0.64) < 0.01, f"sigma before {d}")
        ensure(abs(d.get("sigma_after", 0) - 4.59) < 0.01, f"sigma after {d}")
        return d
    record("TC-CTRL-04", "DPMO 805.825,2 -> 1.000,0 dan sigma 0,64 -> 4,59", tc_ctrl04)

    def tc_ctrl05():
        j = telemetry()
        m = (j.get("snapshot") or j).get("metrics", {})
        ensure(m.get("avg_cycle_ms", 1e9) < 5000, f"avg {m.get('avg_cycle_ms')}")
        ensure(m.get("p95_cycle_ms", 1e9) <= 6000, f"p95 {m.get('p95_cycle_ms')}")
        b = m.get("baseline_cycle_minutes") or {}
        ensure(b.get("avg") == 210 and b.get("p95") == 390, f"baseline {b}")
        return {"avg_cycle_ms": m.get("avg_cycle_ms"), "p95_cycle_ms": m.get("p95_cycle_ms"),
                "baseline_minutes": b, "latency": m.get("latency"),
                "measurement_scope": "latensi ingest event webhook in-process (performance.now di lib/webhooks.ts); tidak melewati polling worker 200 ms ke SQLite dan bukan latensi end-to-end checkout",
                "thesis_sla_reference": "TC-AUTO-01 (end-to-end auto-process)"}
    record("TC-CTRL-05", "Rata-rata < 5.000 ms dan p95 <= 6.000 ms vs baseline 210/390 menit", tc_ctrl05)

    def tc_ctrl06():
        j = telemetry("?manual_minutes=0.10")
        m = (j.get("snapshot") or j).get("metrics", {})
        ensure(abs(m.get("manual_minutes_per_order", 9) - 0.10) < 1e-9, f"manual {m}")
        ensure(abs(m.get("manual_baseline_minutes", 0) - 6.72) < 1e-9, "baseline manual")
        ensure((m.get("manual_savings_hours_per_year") or 0) >= 184, f"savings {m}")
        ensure(m.get("monthly_orders") == 139, "monthly orders")
        return {"manual_minutes_per_order": m.get("manual_minutes_per_order"),
                "baseline_minutes": m.get("manual_baseline_minutes"),
                "monthly_orders": m.get("monthly_orders"),
                "savings_hours_per_year": m.get("manual_savings_hours_per_year"),
                "manual_minutes_is_input_assumption": True,
                "calculation_note": "0,10 menit/order adalah parameter asumsi yang dikirim harness; 184 jam/tahun adalah proyeksi rumus dari baseline 6,72 menit/order dan 139 order/bulan, bukan pengukuran langsung waktu kerja admin"}
    record("TC-CTRL-06", "Beban manual <= 0,10 menit/order dan penghematan >= 184 jam/tahun", tc_ctrl06)

    def tc_ctrl07():
        refs = [("CTRL07-3D", 3, "SICEPAT-QA-073", "SICEPAT-QA-073"),
                ("CTRL07-5D", 5, "SICEPAT-QA-075", "SICEPAT-QA-075")]
        for ref, days, awb, _ in refs:
            insert_order(ref, "sent", awb,
                         order_at=now_iso(-days * 86400), sent_at=now_iso(-days * 86400))
        st, j = erp_call("POST", "/api/to-be/reconcile-orders", {}, token=token)
        ensure(st == 200, f"reconcile {st} {j}")
        rows = db_all("SELECT reference_no,age_days,status,reason FROM order_exceptions "
                      "WHERE reference_no LIKE 'CTRL07-%'")
        ensure(len(rows) == 2, f"detected {len(rows)}")
        ensure(all(r["status"] == "sent" and r["reason"] == "STALLED_SENT_OVER_SLA" for r in rows),
               f"sent harus memakai STALLED_SENT_OVER_SLA: {rows}")
        sent_at_present = {ref: bool(order_row(ref)["sent_at"]) for ref, _, _, _ in refs}
        ensure(all(sent_at_present.values()), f"sent_at kosong pada data uji: {sent_at_present}")
        # Kontrol pemisahan: order pra-sent tanpa sent_at tetap memakai kode lama.
        insert_order("CTRL07-PRE", "picking", "", order_at=now_iso(-3 * 86400))
        st_pre, j_pre = erp_call("POST", "/api/to-be/reconcile-orders", {}, token=token)
        ensure(st_pre == 200, f"reconcile pre-sent {st_pre} {j_pre}")
        pre_row = db_one("SELECT reference_no,status,reason FROM order_exceptions "
                         "WHERE reference_no='CTRL07-PRE'")
        ensure(pre_row and pre_row["reason"] == "STALLED_NO_SENT_AT",
               f"pra-sent harus memakai STALLED_NO_SENT_AT: {pre_row}")
        # Pastikan label order sent tidak tertimpa saat reconcile kedua.
        rows_after = db_all("SELECT reference_no,reason FROM order_exceptions "
                            "WHERE reference_no LIKE 'CTRL07-%' AND reference_no <> 'CTRL07-PRE'")
        ensure(all(r["reason"] == "STALLED_SENT_OVER_SLA" for r in rows_after),
               f"label sent berubah setelah reconcile kedua: {rows_after}")
        db_exec("DELETE FROM order_exceptions WHERE reference_no='CTRL07-PRE'")
        db_exec("DELETE FROM orders WHERE reference_no='CTRL07-PRE'")
        updates = [{"order_ref": ref, "awb": awb, "status": "delivered"}
                   for ref, _, awb, _ in refs]
        st2, j2 = erp_call("POST", "/api/to-be/track-sync", {"updates": updates}, token=token)
        ensure(st2 == 200, f"resolve {st2} {j2}")
        open_left = db_one("SELECT COUNT(*) c FROM order_exceptions WHERE reference_no LIKE 'CTRL07-%'")["c"]
        statuses = [order_row(r)["status"] for r in ("CTRL07-3D", "CTRL07-5D")]
        ensure(open_left == 0 and statuses == ["completed", "completed"], f"resolved {statuses} open {open_left}")
        return {"detected": [{"ref": r["reference_no"], "age_days": r["age_days"],
                              "status": r["status"], "reason": r["reason"]} for r in rows],
                "sent_at_present": sent_at_present,
                "pre_sent_control": {"status": pre_row["status"], "reason": pre_row["reason"]},
                "reasons_after_second_reconcile": {r["reference_no"]: r["reason"] for r in rows_after},
                "resolved_statuses": statuses, "open_exceptions": open_left}
    record("TC-CTRL-07", "Deteksi lalu selesaikan 2 order sent berumur 3 dan 5 hari", tc_ctrl07)

    def tc_ctrl08():
        evs, _ = get_events("erp", 5000)
        audit = [e for e in evs if str(e.get("event_id", "")).startswith("WH09-")]
        ensure(len(audit) == 100, f"audit events {len(audit)}")
        ensure(len({e.get("order_ref") for e in audit}) == 20, "order count")
        stamps = [str((e.get("received_at") or e.get("timestamp") or "")) for e in audit]
        ensure(all(stamps), "timestamp kosong")
        # readEvents menyajikan entri terbaru lebih dulu (unshift); urutan
        # reverse-kronologis ini harus konsisten dan sebaliknya kronologis.
        ensure(stamps == sorted(stamps, reverse=True), "audit tidak konsisten reverse-kronologis")
        ensure(list(reversed(stamps)) == sorted(stamps), "audit tidak kronologis")
        # Tidak dapat diubah/dihapus lewat API (method selain GET/POST -> 405).
        mut = []
        for path, hdr in ((WEB_BASE + "/api/webhooks/erp/events", {}),
                          (WEB_BASE + "/api/webhooks/wms",
                           {"Authorization": f"Bearer {WEBHOOK_TOKEN}"})):
            for method in ("PUT", "PATCH", "DELETE"):
                st, j = http(method, path, {"x": 1}, headers=hdr)
                mut.append({"path": path.rsplit("/api", 1)[1], "method": method, "http": st})
                ensure(st in (404, 405), f"mutasi {method} {path} -> {st} {j}")
        return {"events": len(audit), "orders": 20, "chronological": True,
                "mutations_blocked": mut}
    record("TC-CTRL-08", "Audit log 100 event/20 order lengkap, kronologis, tidak bisa diubah API", tc_ctrl08)

    def tc_ctrl09():
        candidates = []
        for base in (WEB_REPO, ERP_REPO, Path("/home/octarine/Documents"), Path("/home/octarine/Downloads")):
            if not base.exists():
                continue
            r = subprocess.run(
                ["find", str(base), "-maxdepth", "4",
                 "(", "-path", "*/node_modules", "-o", "-path", "*/.git", "-o", "-path", "*/.next", ")",
                 "-prune", "-o", "-type", "f", "(", "-iname", "*2026*09*18*",
                 "-o", "-iname", "*18*09*2026*", "-o", "-iname", "*export*sep*2026*", ")", "-print"],
                capture_output=True, text=True, timeout=20)
            candidates += [x for x in r.stdout.splitlines() if x.strip()]
        return {"status": "BLOCKED", "dataset_found": len(candidates),
                "reason": "dataset beku export 18 September 2026 tidak tersedia lokal; baseline tidak direkayasa"}
    # TC-CTRL-09 ditangani di luar record() karena verdict BLOCKED.
    try:
        c9 = tc_ctrl09()
        RESULTS.append({"tc": "TC-CTRL-09", "title": "Validasi terhadap dataset beku export 18 September 2026",
                        "status": "BLOCKED", "detail": c9})
        log("BLOCKED TC-CTRL-09")
    except Exception as exc:
        RESULTS.append({"tc": "TC-CTRL-09", "title": "Validasi terhadap dataset beku export 18 September 2026",
                        "status": "BLOCKED", "detail": {"reason": str(exc)}})

    # ---------------------------------------------------------------- E2E
    def tc_e2e01():
        # Worker auto-process aktif; checkout QA-BUNDLE-1 sebagai pembayaran tervalidasi.
        db_exec("UPDATE auto_process_state SET value='0' WHERE key='worker_paused'")
        set_stock(100, 100)
        stock_a0, stock_b0 = stock_of("QA-A"), stock_of("QA-B")
        ref, tok, created = checkout(cookie, ref_hint="e2e-01")
        ensure(stock_of("QA-A") == stock_a0 - 1 and stock_of("QA-B") == stock_b0 - 1,
               "stok berkurang saat checkout")
        row = wait_until(lambda: (order_row(ref)["status"] == "process" and order_row(ref)) or None,
                         20, 0.3)
        ensure(row and row["status_actor"] == "SYSTEM", f"auto-process {dict(order_row(ref))}")
        pick = db_one("SELECT COUNT(*) c FROM picklists WHERE reference_no=?", (ref,))["c"]
        ensure(pick >= 1, "picklist tidak dibuat")
        # picking -> packing -> packed via API admin ERP
        for s in ("picking", "packing", "packed", "ready_to_pickup"):
            st, j = erp_call("POST", f"/v1/open/sales-order/{ref}/status",
                             {"status": s}, token=token)
            ensure(st in (200, 202), f"status {s} {st} {j}")
        # sent + AWB
        st, j = erp_call("POST", f"/v1/open/sales-order/{ref}/status",
                         {"status": "sent", "awb": "SICEPAT-QA-010"}, token=token)
        ensure(st in (200, 202), f"sent {st} {j}")
        sent = order_row(ref)
        ensure(sent["status"] == "sent" and sent["awb"] == "SICEPAT-QA-010", f"sent row {dict(sent)}")
        # track-sync delivered -> completed
        st, j = erp_call("POST", "/api/to-be/track-sync",
                         {"updates": [{"order_ref": ref, "awb": "SICEPAT-QA-010", "status": "delivered"}]},
                         token=token)
        ensure(st == 200, f"track-sync {st} {j}")
        fin = order_row(ref)
        ensure(fin["status"] == "completed" and fin["status_actor"] == "SYSTEM",
               f"final {dict(fin)}")
        stw, jw = web_order(cookie, ref, tok)
        bodyw = jw.get("order", jw)
        ensure(stw == 200 and str(bodyw.get("status", "")).upper() == "COMPLETED",
               f"web final {stw} {bodyw}")
        da, dbv = stock_of("QA-A"), stock_of("QA-B")
        ensure(da == stock_a0 - 1 and dbv == stock_b0 - 1,
               f"stok akhir A={da}/{stock_a0 - 1} B={dbv}/{stock_b0 - 1}")
        stp, html = tracking_http(cookie, ref, tok)
        ensure(stp == 200 and "SICEPAT-QA-010" in html, "track page final")
        return {"ref": ref, "status_flow": ["paid", "process(SYSTEM)", "picking", "packing",
                                            "packed", "ready_to_pickup",
                                            "sent(SICEPAT-QA-010)", "completed(SYSTEM)"],
                "picklist_count": pick, "auto_process_actor": row["status_actor"],
                "final_erp_status": fin["status"], "final_web_status": bodyw.get("status"),
                "stock_before": {"QA-A": stock_a0, "QA-B": stock_b0},
                "stock_after": {"QA-A": da, "QA-B": dbv},
                "decrement": {"QA-A": stock_a0 - da, "QA-B": stock_b0 - dbv}}
    record("TC-E2E-01", "Alur end-to-end QA-BUNDLE-1 checkout sampai completed", tc_e2e01)


def audit_environment():
    """Bukti loopback-only, tanpa SUPABASE*, tanpa koneksi keluar."""
    env_leak = [k for k in os.environ if k.startswith("SUPABASE")]
    conns = []
    for p in PROCS:
        try:
            out = subprocess.run(["ss", "-tnp"], capture_output=True, text=True, timeout=10).stdout
            for line in out.splitlines():
                if f"pid={p.pid}," in line:
                    conns.append(line.strip())
        except Exception:
            pass
    return {"supabase_env_in_harness": env_leak,
            "server_process_connections": conns,
            "loopback_only": all("127.0.0.1" in c or "::1" in c for c in conns),
            "ports": {"erp": ERP_PORT, "web": WEB_PORT}}


def main():
    if port_open(ERP_PORT) or port_open(WEB_PORT):
        raise SystemExit(f"Port {ERP_PORT}/{WEB_PORT} sudah dipakai; bersihkan dulu (port 8011 tidak disentuh)")
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    SCRATCH.mkdir(parents=True)
    try:
        token, web = start_stack()
        cookie, op = web_login()
        # Pastikan katalog live Webstore sudah termuat sebelum checkout pertama.
        def catalog_ready():
            st, j = http("GET", WEB_BASE + "/api/catalog/stock?skus=QA-BUNDLE-1",
                         headers={"Cookie": cookie})
            items = j.get("items", []) if isinstance(j, dict) else []
            return st == 200 and any(x.get("sku") == "QA-BUNDLE-1" and x.get("found") for x in items)

        def tc_cold_start():
            """Cold start: katalog live belum siap -> 503 + Retry-After, lalu pulih."""
            payload = {
                "items": [{"sku": "QA-BUNDLE-1", "qty": 1}],
                "customer": {"name": "Cold Probe", "phone": "081200000000", "address": "Loopback"},
                "shipping": {"courier": "SICEPAT", "service": "REG"},
                "idempotency_key": f"sp4-cold-{time.time_ns()}",
            }
            cold_st, cold_j, cold_h = http_full(
                "POST", WEB_BASE + "/api/orders", payload,
                headers={"Cookie": cookie}, timeout=40)
            ensure(cold_st == 503, f"cold start harus 503, dapat {cold_st} {cold_j}")
            ensure(isinstance(cold_j, dict) and cold_j.get("error") == "CATALOG_NOT_READY",
                   f"cold error bukan CATALOG_NOT_READY: {cold_j}")
            retry_after = cold_h.get("retry-after")
            ensure(retry_after is not None and str(retry_after).strip().isdigit()
                   and int(retry_after) >= 1,
                   f"Retry-After tidak valid: {cold_h}")
            ensure(isinstance(cold_j.get("retry_after_seconds"), int)
                   and cold_j["retry_after_seconds"] >= 1,
                   f"retry_after_seconds tidak valid: {cold_j}")
            # Setelah katalog live dimuat, checkout SKU yang sama harus normal.
            ready_at = time.time()
            ensure(wait_until(catalog_ready, 60, 0.5), "katalog Webstore tidak memuat QA-BUNDLE-1")
            ref, _, order = checkout(cookie, ref_hint="cold-ready")
            # SKU yang benar-benar tidak terdaftar tetap 409 (bukan 503) saat katalog siap.
            st_unknown, j_unknown = http("POST", WEB_BASE + "/api/orders", {
                "items": [{"sku": "QA-SKU-TIDAK-ADA-999", "qty": 1}],
                "customer": {"name": "Unknown SKU", "phone": "081200000001", "address": "Loopback"},
                "shipping": {"courier": "SICEPAT", "service": "REG"},
                "idempotency_key": f"sp4-unknown-{time.time_ns()}",
            }, headers={"Cookie": cookie}, timeout=40)
            ensure(st_unknown == 409, f"SKU tak terdaftar harus 409, dapat {st_unknown} {j_unknown}")
            ensure(isinstance(j_unknown, dict) and j_unknown.get("error") == "STOCK_CHANGED",
                   f"error SKU tak terdaftar berubah: {j_unknown}")
            lines_unknown = j_unknown.get("lines") or []
            ensure(any(l.get("error") == "SKU tidak ditemukan" for l in lines_unknown),
                   f"pesan SKU tak terdaftar berubah: {lines_unknown}")
            # Perubahan stok riil (qty > tersedia) tetap 409 STOCK_CHANGED, bukan 503.
            set_stock(100, 100)
            st_stock, j_stock = http("POST", WEB_BASE + "/api/orders", {
                "items": [{"sku": "QA-BUNDLE-1", "qty": 101}],
                "customer": {"name": "Stock Reject", "phone": "081200000002", "address": "Loopback"},
                "shipping": {"courier": "SICEPAT", "service": "REG"},
                "idempotency_key": f"sp4-stockreject-{time.time_ns()}",
            }, headers={"Cookie": cookie}, timeout=40)
            ensure(st_stock == 409, f"penolakan stok harus 409, dapat {st_stock} {j_stock}")
            ensure(isinstance(j_stock, dict) and j_stock.get("error") == "STOCK_CHANGED",
                   f"error penolakan stok berubah: {j_stock}")
            lines_stock = j_stock.get("lines") or []
            ensure(any("Stok tidak mencukupi" in str(l.get("error") or "") for l in lines_stock),
                   f"pesan stok tidak mencukupi hilang: {lines_stock}")
            return {
                "cold_http": cold_st,
                "cold_error": cold_j.get("error"),
                "retry_after_header": retry_after,
                "retry_after_body": cold_j.get("retry_after_seconds"),
                "ready_wait_ms": round((time.time() - ready_at) * 1000),
                "ready_checkout": {"http": 200, "ref": ref, "integration_synced": bool(order.get("integration", {}).get("synced"))},
                "unknown_sku": {"http": st_unknown, "error": j_unknown.get("error"),
                                "line_error": lines_unknown[0].get("error") if lines_unknown else None},
                "real_stock_reject": {"http": st_stock, "error": j_stock.get("error"),
                                      "line_error": lines_stock[0].get("error") if lines_stock else None},
            }

        record("TC-COLD-01", "Cold start mengembalikan 503 CATALOG_NOT_READY + Retry-After lalu checkout normal", tc_cold_start)
        # bersihkan artefak fixture pada tabel baru
        for t in ("shipment_exceptions", "shipment_alerts", "shipment_tracking",
                  "shipment_simulations", "order_exceptions", "push_outbox"):
            db_exec(f"DELETE FROM {t}")
        ctx = {"token": token, "cookie": cookie, "op": op, "web": web}
        env_audit = audit_environment()
        run_tests(ctx)
        env_audit2 = audit_environment()
        summary = {"generated_at": now_iso(),
                   "environment": {"primary": env_audit, "final": env_audit2},
                   "observations": OBSERVATIONS,
                   "results": RESULTS,
                   "total": len(RESULTS),
                   "pass": sum(1 for r in RESULTS if r["status"] == "PASS"),
                   "fail": sum(1 for r in RESULTS if r["status"] == "FAIL"),
                   "blocked": sum(1 for r in RESULTS if r["status"] == "BLOCKED")}
        out = SCRATCH / "sprint4-results.json"
        out.write_text(json.dumps(summary, indent=2, ensure_ascii=False))
        log(f"RESULT {summary['pass']} PASS · {summary['fail']} FAIL · {summary['blocked']} BLOCKED -> {out}")
    finally:
        stop_stack()


if __name__ == "__main__":
    main()
