"""
Server "dịch vụ hosting" CHẠY THẬT trên máy local (phương án mock+local,
19/11). Stdlib only (http.server) - không thêm dependency, không thuê VPS.

KHÁI NIỆM: đây là DATA PLANE (web thật). DB SQLite (control plane) CHỈ
lưu trạng thái quản trị; "web có sống không" được quyết định bởi server
này (HTTP 200 hay không), đúng như VPS thật - cùng 1 interface
HostingBackend (SimBackend=chỉ DB, SshVpsBackend=SSH+HTTP, backend local
này=HTTP local). Agent/Handler không đổi khi chuyển backend.

API:
  GET  /                          danh sách service (HTML, cho người demo)
  GET  /instances/<id>/          TRANG WEB CỦA INSTANCE:
                                   200 nếu service đang chạy (sống thật)
                                   503 nếu stopped; 404 nếu không tồn tại
  POST /control/<id>/stop        dừng service (demo: "làm sập web")
  POST /control/<id>/restart     restart THẬT: stop ngay, tự start lại sau
                                   `restart_delay` giây (mô phỏng khởi động)
  POST /control/<id>/activate   tạo (nếu chưa có) + chạy service (luồng mua)
  GET  /control/status           JSON toàn bộ trạng thái (tooling/test)

Trạng thái lưu file JSON (data/runtime/local_hosting_state.json) để giữ
giữa các lần chạy - nhưng MỌI LẦN DEMO có thể xoá file + --sync-db để
đồng bộ lại từ DB (tái lập được, offline).

Chạy:  python -m src.business.local_hosting_sim --port 8090
       --state data/runtime/local_hosting_state.json --restart-delay 3
       [--sync-db data/runtime/demo.db]
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional

from .local_site_data import LocalSiteData, content_bytes

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE = PROJECT_ROOT / "data" / "runtime" / "local_hosting_state.json"
DEFAULT_PORT = 8090
DEFAULT_RESTART_DELAY = 3.0

# ---------------------------------------------------------------- frontend
# (27/11) LỚP TRÌNH DIỄN TĨNH (presentation-only) — KHÔNG phải data/logic.
# Mỗi instance CHẠY ĐƯỢC được gán một cửa hàng demo (HTML/CSS/JS tĩnh) để web
# "đang sống" hiển thị giao diện riêng thay vì trang thông báo chung.
#
# BẤT BIẾN GIỮ NGUYÊN (đây là điểm then để KHÔNG phá kiến trúc):
#   - HTTP status semantics y hệt: running->200, stopped->503, unknown->404.
#   - /control/* , /control/status, state JSON, sync-db: KHÔNG đổi.
#   - Orchestration / receipt / workflow / SQLite control plane: KHÔNG đổi.
#   - live_check chỉ đọc HTTP status của GET /instances/<id>/ -> vẫn 200.
#   - KHÔNG dùng domain Internet thật (KH-001.vn...); label KH-00x chỉ hiển thị.
#   - Không thanh toán/đăng nhập/API ngoài/thu thập dữ liệu (giữ CSP asset).
# Serve the assets available inside the project.
DEFAULT_FRONTEND_ROOT = PROJECT_ROOT / "data" / "runtime" / "frontend_sites"
# instance_id -> (thư mục frontend, label hiển thị khách). Chỉ 4 fixture active.
FRONTEND_MAP = {
    "INST-T-5976-13": ("01-atelier-thoi-trang", "KH-TEST-5976"),
    "INST-H1": ("02-pulse-giay-dep", "KH-001"),
    "INST-H2": ("03-basil-nha-hang", "KH-002"),
    "INST-H5": ("04-nest-noi-that", "KH-005"),
    "INST-H7": ("01-atelier-thoi-trang", "shop-minh-vps.vn"),
}
# asset duy nhất được phép phục vụ cho người xem (backend CHỈ gọi index).
_FRONTEND_ASSETS = ("index.html", "styles.css", "app.js")


class SimState:
    """State file: {services: {id: {running, domain, stopped_at}}} + lock."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.data: Dict[str, dict] = {"services": {}}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
                self.data.setdefault("services", {})
            except (ValueError, OSError):
                self.data = {"services": {}}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(self.data, ensure_ascii=False, indent=1)
        try:
            # ghi atomic (tmp + rename) khi duoc (mac dinh)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(data, encoding="utf-8")
            tmp.replace(self.path)
        except (PermissionError, OSError):
            # Windows/OneDrive: rename bi khoa (file watch/antivirus) ->
            # ghi truc tiep vao duong (state file cua sim, 0 yeu cau
            # no-atomic - duoc nhun cho demo local).
            self.path.write_text(data, encoding="utf-8")

    def upsert(self, instance_id: str, running: bool, domain: str = "", *,
               operation_id: Optional[str] = None, restart_due: Optional[float] = None) -> dict:
        with self.lock:
            svc = self.data["services"].setdefault(
                instance_id, {"running": False, "domain": domain,
                              "stopped_at": None})
            svc["running"] = running
            if domain:
                svc["domain"] = domain
            svc["stopped_at"] = None if running else time.time()
            if operation_id:
                svc["restart_operation"] = operation_id
            svc["restart_due"] = restart_due
            self.save()
            return dict(svc)

    def get(self, instance_id: str) -> Optional[dict]:
        """Instance chưa từng biết (không trong DB/seed) -> None (khác {}),
        để handler trả 404 sạch thay vì KeyError giữa response."""
        with self.lock:
            svc = self.data["services"].get(instance_id)
            return dict(svc) if svc is not None else None

    def all(self) -> Dict[str, dict]:
        with self.lock:
            return {k: dict(v) for k, v in self.data["services"].items()}


def sync_from_db(state: SimState, db_path: Path) -> Dict[str, int]:
    """Đồng bộ mỗi site_instances trong DB thành một service trong sim."""
    import sqlite3
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT si.instance_id, si.status, si.domain FROM site_instances si"
    ).fetchall()
    counts = {"running": 0, "stopped": 0}
    for r in rows:
        existing = state.get(r["instance_id"]) or {}
        pending = existing.get("restart_due")
        running = pending <= time.time() if pending is not None else r["status"] == "active"
        state.upsert(r["instance_id"], running, r["domain"] or "",
                     restart_due=pending if not running else None)
        counts["running" if running else "stopped"] += 1
    conn.close()
    return counts


class _Handler(BaseHTTPRequestHandler):
    """HTTP handler của data plane. state + timers gắn trên server obj."""

    server_version = "DATN-LocalHosting/1.0"

    # --- utilities
    def _json(self, code: int, payload: dict) -> None:
        body = content_bytes(payload)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, code: int, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _frontend(self, iid: str, asset: str = "index.html") -> bool:
        """Serve only a mapped, allowlisted static asset for a running site."""
        mapping = FRONTEND_MAP.get(iid)
        root: Path = self.server.datn_frontend_root  # type: ignore[attr-defined]
        if not mapping or asset not in _FRONTEND_ASSETS:
            return False
        folder, label = mapping
        path = (root / folder / asset).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError:
            return False
        if not path.is_file():
            return False
        body = path.read_bytes()
        if asset == "index.html":
            text = body.decode("utf-8")
            text = text.replace("ATELIER", label).replace("PULSE", label)
            text = text.replace("BASIL", label).replace("NEST", label)
            text = text.replace("</main>", self._site_catalog(iid) + "</main>", 1)
            body = text.encode("utf-8")
        content_type = {"index.html": "text/html; charset=utf-8",
                        "styles.css": "text/css; charset=utf-8",
                        "app.js": "text/javascript; charset=utf-8"}[asset]
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if asset == "index.html":
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
        return True

    def _site_content(self, iid: str) -> Optional[dict]:
        data = self.server.datn_site_data  # type: ignore[attr-defined]
        return data.current(iid) if data else None

    def _site_catalog(self, iid: str) -> str:
        content = self._site_content(iid)
        if not content:
            return ""
        items = "".join(f"<li>{escape(item)}</li>" for item in content["catalog"])
        return (f'<section aria-label="Danh mục đang phục vụ"><h2>Danh mục – '
                f'{escape(content["version"])}</h2><ul>{items}</ul></section>')

    def log_message(self, *args) -> None:  # im lặng (khong che log agent)
        pass

    # --- routes
    def do_GET(self) -> None:  # noqa: N802
        state: SimState = self.server.datn_state  # type: ignore[attr-defined]
        if self.path.startswith("/instances/"):
            instance_parts = [p for p in self.path[len("/instances/"):].split("/") if p]
            iid = instance_parts[0] if instance_parts else ""
            if len(instance_parts) == 2 and instance_parts[1] == "data.json":
                svc = state.get(iid)
                if svc is None:
                    self._json(404, {"error_code": "INSTANCE_NOT_FOUND"})
                elif not svc["running"]:
                    self._json(503, {"error_code": "SERVICE_DOWN"})
                else:
                    content = self._site_content(iid)
                    if content is None:
                        self._json(404, {"error_code": "CONTENT_NOT_FOUND"})
                    else:
                        self._json(200, content)
                return
            # Relative CSS/JS links from the storefront resolve under the
            # instance URL; serve only the same allowlisted assets.
            if len(instance_parts) == 2 and instance_parts[1] in _FRONTEND_ASSETS:
                svc = state.get(iid)
                if svc is None:
                    self._json(404, {"ok": False, "instance_id": iid,
                                      "error_code": "INSTANCE_NOT_FOUND"})
                    return
                if not svc["running"]:
                    self._html(503, f"<h1>503 Service down</h1><p>{iid}</p>")
                    return
                if self._frontend(iid, instance_parts[1]):
                    return
                self._json(404, {"ok": False, "error_code": "ASSET_NOT_FOUND"})
                return
            svc = state.get(iid) if iid else None

            if svc is None:
                self._json(404, {"ok": False, "instance_id": iid,
                                  "error_code": "INSTANCE_NOT_FOUND"})
            elif not svc["running"]:
                self._html(503, f"<h1>503 Service down</h1>"
                                f"<p>{iid} (domain: {svc.get('domain') or '-'})</p>")
            else:
                # Static storefront is presentation-only; HTTP 200 remains the
                # same health contract consumed by LocalWebHostingBackend.
                if self._frontend(iid, "index.html"):
                    return
                self._html(200,
                           f"<html><body style='font-family:sans-serif'>"
                           f"<h1>✔ {svc.get('domain') or iid} đang hoạt động</h1>"
                           f"<p>Instance {iid} - dịch vụ hosting (data plane "
                           f"local).</p>{self._site_catalog(iid)}</body></html>")
        elif self.path.startswith("/sites/"):
            parts = [p for p in self.path.split("/") if p]
            iid = parts[1] if len(parts) > 1 else ""
            svc = state.get(iid)
            if svc is None:
                self._json(404, {"ok": False, "error_code": "INSTANCE_NOT_FOUND"})
                return
            if not svc["running"]:
                self._html(503, f"<h1>503 Service down</h1><p>{iid}</p>")
                return
            if len(parts) == 2 and self._frontend(iid, "index.html"):
                return
            if len(parts) == 3 and self._frontend(iid, parts[2]):
                return
            self._json(404, {"ok": False, "error_code": "ASSET_NOT_FOUND"})
        elif self.path == "/control/status":
            self._json(200, {"services": state.all()})
        else:
            rows = "".join(
                f"<tr><td>{k}</td><td>{v.get('domain') or '-'}</td>"
                f"<td>{'✔ running' if v['running'] else '✖ stopped'}</td></tr>"
                for k, v in sorted(state.all().items()))
            self._html(200, f"<html><body style='font-family:sans-serif'>"
                            f"<h1>Dịch vụ hosting (local data plane)</h1>"
                            f"<table border=1 cellpadding=6>{rows}</table>"
                            f"</body></html>")

    def do_POST(self) -> None:  # noqa: N802
        state: SimState = self.server.datn_state  # type: ignore[attr-defined]
        timers: Dict[str, threading.Timer] = self.server.datn_timers  # type: ignore[attr-defined]
        delay: float = self.server.datn_restart_delay  # type: ignore[attr-defined]
        parts = [p for p in self.path.strip("/").split("/") if p]
        # /control/<id>/<action>
        if len(parts) == 3 and parts[0] == "control":
            _, iid, action = parts
            if action == "activate":
                svc = state.upsert(iid, True)
                self._json(200, {"ok": True, "instance_id": iid,
                                 "running": svc["running"],
                                 "detail": f"activate {iid} (mới tạo + chạy)"})
            elif action == "stop":
                svc = state.upsert(iid, False)
                if iid in timers:
                    timers[iid].cancel()
                    del timers[iid]
                self._json(200, {"ok": True, "instance_id": iid,
                                 "running": svc["running"],
                                 "detail": f"stop {iid} (demo: làm sập web)"})
            elif action == "restart":
                operation_id = self.headers.get("Idempotency-Key")
                with state.lock:
                    current = state.get(iid) or {}
                    if operation_id and current.get("restart_operation") == operation_id:
                        self._json(200, {"ok": True, "instance_id": iid,
                                         "running": current["running"], "detail": "restart already accepted"})
                        return
                    state.upsert(iid, False, operation_id=operation_id, restart_due=time.time() + delay)
                    if iid in timers:
                        timers[iid].cancel()
                    t = threading.Timer(delay, state.upsert, args=(iid, True))
                    t.daemon = True
                    timers[iid] = t
                    t.start()
                self._json(200, {"ok": True, "instance_id": iid,
                                 "running": False,
                                 "detail": (f"restart {iid}: service thật bị "
                                            f"stop, tự start lại sau {delay}s")})
            else:
                self._json(400, {"ok": False, "error_code": "UNKNOWN_ACTION"})
        else:
            self._json(404, {"ok": False, "error_code": "NOT_FOUND"})


def ensure_frontend_assets(frontend_src_root: Optional[Path] = None) -> Dict[str, int]:
    """Optionally copy frontend assets from another directory inside the project."""
    import shutil
    if frontend_src_root is None:
        return {}
    src = Path(frontend_src_root).resolve()
    if not src.is_relative_to(PROJECT_ROOT) or src == DEFAULT_FRONTEND_ROOT.resolve():
        return {}
    counts: Dict[str, int] = {}
    for folder, _label in FRONTEND_MAP.values():
        target_dir = DEFAULT_FRONTEND_ROOT / folder
        target_dir.mkdir(parents=True, exist_ok=True)
        for asset in _FRONTEND_ASSETS:
            source_file = (src / folder / asset).resolve()
            target_file = target_dir / asset
            if source_file.is_relative_to(src) and source_file.is_file() and (
                    not target_file.exists()
                    or source_file.stat().st_mtime > target_file.stat().st_mtime):
                shutil.copy2(source_file, target_file)
                counts[asset] = counts.get(asset, 0) + 1
    return counts


def start_server(port: int = 0, state_path: Path = DEFAULT_STATE,
                 restart_delay: float = DEFAULT_RESTART_DELAY,
                 db_path: Optional[Path] = None,
                 host: str = "127.0.0.1",
                 frontend_src_root: Optional[Path] = None):
    """Start sim server (in-thread được). Trả (server, actual_port)."""
    state = SimState(state_path)
    site_data = None
    if db_path is not None:
        counts = sync_from_db(state, Path(db_path))
        site_data = LocalSiteData(Path(db_path))
        site_data.initialize()
        print(f"[hosting-sim] sync db {db_path}: "
              f"{counts['running']} running, {counts['stopped']} stopped")
    frontend_counts = ensure_frontend_assets(frontend_src_root)
    if frontend_counts:
        print(f"[hosting-sim] frontend: copied {frontend_counts} static asset(s)")
    srv = ThreadingHTTPServer((host, port), _Handler)
    srv.datn_state = state            # type: ignore[attr-defined]
    srv.datn_restart_delay = restart_delay  # type: ignore[attr-defined]
    srv.datn_timers = {}              # type: ignore[attr-defined]
    for iid, service in state.all().items():
        if service.get("restart_due") is not None:
            delay = max(0, service["restart_due"] - time.time())
            timer = threading.Timer(delay, state.upsert, args=(iid, True))
            timer.daemon = True
            srv.datn_timers[iid] = timer
            timer.start()
    srv.datn_frontend_root = DEFAULT_FRONTEND_ROOT  # type: ignore[attr-defined]
    srv.datn_site_data = site_data    # type: ignore[attr-defined]
    actual_port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, actual_port


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Hosting data plane local (HTTP thật)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--state", default=str(DEFAULT_STATE))
    ap.add_argument("--restart-delay", type=float, default=DEFAULT_RESTART_DELAY,
                    help="giây service 'khởi động' sau lệnh restart (mặc định 3)")
    ap.add_argument("--sync-db", default=None,
                    help="đồng bộ service từ site_instances của DB SQLite")
    args = ap.parse_args(argv)
    srv, port = start_server(port=args.port,
                             state_path=Path(args.state),
                             restart_delay=args.restart_delay,
                             db_path=Path(args.sync_db) if args.sync_db else None)
    print(f"[hosting-sim] serving http://127.0.0.1:{port} "
          f"(state: {args.state}, restart-delay {args.restart_delay}s)")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
