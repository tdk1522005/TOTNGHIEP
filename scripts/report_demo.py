"""Launch a report session in a separate, reproducible runtime database."""

import argparse
import errno
import json
import os
import socket
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from urllib.request import urlopen

from src.business.local_site_data import LocalSiteData


ROOT = Path(__file__).resolve().parents[1]
SOURCE_NAME = "demo_baocao_20261129_r1.db"
REPORT_NAME = "bao_cao.db"
HOSTING_PORT = 8090
WEB_PORT = 8001
ROLES = ("hosting", "web", "agent")


@contextmanager
def _lock(runtime: Path, role: str):
    import msvcrt

    lock_dir = runtime / ".report-locks"
    if not lock_dir.resolve().is_relative_to(runtime):
        raise RuntimeError("Thư mục khóa báo cáo nằm ngoài data/runtime.")
    lock_dir.mkdir(exist_ok=True)
    lock_path = lock_dir / f"{role}.lock"
    if not lock_path.resolve().is_relative_to(lock_dir):
        raise RuntimeError("Tệp khóa báo cáo nằm ngoài thư mục khóa.")
    with lock_path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError(f"Tiến trình {role} báo cáo đang chạy. Hãy dừng cửa sổ đó trước.") from exc
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def _state_path(db: Path) -> Path:
    return db.with_name(f"{db.stem}-hosting.json")


def _seed_report(source: Path, target: Path) -> int:
    if not source.is_file():
        raise RuntimeError(f"Thiếu DB diễn tập để lấy đăng ký khách hàng: {source.name}.")
    prepared_at = datetime.now(timezone.utc)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as origin, \
            closing(sqlite3.connect(target)) as db:
        origin.backup(db)
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            for table in (
                "outbox", "processing_traces", "case_messages", "tasks", "action_receipts",
                "approvals", "events", "escalations", "goals", "plans", "cases", "messages",
                "identity_challenges", "devices", "payments", "licenses", "orders", "invoices",
                "credential_changes", "customer_credentials", "mailbox_cursors",
            ):
                db.execute(f"DELETE FROM {table}")
            db.execute("DELETE FROM backups WHERE backup_id <> 'bkp-seed-h1'")
            demo_only = ("INST-H3", "INST-H4", "INST-H6")
            db.execute("DELETE FROM site_domains WHERE instance_id IN (?, ?, ?)", demo_only)
            db.execute("DELETE FROM site_instances WHERE instance_id IN (?, ?, ?)", demo_only)
            if not db.execute("SELECT 1 FROM backups WHERE backup_id='bkp-seed-h1' AND instance_id='INST-H1'").fetchone():
                raise RuntimeError("Thiếu bản sao V2 bkp-seed-h1 cho ca khôi phục.")
            sites = db.execute(
                "UPDATE site_instances SET status=CASE WHEN instance_id IN ('INST-H5', 'INST-H7')"
                " THEN 'down' ELSE 'active' END, last_restart_at=NULL, restart_ready_at=NULL,"
                " restored_at=NULL, last_backup_at=NULL, updated_at=?"
                " WHERE instance_id IN ('INST-H1', 'INST-H2', 'INST-H5', 'INST-H7')",
                (prepared_at.isoformat(),),
            )
            if sites.rowcount != 4:
                raise RuntimeError("DB nguồn thiếu website cần dùng trong buổi báo cáo.")
            cutoff = int(prepared_at.timestamp())
            db.execute("INSERT INTO mailbox_cursors VALUES ('gmail', 'report-start', ?, ?)",
                       (str(cutoff), prepared_at.isoformat()))
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("DB báo cáo vi phạm khóa ngoại.")
        db.execute("PRAGMA journal_mode = DELETE")
    LocalSiteData(target).initialize()
    return cutoff


def _prepare_report(source: Path, db: Path) -> Path | None:
    content = LocalSiteData(db).path
    state = _state_path(db)
    previous = [db, content, state]
    previous.extend(p.with_name(p.name + suffix) for p in (db, content)
                    for suffix in ("-wal", "-shm", "-journal"))
    if not all(p.resolve().is_relative_to(db.parent) for p in previous):
        raise RuntimeError("Tệp báo cáo trỏ ra ngoài data/runtime.")

    backup_root = db.parent / "report_backups"
    if not backup_root.resolve().is_relative_to(db.parent):
        raise RuntimeError("Thư mục bản lưu nằm ngoài data/runtime.")
    backup = None
    with TemporaryDirectory(prefix="report-prepare-", dir=db.parent) as temp:
        staged_db = Path(temp) / db.name
        _seed_report(source, staged_db)
        moved = []
        installed = []
        try:
            for item in previous:
                if item.exists():
                    if backup is None:
                        backup_root.mkdir(exist_ok=True)
                        backup = Path(mkdtemp(prefix="before-clear-", dir=backup_root))
                    saved = backup / item.name
                    item.replace(saved)
                    moved.append((item, saved))
            for staged, target in ((staged_db, db), (LocalSiteData(staged_db).path, content)):
                staged.replace(target)
                installed.append(target)
        except OSError:
            for target in installed:
                target.unlink()
            for original, saved in reversed(moved):
                saved.replace(original)
            raise
    return backup


def _require_free(port: int) -> None:
    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", port))
    except OSError as exc:
        if exc.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(exc, "winerror", None) != 10048:
            raise
        raise RuntimeError(f"Cổng {port} chưa dùng được. Hãy dừng terminal cũ nếu còn mở.") from exc


def _start(role: str, db: Path) -> int:
    if not db.is_file():
        raise RuntimeError("Chưa có DB báo cáo. Hãy bấm 01-Clear-DB.cmd trước.")
    os.environ.update(DATN_CLOCK_MODE="system", DATN_ORCHESTRATION_V2="1",
                      DATN_VPS_BACKEND="localweb", DATN_LOCAL_HOSTING_URL=f"http://127.0.0.1:{HOSTING_PORT}",
                      DATN_EMBEDDING_PROVIDER="hash", DATN_LLM_BASE_URL="http://127.0.0.1:11434")
    os.environ.setdefault("DATN_RESTART_PROBE_SECONDS", "30")
    if role == "hosting":
        _require_free(HOSTING_PORT)
        from src.business.local_hosting_sim import main
        return main(["--port", str(HOSTING_PORT), "--sync-db", str(db), "--state", str(_state_path(db))])
    if role == "web":
        _require_free(WEB_PORT)
        from src.web.ops import main
        return main(["--port", str(WEB_PORT), "--db", str(db)])

    with urlopen(f"http://127.0.0.1:{WEB_PORT}/api/health", timeout=5) as response:
        web_db = Path(json.load(response)["db"]).resolve()
    if web_db != db:
        raise RuntimeError("Web Ops đang dùng DB khác. Hãy mở bằng 03-Web-Ops.cmd.")
    with urlopen(f"http://127.0.0.1:{HOSTING_PORT}/control/status", timeout=5) as response:
        state = json.load(response)
    if "INST-H1" not in state.get("services", {}):
        raise RuntimeError("Hosting localhost chưa có dữ liệu báo cáo. Hãy mở 02-Hosting-Localhost.cmd.")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        cursor = conn.execute("SELECT cursor FROM mailbox_cursors WHERE provider='gmail' AND mailbox_id='report-start'").fetchone()
    if not cursor:
        raise RuntimeError("DB báo cáo thiếu mốc nhận thư. Hãy bấm 01-Clear-DB.cmd.")
    os.environ["DATN_GMAIL_RECEIVED_AFTER"] = str(int(cursor[0]))
    from src.runtime.agent import main
    return main(["--db", str(db), "--mode", "gmail", "--poll", "3", "--no-seed"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("reset", *ROLES))
    role = parser.parse_args().role
    runtime = (ROOT / "data" / "runtime").resolve()
    db = runtime / REPORT_NAME
    source = (runtime / SOURCE_NAME).resolve()
    if (not runtime.is_relative_to(ROOT) or db.resolve() != db
            or not source.is_relative_to(runtime)):
        print("[Báo cáo] Đường dẫn dữ liệu nằm ngoài thư mục dự án.")
        return 1
    try:
        if role != "reset":
            with _lock(runtime, role):
                return _start(role, db)
        with ExitStack() as locks:
            for active_role in ROLES:
                locks.enter_context(_lock(runtime, active_role))
            for port in (HOSTING_PORT, WEB_PORT):
                _require_free(port)
            backup = _prepare_report(source, db)
        print(f"[Báo cáo] Sẵn sàng: {db.name} có 0 ca, 0 thư đi. Đã lọc hosting mẫu khỏi bộ báo cáo.")
        if backup is not None:
            print(f"[Báo cáo] Bản lưu lượt trước: {backup}")
        return 0
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as exc:
        print(f"[Báo cáo] {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
