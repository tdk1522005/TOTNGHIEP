---
name: project_thesis
description: Kiến trúc hệ thống đồ án - 5 step pipeline, knowledge base, trạng thái triển khai theo tuần
type: project
---

Đồ án tốt nghiệp: "Building and Evaluating a System for Understanding, Verifying, and Coordinating Vietnamese Business Requirements Based on Large Language Models."

> Ngữ cảnh đề cương ban đầu. Xem [checkpoint mới nhất](PROJECT_STATE.md) và [kiến trúc hosting hiện hành](docs/KIEN_TRUC_VA_KY_THUAT.md) để mô tả bản chạy Gmail cuối.

**Kiến trúc pipeline (5 bước):**
1. `InputStep` - tiếp nhận, chuẩn hóa text, tách PII, sinh request_id
2. `UnderstandingStep` - LLM phân loại intent (4 loại) + trích xuất entities
3. `RetrievalStep` - RAG: direct lookup + keyword + FAISS semantic search, trả evidence
4. `VerificationStep` - 5 lớp kiểm tra (format, grounding, DB existence, completeness, business constraints)
5. `OrchestrationStep` - điều phối state machine, routing theo SOP + approval rules

**4 workflows nghiệp vụ:** change_payment_address, request_invoice, renew_contract, technical_support.

**Knowledge base:** `data/sops/*.json` (4 SOP, mỗi SOP có steps + required_fields), `data/rules/business_rules.json` (validation_rules / business_constraints / approval_rules), `data/mock/*.json` (3 khách hàng, 5 hợp đồng, 4 hóa đơn).

**Dataset:** 136 mẫu đã gán nhãn GT trong `data/dataset_labeled.json`; split 70/30 trong `data/splits.json`. FAISS index 28 vectors, 768 chiều tại `data/faiss_index/`.

**Lộ trình tuần (theo checklist Excel):** Tuần 1-2 data layer, 3-4 generator + data processing, 5 Ollama + Step 1-2, 6 Retrieval + Embedding + FAISS, 7 Verification, 8 Orchestration, 9 evaluation, 10 FastAPI + React frontend, 11-12 test + docs.

**How to apply:** Khi đề xuất giải pháp, bám kiến trúc 5-step này. File quan trọng: `src/models/request.py` (Pydantic models), `src/steps/`, `src/services/`.

**Vấn đề đã biết:** `understanding_step.py` có `completeness` trả về "unknown" vì LLM không trả field này — dự kiến xử lý ở verification step thay vì dựa vào LLM.

**Phát hiện quan trọng về LLM (qwen2.5:3b):** model có xu hướng "tự sửa" giá trị không có trong yêu cầu — đổi "Ngân hàng XYZ" thành "Vietcombank", hoặc suy ra `KH-001` từ `HD-001`. Vì vậy grounding check (so khớp giá trị entity với text gốc) là bắt buộc, không phải tuỳ chọn. Ngoài ra LLM không nhất quán tên entity (`account_number` vs `new_account_number`) → cần normalize tên field trước khi check.

**Lưu ý vận hành:** Ollama phải chạy (`ollama serve`) mỗi khi test. Script trong `src/steps/*.py` chạy bằng `python -m src.steps.<tên>` (không phải `python <file>`) vì dùng relative import.
