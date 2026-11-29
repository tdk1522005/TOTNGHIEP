"""
Worker v2 (tài liệu bàn giao §14): vòng lặp chọn task/event đến hạn từ DB.

Chế độ:
- --once         : xử lý 1 vòng (cho test)
- --until-idle   : xử lý đến khi không còn task/event đến hạn (demo)
- (không flag)   : chạy liên tục, poll_interval giây

Restart (A16): khi khởi động lại, worker đọc lại DB bền vững; task WAITING
vẫn WAITING; event chưa processed_at vẫn được áp dụng đúng bước. Stale
RUNNING cần reconcile receipt (không retry mù tác động ngoài).

Không sleep dài trong request API: API trả 202 + case_id, worker xử lý sau.
"""

import argparse
import time
from typing import Optional

from .config import Settings, get_settings
from .clock import get_clock
from .storage.sqlite_store import SQLiteStore
from .workflows.engine import OrchestrationEngine


def _process_once(engine: OrchestrationEngine, store: SQLiteStore) -> dict:
    """1 vòng: event chưa xử lý (payment/identity/approval) + task đến hạn.

    Event phải được ghi TRƯỚC khi xử lý; đến worker thì chỉ việc áp dụng.
    """
    applied_events = []
    for row in store.unprocessed_events():
        from .models.v2 import DomainEvent
        import json
        ev = DomainEvent(
            event_id=row["event_id"], source=row["source"],
            external_event_id=row["external_event_id"], type=row["type"],
            case_id=row["case_id"],
            object_correlation=json.loads(row["object_correlation"] or "{}"),
            actor=row["actor"],
            occurred_at=__import__("datetime").datetime.fromisoformat(row["occurred_at"]),
            payload=json.loads(row["payload"] or "{}"),
        )
        res = engine.resume_from_event(ev)
        applied_events.append(res)
    traces = engine.run_due()
    return {"events_applied": len(applied_events), "task_traces": len(traces),
            "events": applied_events, "traces": traces}


def run_once(store: SQLiteStore, engine: OrchestrationEngine) -> dict:
    return _process_once(engine, store)


def run_until_idle(store: SQLiteStore, engine: OrchestrationEngine,
                   poll_seconds: float = 0.2, max_idle_polls: int = 20) -> dict:
    """Chạy đến khi idle. Trong demo/test (fake provider) các event đã có sẵn
    trong DB nên idle = không event + không task đến hạn. Tránh vòng vô hạn."""
    total = 0
    idle_polls = 0
    while idle_polls < max_idle_polls:
        res = _process_once(engine, store)
        busy = any(t.get("action_success") or t.get("outcome_unknown")
                   for t in res["task_traces"])
        total += 1
        if busy:
            idle_polls = 0
        else:
            idle_polls += 1
            if not store.unprocessed_events():
                break
            time.sleep(poll_seconds)
    return {"passes": total}


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Hosting orchestration worker v2")
    ap.add_argument("--db", default=None, help="đường dẫn DB (mặc định settings)")
    ap.add_argument("--once", action="store_true", help="chạy 1 vòng rồi dừng")
    ap.add_argument("--until-idle", action="store_true", help="chạy đến khi idle")
    ap.add_argument("--poll", type=float, default=1.0, help="giây chờ mỗi poll")
    args = ap.parse_args(argv)

    settings = get_settings()
    if args.db:
        from pathlib import Path
        settings.db_path = Path(args.db)
    settings.ensure_runtime_dir()
    store = SQLiteStore(settings.db_path, get_clock(settings))
    engine = OrchestrationEngine(store, store.clock, settings)

    if args.once:
        print(_process_once(engine, store))
    elif args.until_idle:
        print(run_until_idle(store, engine, poll_seconds=args.poll))
    else:
        print("worker: chế độ liên tục (Ctrl+C để dừng)")
        try:
            while True:
                _process_once(engine, store)
                time.sleep(args.poll)
        except KeyboardInterrupt:
            pass
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
