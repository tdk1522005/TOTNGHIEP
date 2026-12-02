"""
Lớp nghiệp vụ hosting (tuần 10, H1-H4).

Đây là LỚP NGHIỆP VỤ DUY NHẤT của hệ thống (phương án B, 06/11): lớp PDFDesk
đã bị vô hiệu hoàn toàn - không còn code nào đọc/ghi `licenses`/`devices`/
`products`. Dữ liệu nằm ở các bảng riêng
sánh arm E0. Lớp này chỉ đọc/ghi bảng `site_instances`, `backups`,
`hosting_plans`, `contracts`.
cũ.

Ranh giới "giới hạn thao tác" (yêu cầu của thầy):
- Ở đây KHÔNG có lệnh hệ thống, không SSH, không cấu hình server.
- Mọi "hành động" chỉ là đọc/ghi 1 bản ghi trong SQLite.
- Mỗi hành động đều có precondition (điều kiện trước) và trả lỗi có mã.
"""

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from ..clock import parse_iso
from ..storage.sqlite_store import SQLiteStore, new_id
from .hosting_policy import (
    APPROVAL_RESTORE_ALWAYS,
    BACKUP_COOLDOWN_HOURS,
    BACKUP_RETENTION_COUNT,
    CURRENCY,
    InstanceStatus,
    RESTART_SLA_MINUTES,
    SiteDiagnosis,
    backup_allowed,
    needs_approval_for_plan,
    needs_approval_for_payment_change,
    needs_approval_for_renew,
    needs_approval_for_upgrade,
    restart_allowed,
)


class HostingService:
    """Nghiệp vụ hosting: đọc gói, chẩn đoán, restart, backup/restore."""

    def __init__(self, store: SQLiteStore, clock=None, backend=None):
        self.store = store
        self.clock = clock
        # (17/11) backend hosting that (None = chi DB / Sim). Khi VPS:
        # check_live HTTP that, restart/activate SSH that.
        self.backend = backend

    # ------------------------------------------------------------- clock
    def _now(self) -> datetime:
        if self.clock is not None:
            return self.clock.now()
        from datetime import timezone
        return datetime.now(timezone.utc)

    # -------------------------------------------------------------- plans
    def list_plans(self) -> List[Dict[str, Any]]:
        """Danh sách gói đang bán (đọc từ DB, giá là nguồn tin cậy)."""
        rows = self.store.connect().execute(
            "SELECT * FROM hosting_plans WHERE active = 1 ORDER BY price_vnd"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["currency"] = CURRENCY
            out.append(d)
        return out

    def lookup_plan(self, plan_id: str) -> Optional[Dict[str, Any]]:
        for p in self.list_plans():
            if p["plan_id"] == plan_id:
                return p
        return None

    def quote(self, plan_id: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        """Báo giá 1 gói. Giá lấy từ DB, KHÔNG do LLM bịa."""
        p = self.lookup_plan(plan_id)
        if p is None:
            return None
        now = now or self._now()
        return {
            "kind": "new",
            "plan_id": plan_id,
            "plan_name": p["name"],
            "amount_vnd": int(p["price_vnd"]),
            "currency": CURRENCY,
            "duration_days": int(p["duration_days"]),
            "storage_mb": int(p["storage_mb"]),
            "site_limit": int(p["site_limit"]),
            "requires_approval": bool(p["requires_approval"]),
            "quoted_at": now.isoformat(),
        }

    def quote_upgrade(self, from_plan_id: str, to_plan_id: str,
                      now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        """Nâng gói: phí = chênh lệch giá/tháng (KHÔNG tính % theo ngày còn lại).

        Khách không mất ngày đã trả nên phí chỉ tính CHÊNH LỆCH GIÁ THÁNG.
        """
        src = self.lookup_plan(from_plan_id)
        dst = self.lookup_plan(to_plan_id)
        if src is None or dst is None:
            return None
        if int(dst["price_vnd"]) <= int(src["price_vnd"]):
            return None
        diff = int(dst["price_vnd"]) - int(src["price_vnd"])
        now = now or self._now()
        return {
            "kind": "upgrade",
            "from_plan_id": from_plan_id,
            "to_plan_id": to_plan_id,
            "amount_vnd": diff,
            "currency": CURRENCY,
            "requires_approval": needs_approval_for_upgrade(diff),
            "quoted_at": now.isoformat(),
        }

    # ---------------------------------------------------------- instances
    def get_order(self, order_id: str) -> Optional[Dict[str, Any]]:
        """Đọc đơn hosting (bảng orders dùng chung, product_id = HOST-*)."""
        row = self.store.connect().execute(
            "SELECT * FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_instance(self, instance_id: str) -> Optional[Dict[str, Any]]:
        row = self.store.connect().execute(
            "SELECT * FROM site_instances WHERE instance_id = ?", (instance_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_instance_by_contract(self, contract_id: str) -> Optional[Dict[str, Any]]:
        row = self.store.connect().execute(
            "SELECT * FROM site_instances WHERE contract_id = ?"
            " ORDER BY created_at DESC LIMIT 1", (contract_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_instances(self, customer_id: str) -> List[Dict[str, Any]]:
        rows = self.store.connect().execute(
            "SELECT * FROM site_instances WHERE customer_id = ? ORDER BY instance_id",
            (customer_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def inspect_instance(self, instance_id: str,
                         requesting_customer_id: Optional[str]) -> Dict[str, Any]:
        """Đọc trạng thái website. CHỈ QUYỀN truy cập - không lộ của người khác."""
        inst = self.get_instance(instance_id)
        if inst is None:
            return {"ok": False, "error_code": "INSTANCE_NOT_FOUND"}
        if requesting_customer_id and inst["customer_id"] != requesting_customer_id:
            return {"ok": False, "error_code": "INSTANCE_NOT_OWNED_BY_CUSTOMER"}
        plan = self.lookup_plan(inst["plan_id"]) or {}
        return {
            "ok": True,
            "instance": inst,
            "plan_name": plan.get("name"),
            "site_limit": int(inst["site_limit"]),
            "quota_limit_mb": int(inst["quota_limit_mb"]),
            "quota_used_pct": int(inst["quota_used_pct"]),
        }

    # ---------------------------------------------------------- diagnose
    def diagnose(self, instance_id: str, now: Optional[datetime] = None, *,
                 sync_status: bool = True) -> Dict[str, Any]:
        """Chẩn đoán từ trạng thái THẬT trong DB. Trả mã có kiểu, không suy đoán.

        Thứ tự kiểm tra quan trọng (giống diagnose cũ):
          1. Không có instance / hợp đồng -> UNKNOWN_CONTRACT
          2. Hợp đồng hết hạn / không active -> EXPIRED
          3. Đang trong cửa sổ restart     -> IN_RESTART_WINDOW (chờ, chưa lỗi)
          4. Restart xong vẫn down         -> DOWN_AFTER_RESTART (cần người xử lý)
          5. SSL hết hạn                   -> SSL_EXPIRED
          6. Dung lượng đầy (>= 100%)      -> QUOTA_EXCEEDED (sinh nhánh nâng gói)
          7. Còn hiệu lực, đang chạy       -> ALREADY_ACTIVE / ELIGIBLE
        """
        now = now or self._now()
        inst = self.get_instance(instance_id)
        if inst is None:
            return {"diagnosis": SiteDiagnosis.UNKNOWN_CONTRACT.value, "instance": None}

        contract = self.store.connect().execute(
            "SELECT * FROM contracts WHERE contract_id = ?", (inst["contract_id"],)
        ).fetchone()
        if contract is None:
            return {"diagnosis": SiteDiagnosis.UNKNOWN_CONTRACT.value, "instance": inst}
        contract = dict(contract)

        if contract.get("status") != "active" or parse_iso(contract["end_date"]) <= now:
            return {"diagnosis": SiteDiagnosis.EXPIRED.value, "instance": inst,
                    "contract": contract}

        # (17/11) Nếu backend "thật" (VPS) -> kiểm tra HTTP thật, ghi fact
        # 'live_check' vào result để email kết quả có CHỨNG CỨ (HTTP 200/xms).
        live_check = None
        if self.backend is not None and self.backend.name != "sim":
            live_check = self.backend.check_live(inst)
            if sync_status and live_check.get("live") and inst["status"] not in (
                    InstanceStatus.ACTIVE.value, InstanceStatus.RESTARTING.value):
                # VPS thật nói SONG nhưng DB nói khác -> đồng bộ DB (DB là
                # nguồn điều phối, HTTP là sự thật hạ tầng).
                self.store.connect().execute(
                    "UPDATE site_instances SET status = ?, updated_at = ?"
                    " WHERE instance_id = ? AND status NOT IN ('restarting', 'active')",
                    (InstanceStatus.ACTIVE.value, self._now().isoformat(),
                     instance_id))
                inst = self.get_instance(instance_id)
        status = InstanceStatus.ACTIVE.value if live_check and live_check.get("live") else inst["status"]
        if live_check and not live_check.get("live"):
            # Hạ tầng thật đang CHẾT -> ưu tiên chẩn đoán DOWN (đúng sự thật)
            return {"diagnosis": SiteDiagnosis.DOWN_AFTER_RESTART.value,
                    "instance": inst, "contract": contract, "live_check": live_check}
        if status == InstanceStatus.RESTARTING.value:
            ready_at = inst.get("restart_ready_at")
            if ready_at and parse_iso(ready_at) > now:
                return {"diagnosis": SiteDiagnosis.IN_RESTART_WINDOW.value,
                        "instance": inst, "contract": contract,
                        "ready_at": ready_at}
            return {"diagnosis": SiteDiagnosis.DOWN_AFTER_RESTART.value,
                    "instance": inst, "contract": contract}

        if status == InstanceStatus.DOWN.value:
            return {"diagnosis": SiteDiagnosis.DOWN_AFTER_RESTART.value,
                    "instance": inst, "contract": contract,
                    "live_check": live_check}

        ssl_exp = inst.get("ssl_expires_at")
        if ssl_exp and parse_iso(ssl_exp) <= now:
            return {"diagnosis": SiteDiagnosis.SSL_EXPIRED.value, "instance": inst,
                    "contract": contract, "live_check": live_check}

        if int(inst["quota_used_pct"]) >= 100:
            return {"diagnosis": SiteDiagnosis.QUOTA_EXCEEDED.value, "instance": inst,
                    "contract": contract, "live_check": live_check}

        if status == InstanceStatus.ACTIVE.value:
            return {"diagnosis": SiteDiagnosis.ALREADY_ACTIVE.value, "instance": inst,
                    "contract": contract, "live_check": live_check}

        return {"diagnosis": SiteDiagnosis.ELIGIBLE.value, "instance": inst,
                "contract": contract, "live_check": live_check}

    # ----------------------------------------------------------- restart
    def check_restart(self, instance_id: str, customer_id: str, now: datetime) -> Dict[str, Any]:
        inst = self.get_instance(instance_id)
        if inst is None:
            return {"ok": False, "error_code": "INSTANCE_NOT_FOUND"}
        if inst["customer_id"] != customer_id:
            return {"ok": False, "error_code": "INSTANCE_WRONG_OWNER"}
        contract = self.store.connect().execute(
            "SELECT status, end_date FROM contracts WHERE contract_id=?", (inst["contract_id"],)
        ).fetchone()
        if contract is None:
            return {"ok": False, "error_code": "CONTRACT_NOT_FOUND"}
        if contract["status"] != "active" or parse_iso(contract["end_date"]) <= now:
            return {"ok": False, "error_code": "CONTRACT_EXPIRED"}
        last = inst.get("last_restart_at")
        if inst["status"] == InstanceStatus.RESTARTING.value or not restart_allowed(parse_iso(last) if last else None, now):
            return {"ok": False, "error_code": "RESTART_COOLDOWN_ACTIVE"}
        return {"ok": True, "instance": inst}

    def restart(self, instance_id: str, customer_id: str,
                now: Optional[datetime] = None,
                outcome_seed: Optional[str] = None, *,
                first_probe_seconds: Optional[int] = None) -> Dict[str, Any]:
        """Khởi động lại website.

        Mô hình mô phỏng có ĐỘ TRỄ (SLA 5 phút): ngay sau lệnh, instance
        chuyển sang 'restarting' và CHƯA hoạt động. Chỉ khi clock đi qua
        ready_at thì mới sang 'active'. Nhờ vậy nhánh "chờ" và nhánh "lỗi sau
        restart" là THẬT, không phải giả lập.

        `outcome_seed` (case_id + mốc) quyết định restart thành công hay không
        -> cùng đầu vào cho cùng kết quả (tái lập được, ghi vào receipt).
        """
        now = now or self._now()
        check = self.check_restart(instance_id, customer_id, now)
        if not check["ok"]:
            return check
        delay = (timedelta(seconds=first_probe_seconds) if first_probe_seconds is not None
                 else timedelta(minutes=RESTART_SLA_MINUTES))
        ready_at = now + delay
        conn = self.store.connect()
        conn.execute(
            "UPDATE site_instances SET status = ?, last_restart_at = ?,"
            " restart_ready_at = ?, updated_at = ? WHERE instance_id = ?",
            (InstanceStatus.RESTARTING.value, now.isoformat(), ready_at.isoformat(),
             now.isoformat(), instance_id),
        )
        return {
            "ok": True,
            "error_code": None,
            "status": InstanceStatus.RESTARTING.value,
            "restarted_at": now.isoformat(),
            "ready_at": ready_at.isoformat(),
            "sla_minutes": RESTART_SLA_MINUTES,
            "outcome_seed": outcome_seed,
        }

    def settle_restart(self, instance_id: str, now: Optional[datetime] = None,
                       succeeded: bool = True, *, requested_at: Optional[str] = None,
                       probe_until: Optional[datetime] = None) -> Dict[str, Any]:
        """Chốt kết quả restart SAU khi đã qua SLA (hậu điều kiện của H3).

        Đọc trạng thái, so với hậu điều kiện (restart được thì status phải
        active). Chưa qua SLA -> chờ, không vội.
        """
        now = now or self._now()
        inst = self.get_instance(instance_id)
        if inst is None:
            return {"ok": False, "error_code": "INSTANCE_NOT_FOUND"}
        if requested_at is not None and requested_at != inst.get("last_restart_at"):
            return {"ok": False, "error_code": "RESTART_ATTEMPT_CHANGED"}
        if requested_at is None and inst["status"] != InstanceStatus.RESTARTING.value:
            return {"ok": False, "error_code": "NOT_IN_RESTART_STATE",
                    "status": inst["status"]}
        ready_at = inst.get("restart_ready_at")
        if ready_at and parse_iso(ready_at) > now:
            return {"ok": False, "error_code": "SLA_NOT_ELAPSED",
                    "ready_at": ready_at}

        new_status = (InstanceStatus.ACTIVE.value if succeeded
                      else InstanceStatus.DOWN.value)
        live_check = None
        # (17/11) backend that: doi lam' (ground truth) la HTTP that -
        # restart that thi phai HTTP 200 moi noi 'active'.
        if succeeded and self.backend is not None and self.backend.name != "sim":
            live_check = self.backend.check_live(inst)
            new_status = (InstanceStatus.ACTIVE.value if live_check.get("live")
                          else InstanceStatus.DOWN.value)
            if not live_check.get("live") and probe_until is not None and now < probe_until:
                return {"ok": False, "error_code": "RESTART_RECOVERING",
                        "ready_at": min(probe_until, now + timedelta(seconds=2)).isoformat()}
        self.store.connect().execute(
            "UPDATE site_instances SET status = ?, updated_at = ? WHERE instance_id = ?",
            (new_status, now.isoformat(), instance_id),
        )
        return {"ok": True, "status": new_status, "settled_at": now.isoformat(),
                "live_check": live_check}

    # ------------------------------------------------------------ backup
    def take_backup(self, instance_id: str, customer_id: str,
                    now: Optional[datetime] = None) -> Dict[str, Any]:
        """Tạo bản sao lưu. Giới hạn 1 lần/24h + chỉ giữ 7 bản gần nhất."""
        now = now or self._now()
        inst = self.get_instance(instance_id)
        if inst is None:
            return {"ok": False, "error_code": "INSTANCE_NOT_FOUND"}
        if inst["customer_id"] != customer_id:
            return {"ok": False, "error_code": "INSTANCE_WRONG_OWNER"}
        last = inst.get("last_backup_at")
        last_dt = parse_iso(last) if last else None
        if not backup_allowed(last_dt, now):
            return {"ok": False, "error_code": "BACKUP_COOLDOWN_ACTIVE"}

        backup_id = new_id("bkp")
        conn = self.store.connect()
        used_pct = int(inst["quota_used_pct"])
        size_mb = max(1, int(int(inst["quota_limit_mb"]) * used_pct / 100))
        content_store = getattr(self.backend, "site_data", None)
        if content_store is not None:
            try:
                content = content_store.capture(instance_id, backup_id)
            except sqlite3.Error:
                return {"ok": False, "error_code": "BACKUP_STORAGE_UNAVAILABLE"}
            if content is None:
                return {"ok": False, "error_code": "SITE_CONTENT_UNAVAILABLE"}
        conn.execute(
            "INSERT INTO backups (backup_id, instance_id, contract_id, customer_id,"
            " label, size_mb, created_at) VALUES (?,?,?,?,?,?,?)",
            (backup_id, instance_id, inst["contract_id"], customer_id,
             f"backup-{backup_id}", size_mb, now.isoformat()),
        )
        conn.execute(
            "UPDATE site_instances SET last_backup_at = ?, updated_at = ?"
            " WHERE instance_id = ?",
            (now.isoformat(), now.isoformat(), instance_id),
        )
        # Safety copies and a target in an open restore remain available.
        olds = conn.execute(
            "SELECT b.backup_id FROM (SELECT backup_id FROM backups WHERE instance_id=?"
            " AND substr(backup_id,1,7)<>'safety_' ORDER BY created_at DESC, backup_id DESC"
            " LIMIT -1 OFFSET ?) b WHERE NOT EXISTS ("
            " SELECT 1 FROM action_receipts r JOIN tasks t ON t.goal_id=r.goal_id AND t.case_id=r.case_id"
            " WHERE r.action_type='hosting.backup.select' AND r.status='succeeded'"
            " AND json_extract(r.outputs,'$.backup_id')=b.backup_id"
            " AND t.handler='hosting.backup.restore'"
            " AND t.state IN ('pending','ready','running','waiting','retry_scheduled'))",
            (instance_id, BACKUP_RETENTION_COUNT),
        ).fetchall()
        for r in olds:
            conn.execute("DELETE FROM backups WHERE backup_id = ?", (r["backup_id"],))
        return {"ok": True, "backup_id": backup_id, "size_mb": size_mb,
                "created_at": now.isoformat(), "retention": BACKUP_RETENTION_COUNT}

    def list_backups(self, instance_id: str) -> List[Dict[str, Any]]:
        rows = self.store.connect().execute(
            "SELECT * FROM backups WHERE instance_id = ? ORDER BY created_at DESC, backup_id DESC",
            (instance_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def restore(self, instance_id: str, backup_id: str, customer_id: str,
                now: Optional[datetime] = None,
                approval_id: Optional[str] = None,
                expected_hash: Optional[str] = None) -> Dict[str, Any]:
        """Khôi phục từ bản sao lưu.

        ĐÂY LÀ HÀNH ĐỘNG PHÁ HỦY (ghi đè dữ liệu đang chạy) -> LUÔN cần phê
        duyệt. Hàm KHÔNG tự quyết định duyệt; nó chỉ nhận `approval_id` đã có
        sẵn từ bên ngoài (engine/approvals). Không có approval -> trả lỗi,
        KHÔNG thực thi.
        """
        now = now or self._now()
        inst = self.get_instance(instance_id)
        if inst is None:
            return {"ok": False, "error_code": "INSTANCE_NOT_FOUND"}
        if inst["customer_id"] != customer_id:
            return {"ok": False, "error_code": "INSTANCE_WRONG_OWNER"}
        row = self.store.connect().execute(
            "SELECT * FROM backups WHERE backup_id = ? AND instance_id = ?",
            (backup_id, instance_id),
        ).fetchone()
        if row is None:
            return {"ok": False, "error_code": "BACKUP_NOT_FOUND"}

        if APPROVAL_RESTORE_ALWAYS and not approval_id:
            return {"ok": False, "error_code": "APPROVAL_REQUIRED",
                    "requires_approval": True}

        conn = self.store.connect()
        backup = dict(row)
        applied = {}
        content_store = getattr(self.backend, "site_data", None)
        if content_store is not None:
            if not expected_hash or not approval_id:
                return {"ok": False, "error_code": "BACKUP_CONTENT_UNVERIFIED"}
            try:
                applied = content_store.restore(instance_id, backup_id, expected_hash,
                                                approval_id, now.isoformat())
            except sqlite3.OperationalError:
                return {"ok": False, "error_code": "RESTORE_STORAGE_BUSY", "retryable": True}
            except sqlite3.Error:
                return {"ok": False, "error_code": "BACKUP_STORAGE_UNAVAILABLE"}
            if not applied["ok"]:
                return applied
            size_mb = max(1, int(inst["quota_limit_mb"] * inst["quota_used_pct"] / 100))
            conn.execute(
                "INSERT OR IGNORE INTO backups (backup_id, instance_id, contract_id,"
                " customer_id, label, size_mb, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (applied["safety_backup_id"], instance_id, inst["contract_id"],
                 customer_id, "Safety snapshot", size_mb, applied["restored_at"]),
            )
        # quota_used_pct là PHẦN TRĂM -> phải quy đổi từ size_mb, không ghi
        # thẳng size_mb (đơn vị sai).
        limit_mb = int(inst["quota_limit_mb"]) or 1
        used_pct = min(100, int(round(int(backup["size_mb"]) * 100 / limit_mb)))
        restored_at = applied.get("restored_at", now.isoformat())
        conn.execute(
            "UPDATE site_instances SET status = CASE WHEN ? THEN status ELSE ? END, quota_used_pct = ?,"
            " restored_at = ?, updated_at = ? WHERE instance_id = ?",
            (content_store is not None, InstanceStatus.ACTIVE.value,
             used_pct, restored_at,
             now.isoformat(), instance_id),
        )
        return {**applied, "ok": True, "error_code": None, "backup_id": backup_id,
                "restored_at": restored_at, "approval_id": approval_id,
                "restored_size_mb": int(backup["size_mb"])}

    # ------------------------------------------------------------ orders
    def create_order(self, case_id: str, customer_id: str, plan_id: str,
                    order_type: str = "new", amount_vnd: int = 0,
                    from_plan_id: Optional[str] = None,
                    now: Optional[datetime] = None) -> Optional[str]:
        """Tạo đơn hosting. Idempotent theo (khách, gói, loại, tiền, quote).

        Giá KHÔNG khớp catalog -> trả None ngay (không tạo đơn sai giá).
        """
        now = now or self._now()
        plan = self.lookup_plan(plan_id)
        if plan is None:
            return None
        if order_type == "new" and int(plan["price_vnd"]) != int(amount_vnd):
            return None
        if order_type == "upgrade" and from_plan_id is None:
            return None

        conn = self.store.connect()
        existing = conn.execute(
            "SELECT order_id FROM orders WHERE customer_id = ? AND product_id = ?"
            " AND order_type = ? AND amount_vnd = ? AND status = 'awaiting_payment'"
            " AND quoted_at = ? COLLATE NOCASE",
            (customer_id, plan_id, order_type, int(amount_vnd), now.isoformat()),
        ).fetchone()
        if existing:
            return existing["order_id"]

        order_id = new_id("ord")
        expires = now + timedelta(hours=24)
        conn.execute(
            "INSERT INTO orders (order_id, customer_id, product_id, order_type,"
            " amount_vnd, currency, status, from_product_id, quoted_at, expires_at,"
            " created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (order_id, customer_id, plan_id, order_type, int(amount_vnd), CURRENCY,
             "awaiting_payment", from_plan_id, now.isoformat(), expires.isoformat(),
             now.isoformat(), now.isoformat()),
        )
        return order_id

    def issue_instance(self, order_id: str, customer_id: str,
                       now: Optional[datetime] = None) -> Dict[str, Any]:
        """Cấp website (instance) cho đơn ĐÃ thanh toán. 1 đơn -> 1 instance.

        2 chế độ (phương án B - lớp PDFDesk đã vô hiệu nên không còn
        `license.upgrade` riêng):
        - order_type='new'      -> TẠO website mới (instance + hợp đồng mới).
        - order_type='upgrade'  -> NÂNG GÓI website ĐANG CÓ của khách: giữ
          instance_id + domain, đổi plan_id sang gói mới, sang hợp đồng mới.
          (Domain là thứ khách đã đăng ký - KHÔNG được đổi khi nâng gói.)

        Phải: đơn tồn tại, status=paid, đúng chủ, đúng gói. Trùng -> idempotent
        (trả lại instance cũ, không tạo instance thứ 2).
        """
        now = now or self._now()
        conn = self.store.connect()
        order = conn.execute(
            "SELECT * FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if order is None:
            return {"ok": False, "error_code": "ORDER_NOT_FOUND"}
        order = dict(order)
        if order["status"] != "paid":
            return {"ok": False, "error_code": "ORDER_NOT_PAID"}
        if order["customer_id"] != customer_id:
            return {"ok": False, "error_code": "ORDER_WRONG_OWNER"}

        existing = conn.execute(
            "SELECT instance_id FROM site_instances WHERE contract_id = ?"
            " AND plan_id = ?", (order_id, order["product_id"])
        ).fetchone()
        if existing:
            return {"ok": True, "instance_id": existing["instance_id"],
                    "error_code": None, "note": "duplicate: đơn này đã có website"}

        plan = self.lookup_plan(order["product_id"])
        if plan is None:
            return {"ok": False, "error_code": "PLAN_NOT_FOUND"}

        # Tạo hợp đồng TRƯỚC (FK site_instances.contract_id -> contracts)
        end = now + timedelta(days=int(plan["duration_days"]))
        conn.execute(
            "INSERT OR IGNORE INTO contracts (contract_id, customer_id, service_type,"
            " start_date, end_date, status, monthly_fee, auto_renew, created_at)"
            " VALUES (?,?,?,?,?,?,?,0,?)",
            (order_id, customer_id, "cloud_hosting", now.isoformat(),
             end.isoformat(), "active", int(plan["price_vnd"]), now.isoformat()),
        )

        # ---- NÂNG GÓI: dùng lại website hiện có, KHÔNG tạo website thứ 2 ----
        if order.get("order_type") == "upgrade":
            from_plan_id = order.get("from_product_id")
            old = conn.execute(
                "SELECT instance_id FROM site_instances WHERE customer_id = ?"
                " AND plan_id = ? AND status != 'terminated'"
                " ORDER BY created_at DESC LIMIT 1",
                (customer_id, from_plan_id)).fetchone()
            if old is None:
                return {"ok": False, "error_code": "NO_INSTANCE_TO_UPGRADE"}
            conn.execute(
                "UPDATE site_instances SET contract_id = ?, plan_id = ?,"
                " quota_limit_mb = ?, site_limit = ?, updated_at = ?"
                " WHERE instance_id = ?",
                (order_id, order["product_id"], int(plan["storage_mb"]),
                 int(plan["site_limit"]), now.isoformat(),
                 old["instance_id"]),
            )
            return {"ok": True, "instance_id": old["instance_id"],
                    "error_code": None, "upgraded": True,
                    "plan_id": order["product_id"], "contract_id": order_id,
                    "expires_at": end.isoformat()}
        instance_id = new_id("inst")
        # (17/11) backend that: san tao service tren VPS TRUOC khi ghi DB
        # (de instance moi duoc cap co that su chua chay, khong phai chi cao).
        activate_res = None
        if self.backend is not None and self.backend.name != "sim":
            activate_res = self.backend.activate_instance({"instance_id": instance_id})
        conn.execute(
            "INSERT INTO site_instances (instance_id, contract_id, customer_id,"
            " plan_id, domain, status, ssl_expires_at, quota_used_pct,"
            " quota_limit_mb, site_limit, uptime_90d_pct, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (instance_id, order_id, customer_id, order["product_id"],
             None, InstanceStatus.ACTIVE.value,
             (now + timedelta(days=90)).isoformat(), 0,
             int(plan["storage_mb"]), int(plan["site_limit"]), 100.0,
             now.isoformat(), now.isoformat()),
        )
        return {"ok": True, "instance_id": instance_id, "error_code": None,
                "plan_id": order["product_id"], "contract_id": order_id,
                "expires_at": end.isoformat(), "activation": activate_res}

    # ------------------------------------------------------------ payment
    def register_payment(self, order_id: str, amount_vnd: int, currency: str,
                         transaction_id: str, now: Optional[datetime] = None,
                         source: str = "payment_simulator") -> Dict[str, Any]:
        """Payment simulator. Trả typed result {ok, order, error_code}.

        QUY TẮC (giữ nguyên từ lớp orders cũ, A05/A30):
        - currency phải là VND, amount phải khớp đúng đơn -> nếu không thì
          KHÔNG ghi payment, KHÔNG unblock task.
        - Paid event đến SAU khi đơn hết hạn -> đơn chuyển 'expired' và trả
          ORDER_EXPIRED + disposition='review' (không tự cấp website).
        - Order đã paid -> idempotent, trả ok=True kèm note.
        """
        now = now or self._now()
        conn = self.store.connect()
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?",
                           (order_id,)).fetchone()
        if row is None:
            return {"ok": False, "error_code": "ORDER_NOT_FOUND"}
        order = dict(row)
        if currency != CURRENCY:
            return {"ok": False, "error_code": "WRONG_CURRENCY", "order": order}
        if int(amount_vnd) != int(order["amount_vnd"]):
            return {"ok": False, "error_code": "AMOUNT_MISMATCH", "order": order}
        if order["status"] == "paid":
            return {"ok": True, "order": order, "error_code": None,
                    "note": "duplicate: order đã paid"}
        expires_at = parse_iso(order["expires_at"])
        if expires_at < now:
            conn.execute(
                "UPDATE orders SET status = 'expired', updated_at = ?"
                " WHERE order_id = ?", (now.isoformat(), order_id))
            return {"ok": False, "error_code": "ORDER_EXPIRED",
                    "disposition": "review", "order": order}
        payment_id = new_id("pay")
        conn.execute(
            "INSERT INTO payments (payment_id, order_id, amount_vnd, currency,"
            " transaction_id, source, received_at) VALUES (?,?,?,?,?,?,?)",
            (payment_id, order_id, int(amount_vnd), currency, transaction_id,
             source, now.isoformat()),
        )
        conn.execute(
            "UPDATE orders SET status = 'paid', paid_at = ?, transaction_id = ?,"
            " updated_at = ? WHERE order_id = ?",
            (now.isoformat(), transaction_id, now.isoformat(), order_id),
        )
        return {"ok": True, "order": self.get_order(order_id),
                "payment_id": payment_id, "error_code": None}

    # ------------------------------------------------------------ approval
    def approval_reason(self, *, plan_id: Optional[str] = None,
                        term_months: int = 0, upgrade_diff_vnd: int = 0,
                        renew_months: int = 0, days_before_expiry: int = 0,
                        operation: str = "") -> Optional[str]:
        """Trả mã ngưỡng duyệt nếu thao tác cần người phê duyệt, ngược lại None.

        Gom 5 ngưỡng vào 1 chỗ để policy test được và để giải thích với thầy.
        """
        if operation == "restore":
            return "RESTORE_DESTRUCTIVE"
        if plan_id and needs_approval_for_plan(plan_id, term_months):
            return "PLAN_VPS_OR_LONG_TERM"
        if upgrade_diff_vnd and needs_approval_for_upgrade(upgrade_diff_vnd):
            return "UPGRADE_DIFF_ABOVE_THRESHOLD"
        if renew_months and needs_approval_for_renew(renew_months):
            return "RENEW_ABOVE_24_MONTHS"
        if days_before_expiry and needs_approval_for_payment_change(days_before_expiry):
            return "PAYMENT_CHANGE_WITHIN_WINDOW"
        return None
