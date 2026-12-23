#!/usr/bin/env python3
"""Fixture deterministik untuk uji lokal MVP Modul A/B (tanpa PII/live)."""
import json
import os
import sqlite3
import subprocess
import sys


def build(db_path: str, erp_repo: str):
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(db_path + suffix):
            os.remove(db_path + suffix)
    env = {**os.environ, "WMS_DB_PATH": db_path}
    r = subprocess.run([sys.executable, "db/seed.py"], cwd=erp_repo, env=env,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"seed gagal: {r.stdout}\n{r.stderr}")

    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    cur = c.cursor()

    # Isolasi: hanya order uji yang boleh ada.
    for table in ("order_items", "picklist_items", "picklists", "auto_process_alerts",
                  "audit_log", "order_exceptions", "webhook_events", "orders"):
        exists = cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if exists:
            cur.execute(f"DELETE FROM {table}")
    cur.execute("DELETE FROM auto_process_state")
    cur.execute("INSERT INTO auto_process_state(key,value) VALUES ('worker_paused','0')")

    # --- Produk fixture BOM ---
    now = "2026-09-18T00:00:00.000Z"
    for gid, name, sku, price in (
        (990001, "QA Komponen A 20ml", "QA-A", 100000),
        (990002, "QA Komponen B 20ml", "QA-B", 100000),
        (990003, "QA Bundle Test 20ml", "QA-BUNDLE-1", 180000),
        (990004, "QA Bundle Rasio 2:3 20ml", "QA-BUNDLE-2", 250000),
    ):
        cur.execute("INSERT OR REPLACE INTO product_groups "
                    "(id,name,sku,description,thumbnail,brand_json,client_json,integration_json,"
                    "sell_price_min,sell_price_max,weight,height,width,length,created_at,update_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (gid, name, sku, "", "", "{}", "{}", "{}", price, price,
                     100, 5, 5, 5, now, now))
    for vid, gid, name, sku, bundle in (
        (990001, 990001, "QA Komponen A 20ml", "QA-A", 0),
        (990002, 990002, "QA Komponen B 20ml", "QA-B", 0),
        (990003, 990003, "QA Bundle Test 20ml", "QA-BUNDLE-1", 1),
        (990004, 990004, "QA Bundle Rasio 2:3 20ml", "QA-BUNDLE-2", 1),
    ):
        cur.execute("INSERT OR REPLACE INTO product_variants "
                    "(id,product_group_id,name,sku,sku_code,alias,sell_price,purchase_price,"
                    "variation_label,variation_value,weight,height,width,length,type,is_bundle,"
                    "stock_type,stock_sort) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (vid, gid, name, sku, sku, None, 100000, 50000, "", "", 100, 5, 5, 5,
                     "variant", bundle, "physical", "normal"))
    cur.execute("DELETE FROM variant_components WHERE variant_id IN (990003,990004)")
    cur.execute("INSERT INTO variant_components (variant_id,product_id,component_sku,multiplier_qty) "
                "VALUES (990003,990001,'QA-A',1),(990003,990002,'QA-B',1),"
                "(990004,990001,'QA-A',2),(990004,990002,'QA-B',3)")

    def set_stock(vid, qty):
        cur.execute("DELETE FROM variant_stocks WHERE variant_id=?", (vid,))
        cur.execute("INSERT INTO variant_stocks (variant_id,warehouse_id,warehouse_name,available,on_order,reserved) "
                    "VALUES (?,1,'Gudang Uji',?,0,0)", (vid, qty))

    set_stock(990001, 10)
    set_stock(990002, 7)
    set_stock(990003, 9999)   # kuota statis palsu: harus diabaikan
    set_stock(990004, 8888)   # kuota statis palsu: rasio 2:3 wajib floor
    # Sanctum+Noctis (id 4142): M2291=10000, M2292=932, kuota statis lama=10932
    set_stock(3252, 10000)
    set_stock(3253, 932)
    set_stock(4142, 10932)

    c.commit()
    c.close()
    return {
        "qa_bundle": {"sku": "QA-BUNDLE-1", "variant_id": 990003,
                      "components": [{"sku": "QA-A", "stock": 10}, {"sku": "QA-B", "stock": 7}]},
        "qa_bundle2": {"sku": "QA-BUNDLE-2", "variant_id": 990004,
                       "components": [{"sku": "QA-A", "multiplier": 2},
                                      {"sku": "QA-B", "multiplier": 3}],
                       "legacy_quota": 8888},
        "sanctum": {"sku": "Sanctum+Noctis-20ml-A1", "variant_id": 4142,
                    "component_skus": ["M2291", "M2292"], "m2292": 932, "legacy_quota": 10932},
    }


if __name__ == "__main__":
    db = os.getenv("WMS_DB_PATH") or "/home/octarine/.hermes/cache/scratch/mandiri/local-mvp/wms.db"
    repo = os.getenv("ERP_REPO") or "/home/octarine/projects/BPI-Simulation-ERP"
    print(json.dumps(build(db, repo), indent=2))
