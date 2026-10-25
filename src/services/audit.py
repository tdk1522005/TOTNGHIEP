"""Audit logging for processed requests."""

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

import yaml


class AuditLogger:
    """Append one privacy-conscious JSON record per processed request."""

    def __init__(
        self,
        enabled: Optional[bool] = None,
        log_dir: Optional[str] = None,
    ):
        self.project_root = Path(__file__).resolve().parents[2]
        config_path = self.project_root / "config.yaml"

        config = {}
        if config_path.exists():
            with config_path.open("r", encoding="utf-8") as file:
                config = yaml.safe_load(file) or {}

        audit_config = config.get("audit", {})
        self.enabled = (
            bool(audit_config.get("enabled", False))
            if enabled is None
            else enabled
        )

        configured_dir = log_dir or audit_config.get("log_dir", "logs")
        configured_path = Path(configured_dir)
        self.log_dir = (
            configured_path
            if configured_path.is_absolute()
            else self.project_root / configured_path
        )

        self._write_lock = threading.Lock()

    def log_processed_request(self, processed) -> Optional[Path]:
        """Write processing metadata without raw text or entity values."""

        if not self.enabled:
            return None

        verification = processed.verification
        intent = processed.intent

        record = {
            "event": "request_processed",
            "logged_at": datetime.now().astimezone().isoformat(),
            "request_id": processed.original.request_id,
            "source": processed.original.source,
            "received_at": processed.original.timestamp.isoformat(),
            "processed_at": (
                processed.processed_at.isoformat()
                if processed.processed_at
                else None
            ),
            "intent": intent.type.value if intent else None,
            "intent_confidence": intent.confidence if intent else None,
            "state": processed.state.value,
            "entity_count": len(processed.entities),
            "verification": {
                "is_verified": verification.is_verified,
                "confidence": verification.confidence,
                "issues": [
                    {
                        "field": issue.field,
                        "issue_type": issue.issue_type,
                        "severity": issue.severity,
                    }
                    for issue in verification.issues
                ],
            } if verification else None,
        }

        filename = f"audit_{datetime.now().strftime('%Y-%m-%d')}.jsonl"
        output_path = self.log_dir / filename
        line = json.dumps(record, ensure_ascii=False) + "\n"

        self.log_dir.mkdir(parents=True, exist_ok=True)
        with self._write_lock:
            with output_path.open("a", encoding="utf-8") as file:
                file.write(line)

        return output_path
