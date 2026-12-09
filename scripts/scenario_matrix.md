# Ma trận kịch bản test

## 1. CHANGE_PAYMENT_ADDRESS

### Kịch bản hoàn chỉnh (30 mẫu)
- Intent rõ ràng
- Có đủ: mã KH, mã HĐ, thông tin ngân hàng mới
- Không có lỗi chính tả

### Kịch bản thiếu thông tin (10 mẫu)
- Thiếu mã KH
- Thiếu mã HĐ
- Thiếu thông tin ngân hàng

### Kịch bản có lỗi (10 mẫu)
- Sai mã KH (format sai)
- Sai mã HĐ (format sai)
- Tên ngân hàng không đúng

### Kịch bản viết tắt (5 mẫu)
- Dùng từ viết tắt
- Câu ngắn, thiếu ngữ pháp

---

## 2. REQUEST_INVOICE

### Kịch bản hoàn chỉnh (30 mẫu)
- Có mã KH
- Có thông tin thuế (mã số thuế)
- Nêu rõ kỳ thanh toán

### Kịch bản thiếu thông tin (10 mẫu)
- Không có mã KH
- Không có kỳ thanh toán

### Kịch bản có lỗi (5 mẫu)
- Mã số thuế sai format

---

## 3. RENEW_CONTRACT

### Kịch bản hoàn chỉnh (30 mẫu)
- Có mã KH, mã HĐ
- Nêu thời hạn gia hạn

### Kịch bản thiếu thông tin (10 mẫu)
- Không có mã HĐ

### Kịch bản hết hạn (5 mẫu)
- Hợp đồng đã hết hạn

---

## 4. TECHNICAL_SUPPORT

### Kịch bản hoàn chỉnh (30 mẫu)
- Mô tả vấn đề rõ ràng
- Có thông tin dịch vụ

### Kịch bản thiếu thông tin (10 mẫu)
- Mô tả mơ hồ

### Kịch bản khẩn cấp (5 mẫu)
- Từ ngữ thể hiện khẩn cấp

---

## Tổng kết

| Workflow | Hoàn chỉnh | Thiếu | Lỗi | Khác | Tổng |
|----------|-----------|-------|------|------|-------|
| change_payment | 30 | 10 | 10 | 5 | 55 |
| request_invoice | 30 | 10 | 5 | 0 | 45 |
| renew_contract | 30 | 10 | 0 | 5 | 45 |
| technical_support | 30 | 10 | 0 | 5 | 45 |
| **TỔNG** | **120** | **40** | **15** | **15** | **190** |