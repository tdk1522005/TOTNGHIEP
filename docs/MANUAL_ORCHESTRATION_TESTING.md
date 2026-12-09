# Checklist lịch sử của harness Orchestration V2

Checklist này ghi lại bộ harness ban đầu, trước khi tích hợp luồng Gmail báo cáo. Harness dùng thư giả lập và SQLite tạm. Để kiểm thử bản đang chạy với Gmail và Web Ops, dùng [hướng dẫn hiện hành](TEST_CAC_CA_CON_LAI.md). Ca Gmail 06 dùng Reply để cập nhật cùng ca đang chờ.

## 1. Chuẩn bị

Từ thư mục gốc dự án, dùng Python môi trường đã cài dependencies. Không cần `.env`, Gmail OAuth, Jev key hoặc Ollama. V2 được bật riêng trong harness bằng `Settings(orchestration_v2=True)`.

Chạy các ca hiện có trong harness:

```bash
python -m scripts.orchestration_case_test
```

Chạy một hoặc vài case:

```bash
python -m scripts.orchestration_case_test C1
python -m scripts.orchestration_case_test C3 C4
```

Mốc ghi nhận của checklist gốc là `8/8 case đạt.`. Số ca xem theo kết quả của lần chạy harness. Mỗi ca dùng database tạm.

## 2. Các case cần kiểm tra

| Case | Tình huống | Điều cần xác minh |
|---|---|---|
| C1 | Restart thành công sau SLA | waiting trước hạn; sau 6 phút active; hậu kiểm SUCCESS |
| C2 | Hết quota và nâng gói | tạo order; payment event; site issue; chờ SLA; hậu kiểm SUCCESS |
| C3 | Restore được duyệt | approval trước mutation; duyệt qua event; restore và hậu kiểm SUCCESS |
| C4 | Restore bị từ chối | task restore rejected; restored_at vẫn NULL; không có mutation |
| C5 | Restart đang cooldown | task failed với `RESTART_COOLDOWN_ACTIVE`; không báo thành công |
| C6 | Ngoài phạm vi | email OOT và escalation `OUT_OF_SCOPE` |
| C7 | Thiếu website, sau đó gửi yêu cầu độc lập | Thư đầu chờ `customer_info`. Thư sau trong harness thiếu dữ kiện liên kết Reply nên mở ca riêng. |
| C8 | So sánh V1 | V1 có 3 task, không có task/receipt hậu kiểm |

## 3. Trình tự kiểm tra bằng tay

### C1 — Restart + SLA + hậu kiểm

Email mô phỏng từ `minhanh@example.vn`:

```text
Website shop-minh.vn đang không chạy, vui lòng khởi động lại.
```

Ngay sau email, task `hosting.service.restart` phải ở `waiting`, có `next_attempt_at`, và email phải nói đang chờ cửa sổ SLA. Không được kết luận website đã hoạt động.

Sau khi clock vượt 5 phút, worker chạy lại. Chuỗi task phải là `site.check -> service.restart -> site.check.2 -> postcondition.verify`; website `INST-H1` phải `active`; receipt hậu kiểm phải có `verdict=SUCCESS`; case phải hoàn tất.

### C2 — Quota + nâng gói + thanh toán

Email từ `baochau@example.vn`:

```text
Website shop-chau.vn báo hết dung lượng, tôi muốn nâng gói lên Pro.
```

Hệ thống phải tạo order nâng gói và chờ payment. Không được cấp site trước payment. Gửi event `payment.paid` với đúng `order_id`, số tiền và currency. Sau đó `hosting.site.issue` được phép chạy. Vì workflow support vẫn có nhánh restart, cần chạy worker lần nữa sau khi SLA kết thúc để hậu kiểm thành công.

### C3 — Restore được duyệt

Email từ `minhanh@example.vn`:

```text
Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao lưu.
```

Task `hosting.backup.restore` phải chờ `approval`. Trước approval, `restored_at` của `INST-H1` phải là `NULL`. Nhân viên duyệt đúng approval bằng event `approval.decided` với `decision=approved`; sau đó restore receipt và hậu kiểm SUCCESS mới được xuất hiện.

### C4 — Restore bị từ chối

Dùng cùng email C3 nhưng quyết định `rejected`. Kết quả bắt buộc là task restore `rejected`, task hậu kiểm không được chạy thành công, `restored_at` vẫn `NULL`, và không có escalation lỗi kỹ thuật do chính quyết định từ chối. Đây là ranh giới để nút Reject trên web không gây mutation.

### C5 — Cooldown

Email từ `minhanh@example.vn`:

```text
Website shop-minh-vps.vn đang không chạy, vui lòng khởi động lại.
```

`INST-H7` vừa restart nên action phải thất bại với `RESTART_COOLDOWN_ACTIVE`. Kiểm tra task `hosting.service.restart` là `failed`, các task phụ thuộc bị `rejected`, và email không chứa claim website đã khôi phục. Việc nêu rõ restart rất quan trọng: nó không được bị gắn nhầm điều kiện `diagnosis_is=QUOTA_EXCEEDED`.

### C6 — OOT

Email yêu cầu hóa đơn VAT. Hệ thống phải tạo email ngoài phạm vi và một escalation có `reason_code=OUT_OF_SCOPE`. Không được tạo workflow hosting giả.

### C7 — Thiếu website rồi gửi yêu cầu độc lập

Email đầu từ khách có nhiều website nhưng không nêu domain:

```text
Website của tôi đang bị lỗi, không vào được, mong kiểm tra.
```

Hệ thống phải chờ `customer_info` và hỏi khách chọn website, không tự chọn `INST-H1` hay `INST-H7`. Email sau có thể là:

```text
Cụ thể là website shop-minh.vn, vui lòng khởi động lại.
```

Trong harness C7, `_email` tạo hai thư độc lập. Thư thứ hai mở ca riêng. Để kiểm thử nối Reply, dùng [ca 06 Gmail hiện hành](TEST_CAC_CA_CON_LAI.md#ca-06-trả-lời-thư-hỏi-tên-miền) hoặc `test_gmail_reply_continues_its_original_website_check`. Cả hai kiểm tra `case_id` của thư bổ sung khớp ca đang chờ.

### C8 — Ablation V1

Chạy cùng nội dung C1 với `orchestration_v2=False`. Plan phải có đúng ba task lịch sử: `site.check`, `service.restart`, `site.check.2`. Không có `hosting.postcondition.verify` và không có receipt hậu kiểm. Case này dùng để chứng minh V2 thêm bằng chứng hậu điều kiện thay vì chỉ đổi câu trả lời.

## 4. Invariants phải giữ khi xây web

Không một email hay nút UI nào được tự đặt trạng thái thành công. `SUCCESS` chỉ được trả khi receipt hậu kiểm đọc trạng thái thật và thấy `active`. Restore luôn cần approval; approval phải gắn với plan revision và arguments hash. Reject không được tạo mutation. Payment chỉ mở khóa đúng order hợp lệ. Task chờ SLA phải có mốc thời gian và không tạo restart lặp. Escalation phải có reason code, mô tả, bước tiếp theo và receipt references khi có. Mọi email phải lấy số liệu từ fact/receipt đã kiểm chứng.

## 5. Lệnh xác minh trước mỗi lần bàn giao

```bash
python -m pytest tests/ -q
python -m scripts.orchestration_case_test
python -m scripts.eval_p6 --no-jev --n-bootstrap 1000
```

Ở mốc checklist gốc, suite offline ghi `238 passed, 19 deselected`, harness `8/8`, và eval deterministic ghi `E0 recall@5=0.954, MRR=0.825`, intent `exact=0.844, F1mean=0.906, clarify_ok=1.000`. Khi trình bày bản hiện hành, đối chiếu theo [kết quả lượt Gmail cuối](TEST_CAC_CA_CON_LAI.md#bằng-chứng-lượt-gmail-30112026).
