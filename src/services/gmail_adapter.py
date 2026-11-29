"""
P5 - GmailAdapter: production layer ingestion email (cùng interface Inbox).

NGUYÊN TẮC (bài học Jev, mục 4 PROJECT_STATE):
- import SDK + gọi API nằm SAU chốt chặn credential -> thiếu credential
  trả typed error (NO_CRED / NO_PKG), KHÔNG crash ModuleNotFoundError.
- KHÔNG bịa email khi thiếu quyền: gọi thất bại -> lỗi có kiểu, không
  trả list rỗng 'vô cảm'.
- Offline (test/E0-E4) KHÔNG import google.*: mọi import SDK là lazy.

Auth: OAuth2 access_token (user cung cấp trước; refresh flow nằm ngoài
phạm vi đồ án - tài khoản demo chạy bằng token). `google-auth` +
`google-api-python-client` là optional dep (không bắt buộc offline).
"""

from __future__ import annotations

from typing import List, Optional

import re

from .inbox import EmailMessage, Inbox


class GmailError(RuntimeError):
    """Lỗi có KIỂU (không nuốt): message đầu prefix mã (NO_CRED/NO_PKG/HTTP)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class GmailAdapter(Inbox):
    """Inbox trên tài khoản Gmail thật (read-only: labels + mark processed
    bằng label nội bộ, KHÔNG xoá email khách).

    `processed` ghi nhận qua label (mặc định `DN-TXT-PROCESSED`) + map
    trong bộ nhớ (msg_id -> case_id) cho trace trong phiên. Durable map
    (cross-session) có thể nối DB nếu cần - hiện tại là in-memory (khai
    báo như hạn chế, không im lặng).
    """

    def __init__(self, access_token: Optional[str],
                 processed_label: str = "DN-TXT-PROCESSED",
                 http: Optional[str] = None, timeout: int = 20):
        self._token = access_token
        self._label = processed_label
        self._http = http                     # "gmail/v1" (mặc định)
        self._timeout = timeout
        self._client = None                   # lazy
        self._case_map: dict = {}
        self._label_id_cache: Optional[str] = None   # (14/11) cache ID label

    # -------------------------------------------------- credential gate
    def _require_cred(self):
        if not self._token:
            raise GmailError("NO_CRED", "thiếu access_token (OAuth2)")

    def _exec(self, req):
        """Execute 1 request Gmail API; lỗi API/token -> GmailError CÓ KIỂU.

        (17/11) Trước đây list_unread gọi .execute() trần -> token cache
        het han thi thu vien Google no RefreshError (khong co kieu) ->
        toan agent crash. Bay gio loi chuyen thanh GmailError co ma
        + chi dan (GMAIL_AUTH: login lai) de agent log + tick tiep.
        """
        try:
            return req.execute()
        except GmailError:
            raise
        except Exception as e:
            msg = str(e)[:200]
            low = str(e).lower()
            if ("invalid_grant" in low or "refresh" in low
                    or "token has been" in low or "401" in low):
                raise GmailError(
                    "GMAIL_AUTH",
                    f"token Gmail het han/loi: {msg} - chay: "
                    f"python -m scripts.gmail_oauth --login roi dung lai") \
                    from e
            raise GmailError("GMAIL_API", msg) from e

    def _get_client(self):
        """Lazy import SDK SAU khi có credential (bài học Jev)."""
        if self._client is None:
            try:
                import google.auth.transport.requests
                from googleapiclient.discovery import build
            except ImportError as e:
                raise GmailError(
                    "NO_PKG",
                    "thiếu gói google-api-python-client/google-auth: "
                    "pip install google-api-python-client google-auth") from e
            # LÃu (11/11): google.auth.credentials.Credentials là class TRU
            # TUONG, không cấp được -> "Can't instantiate abstract class
            # Credentials". Dùng google.oauth2.credentials.Credentials (token
            # access sẵn có, refresh_token=None = không tự refresh).
            from google.oauth2.credentials import Credentials as _O2
            creds = _O2(token=self._token,
                       token_uri="https://oauth2.googleapis.com/token")
            # LÃu (11/11): build() (googleapiclient) KHONG co tham so
            # 'http_options' (chi co client_options) -> bo di, dung default.
            self._client = build("gmail", self._http or "v1",
                                 credentials=creds)
        return self._client

    # ---------------------------------------------------- interface Inbox
    @staticmethod
    def _parse_sender(from_header: str) -> str:
        """Chuẩn hoá header 'From' -> email TRAN.

        Gmail trả dạng 'Display Name <a@b.vn>' hoac 'a@b.vn' (hoac
        nhieu sender 'a@b, c@d'). Lay email dau tien.
        (Lõi 11/11: tra customers/outbox dung email tran; toan chuoi
        'Display <a@b>' -> khop duoc bang customers / allowlist.)"""
        if not from_header:
            return ""
        m = re.search(r"<([^>]+)>", from_header)
        if m:
            return m.group(1).strip()
        # khong co <> : lay phan truoc dau phau (nhiu sender) hoac email
        return from_header.split(",")[0].strip()

    def list_unread(self, max_results: int = 50) -> List[EmailMessage]:
        self._require_cred()
        client = self._get_client()
        # (16/11) Fix thuc te: thuc to Gmail la 'label:NAME' (CO dau ':"),
        # khong phai 'label_NAME' (cu). Query cui '-label_NAME' khop duoc
        # EMAIL NAO -> list_unread bao giu cung tra lai tung xuong.
        res = self._exec(client.users().messages().list(
            userId="me", q=f"-label:{self._label}",
            maxResults=max_results))
        out: List[EmailMessage] = []
        skipped = 0
        for it in res.get("messages", []):
            # (14/11) Lọc email do HE THONG gui (marker X-Datn-AutoReply):
            # chi doc headers (re: r) -> neu co marker -> BOP (khong
            # process, khong "cho" reply chinh minh).
            md = self._exec(client.users().messages().get(
                userId="me", id=it["id"], format="metadata",
                metadataHeaders=["X-Datn-AutoReply", "Subject"]))
            hdrs = md.get("payload", {}).get("headers", [])
            msub = next((h.get("value") for h in hdrs
                         if h.get("name") == "Subject"), "") or ""
            if (any(h.get("name") == "X-Datn-AutoReply" for h in hdrs)
                    or msub.startswith("Tra loi yeu cau case")):
                # Marker (email gui sau 14/11) HOAC subject OOT cua he thong
                # (email gui truoc khi co marker - legacy, vi mark_processed
                # sot nen van nam trong inbox).
                skipped += 1
                continue
            # LÃu (11/11): Gmail API messages().get() dung 'id', KHONG phai
            # 'messageId' (loaii tham so cua message resource).
            full = self._exec(client.users().messages().get(
                userId="me", id=it["id"]))
            subj = next((h["value"] for h in full.get("payload", {}).get("headers", [])
                         if h.get("name") == "Subject"), "")
            raw_sender = next((h["value"] for h in
                               full.get("payload", {}).get("headers", [])
                               if h.get("name") == "From"), "")
            sender = self._parse_sender(raw_sender)   # email tran (RFC)
            body = self._decode_body(full.get("payload", {}))
            out.append(EmailMessage(
                msg_id=it["id"], sender=sender, body=body, subject=subj,
                received_at=full.get("internalDate", "")))
        # (17/11) Chi in khi so luong loi BIEN DOI (truoc: in lai moi tick
        # -> terminal bi no). Lan dau in dien giai, cac lan sau im lang.
        if skipped:
            prev = getattr(self, "_last_skipped", None)
            if prev != skipped:
                note = "" if prev is None else f" ( truoc: {prev})"
                print(f"[gmail_adapter] BOP {skipped} email he thong "
                      f"(marker X-Datn-AutoReply){note} - khong 'cho' reply chinh minh.")
            self._last_skipped = skipped
        elif getattr(self, "_last_skipped", None):
            self._last_skipped = None
        return out

    def mark_processed(self, msg_id: str, case_id: str) -> None:
        """Duyệt = gắn label đã xử lý (KHÔNG xoá - giữ email khách)."""
        self._case_map[msg_id] = case_id
        self._require_cred()
        try:
            client = self._get_client()
            # Gmail tach LABEL NAME (DN-TXT-PROCESSED) va LABEL ID
            # (Label_xxx). messages.modify chi nhan ID; so sanh theo name de
            # khong tao lai label (409) va luon gui dung ID (khong 400).
            label_id = self._label_id_cache
            if not label_id:
                labels = client.users().labels().list(
                    userId="me").execute().get("labels", [])
                existing = next((l for l in labels
                                 if l.get("name") == self._label), None)
                if existing:
                    label_id = existing.get("id")
                else:
                    created = client.users().labels().create(
                        userId="me",
                        body={"name": self._label}).execute()
                    label_id = created.get("id")
                if not label_id:
                    raise GmailError("GMAIL_LABEL",
                                     f"khong lay duoc ID cho label {self._label}")
                self._label_id_cache = label_id
            client.users().messages().modify(
                userId="me", id=msg_id,
                body={"addLabelIds": [label_id]}).execute()
        except GmailError as e:
            # Thieu scope (gmail.modify) hoac loi label -> KHONG crash toan
            # chuan (email da xly xong, chi label bi sot). Dedup lan chay lai
            # can vao outbox (UNIQUE + guard noi dung) chong gui trung,
            # khong phu thuoc vao label.
            print(f"[gmail_adapter] mark_processed {msg_id} bi sot "
                  f"(label): {e}")
        except Exception as e:  # gọi mạng thất bại -> lỗi có kiểu (không nuốt)
            print(f"[gmail_adapter] mark_processed {msg_id} bi sot "
                  f"(api): {str(e)[:120]}")

    def case_for(self, msg_id: str) -> Optional[str]:
        return self._case_map.get(msg_id)

    # ------------------------------------------------------------- GỬI
    def send_email(self, to: str, subject: str, body: str,
                   *, thread_id: Optional[str] = None) -> str:
        """Gửi email qua Gmail API (scope gmail.send). Trả message_id.

        - Thiếu credential -> GmailError("NO_CRED") (KHÔNG bịa 'đã gửi').
        - Lỗi API -> GmailError("GMAIL_API", ...) - KHÔNG nuốt, KHÔNG ghi
          sent_at trong DB khi thật sự chưa gửi (bất biến 1: số phải truy
          được về code).
        """
        import base64
        from email.message import EmailMessage as Mime
        self._require_cred()
        if not to or "@" not in to:
            raise GmailError("BAD_RECIPIENT", f"recipient không hợp lệ: {to!r}")
        msg = Mime()
        msg["To"] = to
        msg["Subject"] = subject or "(no subject)"
        # (14/11) MARKER auto-reply: header can biet email do HE THONG gui
        # -> list_unread LOI email co header nay (chen huyen 'cho' - system
        # tra loi chinh email cua no, vi send + read dung cung mot inbox).
        # Header tu dinh nghia duoc Gmail giu lai khi gui.
        msg["X-Datn-AutoReply"] = "1"
        msg.set_content(body or "")
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        payload = {"raw": raw}
        if thread_id:
            payload["threadId"] = thread_id
        client = self._get_client()
        res = self._exec(client.users().messages().send(
            userId="me", body=payload))
        return res.get("id", "")

    # ------------------------------------------------------------- helper
    @staticmethod
    def _decode_body(payload: dict) -> str:
        """Giải mã base64url của phần thân (text/plain ưu tiên)."""
        import base64
        def walk(node):
            parts = []
            for part in node.get("parts", []):
                parts.extend(walk(part))
            mime = node.get("mimeType", "")
            data = node.get("body", {})
            if data.get("data") and "text/plain" in mime:
                raw = data["data"].replace("-", "+").replace("_", "/")
                raw += "=" * (-len(raw) % 4)
                parts.append(base64.urlsafe_b64decode(raw).decode("utf-8", "ignore"))
            return parts
        return "\n".join(p for p in walk(payload) if p).strip()


# ------------------------------------------------------------------ factory
def _env_var(name: str) -> Optional[str]:
    """Đọc biến (env thật, fallback file .env) - KHÔNG import config để giữ
    module standalone (bất biến offline: không kéo dependency)."""
    import os
    v = os.environ.get(name)
    if v:
        return v
    from pathlib import Path
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip()
    return None


def make_gmail_from_env(processed_label: str = "DN-TXT-PROCESSED",
                       refresh: bool = True) -> "GmailAdapter":
    """Tạo GmailAdapter từ .env (GMAIL_REFRESH_TOKEN + client info).

    - Có GMAIL_REFRESH_TOKEN -> refresh lấy access token mới (token sống ~1h,
      refresh token sống lâu) -> adapter dùng được ngay.
    - Không có refresh token nhưng có GMAIL_ACCESS_TOKEN -> dùng token sẵn
      (hết hạn sau ~1h).
    - Thiếu credential -> adapter tạo với token=None; gọi list_unread sẽ raise
      GmailError("NO_CRED", ...) - KHÔNG bịa list rỗng (bất biến 1).
    """
    access = _env_var("GMAIL_ACCESS_TOKEN")
    rt = _env_var("GMAIL_REFRESH_TOKEN")
    # LÃu (14/11): neu co refresh_token -> LUON refresh (token cache trong
    # .env chi so~ng ~1h; dung truc tiep 401 -> Google client tu refresh
    # Credentials 'access chi' (khong co refresh_token) -> RefreshError).
    # Refresh token OAuth Web co the dung lan roi (khong single-use).
    # Refresh that bai -> fallback token cache (bi bao).
    if rt:
        cid = _env_var("GMAIL_CLIENT_ID")
        cs = _env_var("GMAIL_CLIENT_SECRET")
        scopes = (_env_var("GMAIL_SCOPES")
                   or "https://www.googleapis.com/auth/gmail.readonly "
                      "https://www.googleapis.com/auth/gmail.send").split()
        if not (cid and cs):
            raise GmailError(
                "NO_CRED",
                "có GMAIL_REFRESH_TOKEN nhưng thiếu "
                "GMAIL_CLIENT_ID/GMAIL_CLIENT_SECRET trong .env "
                "(chạy python -m scripts.gmail_oauth --login)")
        try:
            from google.oauth2.credentials import Credentials
            from google.auth.transport.requests import Request
        except ImportError as e:
            raise GmailError(
                "NO_PKG",
                "thiếu google-auth: pip install google-auth "
                "google-auth-oauthlib google-api-python-client") from e
        c = Credentials(token=None, refresh_token=rt,
                         token_uri=_env_var("GMAIL_TOKEN_URI")
                         or "https://oauth2.googleapis.com/token",
                         client_id=cid, client_secret=cs, scopes=scopes)
        try:
            c.refresh(Request())
            access = c.token
        except Exception as e:
            # (14/11) refresh that bai (mang / refresh token bi thu huoc /
            # thieu scope moi) -> khong crash; neu con token cache thi dung,
            # no bi bao ro de user biet --login lai neu 401.
            if not access:
                raise GmailError(
                    "NO_CRED",
                    "refresh token that bai va khong co access token cache: "
                    f"{str(e)[:160]} (can: python -m scripts.gmail_oauth "
                    "--login)") from e
            print(f"[gmail_adapter] refresh token that bai, dung cache "
                  f"(co the da het han): {str(e)[:120]}")
        if access:
            # (14/11) chi luu vao .env khi co token hieu luc (cach cua refresh
            # thanh cong, hoac cache ton tai) - de lan chay sau tranh refresh
            # thu dua. Neu refresh that bai + co cache: giu cache (da in bao).
            _write_env("GMAIL_ACCESS_TOKEN", access)
    return GmailAdapter(access, processed_label=processed_label)


def _write_env(name: str, value: str) -> None:
    from pathlib import Path
    env_file = Path(__file__).resolve().parents[2] / ".env"
    lines = (env_file.read_text(encoding="utf-8").splitlines()
             if env_file.exists() else [])
    out, replaced = [], False
    for line in lines:
        if line.strip().startswith(name + "="):
            out.append(f"{name}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{name}={value}")
    env_file.write_text("\n".join(out) + "\n", encoding="utf-8")
