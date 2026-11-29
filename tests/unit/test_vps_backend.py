"""(17/11) Backend hosting thật (VPS): Sim + SshVps (SSH/HTTP giả lập).

Chứng minh kiến trúc "mock/real cùng một interface":
- SimBackend: thuần DB, không chạm mạng (toàn bộ test khác dùng chế độ này).
- SshVpsBackend: SSH giả lập (patch _ssh) + HTTP giả lập (patch check_live
  qua monkey) để kiểm tra: (1) VPS down -> restart that loi -> terminal;
  (2) VPS up -> live_check HTTP 200 va vao receipt; (3) activate khi mua."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.business.vps_backend import (
    SimBackend, SshVpsBackend, make_backend,
)
from src.business.hosting import HostingService


def _svc(tmp_path, backend=None):
    from src.storage.sqlite_store import SQLiteStore
    from src.clock import Clock
    s = Clock("fixed", "2026-11-05T00:00:00Z")
    store = SQLiteStore(tmp_path / "t.db", s)
    store.migrate()
    from src.seed_hosting import seed_hosting
    seed_hosting(store, now=s.now())
    return store, s, HostingService(store, s, backend=backend)


def test_make_backend_defaults_to_sim(tmp_path):
    class _S:
        vps_backend = "off"; vps_host = ""
    assert isinstance(make_backend(_S(), None), SimBackend)
    class _S2:
        vps_backend = "ssh"; vps_host = "1.2.3.4"
    assert isinstance(make_backend(_S2(), None), SshVpsBackend)


def test_sim_backend_reads_db_only(tmp_path):
    store, s, svc = _svc(tmp_path, SimBackend(None, None))
    out = svc.diagnose("INST-H1", s.now())
    assert out["diagnosis"] in ("ALREADY_ACTIVE", "ELIGIBLE", "IN_RESTART_WINDOW")
    assert out["live_check"] is None, "Sim chi DB, khong HTTP"


def test_vps_down_restart_fails_terminal(tmp_path, monkeypatch):
    """Hạ tầng thật CHẾT: systemctl restart trả lỗi -> handler KHÔNG được
    flip DB thành 'restarting' (vì SSH thật thất bại là terminal)."""
    store, s, svc = _svc(tmp_path, SshVpsBackend.__new__(SshVpsBackend))
    be = svc.backend
    be.name, be.host, be.user, be.key, be.timeout = "ssh", "9.9.9.9", "root", None, 5
    be._paramiko = None
    be._health_timeout = 5
    be.settings = type("S", (), {"vps_service_template": "datn-{instance}"})()
    monkeypatch.setattr(be, "_ssh", lambda cmd, timeout=None:
                        {"ok": False, "detail": "ssh timeout (VPS chết)",
                         "backend": "ssh-cli"})
    # svc.restart ghi DB (mô phỏng) nhưng handler kiểm tra SSH trước ->
    # tại đây chỉ kiểm tra backend trực tiếp (hành vi handler test ở E2E).
    res = be.restart_service({"instance_id": "INST-H1"})
    assert res["ok"] is False and "VPS" in res["detail"]


def test_vps_alive_lives_check_in_receipt(tmp_path, monkeypatch):
    """VPS SỐNG: HTTP 200 -> diagnose trả live_check (fact HTTP thật)."""
    store, s, svc = _svc(tmp_path, SshVpsBackend.__new__(SshVpsBackend))
    be = svc.backend
    be.name, be.host, be.user, be.key, be.timeout = "ssh", "9.9.9.9", "root", None, 5
    be._paramiko = None
    be._health_timeout = 5
    be.settings = type("S", (), {"vps_service_template": "datn-{instance}"})()
    monkeypatch.setattr(be, "check_live", lambda inst: {
        "live": True, "http_status": 200, "latency_ms": 87,
        "url": "http://9.9.9.9:8080", "detail": "HTTP 200 sau 87ms"})
    out = svc.diagnose("INST-H1", s.now())
    assert out["live_check"]["http_status"] == 200
    assert out["live_check"]["detail"].startswith("HTTP 200")


def test_vps_settle_requires_http_200(tmp_path, monkeypatch):
    """Settle sau SLA: VPS thật trả HTTP != 200 -> instance VẪN down,
    không được tự kết luận 'active' (ground truth = hạ tầng)."""
    store, s, svc = _svc(tmp_path, SshVpsBackend.__new__(SshVpsBackend))
    be = svc.backend
    be.name, be.host, be.user, be.key, be.timeout = "ssh", "9.9.9.9", "root", None, 5
    be._paramiko = None
    be._health_timeout = 5
    be.settings = type("S", (), {"vps_service_template": "datn-{instance}"})()
    r = svc.restart("INST-H1", "KH-001", s.now())
    assert r["ok"]
    s.advance(6*60)  # qua cửa sổ SLA 5p
    monkeypatch.setattr(be, "check_live", lambda inst: {
        "live": False, "http_status": 0, "latency_ms": None,
        "url": "http://9.9.9.9:8080", "detail": "không tới được (VPS chết)"})
    out = svc.settle_restart("INST-H1", s.now(), succeeded=True)
    assert out["ok"] and out["status"] == "down"  # hạ tầng nói CHẾT
    assert out["live_check"]["live"] is False


def test_vps_activate_on_purchase(tmp_path, monkeypatch):
    """Vòng mua: sau khi thanh toán, activate_instance SSH thật được gọi
    khi issue instance mới."""
    store, s, svc = _svc(tmp_path, SshVpsBackend.__new__(SshVpsBackend))
    be = svc.backend
    be.name, be.host, be.user, be.key, be.timeout = "ssh", "9.9.9.9", "root", None, 5
    be._paramiko = None
    be._health_timeout = 5
    be.settings = type("S", (), {"vps_service_template": "datn-{instance}"})()
    calls = []
    monkeypatch.setattr(be, "activate_instance", lambda inst:
                        calls.append(inst["instance_id"]) or
                        {"ok": True, "detail": "activate ok"})
    plan = svc.lookup_plan("HOST-BASIC")
    oid = svc.create_order("case-x", "KH-002", "HOST-BASIC", "new",
                           int(plan["price_vnd"]), None, s.now())
    assert oid, "create_order phai tra order_id (gia doc tu catalog)"
    svc.register_payment(oid, int(plan["price_vnd"]), "VND", "TXN-1", s.now())
    out = svc.issue_instance(oid, "KH-002", s.now())
    assert out["ok"] and calls and calls[0] == out["instance_id"]
    assert out["activation"]["detail"] == "activate ok"
    store.close()
