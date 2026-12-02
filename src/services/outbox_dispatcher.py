"""
OutboxDispatcher: gửi email trả khách (mảnh 3/3 của chuỗi Gmail, 11/11).

Chuỗi đầy đủ: MailProcessor ghi draft -> outbox (DB) -> OutboxDispatcher
dispatch pending -> backend (mock | gmail) -> update_outbox (sent/failed).

HAI BACKEND (DATN_EMAIL_BACKEND):
- mock   (default): KHÔNG gửi thật - chỉ mark outbox 'sent-sim' (cho test,
         demo offline, 0 mạng). Số 'đã gửi' trong sim không được trình
         như gửi thật.
- gmail  (GmailAdapter.send_email): gửi THẬT, CHỈ tới allowlist
         (DATN_EMAIL_TEST_RECIPIENTS). Không có allowlist -> CHẶN (KHÔNG
         gửi thật cho khách lạ khi chưa bật có chủ đích).

NGUYÊN TẮC (bất biến 1): chỉ mark 'sent' khi backend thực sự trả OK;
lỗi -> 'failed' + last_error (KHÔNG nuốt). Dedup: UNIQUE(case,kind,hash)
từ schema outbox (không gửi trùng cùng kết quả).
"""
from __future__ import annotations

from typing import Dict, List, Optional


class OutboxDispatcher:
    def __init__(self, store, backend: Optional[object] = None,
                 allowlist: Optional[List[str]] = None,
                 mode: str = "mock"):
        """backend: đối tượng có send_email(to, subject, body) (GmailAdapter).
        mode='mock' bỏ qua backend (sim). mode='gmail' cần backend khác None."""
        self.store = store
        self.backend = backend
        self.mode = mode
        self._allow = {a.lower() for a in (allowlist or [])}

    # ---------------------------------------------------- an toàn
    def _gate(self, recipient: str):
        """Trả reason CHẶN (None = được gửi). Chỉ gate khi mode thật."""
        if self.mode == "mock":
            return None
        if self.backend is None:
            return "backend_thieu (mode gmail nhưng không có backend)"
        if not self._allow:
            return ("KHONG_GUI: mode gmail nhưng CHUA co allowlist "
                   "(DATN_EMAIL_TEST_RECIPIENTS) - can chon chuc nua")
        if recipient.lower() not in self._allow:
            return f"CHUA TRONG ALLOWLIST: {recipient}"

    def _dup_sent(self, row) -> bool:
        """Return true only when the same inbound email has already produced
        this notification kind.

        Result emails are intentionally scoped to their own case; identical
        template bodies from different cases must not suppress a later case.
        """
        conn = getattr(self.store, "connect", None)
        if conn is None:
            return False
        try:
            raw = conn() if callable(conn) else conn
            inbound_id = row["inbound_msg_id"]
            if not inbound_id:
                # Legacy rows cannot prove that another case owns the body.
                # Case-scoped UNIQUE(case, kind, outcome_hash) remains the guard.
                return False
            found = raw.execute(
                "SELECT 1 FROM outbox WHERE inbound_msg_id=? "
                "AND notification_kind=? AND status IN ('sent','sent-sim') "
                "LIMIT 1",
                (inbound_id, row["notification_kind"]),
            ).fetchone()
            return found is not None
        except (KeyError, IndexError, TypeError):
            # Test/legacy row objects may not expose the new nullable column.
            return False
        except Exception:
            return False

    # ---------------------------------------------------- dispatch
    def pending(self, case_id: str) -> List[str]:
        rows = self.store.get_outbox(case_id)
        return [r["outbox_id"] for r in rows if r["status"] == "pending"]

    def dispatch_case(self, case_id: str, retry_failed: bool = False) -> Dict:
        """Gửi hết outbox pending của 1 case. Trạng thái: sent-sim | sent |
        blocked | failed. KHÔNG xoá pending (worker có thể gọi lại).

        retry_failed=True: các outbox 'failed' do loi he thong (vd sai
        backend) duoc THUC HI LAI 1 lan - khong gui lai dong noi dung
        trung (can dedup inbound_msg_id + guard da co sent cu)."""
        import hashlib
        res = {"sent": 0, "sent_sim": 0, "blocked": 0, "failed": 0,
               "skipped_dup": 0, "detail": []}
        for row in self.store.get_outbox(case_id):
            oid, status = row["outbox_id"], row["status"]
            if status != "pending" and not (retry_failed and status == "failed"):
                continue
            if retry_failed and status == "failed":
                self.store.update_outbox(oid, "pending")
                status = "pending"
            block = self._gate(row["recipient"])
            if block:
                self.store.update_outbox(oid, "blocked", last_error=block)
                res["blocked"] += 1
                res["detail"].append({"outbox": oid, "status": "blocked",
                                      "reason": block})
                continue
            if self._dup_sent(row):
                self.store.update_outbox(oid, "skipped-dup",
                                          last_error="email inbound nay da co "
                                                      "phan hoi -> khong gui lai")
                res["skipped_dup"] += 1
                res["detail"].append({"outbox": oid, "status": "skipped-dup"})
                continue
            if self.mode == "mock":
                self.store.update_outbox(oid, "sent-sim")
                res["sent_sim"] += 1
                res["detail"].append({"outbox": oid, "status": "sent-sim"})
                continue
            # gmail: gửi thật
            try:
                if hasattr(self.backend, "send_case_email"):
                    delivery = self.backend.send_case_email(row["recipient"], row["subject"], row["body"], oid)
                    msg_id = delivery.get("id", "")
                    self.store.update_outbox(oid, "sent", gmail_thread_id=delivery.get("threadId"))
                else:
                    msg_id = self.backend.send_email(row["recipient"], row["subject"], row["body"])
                    self.store.update_outbox(oid, "sent")
                res["sent"] += 1
                res["detail"].append({"outbox": oid, "status": "sent",
                                      "gmail_msg_id": msg_id})
            except Exception as e:   # lỗi có kiểu (GmailError) hoặc lạ
                self.store.update_outbox(oid, "failed",
                                          last_error=str(e)[:300])
                res["failed"] += 1
                res["detail"].append({"outbox": oid, "status": "failed",
                                      "error": str(e)[:200]})
        return res

    # ---------------------------------------------------- tiện ích
    @staticmethod
    def outcome_hash(case_id: str, revision: int, kind: str,
                     body: str) -> str:
        """Hash kết quả (dedup outbox): cùng (case, rev, kind, nội dung)
        -> hash giống -> UNIQUE chặn gửi trùng (idempotent)."""
        import hashlib
        h = hashlib.sha256(
            f"{case_id}|{revision}|{kind}|{body}".encode("utf-8")).hexdigest()
        return h[:32]
