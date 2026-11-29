"""DB-level logic verification for the real-Jev E2E cases (no email out)."""
from pathlib import Path
from tempfile import TemporaryDirectory

from src.clock import Clock
from src.config import Settings
from src.runtime.agent import OrchestrationAgent
from src.services.inbox import EmailMessage, MockInbox
from src.seed_hosting import seed_hosting
from src.storage.sqlite_store import SQLiteStore

FAILS = []


def check(label, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    if not cond:
        FAILS.append(label)
    print(f"[{mark}] {label} {detail}")


def main():
    tmp = TemporaryDirectory(prefix="datn_e2e_verify_")
    db_path = Path(tmp.name) / "verify.db"
    settings = Settings(db_path=db_path, clock_mode="fixed",
                         llm_provider="ollama", embedding_provider="ollama",
                         reranker_mode="jev", orchestration_v2=True)
    settings.ensure_runtime_dir()
    inbox = MockInbox()
    seed_store = SQLiteStore(db_path, Clock(mode="fixed", fixed_now=settings.fixed_now))
    seed_store.migrate()
    seed_hosting(seed_store, now=seed_store.clock.now())
    seed_store.close()
    # Agent tạo clock/engine riêng (get_clock(settings)) -> PHẢI advance
    # agent.clock, engine chỉ nhìn thấy mốc SLA qua clock đó.
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    store = agent.store
    clock = agent.clock

    # C1: INST-H5 DOWN -> restart + wait SLA + postcondition verify SUCCESS.
    m1 = EmailMessage(msg_id="v-c1", sender="ducthang@example.vn",
                      subject="web down",
                      body="shop-thang.vn không truy cập được, khởi động lại giúp.")
    inbox.enqueue(m1)
    agent.tick()
    case1 = store.connect().execute(
        "SELECT case_id FROM outbox WHERE inbound_msg_id='v-c1'").fetchone()["case_id"]
    tasks1 = store.connect().execute(
        "SELECT handler, state FROM tasks WHERE case_id=? ORDER BY handler",
        (case1,)).fetchall()
    restart_row = [r for r in tasks1 if "restart" in r["handler"]]
    verify_row = [r for r in tasks1 if "postcondition" in r["handler"]]
    check("C1 restart task exists", bool(restart_row),
          f"{restart_row[0]['state'] if restart_row else '-'}")
    check("C1 restart WAITING (SLA 5p)", restart_row and restart_row[0]["state"] == "waiting",
          f"state={restart_row[0]['state'] if restart_row else '-'}")
    check("C1 verify task not yet succeeded (chưa qua SLA)",
          verify_row and verify_row[0]["state"] != "succeeded",
          f"state={verify_row[0]['state'] if verify_row else 'MISSING'}")

    clock.advance(6 * 60)
    agent.engine.run_due(case1)
    agent.tick()
    tasks1b = store.connect().execute(
        "SELECT handler, state FROM tasks WHERE case_id=? ORDER BY handler",
        (case1,)).fetchall()
    restart1b = [r for r in tasks1b if "restart" in r["handler"]][0]
    verify1b = [r for r in tasks1b if "postcondition" in r["handler"]]
    check("C1 after SLA: restart settled", restart1b["state"] in ("succeeded", "failed"),
          f"state={restart1b['state']}")
    inst_h5 = store.connect().execute(
        "SELECT status FROM site_instances WHERE instance_id='INST-H5'").fetchone()
    check("C1 INST-H5 active after SLA", inst_h5["status"] == "active",
          f"status={inst_h5['status']}")
    check("C1 verify SUCCESS (postcondition active)",
          verify1b and verify1b[0]["state"] == "succeeded",
          f"state={verify1b[0]['state'] if verify1b else 'MISSING'}")
    esc1 = store.connect().execute(
        "SELECT COUNT(*) c FROM escalations WHERE case_id=?", (case1,)).fetchone()["c"]
    check("C1 no escalation (thành công)", esc1 == 0, f"count={esc1}")
    out1 = store.connect().execute(
        "SELECT status FROM outbox WHERE inbound_msg_id='v-c1' AND status IN ('sent','sent-sim')").fetchall()
    check("C1 outbox sent-sim (draft+result, mock)", len(out1) >= 1, f"rows={len(out1)}")

    # C2: OOT (thuế/hóa đơn) -> escalation OUT_OF_SCOPE, không task hosting.
    m2 = EmailMessage(msg_id="v-c2", sender="minhanh@example.vn",
                      subject="thuế",
                      body="Tôi muốn xuất hóa đơn điện tử và tra cứu mã số thuế.")
    inbox.enqueue(m2)
    agent.tick()
    case2 = store.connect().execute(
        "SELECT case_id FROM outbox WHERE inbound_msg_id='v-c2'").fetchone()["case_id"]
    esc2 = store.connect().execute(
        "SELECT reason_code FROM escalations WHERE case_id=?", (case2,)).fetchall()
    check("C2 escalation OUT_OF_SCOPE",
          any(r["reason_code"] == "OUT_OF_SCOPE" for r in esc2),
          f"reasons={[r['reason_code'] for r in esc2]}")
    tasks2 = store.connect().execute(
        "SELECT COUNT(*) c FROM tasks WHERE case_id=?", (case2,)).fetchone()["c"]
    check("C2 no hosting tasks (OOT)", tasks2 == 0, f"tasks={tasks2}")
    oot_out = store.connect().execute(
        "SELECT COUNT(*) c FROM outbox WHERE inbound_msg_id='v-c2' AND status='sent-sim'").fetchone()["c"]
    check("C2 OOT email sent-sim", oot_out >= 1, f"rows={oot_out}")

    # C3: healthy (ALREADY_ACTIVE) -> support, KHÔNG restart, KHÔNG mutation.
    m3 = EmailMessage(msg_id="v-c3", sender="minhanh@example.vn",
                      subject="chậm",
                      body="shop-minh.vn đang chạy chậm, kiểm tra giúp.")
    inbox.enqueue(m3)
    agent.tick()
    case3 = store.connect().execute(
        "SELECT case_id FROM outbox WHERE inbound_msg_id='v-c3'").fetchone()["case_id"]
    tasks3 = store.connect().execute(
        "SELECT handler, state FROM tasks WHERE case_id=? ORDER BY handler",
        (case3,)).fetchall()
    restart3 = [r for r in tasks3 if "restart" in r["handler"]]
    check("C3 restart never executed (ALREADY_ACTIVE)",
          all(r["state"] != "succeeded" for r in restart3),
          f"restart_states={[(r['handler'], r['state']) for r in restart3]}")
    inst_h1 = store.connect().execute(
        "SELECT status FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    check("C3 INST-H1 unchanged active", inst_h1["status"] == "active",
          f"status={inst_h1['status']}")
    esc3 = store.connect().execute(
        "SELECT COUNT(*) c FROM escalations WHERE case_id=?", (case3,)).fetchone()["c"]
    check("C3 no escalation (trong phạm vi)", esc3 == 0, f"count={esc3}")
    support_out = store.connect().execute(
        "SELECT COUNT(*) c FROM outbox WHERE inbound_msg_id='v-c3' AND status='sent-sim'").fetchone()["c"]
    check("C3 support email sent-sim", support_out >= 1, f"rows={support_out}")

    agent.store.close()
    tmp.cleanup()
    print("=" * 40)
    print("RESULT:", "ALL PASS" if not FAILS else f"FAILED: {FAILS}")


if __name__ == "__main__":
    main()
