"""
LENH NHAN VIEN (skeleton web quyen duyet, 15/11): danh sach approval dang
cho + duyet/từ chổi 1 approval + chay worker de ap dung -> case tiep tuc.

Dung cho demo "nhân viên duyet thong qua web" (nay bang CLI; web sau nay
goi dung 3 ham nay: list_pending_approvals / decide / _run_worker).
Moi quyet dinh co trace (actor + event), khong im lang.

CHAT:
    python -m scripts.employee_approve list
    python -m scripts.employee_approve list --case case_xxx
    python -m scripts.employee_approve decide <APPROVAL_ID> approve --actor nv1
    python -m scripts.employee_approve decide <APPROVAL_ID> reject --actor nv1
    python -m scripts.employee_approve --db duong/dan/db
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.clock import get_clock
from src.config import Settings, get_settings
from src.models.v2 import DomainEvent
from src.storage.sqlite_store import SQLiteStore, new_id
from src.workflows.engine import OrchestrationEngine
from src.worker import _process_once


def _ctx(args):
    settings = get_settings()
    db = getattr(args, "db", None)
    if db:
        settings.db_path = Path(db)
    settings.ensure_runtime_dir()
    store = SQLiteStore(settings.db_path, get_clock(settings))
    engine = OrchestrationEngine(store, store.clock, settings)
    return store, engine


def list_pending(args, store) -> int:
    q = ("SELECT a.approval_id, a.case_id, a.task_id, a.plan_revision, a.decision,"
         " c.sender, s.state AS task_state, s.handler"
         " FROM approvals a JOIN cases c ON c.case_id = a.case_id"
         " LEFT JOIN tasks s ON s.task_id = a.task_id")
    if getattr(args, "case", None):
        q += " WHERE a.case_id = ?"
        rows = store.connect().execute(q, (args.case,)).fetchall()
    else:
        rows = store.connect().execute(q).fetchall()
    print(f"{'APPROVAL_ID':<16} {'CASE':<18} {'TASK':<24} {'TRANG THAI':<10} {'SUA'}")
    for r in rows:
        state = r["task_state"] or "-"
        flag = " (CHO DUYET)" if r["decision"] is None else \
            f" (da: {r['decision']})"
        print(f"{r['approval_id']:<16} {r['case_id']:<18} "
              f"{(r['handler'] or state):<24} {state:<10} "
              f"{(r['sender'] or '-')}{flag}")
    return 0


def decide(args, store, engine) -> int:
    appr = store.connect().execute(
        "SELECT * FROM approvals WHERE approval_id=?", (args.approval_id,)).fetchone()
    if appr is None:
        print(f"KHONG TIM THAY approval {args.approval_id}")
        return 1
    decision = "approved" if args.approval == "approve" else "rejected"
    ev = DomainEvent(event_id=new_id("evt"), source="employee_ui",
                     external_event_id=f"APR-{args.approval_id}",
                     type="approval.decided", case_id=appr["case_id"],
                     actor=args.actor, occurred_at=store.clock.now(),
                     payload={"approval_id": args.approval_id,
                              "decision": decision})
    try:
        with store.transaction():
            store.decide_approval(appr["approval_id"], decision, args.actor)
            store.insert_event(ev)
    except ValueError as exc:
        print(exc)
        return 1
    _process_once(engine, store)
    v = store.build_case_view(appr["case_id"])
    print(f"[employee] {decision} approval {args.approval_id} "
          f"(actor={args.actor}, case={appr['case_id']}) -> "
          f"state={v.processing_state.value if v else 'n/a'}")
    for t in store.get_tasks(appr["case_id"]):
        print(f"   {t['handler']:<28} {t['state']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Lenh nhan vien duyet thuc (CLI)")
    # --db luoi TRUOC subcommand (duoc phan cap bang top-level parser).
    ap.add_argument("--db", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    l = sub.add_parser("list", help="danh sach approval")
    l.add_argument("--case", default=None, help="loc theo case")
    d = sub.add_parser("decide", help="duyet/từ chổi 1 approval")
    d.add_argument("approval_id")
    d.add_argument("approval", choices=["approve", "reject"])
    d.add_argument("--actor", default="employee-cli")
    args = ap.parse_args(argv)
    store, engine = _ctx(args)
    if args.cmd == "list":
        rc = list_pending(args, store)
    else:
        rc = decide(args, store, engine)
    store.close()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
