# ĐỒ ÁN TỐT NGHIỆP
## Xây dựng hệ thống hiểu, xác minh và điều phối yêu cầu doanh nghiệp tiếng Việt dựa trên Large Language Models

> Đề cương ban đầu. Phạm vi triển khai và công nghệ của module hosting đã kiểm thử đọc tại [Kiến trúc bản hiện hành](KIEN_TRUC_VA_KY_THUAT.md) và [Hướng dẫn kiểm thử Gmail](TEST_CAC_CA_CON_LAI.md).

---

## 1. Bài toán

### 1.1 Mô tả vấn đề

Doanh nghiệp Việt Nam tiếp nhận yêu cầu từ khách hàng qua nhiều kênh: email, Zalo, hotline, form web. Các yêu cầu này thường:
- Viết tắt, không chuẩn hóa
- Đa dạng về ngữ cảnh
- Rủi ro nghiệp vụ
- Cần xử lý thủ công

### 1.2 Mục tiêu

Xây dựng hệ thống tự động:
1. Hiểu yêu cầu tiếng Việt (intent, entities)
2. Xác minh thông tin với cơ sở dữ liệu
3. Điều phối xử lý theo quy trình nghiệp vụ
4. Hỗ trợ nhân viên duyệt/phê duyệt qua web dashboard

---

## 2. Phạm vi

### 2.1 4 Workflows xử lý:

1. **Thay đổi địa chỉ thanh toán** - Cập nhật địa chỉ thanh toán trong hợp đồng
2. **Yêu cầu xuất hóa đơn** - Xuất hóa đơn cho dịch vụ đã sử dụng
3. **Gia hạn hợp đồng** - Gia hạn hợp đồng dịch vụ
4. **Hỗ trợ kỹ thuật** - Hỗ trợ vấn đề kỹ thuật

### 2.2 Không thuộc phạm vi:
- Xử lý thanh toán trực tiếp
- Chatbot giao tiếp với khách hàng
- Tích hợp CRM/ERP thực tế
- Multi-language

---

## 3. Tech Stack

| Component      | Technology              |
|----------------|-------------------------|
| LLM            | Qwen 2.5 3B via Ollama  |
| Embedding      | Nomic Embed Text (768d) |
| Vector DB      | FAISS                   |
| Keyword Search | rank-bm25               |
| API            | FastAPI                 |
| Frontend       | React + Next.js         |
| Database       | JSON/SQLite (mock)      |

---

## 4. Experiments

| Experiment    | Mô tả              |
|---------------|--------------------|
| E0 (Baseline) | Rules-based only   |
| E1            | E0 + LLM           |
| E2            | E1 + RAG retrieval |
| E3            | E2 + Verification  |
| E4 (Full)     | E3 + Orchestration |
