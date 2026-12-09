# Hướng dẫn kiểm thử Gmail hiện hành

Áp dụng cho Agent Gmail, Web Ops và Hosting localhost của bản báo cáo cuối. Bằng chứng kiểm thử đầu cuối lấy từ lượt Gmail thật ngày **30/11/2026** trong `data/runtime/bao_cao.db`. [Lịch sử diễn tập trước bản cuối](LICH_SU_KIEM_THU_GMAIL.md) lưu cấu hình, mã ca và hành vi tại từng thời điểm.

**Làm rõ hành vi hiện hành.** Khi khách bấm **Trả lời** thư agent hỏi tên miền và bổ sung tên miền hợp lệ bằng đúng tài khoản, agent tiếp tục **cùng `case_id` đang chờ**. Hành vi này đã được triển khai và xác minh qua Gmail thật. Một email soạn riêng có thể mở ca mới, dù cùng tiêu đề hoặc cùng tên miền.

## Khởi động lượt kiểm thử

1. Để xem lại kết quả đã có, giữ `bao_cao.db`. Để bắt đầu một lượt mới, dừng ba dịch vụ cũ rồi chạy [01-Clear-DB.cmd](../BAO_CAO/01-Clear-DB.cmd). Script sao lưu lượt trước và chuẩn bị DB báo cáo với 5 hosting, H1 đang phục vụ V3 và có bản sao V2 `bkp-seed-h1`.
2. Chạy [02-Hosting-Localhost.cmd](../BAO_CAO/02-Hosting-Localhost.cmd), [03-Web-Ops.cmd](../BAO_CAO/03-Web-Ops.cmd) và [04-Agent-Gmail.cmd](../BAO_CAO/04-Agent-Gmail.cmd). Ba dịch vụ dùng cùng DB báo cáo. Agent poll Gmail sau mỗi vòng xử lý với chu kỳ 3 giây. Kiểm tra terminal báo đã bật Jev Multi-Intent, Jev Score và Qwen `qwen2.5:3b`.
3. Dùng [mẫu thư kiểm thử](../BAO_CAO/Form%20kiem%20thu%20lan%20cuoi.docx) để chọn đúng tài khoản và nội dung. Mở ca trên Web Ops, xem từng mục tiêu, lý do chờ, phiếu duyệt, biên nhận và thư đã gửi. Giữ DB trong suốt lượt để các ca dùng chung lịch sử.

[Hướng dẫn khởi động và đăng nhập lại Gmail](../README.md) · [Cấu hình launcher](../scripts/report_demo.py)

## Ca 06. Trả lời thư hỏi tên miền

1. Dùng email đăng ký của khách có nhiều website. Gửi thư nhờ kiểm tra trạng thái website và để trống tên miền.
2. Khi agent hỏi tên miền, ghi lại `case_id` trên Web Ops. Ca đang chờ `customer_info` ở tác vụ `hosting.site.check`.
3. Bấm **Trả lời** vào đúng email của agent từ cùng tài khoản và giữ nguyên luồng Gmail. Ví dụ điền “Tên miền của tôi là `shop-minh-vps.vn`.”
4. Mở lại `case_id` đã ghi. Kiểm tra ca có thư bổ sung, tác vụ kiểm tra đúng tên miền và biên nhận HTTP. Nếu website đang hoạt động, ca kết thúc và agent gửi thư báo kết quả trong cùng luồng.

**Tiêu chí đạt.** Hai thư đến liên kết với cùng một ca trong `case_messages`. Tác vụ `hosting.site.check` tiếp tục khi đủ dữ kiện. Trên ca đã xác minh, tác vụ chạy một lần, trả HTTP 200 và ca chuyển sang `completed`.

**Điều kiện để nối thư.** Agent đối chiếu `In-Reply-To` với thư của ca và dùng `gmail_thread_id` của thư đi đã gửi khi cần. Kết quả phải khớp người gửi, khách hàng và một ca duy nhất. Ca phải có đúng một tác vụ đang chờ `customer_info` thuộc bước kiểm tra website hoặc chọn bản sao. Dữ kiện hợp lệ tiếp tục tác vụ đó. Dữ kiện thiếu hoặc sai có thể giữ ca chờ và phát sinh câu hỏi tiếp.

**Bằng chứng Gmail.** `case_e25884113b4c` và `case_f7b9b7bf5985` đều có hai thư đến trong cùng ca, một biên nhận `hosting.site.check` cho `shop-minh-vps.vn` với HTTP 200 và trạng thái `completed`. Trong cả hai ca, `external_thread_id` của Reply khớp `gmail_thread_id` của thư agent đã gửi. [Logic nối Reply](../src/services/mail_pipeline.py#L476) · [Kiểm thử theo thư tham chiếu và theo luồng Gmail](../tests/integration/test_mail_processor_orchestration_v2.py#L25)

## Hành vi của bản hiện hành

| Tình huống | Cách kiểm tra |
| --- | --- |
| Kiểm tra trạng thái website | Tác vụ là `hosting.site.check`. Xem tên miền và biên nhận HTTP trong Web Ops. |
| Khởi động lại website | Kiểm tra quyền và cooldown trước lệnh. Với launcher báo cáo, agent hậu kiểm HTTP sớm và định kỳ trong cửa sổ theo dõi mặc định 30 giây. Trong lượt Gmail cuối, ca 02 và 12 chuyển HTTP 503 lên 200 sau khoảng 7 và 12 giây. |
| Một thư về nhiều website | Gộp theo nhóm ý định, loại yêu cầu, thao tác và tập tên miền. Ca A tạo mục tiêu khôi phục H1, kiểm tra H7 và tra giá bốn gói. Nhánh tra giá và kiểm tra có thể xong trước khi nhánh khôi phục được duyệt. |
| Khôi phục | Phiếu gắn với đúng website, bản sao và SHA-256. Khi duyệt, backend tạo bản an toàn rồi khôi phục. Hậu kiểm xác nhận HTTP 200 và mã băm. Từ chối dừng trước ghi đè. |
| Thiếu hoặc sai bản sao | Nếu website chưa có bản sao, agent báo không có bản để khôi phục. Nếu hệ thống đang hỏi mã hoặc ngày và khách Reply dữ kiện không hợp lệ, cùng ca giữ trạng thái chờ để nhập lại. |
| Tên miền sai | Nếu tên miền thuộc khách khác, agent báo tên miền không thuộc tài khoản gửi. Với lỗi thiếu dấu gạch và có ứng viên duy nhất của cùng khách, agent gợi ý tên miền và chờ xác nhận. |
| Hỏi giá kèm yêu cầu VAT | Nhánh tra giá hoàn tất, phần VAT có phiếu chuyển nhân viên. Web Ops hiện **Hoàn tất một phần**. |

### Bằng chứng lượt Gmail 30/11/2026

Lượt đã lưu có **13 ca, 18 thư vào, 22 thư đã gửi và 29 biên nhận**. Cả 18 dấu vết xử lý thư vào ghi nhận Jev Multi-Intent, Jev Score và Qwen. Đây là tổng của lượt Gmail đã đối chiếu. Bộ offline và lượt diễn tập trước có phạm vi riêng.

| Ca | Mã ca | Bằng chứng chính |
| --- | --- | --- |
| 01 | `case_d30dec03385d` | Kiểm tra website thuần, HTTP 200. |
| 02 | `case_ca88a71b347b` | Restart H7, hậu kiểm HTTP 200. |
| 06 | `case_e25884113b4c` | Reply bổ sung vào đúng hồ sơ, kiểm tra H7. |
| 09 | `case_62728427cb1a` | Giá Business và phiếu VAT, Web Ops hiện hoàn tất một phần. |
| 12 | `case_1b30105f9e7a` | Restart H5, hậu kiểm HTTP 200, giá VPS và phiếu VAT. |
| A | `case_bc0ba15c0fbe` | Ba mục tiêu, hai website. Sau duyệt, `shop-minh.vn` chuyển V3 về V2, hậu kiểm HTTP và SHA-256 đạt. |
| B | `case_614192c0b911` | Gợi ý đúng tên miền. Sau khi xác nhận kèm tên miền, cùng ca kiểm tra đúng website một lần. |
| C | `case_70a2053fcee4` | Báo H7 chưa có bản sao. Nhánh tra giá VPS vẫn hoàn tất. |
| D | `case_b4431c2223c9` | Reply `mã v2` vào đúng ca. Agent báo mã hoặc ngày không hợp lệ và chờ nhập lại. |

[Kết quả đầy đủ và cấu hình model](../PROJECT_STATE.md) · [Kiến trúc và cách đọc dấu vết](KIEN_TRUC_VA_KY_THUAT.md#6-bằng-chứng-để-xác-minh-lượt-test)

## Các điểm còn lại

- Ở ca B, Reply chỉ có “Đúng vậy” được nối vào đúng ca nhưng agent hỏi xác nhận lại. Dùng câu có tên miền đầy đủ để tiếp tục kịch bản hiện hành.
- Ở ca 12, Web Ops hiện **Hoàn tất một phần**, trong khi `cases.processing_state` còn lưu `completed` sau tác vụ bất đồng bộ. Khi đối chiếu ca này, xem trạng thái từng mục tiêu và phiếu VAT cùng với nhãn tổng.
- Nâng Basic lên Pro qua Gmail vẫn nằm ngoài lượt kiểm thử báo cáo đã chốt. Harness offline có bộ mã ca riêng. Ví dụ C7 của harness gửi email mới độc lập, còn ca 06 của Gmail dùng nút Trả lời trong đúng luồng.
