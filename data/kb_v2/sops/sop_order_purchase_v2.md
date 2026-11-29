---
process_id: sop_order_purchase_v2
title: Quy trình mua gói / nâng gói / gia hạn hosting
version: v2
effective_from: 2026-11-01
active: true
related_process_ids: ["sop_technical_support_v2"]
supersedes: []
---

# Quy trình mua gói / nâng gói / gia hạn hosting

## Bước 1 - Xác định loại đơn
Phân biệt order_type: new (mua gói mới), upgrade (nâng gói), renew (gia hạn),
payment_change (đổi phương thức thanh toán). Với upgrade và renew, hệ thống
phải biết khách đang ở gói nào. Nếu khách chỉ có một website thì đọc gói
hiện tại từ CSDL; nếu khách có nhiều website thì phải hỏi khách, không được đoán.

## Bước 2 - Đọc giá gói từ CSDL
Giá gói LUÔN đọc từ bảng hosting_plans. LLM không được tự trả giá, tự suy
ngày hết hạn hay tự tính tiền. Nâng gói chỉ tính CHÊNH LỆCH giá tháng giữa
gói cũ và gói mới, không tính trọn giá gói mới.

## Bước 3 - Kiểm tra ngưỡng người duyệt
Trước khi tạo đơn phải kiểm tra 5 ngưỡng người duyệt: gói VPS hoặc hợp
đồng từ 12 tháng; nâng gói chênh lệch trên 2.000.000 đồng mỗi tháng; gia
hạn từ 24 tháng; khôi phục dữ liệu ghi đè luôn phải duyệt; đổi phương thức
thanh toán khi hợp đồng còn từ 30 ngày. Vượt ngưỡng thì DỪNG lại, tạo yêu
cầu duyệt, chưa tạo đơn.

## Bước 4 - Tạo đơn và chờ thanh toán
Đơn được tạo ở trạng thái awaiting_payment. Hệ thống chỉ cấp website hoặc
nâng quyền sau khi có sự kiện thanh toán hợp lệ, tức là có đủ mã đơn, số
tiền khớp và mã giao dịch. Lời khách nói đã chuyển khoản không phải sự kiện
thanh toán.

## Bước 5 - Cấp website hoặc nâng quyền
Với đơn mới thì tạo website và hợp đồng mới. Với nâng gói thì GIỮ NGUYÊN
website cũ, đổi sang gói mới, tăng dung lượng và số website được phép; tên
miền không đổi. Với gia hạn thì kéo dài ngày hết hạn hợp đồng.

## Bước 6 - Thông báo khách hàng
Email phản hồi chỉ dùng sự thật đã kiểm chứng: mã đơn, số tiền, tên gói,
ngày hết hạn. Không tự thêm ưu đãi, không tự nêu hạn mức, không bịa số liệu.