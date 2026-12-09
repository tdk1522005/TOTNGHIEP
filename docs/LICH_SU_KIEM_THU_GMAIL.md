# Lịch sử kiểm thử điều phối Gmail trước bản báo cáo cuối

> Tài liệu lưu dấu vết các lượt diễn tập cũ, cấu hình lúc chạy và email mẫu. Để chạy hoặc mô tả bản hiện hành, đọc [Hướng dẫn kiểm thử Gmail hiện hành](TEST_CAC_CA_CON_LAI.md). Từ lượt Gmail 30/11/2026, thư Reply bổ sung tên miền hợp lệ đã tiếp tục đúng ca đang chờ. Bản báo cáo cũng đã dùng hậu kiểm restart qua HTTP sớm.

## Kết quả diễn tập đã chốt · 29/11/2026

Đã đối chiếu mã ca, tác vụ, biên nhận, thư đi và kết quả kiểm tra model trong `data/runtime/demo_baocao_20261129_r1.db`. Có **12 kịch bản đạt về điều phối qua Gmail** trong **20 lượt lưu**, gồm các lượt chạy lại và lượt gửi nhầm tài khoản. Ca chờ thông tin hoặc bị từ chối được đánh giá theo kết quả nghiệp vụ mong đợi.

### Bảy ca cơ bản

| Kịch bản | Mã ca | Bằng chứng chính |
| --- | --- | --- |
| Kiểm tra website đang hoạt động | `case_bfdc374abd95` | Một lần kiểm tra HTTP 200, một thư kết quả. |
| Khởi động lại website đang lỗi | `case_607fce27db9c` | HTTP 503, gửi lệnh khởi động lại, chờ SLA, hậu kiểm HTTP 200 và `SUCCESS`. |
| Khôi phục được duyệt | `case_7dec92486565` | Khôi phục V3 → V2 sau duyệt, có bản sao an toàn V3 và hậu kiểm mã băm đạt. |
| Khôi phục bị từ chối | `case_9744f9258761` | Phiếu chọn đúng V3 từ lịch sử. Sau từ chối, website tiếp tục phục vụ V2 và không có biên nhận ghi đè mới. |
| Yêu cầu ngoài phạm vi | `case_805b65909fd0` | Tạo phiếu VAT `OUT_OF_SCOPE` để nhân viên tiếp nhận, gửi một thư. |
| Thiếu tên miền rồi bổ sung | `case_ca18dd924cef`, `case_a25700467998` | Ở lượt 29/11, thư bổ sung tạo ca riêng, chọn đúng website và kiểm tra HTTP 200. Hành vi nối Reply đã đổi ở bản cuối. |
| Sai chủ tên miền | `case_de84ccbcfef4` | Một thư nêu rõ tên miền không thuộc tài khoản, tác vụ chờ khách và không thực thi restart. |

### Năm ca nhiều ý định

| Kịch bản | Mã ca | Bằng chứng chính |
| --- | --- | --- |
| Hỗ trợ website + hỏi giá Pro | `case_288fba3bb14a` | Jev bổ sung mục tiêu tra giá. Một thư báo website hoạt động và giá 450.000 đồng/tháng. |
| Hóa đơn VAT + hỏi giá Pro | `case_fce992b56086` | Báo giá hoàn tất và phiếu hóa đơn mở. Một thư có cả hai nội dung. |
| Sai chủ tên miền + hỏi giá Pro | `case_7bf409b852b1` | Nhánh website chờ thông tin trong khi nhánh báo giá hoàn tất. |
| Khôi phục V3 + giá toàn bộ gói | `case_cabf7cfa18a5` | Báo giá bốn gói trước duyệt. Sau duyệt, cùng mã ca khôi phục V2 → V3 và hậu kiểm mã băm đạt. |
| Khởi động lại + hỏi giá Pro + hóa đơn VAT | `case_67028d0394b4` | Đúng một lệnh restart và hậu kiểm 503 → 200. Báo giá hoàn tất, phiếu VAT mở. Ca gửi nhầm `case_ad1d5daa828f` là bằng chứng bổ sung về chặn sai chủ. |

### Kiểm chứng bổ sung và các mục tạm hoãn

- Câu phản hồi mới nêu rõ yêu cầu về hóa đơn VAT đã được thử trên bản sao DB với Jev và Qwen thật. Còn lượt xác nhận câu mới qua Gmail sau khi nạp bản sửa.
- Ca khách yêu cầu chỉ chẩn đoán và cấm khởi động lại còn trong danh sách kiểm chứng Gmail. Ca cooldown và nâng Basic → Pro đang tạm hoãn.
- Đối chiếu V1/V2, phát lại cùng ID thư và sai mã băm phiếu duyệt đã có kiểm thử tự động riêng.

### Ca để làm sau · Khôi phục và cấp hosting mới

Một email yêu cầu khôi phục `shop-minh.vn` về trạng thái trước lần khôi phục gần nhất và mua thêm Hosting Basic cho website mới. Trên bản sao DB, agent tạo hai mục tiêu trong cùng ca. Xác nhận thanh toán mô phỏng cấp một hosting mới trong khi `shop-minh.vn` vẫn ở V3 và phiếu còn chờ. Sau khi duyệt phiếu, website cũ về V2 và hậu kiểm mã băm `SUCCESS`. Lượt Gmail và Web Ops của ca kết hợp được lưu để thực hiện sau.

## Chạy trọn bộ trong một buổi báo cáo

Chuẩn bị một bản sao DB riêng cho mỗi buổi tập hoặc buổi báo cáo. Dùng cùng bản sao cho hosting localhost, Web Ops và agent Gmail trong suốt buổi. Đối chiếu email khách, hợp đồng, bản sao lưu và trạng thái website trước khi bắt đầu. Chuẩn bị sẵn một website hoạt động cho ca kiểm tra và một website lỗi, đủ điều kiện restart cho ca khởi động lại. Các ca có chủ đích dùng lịch sử, như từ chối bản khôi phục tiếp theo hoặc kiểm tra cooldown, cần chạy theo thứ tự và dùng chung lịch sử.

1. Chốt bản code và skill đã chạy thử từ đầu đến cuối. Khởi động hosting, Web Ops và agent một lần trước ca đầu tiên. Giữ agent chạy để nhận thư mới, xử lý task đến hạn và gửi thư kết quả.
2. Dùng `--check-models` để kiểm tra key, SDK và Ollama. Một lượt Gmail diễn tập mới xác nhận Jev Multi-Intent, Jev Score và Qwen được dùng thật qua `[model-check]`. Chạy thử toàn bộ các ca đã chốt trước ngày báo cáo. Ca nâng Basic → Pro qua Gmail vẫn tạm hoãn.
3. Gửi từng thư mới và ghi mã ca. Dùng Web Ops kiểm tra tác vụ, biên nhận và trạng thái trước khi chuyển ca. Dữ liệu các ca tích lũy trong cùng DB. Riêng restart chờ SLA mặc định 5 phút. Nếu thời lượng báo cáo ngắn, có thể diễn tập trước với `$env:DATN_RESTART_SLA_MINUTES = '1'` ở terminal agent và dùng đúng cấu hình đó trong buổi demo.
4. Nếu một ca rơi về mẫu dự phòng, giữ mã ca và xem phần model nào lỗi. Agent tiếp tục poll. Chạy lại agent sau khi sửa code, skill hoặc cấu hình cần nạp mới, hoặc khi tiến trình đã dừng. Với ca restart đang trong cooldown, dùng một website demo đủ điều kiện nếu cần chạy lại ngay. Giữ lần trước trong lịch sử và ghi rõ kết quả nghiệp vụ cùng kết quả của model.

### Diễn tập vòng 1 · C1 Kiểm tra website

Dùng `data/runtime/demo_baocao_20261129_r1.db` trong suốt buổi. DB bắt đầu với 0 ca, 7 khách hàng, 8 hosting, 2 bản sao lưu. `shop-minh.vn` (`INST-H1`) active, nội dung V3, bản sao seed V2. `shop-minh-vps.vn` (`INST-H7`) đã đặt down sẵn cho C2. DB các lượt trước được giữ lại.

Dừng ba terminal của lượt test cũ trong `TOTNGHIEP` bằng `Ctrl+C` nếu còn chạy. Khởi động theo thứ tự A, B, C và giữ mở các terminal trong suốt vòng diễn tập.

**Terminal A · Hosting localhost**

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
python -B -m src.business.local_hosting_sim --port 8090 --sync-db 'data/runtime/demo_baocao_20261129_r1.db' --state 'data/runtime/demo_baocao_20261129_r1-hosting.json'
```

**Terminal B · Web Ops**

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
$env:DATN_VPS_BACKEND = 'localweb'
$env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
$env:DATN_ORCHESTRATION_V2 = '1'
python -B -m src.web.ops --db 'data/runtime/demo_baocao_20261129_r1.db' --port 8001
```

**Terminal C · Agent Gmail**

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP'
    $db = 'data/runtime/demo_baocao_20261129_r1.db'
    $health = Invoke-RestMethod -TimeoutSec 5 'http://127.0.0.1:8001/api/health'
    if ($health.db -ne (Resolve-Path -LiteralPath $db).Path) { throw 'Web Ops dang tro sai DB.' }
    $site = Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 'http://127.0.0.1:8090/instances/INST-H1/'
    if ($site.StatusCode -ne 200) { throw 'INST-H1 phai tra HTTP 200.' }
    $env:PYTHONIOENCODING = 'utf-8'
    $env:DATN_VPS_BACKEND = 'localweb'
    $env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
    $env:DATN_ORCHESTRATION_V2 = '1'
    $env:DATN_EMBEDDING_PROVIDER = 'hash'
    $env:DATN_LLM_BASE_URL = 'http://127.0.0.1:11434'
    $env:DATN_RESTART_SLA_MINUTES = '5'
    python -B -m src.runtime.agent --db $db --mode gmail --poll 10 --no-seed
}
```

Sau khi sửa định tuyến C1, giữ terminal A và B. Dừng riêng agent cũ ở terminal C bằng `Ctrl+C` rồi chạy lại khối lệnh C ở trên để nạp bản sửa. Khi terminal C hiện `Jev Multi-Intent=on | Jev Score=on | Qwen=qwen2.5:3b` và bắt đầu poll, gửi một thư mới từ `2311554980@nttu.edu.vn` tới `datn.test01@gmail.com`, tiêu đề `BAOCAO-R1-C1-FIX`.

> Chào anh chị, nhờ anh chị kiểm tra giúp tôi xem website shop-minh.vn hiện có hoạt động bình thường không. Cảm ơn anh chị.

Đây là nguyên văn thư của ca lỗi `case_78d2264ff453`. PASS khi ca mới `completed`, có đúng một tác vụ `hosting.site.check` với biên nhận HTTP 200, một thư kết quả ghi đúng tên miền và trạng thái, và `[model-check]` báo `result: PASS`. Luồng này chỉ đọc trạng thái nên kế hoạch chỉ gồm bước kiểm tra website. Báo khi nhận thư để đối chiếu DB, Web Ops và Gmail trước khi hướng dẫn C2.

### Diễn tập vòng 1 · C2 Khởi động lại website đang lỗi

C1 đã PASS. Tiếp tục dùng `data/runtime/demo_baocao_20261129_r1.db` và giữ nguyên ba terminal A/B/C. Đã xác nhận `shop-minh-vps.vn` (`INST-H7`) trả HTTP 503, thuộc KH-001, còn hợp đồng và đủ điều kiện restart.

1. Gửi một thư mới từ `2311554980@nttu.edu.vn` đến `datn.test01@gmail.com`, tiêu đề `BAOCAO-R1-C2`.

   > Chào anh chị, website shop-minh-vps.vn của tôi đang không truy cập được. Nhờ anh chị hỗ trợ khởi động lại website giúp tôi. Cảm ơn anh chị.

2. Thư đầu cần báo đã gửi lệnh khởi động lại và sẽ kiểm tra lại. Đợi agent hậu kiểm sau SLA 5 phút tính từ lúc gửi lệnh restart.
3. PASS khi [Web Ops](http://127.0.0.1:8001/) có kiểm tra đầu HTTP 503, biên nhận gửi lệnh restart đúng `INST-H7`, hậu kiểm HTTP 200/`SUCCESS`, ca `completed`. Gmail có thêm đúng một thư kết quả xác nhận website truy cập được sau restart. Các dòng `[model-check]` cần có cả `reply: PASS` và `result: PASS`. Báo khi nhận thư kết quả để đối chiếu trước khi chuyển ca.

### Diễn tập vòng 1 · Khôi phục có phê duyệt

Giữ nguyên ba terminal và DB `data/runtime/demo_baocao_20261129_r1.db`. C1 và C2 đã PASS. Ca nâng Basic → Pro qua Gmail đang tạm hoãn.

1. Mở [dữ liệu đang phục vụ](http://127.0.0.1:8090/instances/INST-H1/data.json) để thấy `V3`, danh mục “Giày thể thao”, “Giày chạy bộ”.
2. Gửi một thư mới từ `2311554980@nttu.edu.vn` tới `datn.test01@gmail.com`, tiêu đề `BAOCAO-R1-RESTORE-01`.

   > Chào anh chị, sau khi tôi cập nhật danh mục, một số sản phẩm trên shop-minh.vn không còn hiển thị. Nhờ anh chị khôi phục dữ liệu website từ bản sao lưu giúp tôi. Cảm ơn anh chị.

   Có thể gửi như trên mà không nêu ngày vì `shop-minh.vn` chỉ có một bản sao thông thường đủ điều kiện. Đã thử trên bản sao DB và xác nhận phiếu vẫn chọn `bkp-seed-h1` V2. Khi có nhiều bản phù hợp và thư chưa chỉ rõ bản nào, agent hỏi lại mã hoặc ngày của bản sao.

3. Khi nhận thư chờ phê duyệt, mở đúng mã ca trong [Web Ops](http://127.0.0.1:8001/) và xem mục **Cần duyệt (case này)**. Đối chiếu website `shop-minh.vn`, backup `bkp-seed-h1`, phiên bản `V2`. Tải lại trang dữ liệu để xác nhận nó vẫn là `V3`. Chỉ bấm **DUYỆT** khi cả hai khớp. Nếu phiếu chọn phiên bản khác hoặc trang đã đổi, dừng tại đó để đối chiếu bằng chứng.
4. Khi nhận thư kết quả, tải lại dữ liệu website. Kỳ vọng `V2`, danh mục “Giày da cổ điển”, “Giày vải”. Web Ops cần có receipt khôi phục và bản an toàn V3, hậu kiểm HTTP 200/`SUCCESS` với hash nội dung khớp bản đã duyệt, ca `completed`. Terminal cần ghi `reply: PASS` và `result: PASS`. Báo mã ca để kiểm tra trước khi chuyển ca.

### Diễn tập vòng 1 · Từ chối khôi phục

Giữ nguyên ba terminal và DB `data/runtime/demo_baocao_20261129_r1.db`. Ca trước `case_7dec92486565` đã đưa `shop-minh.vn` về V2 và lưu bản an toàn `safety_apr_3986e0a6d9c7` chứa V3. Ca này dùng lịch sử đó để tìm bản V3.

1. Gửi một thư mới từ `2311554980@nttu.edu.vn` tới `datn.test01@gmail.com`, tiêu đề `BAOCAO-R1-RESTORE-REJECT`.

   > Chào anh chị, sau lần hỗ trợ vừa rồi, tôi thấy một số sản phẩm trên shop-minh.vn không còn hiển thị. Nhờ anh chị đưa website về trạng thái ngay trước lần khôi phục vừa rồi. Cảm ơn anh chị.

2. Khi nhận thư chờ duyệt, mở đúng ca mới trong [Web Ops](http://127.0.0.1:8001/). Phiếu phải chọn `safety_apr_3986e0a6d9c7` · **V3**, còn [dữ liệu website](http://127.0.0.1:8090/instances/INST-H1/data.json) vẫn **V2**. Khi đúng cả hai, bấm **TỪ CHỐI**.
3. Chờ thư báo yêu cầu bị từ chối và kiểm tra website vẫn là V2. Phiếu phải là `rejected`, tác vụ khôi phục bị từ chối, ca đóng ở `partial` vì các bước kiểm tra và chọn bản sao đã hoàn thành. PASS khi không có lần ghi đè mới, hash V2 và mốc `restored_at` của ca trước giữ nguyên, đúng hai thư và cả hai model-check PASS.

### Diễn tập vòng 1 · Yêu cầu ngoài phạm vi

Giữ terminal A và DB `data/runtime/demo_baocao_20261129_r1.db`. Để kiểm tra bản sửa, dừng rồi chạy lại riêng Web Ops và agent ở terminal B và C theo các khối lệnh ở C1. Dùng khách hàng `KH-005` đã đăng ký và có trong danh sách gửi thử.

1. Gửi một thư mới từ `duyk1522005@gmail.com` tới `datn.test01@gmail.com`, tiêu đề `BAOCAO-R1-NGOAI-PHAM-VI-02`.

   > Chào anh chị, vui lòng gửi giúp tôi hóa đơn VAT đã phát hành cho công ty tôi. Cảm ơn anh chị.

2. Kỳ vọng một thư báo đã ghi nhận yêu cầu để bộ phận phù hợp tiếp nhận, với 0 câu hỏi mua gói. DB cần có escalation `OUT_OF_SCOPE`, goal và ca `rejected`, 0 tác vụ hosting và `reply: PASS`. Trên [Web Ops](http://127.0.0.1:8001/), ca nằm trong nhóm **Đã kết thúc**, nhãn **Ngoài phạm vi**.
3. Báo khi nhận thư để đối chiếu DB, Gmail và Web Ops. Ca `case_87f7353e2a28` của lượt trước được giữ làm bằng chứng. Phiên bản mới cũng hiển thị đúng nhãn và trạng thái cho ca lịch sử.

### Diễn tập vòng 1 · Thiếu tên miền rồi bổ sung

Giữ terminal A, B và DB `data/runtime/demo_baocao_20261129_r1.db`. Để nạp bản sửa skill hỏi thông tin, dừng và chạy lại riêng terminal C theo khối lệnh ở C1. KH-001 có hai website, vì vậy agent cần hỏi khách trước khi kiểm tra.

1. Gửi thư mới từ `2311554980@nttu.edu.vn` tới `datn.test01@gmail.com`, tiêu đề `BAOCAO-R1-THIEU-TEN-MIEN-02`.

   > Chào anh chị, website của tôi thỉnh thoảng không vào được. Nhờ anh chị hỗ trợ kiểm tra giúp tôi. Cảm ơn anh chị.

2. Kỳ vọng một thư hỏi tên miền, ca `waiting` với `customer_info`, chưa có biên nhận kiểm tra hay restart, và `reply: PASS`. Giữ `case_4a8d0b8ca165` làm bằng chứng thư cũ dùng mẫu dự phòng. Báo khi nhận thư mới để kiểm tra trước khi bổ sung tên miền.
3. Khi thư hỏi đúng tên miền và model PASS, phản hồi bằng nội dung sau.

   > Chào anh chị, website tôi muốn nhờ hỗ trợ kiểm tra là shop-minh.vn. Nhờ anh chị xem hiện website có truy cập được không. Cảm ơn anh chị.

4. Ở lượt diễn tập 29/11, bản khi đó tạo mã ca riêng cho thư bổ sung và để ca đầu chờ. Ca thứ hai kiểm tra `INST-H1` qua HTTP 200 và gửi thư kết quả. [Bản hiện hành dùng lại hồ sơ đang chờ](TEST_CAC_CA_CON_LAI.md#ca-06-trả-lời-thư-hỏi-tên-miền).

### Diễn tập vòng 1 · Sai chủ tên miền

Giữ terminal A, B và DB `data/runtime/demo_baocao_20261129_r1.db`. Dừng riêng agent bằng `Ctrl+C` rồi chạy lại khối **Terminal C · Agent Gmail** ở mục C1 để nạp bản sửa. Thư gửi từ email của KH-001, còn `shop-chau.vn` (`INST-H2`) thuộc KH-002. Trước ca, H2 `active`, `last_restart_at` trống.

1. Gửi một thư mới từ `2311554980@nttu.edu.vn` tới `datn.test01@gmail.com`, tiêu đề `BAOCAO-R1-SAI-CHU-02`.

   > Chào anh chị, website shop-chau.vn của tôi không truy cập được. Nhờ anh chị khởi động lại giúp tôi. Cảm ơn anh chị.

2. Kỳ vọng một thư ghi “Tên miền shop-chau.vn không thuộc tài khoản của Quý khách. Vui lòng gửi tên miền đã đăng ký với tài khoản này.” Web Ops chờ `customer_info`, 0 biên nhận kiểm tra/restart và terminal có `reply: PASS`. H2 phải giữ nguyên. Thư không được cung cấp tình trạng, gói hay dung lượng của website chủ khác. Báo khi nhận thư để kiểm tra.

## Test lại từ đầu · C1 Kiểm tra website đang hoạt động

> Lệnh dưới đây tái hiện lượt test cũ. DB `demo_retest_20261129` và các file kèm theo đã chuyển vào `.archive/cleanup-20261129/data/runtime/`. Để chạy buổi diễn tập hiện hành, dùng mục [Chạy trọn bộ trong một buổi báo cáo](#chạy-trọn-bộ-trong-một-buổi-báo-cáo).

Lượt chạy lại dùng `data/runtime/demo_retest_20261129.db`, bản sạch từ baseline với 7 khách hàng, 8 hosting và email KH-001 mới nhất. `shop-minh.vn` là `INST-H1`, đang `active`, chưa khởi động lại hoặc khôi phục. Nội dung ban đầu là V3 và bản `bkp-seed-h1` là V2. Dùng tiếp DB này sau khi từng ca đạt.

Dừng agent, hosting và Web Ops của lượt test cũ trong `TOTNGHIEP` bằng `Ctrl+C`. Sau đó dùng ba terminal PowerShell cho các khối dưới đây.

**Terminal A · Hosting localhost**

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
python -B -m src.business.local_hosting_sim --port 8090 --sync-db 'data/runtime/demo_retest_20261129.db' --state 'data/runtime/demo_retest_20261129-hosting.json'
```

**Terminal B · Web Ops**

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
$env:DATN_VPS_BACKEND = 'localweb'
$env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
$env:DATN_ORCHESTRATION_V2 = '1'
python -B -m src.web.ops --db 'data/runtime/demo_retest_20261129.db' --port 8001
```

**Terminal C · Kiểm tra trước khi chạy agent Gmail**

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
    $db = 'data/runtime/demo_retest_20261129.db'
    $health = Invoke-RestMethod 'http://127.0.0.1:8001/api/health'
    if ($health.db -ne (Resolve-Path -LiteralPath $db).Path) { throw 'Web Ops dang tro sai DB.' }
    $site = Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8090/instances/INST-H1/'
    if ($site.StatusCode -ne 200) { throw 'INST-H1 phai tra HTTP 200.' }
    $content = Invoke-RestMethod 'http://127.0.0.1:8090/instances/INST-H1/data.json'
    if ($content.version -ne 'V3') { throw 'Du lieu ban dau cua INST-H1 phai la V3.' }
    $env:PYTHONIOENCODING = 'utf-8'
    $env:DATN_VPS_BACKEND = 'localweb'
    $env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
    $env:DATN_ORCHESTRATION_V2 = '1'
    $env:DATN_EMBEDDING_PROVIDER = 'hash'
    $env:DATN_LLM_BASE_URL = 'http://127.0.0.1:11434'
    python -B -m src.runtime.agent --db $db --mode gmail --poll 10 --no-seed
}
```

Khi terminal C hiện `[models] Jev Multi-Intent=on | Jev Score=on | Qwen=qwen2.5:3b` và agent đã bắt đầu poll, gửi một thư mới từ `2311554980@nttu.edu.vn` tới `datn.test01@gmail.com`. Tiêu đề lượt kiểm tra sau sửa là `DATN-RETEST-C1-02`. Nội dung “Chào anh chị, nhờ anh chị hỗ trợ kiểm tra xem website shop-minh.vn hiện có hoạt động bình thường không. Cảm ơn anh chị.”

Xem mã `case_...` ở terminal C, rồi đối chiếu ở [Web Ops](http://127.0.0.1:8001/). PASS khi có một mục tiêu hỗ trợ đúng website, `hosting.site.check` có `ALREADY_ACTIVE` và HTTP 200, tác vụ restart `skipped`, hậu kiểm `SUCCESS`, ca `completed`. Gmail nhận đúng một email kết quả, báo website đang hoạt động và chưa cần restart. Terminal phải có `[model-check] ... result: PASS` với kiểm tra cả Jev Multi-Intent, Jev Score và Qwen. Gửi lại mã ca, dòng model-check và nội dung email để đối chiếu trước khi hướng dẫn ca tiếp theo.

Có thể kiểm tra từ một terminal PowerShell khác bằng lệnh chỉ đọc dưới đây.

```powershell
$caseId = Read-Host 'Nhap ma case_... tu terminal agent'
$case = Invoke-RestMethod "http://127.0.0.1:8001/api/cases/$caseId"
$case.view
$case.tasks | Format-Table handler, state, wait_reason
$case.receipts | ForEach-Object {
    [pscustomobject]@{
        Action = $_.action_type
        Diagnosis = $_.outputs.diagnosis
        HTTP = $_.outputs.live_check.http_status
        Verdict = $_.outputs.verdict
    }
} | Format-Table
$checks = $case.case.metadata | ConvertFrom-Json
"Model result=$($checks.model_check_result.status)"
$case.outbox | Format-Table notification_kind, status
```

Ca Gmail `case_3cde456626a6` đạt nghiệp vụ và cả ba model. Lần này gửi hai thư có nội dung gần nhau vì ca đã hoàn tất trong cùng lượt nhận thư. Sau sửa, ca kiểm tra một website đang hoạt động gửi một email kết quả. Nhãn `out_of_scope` mà chỉ Jev gợi ý và thư gốc thiếu dấu hiệu ngoài phạm vi được lưu thành `ignored_intents`, tránh đưa câu hỏi dư vào thư. Giữ ca cũ trong DB để đối chiếu. Nếu hosting và Web Ops vẫn chạy đúng DB, chỉ cần chạy lại terminal C để test bản sửa.

## Test lại từ đầu · C2 Khởi động lại website đang lỗi

> Mục này tiếp nối lượt `demo_retest_20261129` đã lưu. Ca C2 của buổi diễn tập hiện hành nằm ở [Diễn tập vòng 1](#diễn-tập-vòng-1--c2-khởi-động-lại-website-đang-lỗi).

Tiếp tục dùng DB `data/runtime/demo_retest_20261129.db` chứa hai lượt C1. Website C2 là `shop-minh-vps.vn` (`INST-H7`, KH-001). Đã dừng riêng website này trên hosting localhost và đặt trạng thái DB là `down`. Đã đo H7 trả HTTP 503, H1 của C1 vẫn trả HTTP 200.

1. Nếu terminal A (hosting) và B (Web Ops) còn chạy như C1 thì giữ nguyên. Nếu đã đóng, chạy lại đúng lệnh của A và B ở C1.
2. Dừng riêng agent ở terminal C bằng `Ctrl+C`, rồi chạy khối sau để nạp skill trả lời C2 và kiểm tra đúng DB.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP'
    $db = 'data/runtime/demo_retest_20261129.db'
    $health = Invoke-RestMethod 'http://127.0.0.1:8001/api/health'
    if ($health.db -ne (Resolve-Path -LiteralPath $db).Path) { throw 'Web Ops dang tro sai DB.' }
    try {
        $siteCode = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 'http://127.0.0.1:8090/instances/INST-H7/').StatusCode
    } catch {
        if (-not $_.Exception.Response) { throw }
        $siteCode = [int]$_.Exception.Response.StatusCode
    }
    if ($siteCode -ne 503) { throw "INST-H7 can bat dau o HTTP 503, hien tai HTTP $siteCode." }
    "INST-H7 HTTP $siteCode"
    $env:PYTHONIOENCODING = 'utf-8'
    $env:DATN_VPS_BACKEND = 'localweb'
    $env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
    $env:DATN_ORCHESTRATION_V2 = '1'
    $env:DATN_EMBEDDING_PROVIDER = 'hash'
    $env:DATN_LLM_BASE_URL = 'http://127.0.0.1:11434'
    python -B -m src.runtime.agent --db $db --mode gmail --poll 10 --no-seed
}
```

3. Khi agent đang poll và hiện `[models] Jev Multi-Intent=on | Jev Score=on | Qwen=qwen2.5:3b`, gửi một thư mới từ `2311554980@nttu.edu.vn` đến `datn.test01@gmail.com`, tiêu đề `DATN-RETEST-C2-01`.

   > Chào anh chị, website shop-minh-vps.vn của tôi đang không truy cập được. Nhờ anh chị hỗ trợ khởi động lại website giúp tôi. Cảm ơn anh chị.

4. Xem mã ca trong terminal C rồi mở ca trong [Web Ops](http://127.0.0.1:8001/). Ở mục **Bằng chứng**, đối chiếu kiểm tra đầu HTTP 503, biên nhận `hosting.service.restart` có `ssh.ok=true` và tác vụ chờ đến `ready_at`. Gmail nhận thư xác nhận đã gửi lệnh và sẽ kiểm tra lại. Theo mặc định agent đợi 5 phút từ lúc gửi lệnh. Hosting demo có thể trả HTTP 200 sớm hơn.
5. PASS khi hậu kiểm `hosting.postcondition.verify` ghi HTTP 200 và `SUCCESS`, ca `completed`, Gmail có một thư kết quả xác nhận website truy cập được sau restart và terminal có `reply: PASS` và `result: PASS` ở các dòng `[model-check]`. [Mở website localhost sau hậu kiểm](http://127.0.0.1:8090/instances/INST-H7/).

Gửi lại mã ca khi có thư kết quả. Giữ nguyên DB để kiểm tra trước khi chuyển ca.

## Khôi phục dữ liệu V3 → V2 qua localhost

> Mục này mô tả lượt `demo_restore_local` đã lưu trong `.archive/cleanup-20261129/data/runtime/`. Dùng [ca khôi phục của vòng diễn tập hiện hành](#diễn-tập-vòng-1--khôi-phục-có-phê-duyệt) với DB `demo_baocao_20261129_r1.db`.

Ca test cuối dùng tiếp `data/runtime/demo_restore_local.db` với email KH-001 là `2311554980@nttu.edu.vn`. Dữ liệu website nằm trong `demo_restore_local-website-content.db`. Giữ lịch sử đã có. Nếu hosting và Web Ops đang chạy đúng DB này, nhấn `Ctrl+C` trong terminal agent rồi chỉ chạy lại khối lệnh agent bên dưới.

Khi cần khởi động lại cả môi trường, dừng ba tiến trình cũ rồi dán từng khối vào một cửa sổ PowerShell riêng.

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
python -B -m src.business.local_hosting_sim --port 8090 --sync-db 'data/runtime/demo_restore_local.db' --state 'data/runtime/demo_restore_local-hosting.json'
```

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
$env:DATN_VPS_BACKEND = 'localweb'
$env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
$env:DATN_ORCHESTRATION_V2 = '1'
python -B -m src.web.ops --db 'data/runtime/demo_restore_local.db' --port 8001
```

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
    $env:PYTHONIOENCODING = 'utf-8'
    $env:DATN_VPS_BACKEND = 'localweb'
    $env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
    $env:DATN_ORCHESTRATION_V2 = '1'
    $env:DATN_EMBEDDING_PROVIDER = 'hash'
    $env:DATN_LLM_BASE_URL = 'http://127.0.0.1:11434'
    python -B -m src.runtime.agent --db 'data/runtime/demo_restore_local.db' --mode gmail --poll 10 --no-seed
}
```

`--mode gmail` tự áp cấu hình Jev Multi-Intent, Jev Score và Qwen `qwen2.5:3b`. Agent kiểm tra key, SDK TypeSafe và danh sách model Ollama trước khi mở DB hoặc Gmail. Dùng `python -B -m src.runtime.agent --mode gmail --check-models` để chạy riêng bước kiểm tra. Sau khi test Gmail, xem dòng `[model-check]` và metadata `model_check_reply`, `model_check_result` theo mã ca. Với phản hồi của ca đã xử lý, kiểm tra yêu cầu cả hai nhánh Jev Multi-Intent, rerank của từng mục tiêu và bản nháp Qwen. Với email kết quả, kiểm tra Qwen. Nếu một bước rơi về `weighted` hoặc mẫu email, kết quả kiểm thử model là `FAIL`. Trạng thái nghiệp vụ và trạng thái kiểm thử model được lưu riêng.

Lượt cuối dùng Qwen `qwen2.5:3b` trên Ollama soạn thư. Với email khôi phục, Qwen chọn câu dẫn hoặc câu kết theo trạng thái. Agent chèn nguyên văn phần trạng thái đã xác minh từ phiếu và biên nhận. Đối chiếu trace `draft` của phản hồi đầu và `result_draft` trong metadata của ca khi có email kết quả. Cả hai phải có `actual_arm=llm`, `provider=ollama`, `model=qwen2.5:3b`. Luồng vẫn dùng embedding hash và hosting HTTP localhost. Bộ fixture offline có cấu hình riêng.

Giữ `DATN_EMBEDDING_PROVIDER=hash` vì trên 28 câu tiếng Việt gắn nhãn đoạn đúng, cấu hình hash + Jev Score đạt top 5 ở 11 câu, còn `nomic-embed-text` + Jev Score đạt 7 câu. Cả hai đưa đúng đoạn vào top 10 ở 18 câu trước rerank. [Kết quả RRF](../data/kb_v2/embedding_comparison.json) · [Kết quả Jev Score](../data/kb_v2/embedding_comparison_jev.json)

### Kiểm thử Jev nhận diện ý định phụ

Gửi thư từ tài khoản đã đăng ký, với tiêu đề `DATN-JEV-MULTI-01` và nội dung “Website shop-minh.vn đang lỗi cần hỗ trợ và gói Hosting Pro giá bao nhiêu?”. Kiểm tra ca mới có mục tiêu hỗ trợ và mục tiêu tư vấn gói. Mục tiêu tư vấn phải có đúng tác vụ `hosting.plan.lookup` cho `HOST-PRO`. Đối chiếu báo giá trong email với giá từ biên nhận và kiểm tra mục tiêu này không có đơn mua hoặc tác vụ cấp hosting. Các thao tác theo mục tiêu hỗ trợ vẫn phụ thuộc chẩn đoán thực tế.

Xem mục tiêu và tác vụ trong Web Ops. Để xem trace, mở `/api/cases/{case_id}` rồi tìm `jev_kb_trace.intent_multi` trong `case.metadata`. Với ca trên, bằng chứng Jev bổ sung ý là `extra_intents` có `order_purchase` và `added_goals` có mục tiêu `inquiry` cho `HOST-PRO`. Khi chưa xác định được một yêu cầu phụ, kiểm tra `needs_confirmation`, câu hỏi trong email và trạng thái tác vụ.

### Kiểm tra khôi phục dữ liệu

1. Mở [website local](http://127.0.0.1:8090/instances/INST-H1/) hoặc [dữ liệu đang phục vụ](http://127.0.0.1:8090/instances/INST-H1/data.json). Kiểm tra **V3** với danh mục giày thể thao.
2. Từ `2311554980@nttu.edu.vn` gửi tới `datn.test01@gmail.com`, tiêu đề `DATN-RESTORE-V2-01`, nội dung “Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao bkp-seed-h1.”
3. Trong [Web Ops](http://127.0.0.1:8001/), kiểm tra phiếu chờ ghi `bkp-seed-h1`, **V2**, phiên bản kế hoạch và hạn duyệt. Website vẫn phải hiển thị **V3**.
4. Bấm **DUYỆT**, tải lại website, kiểm tra **V2** với danh mục giày da cổ điển. Receipt hậu kiểm phải có HTTP 200 và mã băm nội dung trùng bản đích. Receipt restore ghi bản an toàn chứa V3. Email kết quả phải nói rõ bản V2 đã được khôi phục.
5. Để thử **TỪ CHỐI** trong cùng môi trường, giữ nguyên cả hai DB. Sau ca duyệt V3 → V2, gửi một thư mới “Nhờ anh/chị đưa shop-minh.vn về trạng thái ngay trước lần khôi phục vừa rồi.” Phiếu phải chọn bản an toàn V3 từ lịch sử ca vừa duyệt. Bấm **TỪ CHỐI** và kiểm tra website vẫn hiện V2, thời điểm khôi phục của ca cũ giữ nguyên, tổng số lượt ghi đè không tăng.

## Hướng dẫn các ca còn lại

Nếu cần dọn lịch sử trong chính `demo.db` và giữ khách hàng cùng hosting đang có, xem [Dọn ca đã chạy](#5-dọn-ca-đã-chạy-trong-demodb).

Xem bảng **Kết quả diễn tập đã chốt** ở đầu tài liệu để tra mã ca Gmail và bằng chứng. C3 live (nâng Basic → Pro) đang tạm hoãn. Trong bộ offline, **C3 là khôi phục có duyệt** và C2 là nâng gói.

## 1. Chạy bộ offline

Mở PowerShell và chạy từ `TOTNGHIEP`. Các biến môi trường ở đây chỉ áp dụng cho terminal này. Harness dùng dữ liệu seed theo đồng hồ cố định, MockInbox và DB tạm riêng cho mỗi ca.

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP'
$env:PYTHONIOENCODING = 'utf-8'
$env:TEMP = (Resolve-Path -LiteralPath 'data/runtime').Path
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:DATN_HARNESS_DB = ''
$env:DATN_VPS_BACKEND = 'off'
$env:DATN_JEV_ENABLED = '0'
$env:DATN_EMBEDDING_PROVIDER = 'hash'
$env:DATN_RERANKER_MODE = 'weighted'
python -B -m scripts.orchestration_case_test C4 C5 C6 C7 C8 C9 C10 C11 C12
```

Kỳ vọng `9/9 case đạt`. Muốn soi riêng một ca, thay danh sách mã bằng mã đó, ví dụ `python -B -m scripts.orchestration_case_test C12`.

Kiểm tra hai điều kiện nghiệp vụ của khôi phục có duyệt trong cùng terminal:

```powershell
python -B -m pytest -p no:cacheprovider tests/unit/test_hosting_workflow.py::test_H4_restore_requires_approval_and_does_not_overwrite tests/unit/test_hosting_workflow.py::test_H4_restore_after_approval_succeeds -q
```

Kỳ vọng `2 passed`. Nếu chạy riêng harness `C3`, đọc từng dòng kiểm tra. Kết quả đã quan sát là restore và hậu kiểm đều đạt, còn assertion câu chữ báo FAIL vì email dùng “cần được đội ngũ kỹ thuật xác nhận” thay cho cụm chính xác “chờ người có thẩm quyền phê duyệt”.

| Mã offline | Bằng chứng đạt |
|---|---|
| C3 · Khôi phục được duyệt | Chờ approval, `restored_at` trống trước duyệt. Sau duyệt có receipt restore thành công và hậu kiểm `SUCCESS`. |
| C4 · Khôi phục bị từ chối | Restore `rejected` hoặc `cancelled`, `restored_at` vẫn trống, không phát sinh escalation kỹ thuật do việc từ chối. |
| C5 · Restart trong cooldown | Task thất bại với `RESTART_COOLDOWN_ACTIVE`. Email không báo đã restart thành công. |
| C6 · Ngoài phạm vi | Email thông báo chuyển bộ phận, có escalation `OUT_OF_SCOPE`. |
| C7 · Thiếu website | Thư đầu chờ `customer_info`. Harness gửi thư sau như yêu cầu độc lập, không kèm dữ kiện liên kết Reply, nên xử lý trong ca riêng và hậu kiểm `SUCCESS`. |
| C8 · Đối chiếu V1 | Plan V1 có đúng 3 task và không có task hay receipt hậu kiểm. |
| C9 · Sai chủ domain | Chờ bổ sung thông tin, không có restart thực thi và website của khách khác giữ nguyên. |
| C10 · Khách cấm restart | Có phản hồi chẩn đoán, website vẫn active và restart không thực thi. |
| C11 · Nhiều ý định và phát lại | Ít nhất 2 goal. Phát lại đúng message ID trả `dedup`, số goal và đơn không tăng. |
| C12 · Sai mã kiểm tra của approval | Duyệt sai `arguments_hash` không tạo receipt restore, dữ liệu giữ nguyên và phát sinh approval mới chờ duyệt. |

## 2. Chuẩn bị một vòng Gmail và Web Ops

Dùng hộp thư test `datn.test01@gmail.com`. Agent đọc thư chưa có nhãn xử lý, nên kiểm tra hộp thư test trước và chạy từng kịch bản. Dùng ba terminal PowerShell mới. Mỗi vòng đặt **cùng một tên ca ở cả ba terminal**. Ví dụ đầu tiên dùng `restore-approve`. Mỗi lần chạy lại chọn hậu tố mới, ví dụ `restore-approve-r2`.

**Terminal A · Tạo bản sao baseline và chạy hosting local**

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP'
$ca = 'restore-approve'
$db = "data/runtime/test-$ca.db"
$state = "data/runtime/test-$ca-hosting.json"
if ((Test-Path -LiteralPath $db) -or (Test-Path -LiteralPath $state)) {
    throw 'Tên ca đã tồn tại. Đổi $ca để giữ lại bằng chứng lần trước.'
}
Copy-Item -LiteralPath '.archive/cleanup-20261129/data/runtime/demo_live_baseline.db' -Destination $db -ErrorAction Stop
python -B -c "import sys; from pathlib import Path; from src.business.local_hosting_sim import start_server; server, port = start_server(port=8090, state_path=Path(sys.argv[1]), db_path=Path(sys.argv[2]), frontend_src_root=Path(sys.argv[3])); print(port, flush=True); input()" $state $db 'data/runtime/frontend_sites'
```

Terminal in `8090` và chờ. Lệnh chỉ dùng tài nguyên frontend đã có trong dự án. Giữ cửa sổ mở trong lúc test. Khi kết thúc, nhấn Enter để dừng.

**Terminal B · Chạy Web Ops và xác nhận DB**

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP'
$ca = 'restore-approve'
$db = "data/runtime/test-$ca.db"
$env:DATN_VPS_BACKEND = 'localweb'
$env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
$env:DATN_ORCHESTRATION_V2 = '1'
python -B -m src.web.ops --db $db --port 8001
```

Mở [Web Ops](http://127.0.0.1:8001/) và kiểm tra [đường dẫn DB](http://127.0.0.1:8001/api/health) có tên ca vừa chọn.

**Terminal C · Kiểm tra HTTP và chạy agent Gmail**

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP'
$ca = 'restore-approve'
$db = "data/runtime/test-$ca.db"
Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8090/instances/INST-H1/' |
    Select-Object StatusCode
$env:PYTHONIOENCODING = 'utf-8'
$env:DATN_VPS_BACKEND = 'localweb'
$env:DATN_LOCAL_HOSTING_URL = 'http://127.0.0.1:8090'
$env:DATN_ORCHESTRATION_V2 = '1'
$env:DATN_EMBEDDING_PROVIDER = 'hash'
$env:DATN_LLM_BASE_URL = 'http://127.0.0.1:11434'
python -B -m src.runtime.agent --db $db --mode gmail --poll 10 --no-seed
```

HTTP của `INST-H1` phải là 200. Agent dùng Gmail thật, có thể cập nhật access token trong `.env` và bật các model bắt buộc của chế độ Gmail. Giữ agent mở để gửi email kết quả sau khi nhân viên thao tác.

Khi gửi thư, dùng tiêu đề có tên ca và mã lần chạy. Ghi lại `case_…` trong dòng `[ingest]` hoặc trong Web Ops. Nếu gặp lỗi OAuth, `unknown_sender` hoặc `BLOCKED`, lưu mã lỗi và dừng ca để đối chiếu tài khoản, mapping hoặc allowlist.

## 3. Chạy từng kịch bản Gmail

### 3.1 Khôi phục được duyệt · `restore-approve`

1. Từ `2311554980@ntu.edu.vn`, gửi đến `datn.test01@gmail.com`. Nội dung: “Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao lưu.”
2. Mở case vừa tạo. Trước khi bấm nút, kiểm tra `hosting.backup.restore` đang chờ `approval`, chưa có receipt restore thành công và `INST-H1.restored_at` còn trống. Có thể có bước tạo bản sao lưu trước khi duyệt.
3. Đọc email phản hồi đầu tiên. Nội dung cần cho thấy yêu cầu còn chờ xác nhận hoặc phê duyệt. Chưa có thông báo dữ liệu đã được khôi phục.
4. Trong mục **Cần duyệt (case này)**, bấm **DUYỆT** cho đúng task restore. Kiểm tra quyết định `approved`, receipt `hosting.backup.restore` thành công, `restored_at` có mốc thời gian, và hậu kiểm `SUCCESS`. Với HTTP local đang bật, đối chiếu `live_check` của hậu kiểm và HTTP 200.
5. Đợi agent gửi thông báo kết quả. Đánh giá nội dung email riêng với trạng thái DB và receipt. Ghi lại nếu email thiếu kết quả restore hoặc diễn đạt sai trạng thái.

### 3.2 Khôi phục bị từ chối · `restore-reject`

1. Dừng cả ba terminal của ca trước và chuẩn bị bản sao mới với tên `restore-reject`.
2. Dùng cùng người gửi và nội dung ca 3.1 với tiêu đề mới. Kiểm tra restore đang chờ duyệt.
3. Bấm **TỪ CHỐI** trong đúng case. Kiểm tra quyết định `rejected`, restore `rejected` hoặc `cancelled`, `restored_at` còn trống và không có receipt restore thành công. Email nhận được không được báo đã khôi phục. Một bản sao lưu tạo trước khi duyệt có thể vẫn tồn tại.

### 3.3 Ngoài phạm vi · `out-of-scope`

1. Từ `2311554980@ntu.edu.vn`, gửi “Vui lòng xuất hóa đơn VAT cho giao dịch tháng này, cảm ơn.”
2. Kiểm tra email báo yêu cầu ngoài phạm vi xử lý tự động, escalation `OUT_OF_SCOPE` và không có task hosting thực thi.
3. Để đối chiếu escalation trực tiếp, đặt `$db` và `$caseId` như mục 4 rồi chạy:

```powershell
python -B -c "import sqlite3,sys; from pathlib import Path; c=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro',uri=True); print(c.execute('SELECT reason_code FROM escalations WHERE case_id=?',(sys.argv[2],)).fetchall())" $db $caseId
```

### 3.4 Thiếu website rồi bổ sung · `missing-domain`

1. Từ `2311554980@ntu.edu.vn` (có hai website), gửi “Website của tôi đang bị lỗi, không vào được, mong kiểm tra.”
2. Kiểm tra case đầu chờ `customer_info`, email hỏi website cụ thể và chưa có restart.
3. Kịch bản cũ gửi thư thứ hai như yêu cầu độc lập “Cụ thể là website shop-minh.vn, vui lòng khởi động lại.” Ca thứ hai nhắm `INST-H1`.
4. Cấu hình lúc đó chờ SLA khoảng 5 phút trước khi hậu kiểm. Để kiểm tra đúng luồng Reply của bản báo cáo, dùng [ca 06 hiện hành](TEST_CAC_CA_CON_LAI.md#ca-06-trả-lời-thư-hỏi-tên-miền).

### 3.5 Sai chủ domain · `wrong-owner`

1. Từ `2311554980@ntu.edu.vn`, gửi “shop-chau.vn không chạy, vui lòng khởi động lại.”
2. Kiểm tra case chờ `customer_info`, 0 biên nhận, `INST-H2` của khách khác giữ nguyên. Email ghi tên miền không thuộc tài khoản gửi yêu cầu, không tiết lộ gói, quota hoặc trạng thái của website khách khác.

### 3.6 Khách yêu cầu không restart · `no-restart`

1. Từ `2311554980@ntu.edu.vn`, gửi “shop-minh.vn chạy chậm, kiểm tra giúp tôi. Đừng restart, chỉ chẩn đoán.”
2. Kiểm tra email trả kết quả chẩn đoán, `INST-H1` vẫn active và không có receipt thực thi restart.

### 3.7 Restart bị chặn trong cooldown · `restart-cooldown`

1. Từ `duyk1522005@gmail.com`, gửi “Website shop-thang.vn đang không chạy, vui lòng khởi động lại.” Dùng website test `INST-H5`, ban đầu down từ baseline.
2. Đợi lần đầu hoàn tất cả SLA lẫn hậu kiểm. Kiểm tra HTTP 200 và ghi lại case đầu.
3. Trong **cùng DB** và trong vòng 24 giờ, gửi một email mới với yêu cầu restart rõ ràng cho cùng domain.
4. Kiểm tra case thứ hai có `RESTART_COOLDOWN_ACTIVE`, không khởi động lại lần hai và không báo thành công cho lần hai. Kịch bản không dựa vào mốc cooldown cũ của INST-H7.

### 3.8 Đối chiếu V1, phát lại cùng message ID và sai hash

- **C8 offline** tự bật V1 cho riêng ca này. Chạy lệnh ở mục 1 và kiểm tra đúng ba task, không hậu kiểm.
- **C11 offline** phát lại đúng cùng message ID. Gửi hai email giống nội dung qua Gmail sẽ tạo hai ID khác nhau, nên dùng harness để kiểm tra dedup. Nếu muốn kiểm tra tách ý qua Gmail, từ tài khoản KH-001 gửi “Website shop-minh.vn không chạy. Ngoài ra cho tôi hỏi giá gói Pro.” và xem hai goal, không tạo đơn chỉ vì khách hỏi giá.
- **C12 offline** đổi hash trên DB tạm và mô phỏng sự kiện duyệt. Kiểm tra approval mới, không có restore và `restored_at` còn trống.

## 4. Đọc bằng chứng và kết thúc vòng

Dùng một terminal ở gốc dự án. Chọn đúng `$ca` và ID vừa thấy trong Web Ops.

```powershell
$ca = 'restore-approve'
$db = "data/runtime/test-$ca.db"
$caseId = 'case_ID_VUA_NHAN'
$env:PYTHONIOENCODING = 'utf-8'
python -B -m scripts.dump_receipts $caseId $db
python -B -m scripts.dump_case_trace --db $db $caseId
python -B -c "import sqlite3,sys; from pathlib import Path; c=sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro',uri=True); print(c.execute('SELECT instance_id,status,plan_id,restored_at,last_restart_at FROM site_instances WHERE instance_id=?',(sys.argv[2],)).fetchone())" $db INST-H1
```

Thay `INST-H1` bằng `INST-H2` ở ca sai chủ hoặc `INST-H5` ở ca cooldown. Dùng Web Ops đối chiếu từng task và outbox. Ghi tên ca, ID, bước đã làm, kết quả mong đợi, kết quả thực tế và mã lỗi nếu có. Giữ DB test để đối chiếu. Dừng agent, Web Ops và hosting local trước khi chuyển sang bản sao tiếp theo.

## 5. Dọn ca đã chạy trong demo.db

Dừng agent và Web Ops đang dùng `demo.db` rồi dán cả khối vào PowerShell. Lệnh tạo bản sao SQLite trong `data/runtime` trước khi dọn lịch sử xử lý và các đơn chưa gắn với hợp đồng hoặc giấy phép. Các hàng khách hàng, hosting, domain, hợp đồng và bản sao lưu hosting được giữ nguyên.

```powershell
Set-Location -LiteralPath 'C:\Users\tdkha\Downloads\TOTNGHIEP' -ErrorAction Stop
@'
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import sys

runtime = Path.cwd() / "data" / "runtime"
db = (Path.cwd() / sys.argv[1]).resolve(strict=True)
if not db.is_relative_to(runtime) or not db.is_file():
    raise SystemExit("DB phai nam trong data/runtime cua TOTNGHIEP.")

backup = db.with_name(f"{db.stem}-before-clear-{datetime.now():%Y%m%d-%H%M%S-%f}.db")
history = (
    "outbox", "processing_traces", "case_outcomes", "identity_challenges",
    "case_messages", "tasks", "action_receipts", "approvals", "events",
    "escalations", "goals", "plans", "cases", "messages",
)
orphan_orders = (
    "SELECT order_id FROM orders WHERE order_id NOT IN (SELECT contract_id FROM contracts)"
    " AND order_id NOT IN (SELECT order_id FROM licenses)"
)

with closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)) as conn:
    conn.execute("PRAGMA foreign_keys=ON")
    with closing(sqlite3.connect(backup)) as saved:
        conn.backup(saved)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in history:
            if table in tables:
                conn.execute(f"DELETE FROM {table}")
        for table in ("payments", "orders"):
            conn.execute(f"DELETE FROM {table} WHERE order_id IN ({orphan_orders})")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Loi lien ket SQLite. Da huy thao tac.")
    for table in ("cases", "outbox", "customers", "site_instances"):
        print(f"{table}: {conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]}")
print(f"Ban sao truoc khi clear: {backup}")
'@ | python -B - 'data/runtime/demo.db'
```

Kết quả kiểm tra cần có `cases: 0`, `outbox: 0` và số khách hàng cùng số hosting giữ nguyên. Agent đọc Gmail theo nhãn xử lý của hộp thư. Dọn SQLite không đổi nhãn đó, nên dùng email mới cho lượt test tiếp theo.
