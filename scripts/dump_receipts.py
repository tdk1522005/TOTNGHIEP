"""In toan bo receipts (action + outputs JSON) cua mot case de kiem chung.

Su dung:  python -m scripts.dump_receipts CASE_ID [duong_dan_db]
Mac dinh db: data/runtime/demo.db

In tat ca action_receipts theo thu thoi gian, tung bien 'outputs' dang JSON
dep (co chua live_check / verdict / status / diagnosis ...). Chi doc,
khong ghi gi vao DB.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "runtime" / "demo.db"


def main(argv: list) -> int:
    if len(argv) < 1:
        print("su dung: python -m scripts.dump_receipts CASE_ID [duong_dan_db]")
        return 2
    case_id = argv[0]
    db = Path(argv[1]) if len(argv) > 1 else DEFAULT_DB

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT action_type, status, outputs, created_at FROM action_receipts "
        "WHERE case_id = ? ORDER BY created_at", (case_id,),
    ).fetchall()
    conn.close()

    if not rows:
        print(f"[dump_receipts] khong co receipt nao cho {case_id} trong {db}")
        return 0

    print(f"[dump_receipts] case {case_id} - {len(rows)} receipts:\n")
    for i, r in enumerate(rows, 1):
        try:
            out = json.loads(r["outputs"] or "{}")
        except (ValueError, TypeError):
            out = {"_raw_outputs": r["outputs"]}
        print(f"--- {i}. {r['action_type']}  status={r['status']} ---")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        print()

    # Tong ket live_check + verdict de dung nhan
    print("=== tong ket kiem chung ===")
    for r in rows:
        try:
            out = json.loads(r["outputs"] or "{}")
        except (ValueError, TypeError):
            continue
        lc = out.get("live_check")
        verdict = out.get("verdict") or out.get("diagnosis")
        if lc or verdict:
            lc_view = (f"live={lc.get('live')} http={lc.get('http_status')} "
                       f"ms={lc.get('latency_ms')} url={lc.get('url')}") if lc else "none"
            print(f"  {r['action_type']:<28} verdict={verdict} | {lc_view}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
