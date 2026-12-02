"""
Backend hosting "thật" (17/11): interface HostingBackend với 2 cài đặt.

- SimBackend (mac dinh, chi DB): gia tri mo phong tu site_instances SQLite.
  Toan bo test (246) chay khong can VPS.
- SshVpsBackend (demo hoi dong, DATN_VPS_BACKEND=ssh):
    * check_live: HTTP GET that (urllib, khong thu thuan) - web song/chet that.
    * restart_service: SSH that (param neu co, neu thi subprocess)
      chuyen systemd service cua instance tren VPS.
    * activate_instance: SSH that - khoi tao bien moi + start service
      (vong "mua" sau khi nhan tien).

Kien truc (de ke voi hoi dong): "Mock va that dung CUNG MOT interface.
Test dung Sim (nhanh, khong phuthuoc ngoai), demo dung SshVps (chung cu that).
Agent/Handler co doi mot dong cai dat - code dieu phoi khong thay doi."

GIAI PHAP HAI CHANG (demo): VPS chay 1 website that (1 bien moi
/datn-site/<instance>/index.html + systemd service datn-<instance>.
Domain cua instance chi (khong can DNS thuc - dung IP VPS : port bien).
"""

from __future__ import annotations

import hashlib
import json
import socket
import subprocess
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, Optional

from ..storage.sqlite_store import SQLiteStore
from .local_site_data import LocalSiteData


# ---------------------------------------------------------------- interface
class HostingBackend(ABC):
    """Giao dien backend hosting. Agent chi biet interface, khong biet
    no la Sim hay that -> thay backend ma code dieu phoi khong doi."""

    name = "abstract"

    @abstractmethod
    def check_live(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        """Kiem tra website DANG SONG khong (HTTP 200?). Tra
        {live, http_status, latency_ms, url, detail}."""

    @abstractmethod
    def restart_service(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        """Khởi động lại service của instance trên VPS (thật).
        Trả {ok, detail} - CHƯA KẾT LUẬN (vẫn cần check_live sau SLA)."""

    @abstractmethod
    def activate_instance(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        """Kích hoạt instance MỚI sau khi khách thanh toán (vòng mua).
        Trả {ok, detail}."""

    def describe(self) -> str:
        return self.name


def make_backend(settings, store: SQLiteStore) -> HostingBackend:
    """Chọn backend theo settings.vps_backend:
    - 'ssh' (+ DATN_VPS_HOST)   -> SshVpsBackend (VPS thật).
    - 'localweb' (19/11)        -> LocalWebHostingBackend (web THẬT local,
      0 cloud, vẫn HTTP thật) - cùng interface, agent/handler KHÔNG đổi.
    - còn lại (off)            -> SimBackend (chỉ DB, mặc định, test)."""
    vb = getattr(settings, "vps_backend", "off")
    if vb == "ssh" and getattr(settings, "vps_host", ""):
        return SshVpsBackend(settings, store)
    if vb == "localweb":
        return LocalWebHostingBackend(settings, store)
    return SimBackend(settings, store)


# ------------------------------------------------------------------- sim
class SimBackend(HostingBackend):
    """Backend mô phỏng (mặc định): đọc/ghi DB, không chạm mạng/SSH.

    Kết quả 'live' suy từ site_instances.status trong DB - đúng mô hình
    mô phỏng có SLA của phương án B (06/11)."""

    name = "sim"

    def __init__(self, settings, store: SQLiteStore):
        self.settings = settings
        self.store = store

    def check_live(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        # Instance 'restarting' trong cửa sổ SLA: coi là chưa live (chờ).
        status = instance.get("status", "down")
        live = status == "active"
        return {"live": live, "http_status": 200 if live else 0,
                "latency_ms": None, "url": f"https://{instance.get('domain') or instance.get('instance_id')}",
                "detail": f"sim: status={status} (nguồn: site_instances DB)"}

    def restart_service(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        return {"ok": True, "detail": "sim: lệnh restart mô phỏng (DB đã flip trạng thái)"}

    def activate_instance(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        return {"ok": True, "detail": "sim: kích hoạt mô phỏng (DB ghi instance active)"}


# ------------------------------------------------------------- ssh + http
class SshVpsBackend(HostingBackend):
    """Backend THẬT trên VPS (demo hội đồng).

    Trên VPS đặt trước:
      - /datn-sites/<instance>/ : thư mục site (index.html)
      - systemd unit datn-<instance>.service (serve HTTP cổng 8080+<seq>)
    Agent:
      - check_live   -> HTTP GET http://<vps_host>:<port>/ (200 = sống)
      - restart      -> ssh "systemctl restart datn-<instance>"
      - activate     -> ssh "systemctl enable --now datn-<instance>"
    """

    name = "ssh"

    def __init__(self, settings, store: SQLiteStore):
        self.settings = settings
        self.store = store
        self.host = getattr(settings, "vps_host", "")
        self.user = getattr(settings, "vps_user", "") or "root"
        self.key = getattr(settings, "vps_ssh_key", None)
        self.timeout = getattr(settings, "vps_ssh_timeout", 20)
        self._health_timeout = getattr(settings, "vps_health_timeout", 15)
        self._paramiko = None
        try:
            import paramiko  # noqa
            self._paramiko = paramiko
        except Exception:
            self._paramiko = None  # fallback subprocess ssh

    # -------------------------------------------------------------- ssh
    def _service(self, instance_id: str) -> str:
        tpl = getattr(self.settings, "vps_service_template", "datn-{instance}")
        return tpl.replace("{instance}", instance_id)

    def _ssh(self, cmd: str, timeout: Optional[int] = None) -> Dict[str, Any]:
        t = timeout or self.timeout
        if self._paramiko is not None:
            import paramiko
            c = paramiko.SSHClient()
            c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                kwargs: Dict[str, Any] = {"hostname": self.host,
                                          "username": self.user,
                                          "timeout": t}
                if self.key:
                    kwargs["key_filename"] = self.key
                c.connect(**kwargs)
                _, out, err = c.exec_command(cmd, timeout=t)
                rc = out.channel.recv_exit_status()
                return {"ok": rc == 0, "detail": f"paramiko rc={rc} "
                        f"{err.read().decode()[:200]}".strip(), "backend": "paramiko"}
            except Exception as e:
                return {"ok": False, "detail": f"paramiko: {e}", "backend": "paramiko"}
            finally:
                c.close()
        # fallback: ssh CLI (khóa trong ~/.ssh, cần ssh-add hoặc StrictHostKeyChecking=no)
        argv = ["ssh", "-o", f"ConnectTimeout={t}", "-o",
                "StrictHostKeyChecking=accept-new"]
        if self.key:
            argv += ["-i", self.key]
        argv += [f"{self.user}@{self.host}", cmd]
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=t + 5)
            return {"ok": p.returncode == 0,
                    "detail": f"ssh rc={p.returncode} {p.stderr[:200]}".strip(),
                    "backend": "ssh-cli"}
        except Exception as e:
            return {"ok": False, "detail": f"ssh-cli: {e}", "backend": "ssh-cli"}

    # ----------------------------------------------------------- http
    def _url_for(self, instance: Dict[str, Any]) -> str:
        # Domain instance (nếu có DNS) hoặc IP VPS + cổng dịch vụ
        dom = instance.get("domain")
        port = instance.get("service_port")
        if dom:
            return f"https://{dom}"
        return f"http://{self.host}:{port or 8080}"

    def check_live(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        url = self._url_for(instance)
        try:
            t0 = time.time()
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=self._health_timeout) as r:
                code = r.getcode()
            lat = int((time.time() - t0) * 1000)
            return {"live": code == 200, "http_status": code, "latency_ms": lat,
                    "url": url, "detail": f"HTTP {code} sau {lat}ms (control VPS thật)"}
        except Exception as e:
            return {"live": False, "http_status": 0, "latency_ms": None, "url": url,
                    "detail": f"không tới được: {type(e).__name__}: {str(e)[:120]}"}

    def restart_service(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        svc = self._service(instance.get("instance_id", ""))
        r = self._ssh(f"systemctl restart {svc}.service")
        r["detail"] = f"restart {svc}.service -> {r['detail']}"
        return r

    def activate_instance(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        svc = self._service(instance.get("instance_id", ""))
        r = self._ssh(f"systemctl enable --now {svc}.service")
        r["detail"] = f"activate {svc}.service -> {r['detail']}"
        return r


# ------------------------------------------------------ local web (19/11)
class LocalWebHostingBackend(HostingBackend):
    """Backend "web THẬT chạy local" (phương án mock+local, không VPS).

    Data plane: src.business.local_hosting_sim (HTTP server 127.0.0.1).
    CÙNG interface Sim/SSH -> agent, handler, engine KHÔNG đổi:
      - check_live     -> HTTP GET THẬT {url}/instances/<id>/ (200 = sống)
      - restart_service-> HTTP POST {url}/control/<id>/restart
      - activate_instance -> HTTP POST {url}/control/<id>/activate

    Bật: DATN_VPS_BACKEND=localweb
         + chạy: python -m src.business.local_hosting_sim
           --port 8090 --state data/runtime/local_hosting_state.json
           --restart-delay 3 --sync-db data/runtime/demo.db
    Khi nào cần VPS thật: chỉ đổi DATN_VPS_BACKEND=ssh + host - code
    điều phối nguyên vẹn (cùng interface), đúng như kiến trúc trình bày.
    """

    name = "localweb"

    def __init__(self, settings, store: SQLiteStore):
        self.settings = settings
        self.store = store
        base = getattr(settings, "local_hosting_url", "") or "http://127.0.0.1:8090"
        self.base = base.rstrip("/")
        self.timeout = getattr(settings, "vps_health_timeout", 15)
        self.site_data = LocalSiteData(store.db_path)

    # ----------------------------------------------------------- http
    def _get(self, path: str, read_content: bool = False) -> Dict[str, Any]:
        t0 = time.time()
        try:
            req = urllib.request.Request(f"{self.base}{path}", method="GET")
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                code = r.getcode()
                content = r.read(1_048_577) if read_content else None
            lat = int((time.time() - t0) * 1000)
            result = {"live": code == 200, "http_status": code,
                      "latency_ms": lat, "url": f"{self.base}{path}",
                      "detail": f"HTTP {code} sau {lat}ms (local data plane)"}
            if content is not None and len(content) <= 1_048_576:
                result["content_sha256"] = hashlib.sha256(content).hexdigest()
            return result
        except urllib.error.HTTPError as e:
            # (19/11) HTTP 5xx/4xx là TRẢ LỜI THẬT (web 503 = down,
            # 404 = instance không tồn tại) - ghi đúng mã, không phải
            # 'không tới được'.
            lat = int((time.time() - t0) * 1000)
            return {"live": False, "http_status": e.code,
                    "latency_ms": lat, "url": f"{self.base}{path}",
                    "detail": f"HTTP {e.code} sau {lat}ms (local data plane)"}
        except Exception as e:
            return {"live": False, "http_status": 0, "latency_ms": None,
                    "url": f"{self.base}{path}",
                    "detail": f"không tới được: {type(e).__name__}: {str(e)[:120]}"}

    def _post(self, path: str, operation_id: Optional[str] = None) -> Dict[str, Any]:
        try:
            headers = {"Idempotency-Key": operation_id} if operation_id else {}
            req = urllib.request.Request(f"{self.base}{path}", headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = json.loads(r.read().decode() or "{}")
            return {"ok": bool(payload.get("ok", r.getcode() == 200)),
                    "detail": f"POST {path} -> {str(payload.get('detail'))[:200]}",
                    "http_status": r.getcode()}
        except Exception as e:
            return {"ok": False,
                    "detail": f"POST {path} lỗi: {type(e).__name__}: {str(e)[:120]}"}

    # -------------------------------------------------------- interface
    def check_live(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        iid = instance.get("instance_id", "")
        r = self._get(f"/instances/{iid}/")
        r["url_shown"] = f"http://localhost:8090/instances/{iid}/"
        return r

    def check_content(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        return self._get(f"/instances/{instance['instance_id']}/data.json", read_content=True)

    def restart_service(self, instance: Dict[str, Any], *, operation_id: Optional[str] = None) -> Dict[str, Any]:
        r = self._post(f"/control/{instance.get('instance_id', '')}/restart", operation_id)
        r["detail"] = (f"restart local (web thật bị stop, tự start lại) "
                       f"-> {r['detail']}")
        return r

    def activate_instance(self, instance: Dict[str, Any]) -> Dict[str, Any]:
        r = self._post(f"/control/{instance.get('instance_id', '')}/activate")
        r["detail"] = f"activate local (tạo service + chạy) -> {r['detail']}"
        return r
