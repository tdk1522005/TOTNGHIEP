"""Reset DB demo AN TOÀN cho buoi hoi dong (17/11).

Vi sao: DB "datn.db" duoi nhieu (69 case cu, task ket, duplicate customer
KH-TEST, outbox failed) -> agent in log 'doi' hang chuc muc, demo khong dep.

Chuc nang: XOA case/task/outbox/approval/escalation + customer KH-TEST* (demo
test), GIU: customers seed, site_instances/contracts/backups, hosting_plans.
Sau reset, demo chay tu trang thai SACH.

DUng (mac dinh data/runtime/demo.db, hoc ra DB rieng cho hoi dong,
khong dat len datn.db da nhieu):
  python -m scripts.reset_demo_db
  python -m scripts.reset_demo_db --db data/runtime/demo.db --wipe
      --wipe: xoa DB tung (tao DB moi tu seed) - dung khi muon SACH tuyet doi
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.clock import get_clock
from src.config import get_settings
from src.seed import seed
from src.seed_hosting import seed_hosting
from src.storage.sqlite_store import SQLiteStore


def _wipe(db_path: Path) -> None:
    """Tao DB moi tu seed + seed_hosting (sach tuyet doi)."""
    for suffix in ("", "-wal", "-shm"):
        p = db_path.with_name(db_path.name + suffix)
        if p.exists():
            p.unlink()
    s = get_settings()
    s.db_path = db_path
    s.ensure_runtime_dir()
    store = SQLiteStore(db_path, get_clock(s))
    store.migrate()
    now = store.clock.now()
    seed(store, now=now)
    seed_hosting(store, now=now)
    store.close()
    print(f"[reset_demo_db] DA WIPES + SEED lai {db_path.name} (sach tuyet doi)")


def _purge(db_path: Path) -> None:
    """Xoa du lieu DEMO (case/outbox/... + KH-TEST), GIU seed + instances."""
    s = get_settings()
    s.db_path = db_path
    s.ensure_runtime_dir()
    store = SQLiteStore(db_path, get_clock(s))
    store.migrate()
    conn = store.connect()
    # (27/11) THU TU XOA: bang CON truoc, bang CHA sau (FK bat ON).
    # Loai cu xoa 'customers' TRUOC 'contracts'/'site_instances' (bang
    # con FK ve customers) -> FOREIGN KEY constraint failed. Fix: xoa
    # bang con (invoices, site_domains, backups, site_instances) roi
    # moi den contracts (FK -> customers), cuoi cung moi xoa customers.
    # (processing_traces/case_outoms/plan ko co bang con FK nao nen
    #  nem vao danh sach bang toan bo duoc xoa.)
    tables = ["outbox", "processing_traces", "case_outcomes",
              "case_messages", "tasks", "action_receipts", "approvals",
              "events", "escalations", "goals", "plans", "cases",
              "messages"]
    counts = {}
    for t in tables:
        try:
            counts[t] = conn.execute(f"DELETE FROM {t}").rowcount
        except Exception:
            pass  # bang co the co FK con (du that / ko co bang) -> bo qua
    # (27/11) Xoa theo KH-TEST-*: bang con (con FK ve orders/contracts/
    # site_instances/customers) truoc, bang cha (contracts/orders/
    # customers) sau. Thu tu: credential_changes -> customer_credentials
    # -> invoices -> payments/licenses -> site_domains/backups ->
    # site_instances -> contracts -> orders -> customers.
    scoped = {}

    def _scoped(name, sql):
        try:
            scoped[name] = conn.execute(sql).rowcount
        except Exception:
            scoped[name] = 0

    _scoped("credential_changes",
            "DELETE FROM credential_changes WHERE credential_id IN"
            " (SELECT credential_id FROM customer_credentials"
            "  WHERE customer_id LIKE 'KH-TEST%')")
    _scoped("customer_credentials",
            "DELETE FROM customer_credentials WHERE customer_id LIKE 'KH-TEST%'")
    _scoped("invoices",
            "DELETE FROM invoices WHERE contract_id IN"
            " (SELECT contract_id FROM contracts WHERE customer_id LIKE 'KH-TEST%')")
    _scoped("payments",
            "DELETE FROM payments WHERE order_id IN"
            " (SELECT order_id FROM orders WHERE customer_id LIKE 'KH-TEST%')")
    _scoped("licenses",
            "DELETE FROM licenses WHERE order_id IN"
            " (SELECT order_id FROM orders WHERE customer_id LIKE 'KH-TEST%')")
    _scoped("site_domains",
            "DELETE FROM site_domains WHERE customer_id LIKE 'KH-TEST%'")
    _scoped("backups",
            "DELETE FROM backups WHERE customer_id LIKE 'KH-TEST%'")
    _scoped("site_instances",
            "DELETE FROM site_instances WHERE customer_id LIKE 'KH-TEST%'")
    # (27/11) Bang contracts KHONG co cot 'order_id' (truyen: cot
    # contract_id) - loai cu query 'order_id IN ...' bao loai.
    _scoped("contracts",
            "DELETE FROM contracts WHERE customer_id LIKE 'KH-TEST%'")
    _scoped("orders",
            "DELETE FROM orders WHERE customer_id LIKE 'KH-TEST%'")
    # customers: the parent table, deleted last so FK children are gone first
    _scoped("customers",
            "DELETE FROM customers WHERE customer_id LIKE 'KH-TEST%'")
    print(f"[reset_demo_db] XOA (purge):")
    for t, n in counts.items():
        if n:
            print(f"   -{n:>5} {t}")
    for t, n in scoped.items():
        if n:
            print(f"   -{n:>5} {t} (KH-TEST)")
    store.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/runtime/demo.db",
                    help="duong dan DB demo (mac dinh: demo.db, RING voi datn.db)")
    ap.add_argument("--wipe", action="store_true",
                    help="xoacung DB + seed lai (sach tuyet doi)")
    args = ap.parse_args()
    db = ROOT / args.db
    if args.wipe:
        _wipe(db)
    else:
        _purge(db)
    print(f"[reset_demo_db] XONG: {db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
