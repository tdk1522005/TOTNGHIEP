"""Website content and snapshots for the local hosting data plane."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


def content_bytes(content: dict) -> bytes:
    return json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8")


def content_hash(content: dict) -> str:
    return hashlib.sha256(content_bytes(content)).hexdigest()


class LocalSiteData:
    """Keep the live content, safety snapshot and restore record in one commit."""

    def __init__(self, control_db: Path):
        self.path = control_db.with_name(f"{control_db.stem}-website-content.db")

    def initialize(self) -> None:
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS websites (
                    instance_id TEXT PRIMARY KEY, content BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    instance_id TEXT NOT NULL, backup_id TEXT NOT NULL, content BLOB NOT NULL,
                    PRIMARY KEY(instance_id, backup_id)
                );
                CREATE TABLE IF NOT EXISTS restore_runs (
                    operation_id TEXT PRIMARY KEY, instance_id TEXT NOT NULL,
                    backup_id TEXT NOT NULL, result TEXT NOT NULL
                );
            """)
            current = {"version": "V3", "catalog": ["Giày thể thao", "Giày chạy bộ"]}
            earlier = {"version": "V2", "catalog": ["Giày da cổ điển", "Giày vải"]}
            conn.execute("INSERT OR IGNORE INTO websites VALUES (?, ?)",
                         ("INST-H1", content_bytes(current)))
            conn.execute("INSERT OR IGNORE INTO snapshots VALUES (?, ?, ?)",
                         ("INST-H1", "bkp-seed-h1", content_bytes(earlier)))

    @contextmanager
    def _connect(self, read_only: bool = False):
        mode = "ro" if read_only else "rwc"
        uri = self.path.resolve().as_uri() + f"?mode={mode}"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn, conn:
            yield conn

    def current(self, instance_id: str) -> dict | None:
        with self._connect(read_only=True) as conn:
            row = conn.execute("SELECT content FROM websites WHERE instance_id=?",
                               (instance_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def snapshot_info(self, instance_id: str, backup_id: str) -> dict | None:
        with self._connect(read_only=True) as conn:
            row = conn.execute("SELECT content FROM snapshots WHERE instance_id=? AND backup_id=?",
                               (instance_id, backup_id)).fetchone()
        if row is None:
            return None
        return self._describe(json.loads(row[0]))

    def capture(self, instance_id: str, backup_id: str) -> dict | None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT content FROM websites WHERE instance_id=?",
                               (instance_id,)).fetchone()
            if row is None:
                return None
            conn.execute("INSERT INTO snapshots VALUES (?, ?, ?)", (instance_id, backup_id, row[0]))
            return self._describe(json.loads(row[0]))

    def restore(self, instance_id: str, backup_id: str, expected_hash: str,
                operation_id: str, restored_at: str) -> dict:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = conn.execute(
                "SELECT instance_id, backup_id, result FROM restore_runs WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
            if previous:
                result = json.loads(previous[2])
                if previous[:2] == (instance_id, backup_id) and result["content_sha256"] == expected_hash:
                    return result
                return {"ok": False, "error_code": "RESTORE_OPERATION_MISMATCH"}

            target = conn.execute("SELECT content FROM snapshots WHERE instance_id=? AND backup_id=?",
                                  (instance_id, backup_id)).fetchone()
            active = conn.execute("SELECT content FROM websites WHERE instance_id=?",
                                  (instance_id,)).fetchone()
            if target is None or active is None:
                return {"ok": False, "error_code": "BACKUP_CONTENT_UNAVAILABLE"}
            selected = self._describe(json.loads(target[0]))
            if selected["content_sha256"] != expected_hash:
                return {"ok": False, "error_code": "BACKUP_CONTENT_CHANGED"}

            safety = self._describe(json.loads(active[0]))
            safety_id = f"safety_{operation_id}"
            conn.execute("INSERT INTO snapshots VALUES (?, ?, ?)", (instance_id, safety_id, active[0]))
            conn.execute("UPDATE websites SET content=? WHERE instance_id=?", (target[0], instance_id))
            result = {
                "ok": True, "restored_at": restored_at, **selected,
                "safety_backup_id": safety_id, "previous_version": safety["content_version"],
                "safety_content_sha256": safety["content_sha256"],
            }
            conn.execute("INSERT INTO restore_runs VALUES (?, ?, ?, ?)",
                         (operation_id, instance_id, backup_id, json.dumps(result)))
            return result

    @staticmethod
    def _describe(content: dict) -> dict:
        return {"content_version": content["version"], "content_sha256": content_hash(content)}
