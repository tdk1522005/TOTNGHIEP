"""
Conftest M1: fixture DB tạm + seed + engine. KHÔNG dùng file demo/runtime đang
chạy, không gọi mạng (fake providers), không cần Ollama/FAISS/Gmail (A28).
"""

import tempfile
from pathlib import Path

import pytest

from src.clock import Clock, parse_iso
from src.config import Settings
from src.seed import seed
from src.storage.sqlite_store import SQLiteStore, new_id
from src.models.v2 import (
    DomainEvent,
    ExtractedGoal,
    IntentGroup,
)
from src.workflows.engine import OrchestrationEngine

FIXED_NOW = parse_iso("2026-11-05T00:00:00Z")


class TempDB:
    """DB tạm + seed + services bundle cho 1 scenario."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="datn_v2_")
        self.db_path = Path(self._tmp.name) / "test.db"
        self.clock = Clock(mode="fixed", fixed_now="2026-11-05T00:00:00Z")
        self.settings = Settings(db_path=self.db_path, clock_mode="fixed",
                                  llm_provider="fake", draft_mode="template",
                                  embedding_provider="hash",
                                  reranker_mode="weighted",
                                  environment="simulation")
        self.store = SQLiteStore(self.db_path, self.clock)
        self.store.migrate()
        self.seeded = seed(self.store, now=self.clock.now())
        self.engine = OrchestrationEngine(self.store, self.clock, self.settings)

    def goals(self, customer_id, goals_spec, case_id=None, sender=None) -> tuple:
        """Tạo case + goals từ spec.

        goals_spec: list dict {intent, action, entities, conditions, constraints}
        Trả về (case_id, [goal_id...])."""
        case_id = case_id or new_id("case")
        sender = sender or f"{customer_id}@example.vn"
        self.store.create_case(case_id, sender, customer_id=customer_id)
        goal_ids = []
        for i, spec in enumerate(goals_spec):
            g = ExtractedGoal(
                goal_id=new_id(f"g{i}"),
                intent=IntentGroup(spec["intent"]),
                requested_action=spec.get("action", ""),
                entities=spec.get("entities", {}),
                conditions=spec.get("conditions", []),
                constraints=spec.get("constraints", []),
            )
            goal_ids.append(g.goal_id)
        out = self.engine.compile_and_store(case_id, _as_goal_models(goal_ids, goals_spec))
        return case_id, goal_ids

    def close(self):
        self.store.close()
        self._tmp.cleanup()


def _as_goal_models(goal_ids, goals_spec):
    return [
        ExtractedGoal(
            goal_id=goal_ids[i],
            intent=IntentGroup(spec["intent"]),
            requested_action=spec.get("action", ""),
            entities=spec.get("entities", {}),
            conditions=spec.get("conditions", []),
            constraints=spec.get("constraints", []),
        )
        for i, spec in enumerate(goals_spec)
    ]


@pytest.fixture
def db():
    t = TempDB()
    yield t
    t.close()


# ----------------------------------------------------------------- helpers
def paid_event(case_id, order_id, amount=450_000, source="payment_simulator",
               external_id=None, clock=None) -> DomainEvent:
    return DomainEvent(
        event_id=new_id("evt"),
        source=source,
        external_event_id=external_id or new_id("ext"),
        type="payment.paid",
        case_id=case_id,
        actor="payment_simulator",
        occurred_at=(clock.now() if clock else FIXED_NOW),
        payload={"order_id": order_id, "amount_vnd": amount, "currency": "VND",
                 "transaction_id": f"TXN-{order_id}"},
    )
