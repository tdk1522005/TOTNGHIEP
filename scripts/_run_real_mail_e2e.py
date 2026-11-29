"""Safe production-like E2E: real Jev + Ollama embedding, MockInbox only.

Run multiple orchestration cases (restart/SLA, OOT, support) and the
weighted-fallback config. MockInbox has no send_email -> OutboxDispatcher
mock -> 0 real email leaves the machine. Temp DB is closed before cleanup.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from src.clock import Clock
from src.config import Settings
from src.runtime.agent import OrchestrationAgent
from src.services.inbox import EmailMessage, MockInbox
from src.seed_hosting import seed_hosting
from src.storage.sqlite_store import SQLiteStore


def _trace(store, msg_id):
    row = store.connect().execute(
        "SELECT case_id, trace_json FROM processing_traces WHERE inbound_msg_id=?",
        (msg_id,)).fetchone()
    if not row:
        return None
    trace = json.loads(row["trace_json"])
    return {
        "case_id": row["case_id"],
        "intent_model": trace.get("intent_advisory", {}).get("model"),
        "rerank": next((x.get("rerank") for x in trace.get("retrieval", [])), None),
        "hits": sum(len(x.get("hits", [])) for x in trace.get("retrieval", [])),
        "grounding": len(trace.get("grounding_checks", [])),
        "draft": trace.get("draft"),
        "secret_leak": [m for m in ("api_key", "access_token", "refresh_token")
                         if m in json.dumps(trace).lower()],
    }


def _run(reranker_mode, label):
    inbox = MockInbox()
    tmp = TemporaryDirectory(prefix="datn_real_e2e_")
    db_path = Path(tmp.name) / "real_e2e.db"
    settings = Settings(db_path=db_path, clock_mode="fixed",
                         llm_provider="ollama", embedding_provider="ollama",
                         reranker_mode=reranker_mode, orchestration_v2=True)
    settings.ensure_runtime_dir()
    clock = Clock(mode="fixed", fixed_now=settings.fixed_now)
    store = SQLiteStore(db_path, clock)
    store.migrate()
    seed_hosting(store, now=clock.now())
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    out = {"label": label, "reranker_mode": reranker_mode, "results": {}}
    # Case 1: DOWN site -> restart + V2 postcondition (settle SLA after).
    m1 = EmailMessage(msg_id=f"{reranker_mode}-c1", sender="ducthang@example.vn",
                      subject="Website không truy cập được",
                      body="shop-thang.vn không truy cập được, vui lòng kiểm tra và khởi động lại.")
    inbox.enqueue(m1)
    agent.tick()
    out["results"]["restart"] = {"tick": True, "trace": _trace(store, m1.msg_id)}
    clock.advance(5 * 60)
    agent.tick()
    # Case 2: OOT email -> escalation OUT_OF_SCOPE (deterministic, Jev advisory).
    m2 = EmailMessage(msg_id=f"{reranker_mode}-c2", sender="minhanh@example.vn",
                      subject="Hóa đơn thuế",
                      body="Tôi muốn xuất hóa đơn điện tử và tra cứu mã số thuế.")
    inbox.enqueue(m2)
    agent.tick()
    out["results"]["oot"] = {"trace": _trace(store, m2.msg_id)}
    # Case 3: healthy support (INST-H1 ALREADY_ACTIVE) -> support skill, no restart.
    m3 = EmailMessage(msg_id=f"{reranker_mode}-c3", sender="minhanh@example.vn",
                      subject="Kiểm tra website",
                      body="shop-minh.vn đang chạy chậm, kiểm tra giúp tôi.")
    inbox.enqueue(m3)
    agent.tick()
    out["results"]["support"] = {"trace": _trace(store, m3.msg_id)}
    agent.store.close()
    store.close()
    tmp.cleanup()
    return out


def main():
    print(json.dumps(_run("jev", "real_jev"), ensure_ascii=False, indent=2))
    print(json.dumps(_run("weighted", "fallback_weighted"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
