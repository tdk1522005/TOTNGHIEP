"""
Gmail OAuth: đăng nhập 1 LẦN, lưu refresh token, tự refresh khi access token hết hạn.

DÙNG (máy user, cần file client_secret_*.json từ Google Cloud):
  python -m scripts.gmail_oauth --login
      -> mở trình duyệt -> bạn DUYỆT quyền -> lưu .env: GMAIL_REFRESH_TOKEN + client info
  python -m scripts.gmail_oauth --login --port 8085
      -> (Web app: port cố định, phải khớp redirect URI đã khai báo console)

TẠO OAUTH CLIENT (GCP Console) - 2 kiểu được hỗ trợ:
  a) Desktop app: Download JSON, chạy --login (port ngẫu nhiên).
  b) Web application (KHUYẾN Nghị khi desktop khó): phải khai báo
     "Authorized redirect URI" = http://localhost:8085/oauth2/callback
     (hoặc port khác + --port), Download JSON, chạy --login.
  Lưu ý: project MỚI (consent screen chưa publish) -> phải thêm email của
  bạn vào "OAuth consent screen > Test users", không thì 'access denied'.
  python -m scripts.gmail_oauth --status
      -> in trạng thái credential (KHÔNG in token)
  python -m scripts.gmail_oauth --token
      -> in access_token ngắn hạn (dán vào lệnh khác nếu cần)

QUYỀN: gmail.readonly + gmail.send (read + gửi draft trả khách).
  - KHÔNG xoá email (không xin quyền gmail.modify trừ label tự thêm; nếu bị từ chối
    quyền label thì adapter vẫn đọc/gửi được, chỉ mất chức năng đánh dấu đã xử lý).

NGUYÊN TẮC (bất biến 6): token KHÔNG in ra log dài hạn, KHÔNG commit.
Lưu vào .env (đã gitignore) + .gitignore thêm *.token.json.

KHÔNG CẦN google-auth khi chưa đăng nhập -> import lazy, báo lỗi có kiểu.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    # gmail.modify: tao/gan label "da xu ly" (mark_processed). Thieu scope
    # -> mark_processed bi sot (fail-soft), dedup lan chay lai can vao
    # outbox guard (khong crash chuan).
    "https://www.googleapis.com/auth/gmail.modify",
]


def _env_get(name: str):
    if not ENV_FILE.exists():
        return None
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == name:
            return v.strip()
    return None


def _env_set(name: str, value: str) -> None:
    lines = (ENV_FILE.read_text(encoding="utf-8").splitlines()
             if ENV_FILE.exists() else [])
    out, replaced = [], False
    for line in lines:
        if line.strip().split("=", 1)[0].strip() == name if "=" in line else False:
            out.append(f"{name}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{name}={value}")
    ENV_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")


def _find_client_secret(explicit: str = "") -> Path:
    if explicit:
        p = Path(explicit)
        if p.exists():
            return p
        raise SystemExit(f"[gmail_oauth] KHONG tim thay file: {explicit}")
    cands = sorted(ROOT.glob("client_secret*.json")) + \
        sorted(ROOT.glob("credentials*.json"))
    sub = ROOT / "gmail"
    if sub.exists():
        cands += sorted(sub.glob("client_secret*.json")) + \
            sorted(sub.glob("credentials*.json"))
    if not cands:
        raise SystemExit(
            "[gmail_oauth] KHONG tim thay client_secret*.json.\n"
            "  -> Tao tren Google Cloud Console: APIs & Services > Credentials >\n"
            "     OAuth client ID (Desktop app) > Download JSON > dat file vao\n"
            "     thu muc goc du an (KHONG commit file nay).\n"
            "  -> KHONG dung Supabase; day la Google Cloud Platform (GCP).")
    return cands[0]


def _require_pkgs():
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError:
        raise SystemExit(
            "[gmail_oauth] THIEU goi cai: pip install google-auth "
            "google-auth-oauthlib")
    return InstalledAppFlow, Request, Credentials


def pick_port(conf: dict, cli_port: int = -1) -> int:
    """Chọn port cho run_local_server theo KIỂU OAuth client:

    - installed (Desktop app): port=0 (ngẫu nhiên - Google trust localhost
      không cần khai báo redirect).
    - web (Web application): port CỐ ĐỊNH (mặc định 8085) - vì Google kiểm
      tra redirect URI PHẢI KHỚP với "Authorized redirect URIs" đã khai báo
      trong console:  http://localhost:<port>/oauth2/callback
      (user khai báo port nào ở console thì dùng port đó, --port để ghi đè).
    """
    if cli_port >= 0:
        return cli_port
    if "web" in conf:
        return 8085
    return 0


def redirect_uri_for(conf: dict, port: int, override: str = "") -> str:
    """Redirect URI PHẢI KHỚP CHÍNH XÁT dòng đã khai trong GCP Console.

    Lỗi đã gặp (11/11): thư viện google-auth-oauthlib MẶC ĐỊNH dựng
    redirect = "http://localhost:{port}/" (dấu '/' cuối, KHÔNG có path)
    -> lệch với URI trong console (".../oauth2/callback") -> Google trả
    400 redirect_uri_mismatch. Ở đây ta truyền redirect_uri TƯỜNG MINH
    để khớp console (mặc định web: .../oauth2/callback; desktop: port 0
    -> dùng mặc định thư viện vì console không cần khai báo)."""
    if override:
        return override
    if "web" in conf:
        return f"http://localhost:{port}/oauth2/callback"
    return ""      # "" -> để thư viện tự dựng (desktop app)


def _run_local_server_with_uri(flow, redirect_uri: str, port: int):
    """Chạy OAuth local server với redirect_uri TƯỜNG MINH.

    Mô phỏng đúng logic `InstalledAppFlow.run_local_server` của thư viện
    (google-auth-oauthlib) nhưng ÉP `flow.redirect_uri` = giá trị đã khai
    trong GCP Console (Web app). Bản thư viện KHÔNG cho truyền
    redirect_uri vào run_local_server -> TypeError 'multiple values' (11/11).
    """
    import wsgiref.simple_server
    import webbrowser
    from google_auth_oauthlib.flow import _RedirectWSGIApp

    success_message = ("The authentication flow has completed. "
                       "You may close this window.")
    wsgi_app = _RedirectWSGIApp(success_message)
    local_server = wsgiref.simple_server.make_server(
        "localhost", port, wsgi_app)
    flow.redirect_uri = redirect_uri
    try:
        auth_url, _ = flow.authorization_url(prompt="consent",
                                             access_type="offline")
        print(f"[gmail_oauth] mo trinh duyet, hay duyet quyen...")
        webbrowser.get().open(auth_url, new=1, autoraise=True)
        print(f"[gmail_oauth] URL (neu trinh duyet khong mo):\n{auth_url}\n")
        local_server.timeout = 300
        local_server.handle_request()
        if wsgi_app.last_request_uri is None:
            raise SystemExit(
                "[gmail_oauth] HET THOI GIAN (300s) - chua duoc duyet quyen.")
        # oauthlib chỉ nhận https -> chuyển http->https (nhu thu vien lam)
        resp = wsgi_app.last_request_uri.replace("http", "https")
        flow.fetch_token(authorization_response=resp)
    finally:
        local_server.server_close()
    return flow.credentials


def do_login(client_path: str, port: int = -1,
             redirect_uri: str = "") -> int:
    InstalledAppFlow, _Request, Credentials = _require_pkgs()
    cpath = _find_client_secret(client_path)
    conf = json.loads(cpath.read_text(encoding="utf-8"))
    print(f"[gmail_oauth] client: {cpath.name}")
    p = pick_port(conf, port)
    ru = redirect_uri_for(conf, p, redirect_uri)
    if ru:
        print(f"[gmail_oauth] redirect_uri: {ru}")
        print("  -> dòng này PHẢI có trong GCP Console > OAuth client ID > "
              "Authorized redirect URIs (khớp từng ký tự), nếu không sẽ "
              "báo 400 redirect_uri_mismatch.")
    else:
        print("[gmail_oauth] redirect_uri: mặc định thư viện "
              "(desktop app - không cần khai báo trong console)")
    flow = InstalledAppFlow.from_client_config(conf, SCOPES)
    if ru:
        # ÉP redirect URI KHỚP CONSOLE.
        # KHÔNG truyền redirect_uri vào run_local_server (thư viện tự set ->
        # TypeError: multiple values for keyword 'redirect_uri', lỗi 11/11),
        # nên tự dựng flow + callback server giống hệt logic thư viện.
        creds = _run_local_server_with_uri(flow, ru, p)
    else:
        creds = flow.run_local_server(port=p, open_browser=True,
                                     prompt="consent")
    if not creds.refresh_token:
        raise SystemExit(
            "[gmail_oauth] KHONG co refresh_token.\n"
            "  -> Thuong do da cap quyen truoc. Xoa dong GMAIL_* trong .env roi\n"
            "     chay lai voi --login (them prompt=consent de xin refresh_token).")
    _env_set("GMAIL_REFRESH_TOKEN", creds.refresh_token)
    # KIỂU WEB (OAuth client "Web application") có client_id/client_secret
    # nằm trong block "web"; KIỂU DESKTOP nằm trong block "installed"
    # (lỗi 11/11: chỉ tìm "installed" -> Web app lưu client_id RỖNG ->
    # refresh token báo "Could not determine client ID").
    blk = conf.get("web") or conf.get("installed") or {}
    _env_set("GMAIL_CLIENT_ID", blk.get("client_id", ""))
    _env_set("GMAIL_CLIENT_SECRET", blk.get("client_secret", ""))
    _env_set("GMAIL_TOKEN_URI", blk.get("token_uri",
             "https://oauth2.googleapis.com/token"))
    _env_set("GMAIL_SCOPES", " ".join(SCOPES))
    print("[gmail_oauth] DA LUU refresh token vao .env (KHONG commit).")
    print("[gmail_oauth] Tiep theo: python -m scripts.gmail_oauth --token")
    return 0


def do_repair(client_path: str) -> int:
    """Bổ sung GMAIL_CLIENT_ID/GMAIL_CLIENT_SECRET vào .env (không mở browser).

    Dùng khi đã --login thành công (có GMAIL_REFRESH_TOKEN) nhưng .env thiếu
    client id/secret (lỗi Web app: client info nằm trong block "web" mà code
    cũ chỉ đọc block "installed")."""
    rt = _env_get("GMAIL_REFRESH_TOKEN")
    if not rt:
        raise SystemExit("[gmail_oauth] --repair: .env chua co GMAIL_REFRESH_TOKEN "
                         "-> chay --login truoc.")
    cpath = _find_client_secret(client_path)
    conf = json.loads(cpath.read_text(encoding="utf-8"))
    blk = conf.get("web") or conf.get("installed") or {}
    cid, csec = blk.get("client_id", ""), blk.get("client_secret", "")
    if not (cid and csec):
        raise SystemExit(f"[gmail_oauth] --repair: {cpath.name} khong co "
                         "client_id/client_secret.")
    _env_set("GMAIL_CLIENT_ID", cid)
    _env_set("GMAIL_CLIENT_SECRET", csec)
    _env_set("GMAIL_TOKEN_URI", blk.get("token_uri",
                                        "https://oauth2.googleapis.com/token"))
    _env_set("GMAIL_SCOPES", " ".join(SCOPES))
    print("[gmail_oauth] DA BO SUNG GMAIL_CLIENT_ID/SECRET vao .env.")
    print("[gmail_oauth] Tiep theo: python -m scripts.gmail_oauth --status")
    return 0


def _creds_from_env():
    _IF, _Request, Credentials = _require_pkgs()
    rt = _env_get("GMAIL_REFRESH_TOKEN")
    if not rt:
        raise SystemExit(
            "[gmail_oauth] Chua co GMAIL_REFRESH_TOKEN trong .env -> "
            "chay: python -m scripts.gmail_oauth --login")
    cid = _env_get("GMAIL_CLIENT_ID")
    cs = _env_get("GMAIL_CLIENT_SECRET")
    scopes = (_env_get("GMAIL_SCOPES") or " ".join(SCOPES)).split()
    c = Credentials(token=None, refresh_token=rt, token_uri=_env_get(
        "GMAIL_TOKEN_URI") or "https://oauth2.googleapis.com/token",
        client_id=cid, client_secret=cs, scopes=scopes)
    if not c.valid:
        c.refresh(_Request())
    return c


def _try_client_secret():
    try:
        return _find_client_secret().name
    except SystemExit:
        return "KHONG tim thay (can client_secret*.json o thu muc goc)"


def do_status() -> int:
    print("[gmail_oauth] trang thai:")
    print("  client_secret          :", _try_client_secret())
    for k in ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN",
              "GMAIL_SCOPES"):
        v = _env_get(k)
        print(f"  {k:22}: {'co' if v else 'KHONG'}"
              + (f" (len={len(v)})" if v else ""))
    try:
        c = _creds_from_env()
        print("  token hien tai          : HOP LE (co the lay email)")
    except SystemExit as e:
        print("  token hien tai          :", str(e).split("->")[-1].strip())
    return 0


def do_token() -> int:
    c = _creds_from_env()
    print(c.token)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Gmail OAuth (GCP)")
    ap.add_argument("--login", action="store_true",
                    help="mo trinh duyet, luu refresh token vao .env")
    ap.add_argument("--status", action="store_true", help="in trang thai")
    ap.add_argument("--repair", action="store_true",
                    help="bo sung GMAIL_CLIENT_ID/SECRET (khong mo browser) - "
                         "dung khi Web app: .env thieu client info")
    ap.add_argument("--token", action="store_true",
                    help="in access token (dung 1 lan)")
    ap.add_argument("--client-secret", default="", help="duong dan client_secret json")
    ap.add_argument("--port", type=int, default=-1,
                    help="port cho Web app (mac dinh 8085 voi kieu web; "
                         "duong dan console phai khai bao redirect khop port)")
    ap.add_argument("--redirect-uri", default="",
                    help="redirect URI TUONG MINH (Web app: mac dinh "
                         "http://localhost:8085/oauth2/callback) - phai khop "
                         "chinh xac dong da khai trong GCP Console")
    args = ap.parse_args(argv)
    if args.repair:
        return do_repair(args.client_secret)
    if args.login:
        return do_login(args.client_secret, args.port, args.redirect_uri)
    if args.token:
        return do_token()
    return do_status()


if __name__ == "__main__":
    sys.exit(main())
