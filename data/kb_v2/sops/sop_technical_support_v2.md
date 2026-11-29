---
process_id: sop_technical_support_v2
title: Quy trình hỗ trợ kỹ thuật hosting
version: v2
effective_from: 2026-11-01
active: true
related_process_ids: ["sop_order_purchase_v2"]
supersedes: ["sop_technical_support"]
---

# Quy trình hỗ trợ kỹ thuật hosting

## Bước 1 - Nhận yêu cầu và xác định website
Xác định website của khách. Nếu khách có nhiều website mà email không chỉ rõ
website nào thì phải chờ khách chỉ định, không được đoán.

## Bước 2 - Đọc trạng thái thật trong CSDL
Lời khách nói website đầy dung lượng hoặc không chạy chỉ là lời khách nói,
chưa phải sự thật. Phải đọc dung lượng đã dùng, trạng thái website và ngày
hết hạn chứng chỉ trong CSDL rồi mới kết luận. Chẩn đoán trả về mã lỗi cố
định, không trả về câu văn tự do.

## Bước 3 - Chọn nhánh xử lý theo mã chẩn đoán
Ba mã QUOTA_EXCEEDED, SSL_EXPIRED và DOWN_AFTER_RESTART dẫn tới nhánh khởi
động lại. Mã QUOTA_EXCEEDED còn sinh nhánh nâng gói nhưng chỉ khi đúng mã
này. Hai mã IN_RESTART_WINDOW và RESTART_COOLDOWN_ACTIVE nghĩa là đã có
lệnh khởi động lại hoặc còn trong thời gian chờ, không được gửi thêm lệnh
mới. Mã EXPIRED chặn mọi thao tác thay đổi dữ liệu và không thử lại lần nữa.

## Bước 4 - Sao lưu và khôi phục
Sao lưu chỉ tạo bản sao, không ghi đè dữ liệu đang chạy. Khôi phục là thao
tác phá hủy nên LUÔN cần người duyệt trước, gắn cả chữ ký phiên bản và
chữ ký tham số; chưa duyệt thì dữ liệu đang chạy không bị đụng tới.

## Bước 5 - Kiểm tra lại và thông báo
Sau mỗi nhánh xử lý phải kiểm tra lại trạng thái website. Email phản hồi chỉ
dùng biên nhận thực thi, tức là bằng chứng đã hành động, không dùng lời của
mô hình ngôn ngữ.