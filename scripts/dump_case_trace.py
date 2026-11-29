"""Print one processing trace from a demo DB without exposing secrets."""
import argparse
import json
import sqlite3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("case_id")
    args = ap.parse_args()
    conn = sqlite3.connect(args.db)
    row = conn.execute(
        "SELECT trace_json FROM processing_traces WHERE case_id=? "
        "ORDER BY created_at DESC LIMIT 1", (args.case_id,)).fetchone()
    if not row:
        print("KHONG CO TRACE - ca nay tao truoc migration 006")
        return 1
    trace = json.loads(row[0])
    print(json.dumps(trace, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
