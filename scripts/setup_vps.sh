#!/usr/bin/env bash
# (17/11) Chuan bi VPS cho demo "dich vu hosting that".
# Chay tren VPS (Ubuntu/Debian), root hoac sudo:
#   sudo bash setup_vps.sh shop-minh.vn 8081
# Tu lieu: ten website + cong HTTP. Tai:
#   - /datn-sites/<ten>/index.html  (trang web that, co endpoint /health)
#   - systemd service datn-<ten>.service (co the restart/kill that)
# Agent (ben may tinh) goi: ssh "systemctl restart datn-<ten>.service"
# va HTTP GET http://<IP_VPS>:<cong>/  (HTTP 200 = web song).
set -e
NAME="${1:?dung: setup_vps.sh <ten-website> <cong>}"
PORT="${2:-8081}"
DIR="/datn-sites/${NAME}"
UNIT="/etc/systemd/system/datn-${NAME}.service"

mkdir -p "$DIR"
cat > "$DIR/index.html" <<HTML
<!doctype html><html lang="vi"><head><meta charset="utf-8">
<title>${NAME}</title></head>
<body style="font-family:sans-serif;max-width:640px;margin:60px auto">
<h1>Web ${NAME} - dang hoat dong</h1>
<p>Website nay duoc he thong DHTN quan ly: restart/khich hoat
qua agent (SSH that) va kiem tra HTTP that (endpoint /health).</p>
<p id="boot">boot: --</p>
<script>fetch('/health').then(r=>r.json()).then(d=>{
 document.getElementById('boot').textContent='boot: '+d.booted_at+' (uptime check OK)';});</script>
</body></html>
HTML
cat > "$DIR/app.py" <<'PY'
import http.server, json, time
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            body = json.dumps({"ok": True, "site": "${NAME}",
                              "booted_at": time.strftime("%Y-%m-%d %H:%M:%S")}).encode()
            self.send_response(200); self.send_header("Content-Type","application/json")
        else:
            body = open("/datn-sites/${NAME}/index.html","rb").read()
            self.send_response(200); self.send_header("Content-Type","text/html")
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): pass
http.server.HTTPServer(("0.0.0.0", ${PORT}), H).serve_forever()
PY

cat > "$UNIT" <<UNIT
[Unit]
Description=DATN demo site ${NAME}
After=network.target

[Service]
ExecStart=/usr/bin/python3 ${DIR}/app.py
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now "datn-${NAME}"
sleep 1
curl -s "http://127.0.0.1:${PORT}/health" && echo && echo "OK: datn-${NAME}.service chay, port ${PORT}"
