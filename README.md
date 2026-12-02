# Điều phối yêu cầu hosting qua Gmail

Agent V2 xử lý email với Jev Multi-Intent, Jev Score và Qwen `qwen2.5:3b`. Web Ops hiển thị tác vụ, biên nhận và phiếu duyệt. Hosting localhost phục vụ website và dữ liệu để kiểm tra trước và sau khi thực thi.

## Luồng xử lý

Agent dùng bộ luật và Jev Multi-Intent để xác định mục tiêu theo từng yêu cầu. BM25 và tìm kiếm vector bằng cosine tạo ứng viên từ kho tri thức. RRF hợp nhất thứ hạng và Jev Score xếp hạng lại. Kết quả xếp hạng các SOP phù hợp có thể chọn hướng xử lý trước khi Compiler lập kế hoạch. Engine kiểm tra điều kiện, thực thi và lưu biên nhận. Qwen soạn thư theo kết quả thực thi.

## Chuẩn bị DB mẫu

Chạy trong PowerShell tại thư mục gốc của repo. Dùng DB demo riêng cho lần chạy mới.

```powershell
python -m pip install -r requirements.txt
$env:DATN_CLOCK_MODE = 'system'
$db = 'data/runtime/demo-github.db'
if (-not (Test-Path -LiteralPath $db)) {
    python -B -m scripts.reset_demo_db --db $db --wipe
    if ($LASTEXITCODE -ne 0) { throw 'Khong tao duoc DB mau.' }
}
```

Để nhận và gửi Gmail, sao chép `.env.example` thành `.env`, điền key Jev, thông tin Gmail OAuth và danh sách email test được phép nhận. Tệp OAuth và `.env` thuộc cấu hình cục bộ. Đăng nhập bằng `python -B -m scripts.gmail_oauth --login` khi cần lấy refresh token. Ollama cần chạy và có model `qwen2.5:3b`.

## Chạy ba terminal

Mở ba terminal ở thư mục gốc. Cả ba dùng `data/runtime/demo-github.db`.

**Terminal A · Hosting localhost**

```powershell
python -B -m src.business.local_hosting_sim --port 8090 --sync-db 'data/runtime/demo-github.db' --state 'data/runtime/demo-github-hosting.json'
```

**Terminal B · Web Ops**

```powershell
$env:DATN_ORCHESTRATION_V2 = '1'
$env:DATN_VPS_BACKEND = 'localweb'
$env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
python -B -m src.web.ops --db 'data/runtime/demo-github.db' --port 8001
```

**Terminal C · Agent Gmail**

```powershell
$env:PYTHONIOENCODING = 'utf-8'
$env:DATN_ORCHESTRATION_V2 = '1'
$env:DATN_VPS_BACKEND = 'localweb'
$env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
$env:DATN_EMBEDDING_PROVIDER = 'hash'
$env:DATN_LLM_BASE_URL = 'http://127.0.0.1:11434'
python -B -m src.runtime.agent --db 'data/runtime/demo-github.db' --mode gmail --check-models
if ($LASTEXITCODE -ne 0) { throw 'Kiem tra model chua dat.' }
python -B -m src.runtime.agent --db 'data/runtime/demo-github.db' --mode gmail --poll 10 --no-seed
```

Mở [Web Ops](http://127.0.0.1:8001/) và [website mẫu](http://127.0.0.1:8090/instances/INST-H1/). Để thử email từ địa chỉ của mình, thêm địa chỉ đó vào danh sách nhận thử và đăng ký tài khoản demo bằng tùy chọn `--register` của agent.

Các lệnh trong thư mục BAO_CAO được dùng với dữ liệu buổi báo cáo tại máy. Thiết lập ba terminal ở trên sử dụng cơ sở dữ liệu demo tạo từ mã nguồn của kho.

## Kiểm thử offline

```powershell
$env:DATN_ORCHESTRATION_V2 = '1'
$env:DATN_VPS_BACKEND = 'off'
$env:DATN_JEV_ENABLED = '0'
$env:DATN_JEV_MULTI_ENABLED = '0'
$env:DATN_EMBEDDING_PROVIDER = 'hash'
python -X utf8 -B -m pytest -q
```

Các bài kiểm thử mặc định dùng dữ liệu mẫu. Nhóm test có nhãn `live` dành cho các lượt đánh giá model thật.
