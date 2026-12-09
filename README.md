# Đồ án điều phối yêu cầu hosting

Luồng diễn tập hiện hành chạy điều phối V2 qua Gmail. Agent xử lý yêu cầu với Jev Multi-Intent, Jev Score và Qwen `qwen2.5:3b`. Web Ops hiển thị tác vụ, biên nhận và phiếu duyệt. Hosting localhost phục vụ website và dữ liệu dùng để hậu kiểm.

| Thành phần | Điểm chạy |
| --- | --- |
| Hosting localhost, cổng 8090 | `src.business.local_hosting_sim` |
| Web Ops, cổng 8001 | `src.web.ops` |
| Agent Gmail | `src.runtime.agent --mode gmail` |

## Bắt đầu buổi báo cáo trên Windows

Dừng ba terminal diễn tập cũ bằng `Ctrl+C` nếu còn chạy. Mở thư mục `BAO_CAO`, nơi có [hướng dẫn kiểm thử lần cuối](BAO_CAO/Form%20kiem%20thu%20lan%20cuoi.docx), rồi nhấn đúp lần lượt các tệp sau.

1. [01-Clear-DB.cmd](BAO_CAO/01-Clear-DB.cmd) chuẩn bị DB báo cáo. Khi thấy `Sẵn sàng`, nhấn phím bất kỳ để đóng cửa sổ.
2. [02-Hosting-Localhost.cmd](BAO_CAO/02-Hosting-Localhost.cmd) chạy hosting ở `http://127.0.0.1:8090`.
3. [03-Web-Ops.cmd](BAO_CAO/03-Web-Ops.cmd) chạy trang điều phối ở `http://127.0.0.1:8001`.
4. [04-Agent-Gmail.cmd](BAO_CAO/04-Agent-Gmail.cmd) kiểm tra model bắt buộc và chạy Agent Gmail. Gửi thư test mới sau khi agent đã chạy.

Giữ mở ba cửa sổ dịch vụ suốt buổi. Chúng dùng chung `data/runtime/bao_cao.db`. Nút Clear giữ đăng ký khách và hosting từ DB diễn tập, đồng thời lưu lượt báo cáo trước vào `data/runtime/report_backups/`. Bấm Clear khi bắt đầu một lượt báo cáo mới.

DB báo cáo bỏ ba hosting mẫu `shop-nam.vn`, `shop-ha.vn` và `shop-linh.vn`. Agent xem thư mới mỗi 3 giây sau một vòng xử lý. Sau lệnh restart, agent hậu kiểm định kỳ và chốt khi website truy cập lại hoặc hết thời hạn theo dõi.

Khi agent hỏi tên miền, bấm **Trả lời** bằng cùng tài khoản trong đúng luồng Gmail. Thư bổ sung tiếp tục xử lý trên cùng ca đang chờ. [Cách thao tác và bằng chứng ca 06](docs/TEST_CAC_CA_CON_LAI.md#ca-06-trả-lời-thư-hỏi-tên-miền)

Khi Google yêu cầu cấp quyền Gmail lại, dừng riêng Agent Gmail và nhấn đúp [Dang-Nhap-Lai-Gmail.cmd](BAO_CAO/Dang-Nhap-Lai-Gmail.cmd). Cấp quyền cho `datn.test01@gmail.com` trong trình duyệt, rồi mở lại `04-Agent-Gmail.cmd` để tiếp tục buổi test.

Đọc [hướng dẫn kiểm thử hiện hành](docs/TEST_CAC_CA_CON_LAI.md) để xem cách chạy và kết quả lượt Gmail cuối. [Lịch sử diễn tập](docs/LICH_SU_KIEM_THU_GMAIL.md) lưu các kịch bản và lệnh của những vòng trước. Kiến trúc và số liệu đánh giá nằm trong [tài liệu kỹ thuật](docs/KIEN_TRUC_VA_KY_THUAT.md). Khi mở phiên làm việc mới, đọc checkpoint mới nhất ở đầu [ngữ cảnh dự án](PROJECT_STATE.md).

Các điểm chạy cũ, DB của những lượt trước và tệp phát sinh khi test nằm trong [bản lưu dọn dự án](.archive/cleanup-20261129/manifest.json). Manifest ghi đường dẫn gốc để tra cứu và khôi phục.
