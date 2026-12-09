# WORKFLOW: DESKTOP = GIÁM ĐỐC, CLAUDE CODE = KỸ SƯ (11/11/2026)

## Phân vai
- **Claude Desktop** (phiên hiện tại): giám đốc — phân tích, lập kế hoạch,
  review diff độc lập, báo cáo. KHÔNG tự viết code sửa file.
- **Claude Code** (MCP tool "claude-code"): kỹ sư — thực thi trong repo
  C:\Users\tdkha\OneDrive\Desktop\DOANTOTNGHIEP. Tự động đọc CLAUDE.md gốc repo.
- **tdkha**: người DUYỆT giữa các task.

## Cài đặt (một lần)
1. Chốt headless (PowerShell, từ gốc repo):
   cd C:\Users\tdkha\OneDrive\Desktop\DOANTOTNGHIEP
   claude -p "Nói ngắn gọn repo này làm gì, 3 dòng." --output-format json
   -> JSON có "result" là OK. Nếu dính login: chạy "claude" trong terminal,
      login lại, rồi thử -p tiếp.
2. Tìm đường dẫn claude thật (đừng đoán):
   Get-Command claude | Select-Object -ExpandProperty Source
3. Sửa %APPDATA%\Claude\claude_desktop_config.json:
   {
     "mcpServers": {
       "claude-code": {
         "command": "<đường dẫn claude.cmd từ bước 2>",
         "args": ["mcp", "serve", "--stdio"]
       }
     }
   }
   LƯU Ý:
   - Dùng đường dẫn TUYỆT ĐỐI (PATH của Desktop khác PATH terminal).
   - args nền: "mcp", "serve", "--stdio" (cú pháp chính thức).
     Cờ --permission-mode / --allowedTools phụ thuộc version Claude Code:
     chạy "claude mcp serve --help" xem version của bạn hỗ trợ gì rồi thêm.
   - Nếu Desktop báo lỗi khởi động claude-code (npm shim .cmd thiếu node):
     dùng command "node" + args
     ["C:\\Users\\tdkha\\AppData\\Roaming\\npm\\node_modules\\@anthropic-ai\\claude-code\\cli.js",
      "mcp", "serve", "--stdio"] (điều chỉnh theo thư mục thật của bạn).
4. Restart Claude Desktop hoàn toàn (đóng hẳn, mở lại).
5. Xác nhận tool vào: hỏi Desktop "List các MCP server đang chạy, có
   claude-code không?" — khi nào liệt kê được là thành.

## Prompt giám đốc (DÁN vào Desktop khi bắt đầu chuỗi task)
Vai trò: Anh là giám đốc kỹ thuật. Tôi là người DUYỆT. Claude Code
(tool "claude-code") là kỹ sư thực thi trong repo
C:\Users\tdkha\OneDrive\Desktop\DOANTOTNGHIEP (đồ án tốt nghiệp —
mọi số liệu đều được trích dẫn vào luận văn). Quy trình bắt buộc:

1. PHÂN TÍCH — chỉ đọc: đọc PROJECT_STATE.md + spec task, tóm tắt hiện
   trạng + rủi ro. Chưa gọi Code.
2. KẾ HOẠCH — viết task list; mỗi task có: mục tiêu, file dự kiến, tiêu
   chí nghiệm thu (chạy lệnh gì, expected gì). Cho tôi xem trước.
3. Tôi duyệt task list.
4. MỖI TASK — gọi claude-code CHỈ để thực thi đúng task đó, kèm yêu cầu:
   - chạy "python -m pytest tests/ -q" sau khi sửa (expect 211 passed
     hoặc con số mới nếu task thêm test)
   - nếu đụng retrieval/intent: chạy "python -m scripts.eval_p6 --no-jev
     --n-bootstrap 1000" để chứng minh không regression
   - KHÔNG chạy Jev live (eval_p6 không --no-jev, self_consistency,
     diag_jev) trừ khi tôi cho phép — tốn token thật
   - 1 task = 1 commit, message "P<task>: ..."
   Code xong: tôi nhận DIFF + kết quả test.
   - Anh REVIEW ĐỘC LẬP diff (tự đọc, không tin Code tự báo).
     Không đạt tiêu chí -> yêu cầu sửa lại (TỐI ĐA 3 vòng).
   - Đạt -> BÁO CÁO: thay đổi gì, test nào chạy, rủi ro còn lại.
   - DỪNG và HỎI TÔI "duyệt task tiếp theo chưa?". Không tự chạy task kế.
5. HẾT CHUỖI — tổng kết: task nào xong, còn gì chưa làm, việc cần tôi làm.

Nguyên tắc: Code không tự chứng nhận code của nó; anh review độc lập.
Test fail 3 lần -> dừng, báo tôi, không vòng lặp vô tận. Số nào "đúng"
phải có lệnh chạy lại được.

## Tiêu chí nghiệm thu MẶC ĐỊNH cho task ở repo này
| Đụng gì | Bắt buộc chạy | Expected |
|---|---|---|
| bất kỳ code src/tests | python -m pytest tests/ -q | 211 passed, 4 deselected |
| retrieval/kb/intent | python -m scripts.eval_p6 --no-jev --n-bootstrap 1000 | không regression (số trước/sau đối chiếu) |
| Jev adapter/rubric | python -m scripts.diag_jev | ok=True, không 422 |
| dataset/stats | python -m scripts.gen_dataset_2000 (nếu đổi sinh) | stats.json tái lập, seed cố định |

## Rà soát nhanh (checklist)
1. claude -p trả JSON không dính login
2. Desktop liệt kê được tool claude-code
3. 1 task nhỏ (vd: thêm 1 test + sửa 1 docstring) -> Code tự sửa, thấy diff
4. Approval gate: Desktop THỰC SỰ DỪNG giữa 2 task và hỏi

Dấu hiệu gate hỏng: Desktop chạy xâu nhiều task mới báo. Khi đó tăng độ
cứng: "Chỉ chạy ĐÚNG 1 task mỗi lần gọi tool, rồi dừng ngay."

## SỐ THẬT ĐÃ KIỂM CHỨNG trên máy user (11/11) — dùng bản này, không đoán
- Claude Code CLI: **2.1.322** (đã cài, npm). Headless `-p` CHẠY (trả JSON) —
  chỉ cần login 1 lần (`claude` -> /login) thì `claude -p` dùng được.
- `Get-Command claude` -> `C:\Users\tdkha\AppData\Roaming\npm\claude.ps1`
  (PowerShell script — KHÔNG dùng làm `command` của MCP: client spawn
  bằng child_process không chạy .ps1).
- `claude mcp serve --help` (v2.1.322) CHỈ có: `-d/--debug`, `-h/--help`,
  `--verbose`.
  => KHÔNG có cờ `--stdio` (stdio là mặc định ở version này) và KHÔNG có
  `--permission-mode` / `--allowedTools`.
  => args đúng: ["mcp", "serve"]  (+ "-d" nếu cần debug).
  => KHÔNG dùng "mcp","serve","--stdio" cho version này (docs cũ).
- Quyền (permission) cấu hình ở %USERPROFILE%\.claude\settings.json,
  KHÔNG qua cờ của `mcp serve`.
- Node v26.13.0 + npm 11.20.0 (đã có, đủ điều kiện).
