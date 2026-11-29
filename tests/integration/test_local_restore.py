"""Exercise mail, API, engine, persisted content and HTTP in one restore."""

import json
from pathlib import Path
from urllib.request import urlopen

import pytest
from fastapi.testclient import TestClient

from src.business.hosting import HostingService
from src.business.local_hosting_sim import start_server
from src.business.local_site_data import content_hash
from src.business.vps_backend import LocalWebHostingBackend
from src.config import Settings
from src.runtime.agent import OrchestrationAgent
from src.seed_hosting import seed_hosting
from src.services.inbox import EmailMessage, MockInbox
from src.services.providers.base import GenerationResult
from src.web import ops


class RestoreDraftStub:
    name = "ollama"
    model = "qwen2.5:3b"

    def generate_structured(self, messages, response_schema, *, request_id):
        return GenerationResult(parsed_data={
            "courtesy": "Cảm ơn Quý khách đã liên hệ với đội ngũ hỗ trợ.", "position": "before",
        })


@pytest.fixture
def restore_case(tmp_path, monkeypatch):
    settings = Settings(
        db_path=tmp_path / "restore.db", clock_mode="fixed", orchestration_v2=True,
        vps_backend="localweb", llm_provider="ollama", draft_mode="llm",
        embedding_provider="hash", reranker_mode="weighted", jev_enabled=False,
    )
    monkeypatch.setattr("src.services.providers.make_provider", lambda _: RestoreDraftStub())
    inbox = MockInbox([EmailMessage(
        "restore-email", "minhanh@example.vn",
        "Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao bkp-seed-h1.",
        subject="Khôi phục shop-minh.vn",
    )])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    from src.seed import seed
    seed(agent.store, now=agent.clock.now())
    seed_hosting(agent.store, now=agent.clock.now())
    server, port = start_server(db_path=settings.db_path, state_path=tmp_path / "hosting.json")
    settings.local_hosting_url = f"http://127.0.0.1:{port}"
    monkeypatch.setattr(ops, "get_clock", lambda _: agent.clock)
    monkeypatch.setattr(ops, "Settings", lambda **_: settings)
    monkeypatch.setattr(ops, "CTX", {})
    try:
        with TestClient(ops.app(str(settings.db_path))) as client:
            assert agent.tick()["ingested"] == 1
            yield agent, server, client
    finally:
        ops.CTX["store"].close()
        agent.stop()
        server.shutdown()
        server.server_close()


def _approval(client):
    pending = client.get("/api/approvals").json()["pending"]
    assert len(pending) == 1
    return pending[0]


def _decide(client, approval, decision):
    return client.post(f"/api/approvals/{approval['approval_id']}/decide",
                       json={"decision": decision, "actor": "nv-web"})


@pytest.mark.parametrize("scenario", ["approve", "reject", "wrong_hash", "expired",
                                      "stale_plan", "bad_http", "wrong_content"])
def test_restore_outcomes(restore_case, scenario, monkeypatch):
    agent, server, client = restore_case
    approval = _approval(client)
    case_id = approval["case_id"]
    context = approval["context"]
    url = agent.settings.local_hosting_url + "/instances/INST-H1/"
    content = server.datn_site_data

    assert context["backup_id"] == "bkp-seed-h1"
    assert context["content_version"] == "V2"
    assert approval["plan_revision"] == approval["task_revision"] == 1
    assert agent.store.get_case(case_id)["plan_revision"] == 1
    with urlopen(url + "data.json", timeout=5) as response:
        before = json.load(response)
    with urlopen(url, timeout=5) as response:
        assert "Danh mục – V3" in response.read().decode("utf-8")
    assert before["version"] == "V3"
    assert content.current("INST-H1") == before
    assert agent.store.get_instance("INST-H1")["restored_at"] is None
    assert content.snapshot_info("INST-H1", "safety_" + approval["approval_id"]) is None
    assert "bkp-seed-h1 (V2) đang chờ" in agent.store.get_outbox(case_id)[0]["body"]
    initial_draft = json.loads(agent.store.get_case(case_id)["metadata"])["jev_kb_trace"]["draft"]
    assert initial_draft["actual_arm"] == "llm" and initial_draft["model"] == "qwen2.5:3b"

    if scenario == "approve":
        service = HostingService(agent.store, agent.clock, LocalWebHostingBackend(agent.settings, agent.store))
        latest = service.take_backup("INST-H1", "KH-001")
        assert latest["ok"] and latest["backup_id"] != context["backup_id"]
    elif scenario == "expired":
        agent.clock.advance(agent.settings.approval_timeout_seconds)
    elif scenario == "stale_plan":
        agent.store.update_case(case_id, plan_revision=2)
    elif scenario == "wrong_hash":
        agent.store.connect().execute("UPDATE approvals SET arguments_hash='changed' WHERE approval_id=?",
                                      (approval["approval_id"],))
    elif scenario == "bad_http":
        server.datn_state.upsert("INST-H1", False)
    elif scenario == "wrong_content":
        monkeypatch.setattr(content, "current", lambda _: before)

    decision = "reject" if scenario == "reject" else "approve"
    response = _decide(client, approval, decision)
    assert response.status_code == (409 if scenario in ("expired", "stale_plan") else 200)
    agent.tick()
    receipts = {r["action_type"]: r for r in agent.store.get_receipts(case_id)}
    emails = {r["notification_kind"]: r["body"] for r in agent.store.get_outbox(case_id)}
    if "result" in emails:
        final_draft = json.loads(agent.store.get_case(case_id)["metadata"])["result_draft"]
        assert final_draft["actual_arm"] == "llm" and final_draft["model"] == "qwen2.5:3b"
        assert "Cảm ơn Quý khách" in emails["result"]
    if scenario in ("reject", "wrong_hash", "expired", "stale_plan"):
        assert "hosting.backup.restore" not in receipts
        assert agent.store.get_instance("INST-H1")["restored_at"] is None
        assert content.current("INST-H1") == before
        if scenario == "reject":
            assert "đã bị từ chối" in emails["result"]
        if scenario in ("wrong_hash", "expired"):
            assert _approval(client)["approval_id"] != approval["approval_id"]
        return

    applied = json.loads(receipts["hosting.backup.restore"]["outputs"])
    assert applied["backup_id"] == context["backup_id"]
    assert applied["previous_version"] == "V3"
    safety = content.snapshot_info("INST-H1", applied["safety_backup_id"])
    assert safety["content_sha256"] == content_hash(before)
    verified_receipt = receipts["hosting.postcondition.verify"]
    verification = json.loads(verified_receipt["outputs"])
    if scenario == "approve":
        with urlopen(url + "data.json", timeout=5) as response:
            active = json.load(response)
        with urlopen(url, timeout=5) as response:
            assert "Danh mục – V2" in response.read().decode("utf-8")
        assert active["version"] == "V2" and active["catalog"] != before["catalog"]
        assert verification["content_check"]["content_sha256"] == context["content_sha256"]
        assert verification["verdict"] == "SUCCESS"
        assert agent.store.get_case(case_id)["processing_state"] == "completed"
        assert "Đã khôi phục shop-minh.vn từ bản sao bkp-seed-h1 (V2)" in emails["result"]
        assert _decide(client, approval, "approve").status_code == 409
    else:
        assert verified_receipt["status"] == "failed"
        assert verification["verdict"] == "FAILED"
        assert agent.store.get_case(case_id)["processing_state"] == "partial"
        assert agent.store.open_escalations(case_id)
        assert "hậu kiểm chưa đạt" in emails["result"]


def test_wrong_restore_draft_cannot_claim_success_after_rejection(restore_case, monkeypatch):
    agent, _, client = restore_case
    approval = _approval(client)

    def wrong_status(*args, **kwargs):
        return GenerationResult(parsed_data={
            "courtesy": "Đã khôi phục shop-minh.vn từ bản sao bkp-seed-h1 (V2).",
            "position": "before",
        })

    monkeypatch.setattr(agent.mp.draft_llm, "generate_structured", wrong_status)
    assert _decide(client, approval, "reject").status_code == 200
    agent.tick()

    case_id = approval["case_id"]
    result = next(r for r in agent.store.get_outbox(case_id) if r["notification_kind"] == "result")
    assert "đã bị từ chối" in result["body"]
    assert "Đã khôi phục" not in result["body"]
    trace = json.loads(agent.store.get_case(case_id)["metadata"])["result_draft"]
    assert trace["actual_arm"] == "template"
    assert trace["fallback_reasons"] == ["llm_invalid_restore_status_draft"]
