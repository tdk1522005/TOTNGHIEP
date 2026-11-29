---
process_id: rules_diagnosis_codes_v1
title: Mã chẩn đoán trạng thái website
version: v1
effective_from: 2026-03-03
active: true
related_process_ids: ["sop_technical_support_v2"]
supersedes: []
---

# Mã chẩn đoán trạng thái website

## ALREADY_ACTIVE
Website đang chạy bình thường, đã có dữ liệu, không cần khởi động lại.

## QUOTA_EXCEEDED
Dung lượng đã dùng vượt quá dung lượng của gói. Cần nâng gói. Đây là mã duy
nhất được phép sinh nhánh nâng gói.

## SSL_EXPIRED
Chứng chỉ bảo mật đã hết hạn, cần cấp lại.

## DOWN_AFTER_RESTART
Sau khi khởi động lại, kiểm tra cho thấy website vẫn không hoạt động.

## IN_RESTART_WINDOW
Lệnh khởi động lại đã gửi và chưa quá thời gian chờ, chưa thể kết luận.
Chưa biết khác với đã sai, nên phải chờ hết thời gian chờ rồi kiểm tra lại.

## RESTART_COOLDOWN_ACTIVE
Đã khởi động lại trong vòng 24 giờ gần nhất, không được gửi thêm lệnh.

## EXPIRED
Hợp đồng đã hết hạn. Đây là trạng thái kết thúc, chặn mọi thao tác ghi và
không được thử lại.

## UNKNOWN_CONTRACT
Không tìm thấy hợp đồng của website, cần nhân viên tra cứu thủ công.