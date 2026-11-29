"""
(17/11) Tai khoan quan tri cho khach - luong "khach moi mua + cap quyen".

Nguyc cau hoi dong:
- Khach moi (chua trong CSDL) MUA duoc: tu tao tai khoan theo email nguoi gui.
- Sau khi DAP TIEN: he thong cap MAT KHAU NGAU NHIENT (16 ky tu,
  secrets.token_urlsafe) - KHAM BAOI:
    * hash SHA-256(salt|pw) duoc luu; plaintext KHONG luu o do
    * mat khau KHONG TRUNG giua cac khach (token random, doc do kiem chuang)
    * khach DUEOI DUY THUY mat khau (change_password, co audit trail)
    * plaintext chi xuat hien MOTEI LAN: trong receipt site.issue
      -> email ket qua (khong lap lai trong cac email sau)
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any, Dict, Optional

from ..storage.sqlite_store import SQLiteStore, new_id

# 16 ky tu alphanum (urlsafe): kha nang trung ~0 voi so luong khach hop ly.
PW_LEN = 16


def _hash(password: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}|{password}".encode()).hexdigest()


class CredentialService:
    def __init__(self, store: SQLiteStore, clock=None):
        self.store = store
        self.clock = clock

    def _now(self):
        c = self.clock or self.store.clock
        return c.now().isoformat() if c else self.store.connect().execute(
            "SELECT (julianday('now')-2440587.5)*86400 AS e").fetchone() or \
            __import__("datetime").datetime.now().isoformat()

    # ------------------------------------------------------------- emit
    def issue_for_customer(self, customer_id: str, email: str,
                           actor: str = "system") -> Dict[str, Any]:
        """Cap 1 lan duy nhat tai khoan (idempotent: co roi -> khong cap
        mat khau moi, tra luu ý). Mat khau ngau nhient, khac gioi."""
        conn = self.store.connect()
        now = self._now()
        existing = conn.execute(
            "SELECT credential_id, password_hash FROM customer_credentials"
            " WHERE customer_id = ?", (customer_id,)).fetchone()
        if existing:
            return {"ok": True, "credential_id": existing["credential_id"],
                    "password": None, "note": "da cap truoc do (idempotent)"}
        password = secrets.token_urlsafe(PW_LEN)[:PW_LEN]
        salt = secrets.token_hex(8)
        cred_id = new_id("cred")
        conn.execute(
            "INSERT INTO customer_credentials (credential_id, customer_id,"
            " email, password_hash, salt, issued_at, issued_by)"
            " VALUES (?,?,?,?,?,?,?)",
            (cred_id, customer_id, email, _hash(password, salt), salt,
             now, actor))
        conn.execute(
            "INSERT INTO credential_changes (change_id, credential_id,"
            " actor, changed_at) VALUES (?,?,?,?)",
            (new_id("chg"), cred_id, actor, now))
        return {"ok": True, "credential_id": cred_id, "password": password}

    # ---------------------------------------------------------- thay doi
    def change_password(self, credential_id: str, new_password: str,
                        actor: str = "customer") -> Dict[str, Any]:
        """Khach/nhan vien DUEOI mat khau. KHAM BAOI:
        - mat khau moi (>= 8 ky tu) PHAI KHAC mat khau hien tai
          (hmac.compare_digest tren hash).
        - moi lan co audit row (actor, thoi diem)."""
        if len(new_password) < 8:
            return {"ok": False, "error_code": "PW_TOO_SHORT"}
        conn = self.store.connect()
        row = conn.execute(
            "SELECT * FROM customer_credentials WHERE credential_id = ?",
            (credential_id,)).fetchone()
        if row is None:
            return {"ok": False, "error_code": "CREDENTIAL_NOT_FOUND"}
        row = dict(row)
        salt = row["salt"]
        new_hash = _hash(new_password, salt)
        if hmac.compare_digest(new_hash, row["password_hash"]):
            return {"ok": False, "error_code": "PW_SAME_AS_CURRENT"}
        now = self._now()
        conn.execute(
            "UPDATE customer_credentials SET password_hash = ?,"
            " last_changed_at = ?, change_count = change_count + 1"
            " WHERE credential_id = ?", (new_hash, now, credential_id))
        conn.execute(
            "INSERT INTO credential_changes (change_id, credential_id,"
            " actor, changed_at) VALUES (?,?,?,?)",
            (new_id("chg"), credential_id, actor, now))
        return {"ok": True}

    def verify_password(self, credential_id: str, password: str) -> bool:
        row = self.store.connect().execute(
            "SELECT salt, password_hash FROM customer_credentials"
            " WHERE credential_id = ? AND status = 'active'",
            (credential_id,)).fetchone()
        if row is None:
            return False
        return hmac.compare_digest(_hash(password, row["salt"]),
                                   row["password_hash"])

    # ---------------------------------------------------- doi mat khau
    def rotate_password(self, credential_id: str,
                       actor: str = "customer") -> Dict[str, Any]:
        """Cấp mat khau MOI (ngau nhient, KHAM BAOI:
        - phai KHAC hien tai (generate den khi khac),
        - audit row (actor, thoi diem).
        Tra plaintext 1 lan - khong luu DB. Dung cho:
          * khach gui email 'doi mat khau' (actor='customer')
          * nhan vien reset tren web (actor='nv-web').
        """
        if self.get_credential(credential_id) is None:
            return {"ok": False, "error_code": "CREDENTIAL_NOT_FOUND"}
        current_hash = self.get_credential(credential_id)["password_hash"]
        salt = self.get_credential(credential_id)["salt"]
        import hmac as _hmac
        for _ in range(8):   # de phui: chon mat khau khac hien tai
            pw = secrets.token_urlsafe(PW_LEN)[:PW_LEN]
            if not _hmac.compare_digest(_hash(pw, salt), current_hash):
                break
        r = self.change_password(credential_id, pw, actor=actor)
        if r["ok"]:
            r["password"] = pw          # chi tra 1 lan (de email/web nhan)
        return r

    # -------------------------------------------------------- tra cuu
    def get_credential(self, credential_id: str) -> Optional[Dict[str, Any]]:
        row = self.store.connect().execute(
            "SELECT credential_id, customer_id, email, password_hash, salt,"
            " issued_at, issued_by, change_count, last_changed_at, status"
            " FROM customer_credentials WHERE credential_id = ?",
            (credential_id,)).fetchone()
        return dict(row) if row else None

    def get_for_customer(self, customer_id: str) -> Optional[Dict[str, Any]]:
        row = self.store.connect().execute(
            "SELECT credential_id, customer_id, email, issued_at, change_count,"
            " last_changed_at, status FROM customer_credentials"
            " WHERE customer_id = ?", (customer_id,)).fetchone()
        return dict(row) if row else None
