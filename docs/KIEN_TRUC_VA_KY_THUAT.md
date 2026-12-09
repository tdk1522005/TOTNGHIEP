# Kiến trúc và kỹ thuật của luồng hỗ trợ hosting qua Gmail

Tài liệu này mô tả agent Gmail và Web Ops của bản báo cáo cuối. Cấu hình dùng `jev-latest` qua TypeSafe, Qwen `qwen2.5:3b` trên Ollama, embedding hash, điều phối V2 và hosting HTTP localhost. [Hướng dẫn kiểm thử hiện hành](TEST_CAC_CA_CON_LAI.md)

```text
Gmail → lọc thư và xác định khách → tách ý định và nhận diện đối tượng
      → tra kho tri thức → tạo kế hoạch và thực thi bước đủ điều kiện
      → soạn, kiểm chứng và gửi email phản hồi đầu
      → nhận Reply bổ sung hoặc quyết định trên Web Ops → thực thi tiếp và hậu kiểm
      → soạn và gửi email kết quả
```

## 1. Nhận thư và xác định khách hàng

- **Gmail API và OAuth** nhận thư bằng cơ chế polling. Launcher báo cáo đặt chu kỳ 3 giây sau mỗi vòng xử lý. Adapter đọc người gửi, tiêu đề, thân thư và dữ kiện luồng. Agent lọc thư từ địa chỉ tự động và dùng ID thư, nhãn Gmail và bản ghi outbox để tránh xử lý trùng. [Gmail adapter](../src/services/gmail_adapter.py) · [Launcher](../scripts/report_demo.py)
- **SQLite** tra email trong bảng khách hàng. Regex nhận diện tên miền, tên gói, mã bản sao và mốc thời gian. Tên miền được tra cùng chủ sở hữu để lấy instance hosting. Dữ kiện thiếu hoặc bản sao mơ hồ có thể đưa yêu cầu vào trạng thái chờ khách làm rõ. [Xử lý thư](../src/services/mail_pipeline.py) · [Trích đối tượng](../src/services/email_entities.py)
- **Nối thư bổ sung vào ca đang chờ.** Agent dùng `In-Reply-To` và, khi cần, `gmail_thread_id` của thư đi đã gửi để tìm một ca duy nhất của đúng người gửi và khách hàng. Khi ca có đúng một tác vụ kiểm tra website hoặc chọn bản sao đang chờ `customer_info`, agent trích phần khách vừa viết và bổ sung dữ kiện cho mục tiêu đó. Thư được liên kết với cùng `case_id`. Dữ kiện sai hoặc thiếu có thể giữ ca chờ. [Logic nối Reply](../src/services/mail_pipeline.py#L476) · [Ca 06 đã xác minh qua Gmail](TEST_CAC_CA_CON_LAI.md#ca-06-trả-lời-thư-hỏi-tên-miền)

## 2. Nhận diện một và nhiều ý định

- **Một ý định:** `classify_by_rules` đếm từ khóa và áp quy tắc ưu tiên để chọn nhóm mua hoặc tư vấn gói, hỗ trợ kỹ thuật, ngoài phạm vi, hoặc chưa xác định. Trong nhóm hỗ trợ, mã tiếp tục nhận diện thao tác cụ thể như sao lưu, khôi phục hoặc khởi động lại. [Luật phân loại](../src/services/intent_router.py#L109) · [Xử lý thư](../src/services/mail_pipeline.py#L423)
- **Nhiều ý định:** `split_email_segments` tách theo ranh giới câu, xuống dòng và dấu hiệu chuyển ý. `classify_segments` phân loại từng đoạn bằng luật. `merge_goals` gộp theo nhóm ý định, loại yêu cầu và, với nhánh hỗ trợ, theo thao tác và tập tên miền của từng đoạn. Khi thư tách được hai yêu cầu có thao tác hoặc website khác nhau, hệ thống giữ mục tiêu riêng. [Tách đoạn và gộp mục tiêu](../src/services/multi_intent.py)
- **Jev Choice:** agent gửi nội dung email để Jev tư vấn một nhãn tổng thể và ghi độ tin cậy cùng mức đồng thuận với các mục tiêu đã xác định. `JevMultiArm` rà soát nhóm ý định luật có thể bỏ sót. Chế độ Gmail của agent luôn bật chức năng này. [Tư vấn ý định](../src/services/mail_pipeline.py) · [Jev nhiều ý định](../src/services/jev_multi.py) · [Cấu hình agent](../src/runtime/agent.py)

**Ví dụ về mục tiêu và dữ kiện**

| Nội dung thư | Kết quả |
|---|---|
| “Nhờ hỗ trợ khôi phục dữ liệu cho shop-minh.vn từ bản sao bkp-seed-h1.” | Một mục tiêu `tech_support`. Bước trích xuất nhận thêm tên miền và mã bản sao. |
| “Website shop-minh.vn đang lỗi, nhờ kiểm tra. Ngoài ra, gói Hosting Pro giá bao nhiêu?” | Hai mục tiêu gồm hỗ trợ website và tư vấn giá (`inquiry`). |
| “Gói Hosting Pro giá bao nhiêu? Ngoài ra, tôi muốn đăng ký gói Hosting Basic.” | Hai mục tiêu cùng nhóm `order_purchase` với hành động `inquiry` và `purchase`. Đây là kết quả phân loại. Giá trị gói được trích ở bước sau. |
| “Khôi phục `shop-minh.vn`, kiểm tra trạng thái `shop-minh-vps.vn` và cho biết giá các gói hosting.” | Ca A của lượt Gmail cuối có ba mục tiêu. Khôi phục nhắm H1, kiểm tra nhắm H7, tra giá trả bốn gói. |

Trong trace Gmail, `intent_advisory.available` cho biết Jev có trả kết quả. `used` cho biết nhãn đạt ngưỡng tin cậy 0,7 và được giữ lại để đối chiếu. `advisory_agrees` cho biết nhãn này trùng ít nhất một nhóm do luật tìm được. [Ngưỡng Jev](../src/services/decisions.py#L197) · [Ghi trace](../src/services/mail_pipeline.py#L283)

**Jev nhận diện nhiều ý định trong nhánh đánh giá.** Nhánh A hỏi ba câu Noul riêng trên cả thư trong một lượt gọi và giữ mọi nhóm có điểm từ 0,7. Nhánh B tách đoạn bằng luật rồi dùng Choice để lấy một nhãn cho mỗi đoạn, cũng gom các câu hỏi vào một lượt gọi. Nhánh AB hợp nhất hai tập nhãn từ hai lượt gọi. Trên 34 email nhiều ý định của bộ đánh giá, AB khớp toàn bộ tập nhãn ở 28 email. Kết quả của `JevMultiArm` là tập nhóm ý định. Tạo mục tiêu cho từng website và thao tác vẫn thuộc bước tách yêu cầu và trích đối tượng của agent. [Mã JevMultiArm](../src/services/jev_multi.py#L89) · [Báo cáo đánh giá](../data/dataset_2000/jev_multi_p8.json)

**Áp dụng trong Gmail.** Agent đối chiếu tập nhãn Jev với luật trước khi tạo kế hoạch. Khi Jev phát hiện thêm nhóm mua gói và thư có câu hỏi giá rõ ràng về gói đang bán hoặc toàn catalog, agent có thể bổ sung mục tiêu tư vấn chỉ đọc. Gợi ý ngoài phạm vi thiếu căn cứ bị bỏ qua. Các gợi ý còn mơ hồ có thể dẫn đến câu hỏi làm rõ. Trace `intent_multi` ghi phần chênh lệch, mục tiêu được thêm và câu hỏi còn mở. Mỗi câu Choice của nhánh B chỉ đọc đoạn được chỉ định. [Agent rà soát ý định](../src/services/mail_pipeline.py) · [Mã nhánh B](../src/services/jev_multi.py)

Trên 34 email nhiều ý định của bộ đánh giá ban đầu, bộ luật khớp đủ tập nhãn ở 6 email, nhánh A ở 15 và nhánh AB ở 28. Trên cả 95 email đánh giá, bộ luật đạt precision 96,0% và recall 75,2%. Nhánh AB đạt precision 89,8% và recall 95,3%. Đây là số đo thành phần trước khi tích hợp Gmail. [Kết quả từng mẫu](../data/dataset_2000/jev_multi_p8.json) · [Kết quả kiểm thử đầu cuối](TEST_CAC_CA_CON_LAI.md#bằng-chứng-lượt-gmail-30112026)

## 3. Kho tri thức và tìm kiếm

| Thành phần | Dữ liệu hoặc kỹ thuật |
|---|---|
| **KB1** | SOP mua gói và SOP hỗ trợ kỹ thuật. SOP là quy trình thao tác chuẩn. |
| **KB2** | Quy tắc bảo hành, mã chẩn đoán và ngưỡng cần phê duyệt. |
| **Chỉ mục** | `index.json` hiện có 34 đoạn từ các bản tài liệu đang hiệu lực. Mỗi đoạn có mã quy trình, phiên bản, mục và liên kết tới quy trình liên quan. |
| **Tạo truy vấn** | Mỗi mục tiêu tạo truy vấn từ nhóm ý định, thao tác và đối tượng đã trích. |
| **BM25** | Tìm theo từ khóa. Bộ tách từ chuẩn hóa chữ thường và dấu tiếng Việt. |
| **Tìm theo vector** | Tạo vector hash 64 chiều từ token, rồi so độ tương đồng cosine. Cấu hình khác hỗ trợ `nomic-embed-text` trên Ollama. |
| **RRF** | Reciprocal Rank Fusion hợp nhất thứ hạng BM25 và thứ hạng vector thành tối đa 10 ứng viên theo cấu hình mặc định. |
| **Jev Score** | Chấm điểm các ứng viên theo mức 0–9 để xếp hạng lại. Agent lấy tối đa 5 đoạn đứng đầu và có thể thêm 2 đoạn liên quan. Nếu Jev lỗi hoặc thiếu điểm, retriever dùng `weighted` và ghi lý do. |

Kho tri thức cung cấp ngữ cảnh quy trình và bằng chứng văn bản. SQLite và biên nhận cung cấp dữ kiện cụ thể như chủ website, bản sao V2/V3 và kết quả khôi phục. Luồng Gmail đọc chỉ mục JSON và tính điểm vector trong tiến trình. Script FAISS thuộc đường chạy riêng. [Chỉ mục](../data/kb_v2/index.json) · [Tạo chỉ mục](../scripts/build_kb_index.py) · [Retriever](../src/kb2/retriever.py) · [Hash embedding](../src/kb2/embeddings.py)

**Tạo chỉ mục.** Kho có 5 tài liệu Markdown. KB1 có 13 đoạn từ SOP mua gói và hỗ trợ. KB2 có 21 đoạn từ quy tắc bảo hành, chẩn đoán và phê duyệt. `registry.json` xác định bản nào đang được dùng. Script tạo chỉ mục lấy các bản đang hoạt động, tách theo tiêu đề `##` và giữ phần mở đầu riêng nếu có. Mỗi đoạn có mã, tên mục, phiên bản và liên kết tới các quy trình liên quan. `index.json` là chỉ mục mà agent nạp khi khởi động. [Danh mục tài liệu](../data/kb_v2/registry.json) · [Tách đoạn](../src/kb/store.py#L152)

**Ví dụ đã đối chiếu với ca khôi phục `case_1b92180680e6`.** Truy vấn của mục tiêu chứa `tech_support`, `restore`, `INST-H1`, `bkp-seed-h1` và câu khách đã viết. Chạy lại truy vấn cục bộ với đúng cấu hình `weighted` cho ra cùng kết quả như trace cũ. RRF chọn 10 ứng viên. Mục “Ngưỡng 4 - Khôi phục dữ liệu ghi đè” đứng thứ 2 ở BM25 và thứ 6 ở nhánh vector, nên điểm RRF là `1/(60+2) + 1/(60+6) ≈ 0,031281`. Sau `weighted`, mục này xếp thứ 2 và SOP “Bước 4 - Sao lưu và khôi phục” xếp thứ 3. “Phạm vi không bao gồm” của quy tắc bảo hành đứng đầu. Kết quả minh họa vì sao cần kiểm tra thứ hạng sau rerank và đọc đúng ngữ cảnh của từng đoạn. [Tạo truy vấn và ghi trace](../src/services/mail_pipeline.py#L153) · [RRF](../src/kb2/retriever.py#L171)

**Cách dùng kết quả tra cứu trong bản `DOANTOTNGHIEP`.** Agent rà soát ý định bằng Jev Multi-Intent rồi truy xuất cho từng mục tiêu. Với mục tiêu có SOP tương ứng, agent giới hạn các mục ứng viên theo nhóm và thao tác đã xác minh. BM25, cosine và RRF chọn ứng viên, sau đó Jev Score xếp hạng. Khi khách báo lỗi chung, mục SOP về đọc trạng thái có thể dẫn tới kế hoạch chỉ kiểm tra, còn mục SOP về chẩn đoán dẫn tới kế hoạch có tác vụ khởi động lại theo điều kiện. Các thao tác khách đã nêu rõ giữ nguyên phạm vi và điều kiện nghiệp vụ. Trace `retrieval[].routing` ghi mục SOP được chọn. [Mã ánh xạ SOP](../src/services/knowledge_routing.py)

Nếu Jev Multi-Intent hoặc Jev Score gặp lỗi ở bước xử lý bắt buộc, agent Gmail giữ thư để thử lại. Sau khi thực thi, Qwen soạn từ dữ kiện và biên nhận. Jev Noul vẫn đối chiếu một số câu trong bản nháp với đoạn đã tra và ghi kết quả để phân tích. [Mã xử lý thư](../src/services/mail_pipeline.py)

**Embedding ngữ nghĩa đã có trong bộ tra cứu.** `EmbeddingService` dùng tiền tố `search_query:` và `search_document:` với Nomic. Agent gửi các đoạn trong kho theo lô tới Ollama và giữ vector trong bộ nhớ của retriever trong tiến trình. Trace ghi nhà cung cấp và tên model đã dùng. Chế độ hash và chế độ Ollama dùng cùng BM25, RRF và nhánh rerank theo cấu hình. [EmbeddingService](../src/services/embedding_service.py) · [Hướng dẫn Nomic](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5#usage) · [API embedding theo lô](https://docs.ollama.com/api/embed)

**So sánh trên chỉ mục hosting.** Dùng cùng 28 câu tiếng Việt tự soạn được gắn nhãn đến đúng đoạn, một chỉ mục, tối đa 10 ứng viên và Jev Score giống nhau cho cả hai phương án. Kiểm tra thêm 19 câu cũ gắn nhãn cấp quy trình ở bước RRF. MRR@5 tính nghịch đảo thứ hạng của đoạn đúng trong top 5 rồi lấy trung bình, với điểm 0 khi đoạn đúng nằm ngoài top 5.

| Phép đo trên 28 câu | Hash | `nomic-embed-text:latest` |
|---|---:|---:|
| Đúng đoạn trong top 10 sau RRF | 18/28 | 18/28 |
| Đúng đoạn trong top 5 sau RRF | 15/28 | 15/28 |
| Đúng đoạn trong top 5 sau Jev Score | 11/28 | 7/28 |
| MRR@5 sau Jev Score | 0,2244 | 0,1262 |

Trên 19 câu cũ, cả hai đạt top 10 ở 19 câu và top 5 ở 18 câu sau RRF. Cả 56 lần xếp hạng trong phép đo Jev dùng Jev Score. Hash được giữ cho lượt Gmail vì bộ đánh giá này cho kết quả top 5 tốt hơn sau bước xếp hạng mà agent sử dụng. Kết luận áp dụng cho model Nomic đã thử và bộ câu hỏi này. [Bộ 28 câu](../data/kb_v2/eval_semantic_queries.json) · [Script so sánh](../scripts/eval_semantic_retrieval.py) · [Kết quả RRF](../data/kb_v2/embedding_comparison.json) · [Kết quả Jev](../data/kb_v2/embedding_comparison_jev.json)

## 4. Kiểm chứng và điều phối nghiệp vụ

Kiến trúc toàn module dùng **workflow theo mẫu, máy trạng thái tác vụ và worker xử lý sự kiện**. Engine là lõi dùng chung cho các luồng hosting. Agent Gmail đưa mục tiêu từ email vào engine. API V2 cũng có đường tạo ca từ văn bản hoặc mục tiêu có sẵn. Web Ops xem dữ liệu của ca và cung cấp các thao tác như duyệt hoặc xác nhận thanh toán demo. [Agent Gmail](../src/runtime/agent.py) · [API V2](../src/api/v2.py#L225) · [Web Ops](../src/web/ops.py)

```text
Gmail / API V2 → Ca + các mục tiêu → Compiler + mẫu workflow
                                         ↓
                       SQLite lưu phiên bản kế hoạch và tác vụ
                                         ↓
Web Ops / sự kiện nghiệp vụ → Worker → Engine → Action nghiệp vụ
                                         ↑              ↓
                                  Trạng thái ← Biên nhận + hậu kiểm
                                         ↓
                                   Web Ops / Outbox
```

| Mẫu workflow | Nhánh nghiệp vụ và cách điều phối |
|---|---|
| `hosting_order_v1` | Hỏi giá chỉ đọc catalog. Mua gói đọc giá, tạo đơn và chờ trạng thái `paid` trước khi cấp hosting. Bước tạo đơn có thể chờ duyệt nếu chạm ngưỡng nghiệp vụ. |
| `hosting_support_v1` | Kiểm tra site và chẩn đoán. Nhánh khởi động lại có điều kiện và lịch hậu kiểm. Nhánh nâng gói theo quota tạo đơn khi điều kiện đạt, chờ thanh toán và chờ nhân viên duyệt nâng trước khi thay gói. |
| `hosting_backup_v1` | Sao lưu chạy kiểm tra website rồi tạo bản sao. Khôi phục chọn bản sao trước khi chờ duyệt, tạo bản an toàn, ghi đè dữ liệu local và hậu kiểm. |
| `hosting_account_v1` | Xử lý yêu cầu thay đổi mật khẩu quản trị theo tài khoản khách. V2 thêm tác vụ hậu kiểm thay đổi. |

Engine gọi các thao tác thông qua `ActionRegistry`. Mỗi handler thực hiện logic đọc hoặc ghi tương ứng. Lớp backend của hosting có các chế độ mô phỏng qua DB, HTTP localhost và VPS qua SSH. Lượt demo hiện tại dùng HTTP localhost. Đường xác nhận thanh toán trên Web Ops dùng dữ liệu demo. [Các mẫu workflow](../src/workflows/templates.py#L166) · [Đăng ký action](../src/workflows/actions.py#L112) · [Backend hosting](../src/business/vps_backend.py#L65) · [Xác nhận thanh toán](../src/web/ops.py#L266)

- **SQLite lưu trạng thái điều phối:** `cases` là hồ sơ, `goals` là các mục tiêu trong hồ sơ, `plans` lưu phiên bản kế hoạch, `tasks` lưu trạng thái từng bước, `events` và `approvals` lưu dữ liệu để tiếp tục, `action_receipts` lưu bằng chứng đã thực thi, `escalations` lưu việc cần người xử lý, và `outbox` lưu email chờ gửi. Engine có cơ chế chống lặp bằng mã sự kiện và khóa hành động cho các thao tác áp dụng. [Schema](../src/storage/migrations/001_initial.sql) · [Escalation](../src/storage/migrations/004_escalations.sql)
- **Worker tiếp tục từ trạng thái đã lưu:** xử lý sự kiện chưa áp dụng và chạy tác vụ đến hạn. Ví dụ có `approval.decided`, `payment.paid` và `identity.verified`. Với Reply Gmail đủ điều kiện, `MailProcessor` bổ sung dữ kiện vào đúng mục tiêu qua `resume_with_customer_info`, rồi chạy các tác vụ đủ điều kiện của cùng ca. [Worker](../src/worker.py#L26) · [Logic tiếp tục ca Gmail](../src/services/mail_pipeline.py#L508) · [Tiếp tục khi có dữ kiện](../src/workflows/engine.py#L583)
- **Hậu kiểm restart trên bản báo cáo:** Hosting localhost hỗ trợ kiểm tra HTTP sớm. Launcher đặt cửa sổ theo dõi mặc định 30 giây. Hệ thống chốt theo kết quả HTTP và biên nhận tác vụ. [Launcher](../scripts/report_demo.py) · [Kết quả restart qua Gmail](TEST_CAC_CA_CON_LAI.md#bằng-chứng-lượt-gmail-30112026)

- **Workflow V2:** compiler chọn mẫu quy trình theo mục tiêu rồi tạo danh sách tác vụ có quan hệ phụ thuộc. Engine chạy tác vụ đủ điều kiện, chờ duyệt, thông tin khách, thanh toán hoặc thời điểm phù hợp, và thử lại có giới hạn với lỗi tạm thời. SQLite lưu trạng thái tác vụ và biên nhận thực thi. [Compiler](../src/workflows/compiler.py) · [Engine](../src/workflows/engine.py)
- **Web Ops:** giao diện HTML/JavaScript lấy dữ liệu từ FastAPI, hiển thị tác vụ, phiếu duyệt, biên nhận và email. Khi nhân viên bấm duyệt hoặc từ chối, API ghi quyết định và sự kiện `approval.decided`. Worker áp sự kiện để tiếp tục hoặc dừng nhánh đang chờ. [Web Ops](../src/web/ops.py#L190) · [Giao diện](../data/web/ops.html)
- **Khôi phục:** kiểm tra site → tìm bản sao → khóa đích trên phiếu theo website, mã bản, phiên bản kế hoạch và SHA-256 → chờ duyệt. Duyệt hợp lệ tạo bản an toàn trước khi thay dữ liệu website local. Hậu kiểm yêu cầu HTTP 200 và hash của dữ liệu đang phục vụ khớp bản đã duyệt. Từ chối giữ nguyên dữ liệu. Yêu cầu “quay lại trước lần khôi phục vừa rồi” dựa trên biên nhận của đúng khách và website để tìm bản an toàn. [Mẫu khôi phục](../src/workflows/templates.py#L123) · [Hành động hosting](../src/workflows/actions.py) · [Dữ liệu website local](../src/business/local_site_data.py)

**Lập kế hoạch.** Mỗi mục tiêu có thao tác và đối tượng đã trích từ thư. Compiler chọn mẫu workflow bằng luật, rồi sinh các tác vụ có mã riêng, thứ tự phụ thuộc và điều kiện tương ứng. Một ca có thể chứa nhiều mục tiêu. Mỗi mục tiêu tạo một nhánh, sau đó các nhánh được lưu chung theo phiên bản kế hoạch của ca. Ví dụ, mục tiêu hỏi giá chỉ tạo `hosting.plan.lookup`. Mục tiêu khôi phục tạo chuỗi kiểm tra site → chọn bản sao → khôi phục → hậu kiểm. Phiếu duyệt phát sinh khi tác vụ khôi phục chạy đến bước kiểm tra quyền ghi đè. [Compiler](../src/workflows/compiler.py#L79) · [Lưu kế hoạch](../src/workflows/engine.py#L72)

**Điều phối.** Engine đọc kết quả bước trước và chỉ cho tác vụ tiếp tục khi đủ điều kiện. Nếu đang chờ duyệt, thông tin khách hoặc đến hạn, lý do chờ được lưu trong SQLite. Nếu điều kiện sai, bước tương ứng có thể được bỏ qua. Nếu tác vụ trước bị từ chối hoặc thất bại, engine chặn những bước phụ thuộc theo trạng thái của tác vụ đó. Với lỗi được đánh dấu tạm thời, engine có thể hẹn chạy lại theo giới hạn cấu hình. Web Ops ghi sự kiện, worker áp sự kiện và cho engine chạy các tác vụ vừa đủ điều kiện. [Kiểm tra điều kiện](../src/workflows/engine.py#L94) · [Worker](../src/worker.py#L26)

| Ca đã lưu | Kết quả đối chiếu SQLite |
|---|---|
| `case_1b92180680e6` | Bản `V2` được chọn và duyệt trên phiên bản kế hoạch 1. Bốn tác vụ đều thành công, có bốn biên nhận. Hậu kiểm `SUCCESS`, ca `completed`. |
| `case_d695ba2fa364` | Bản `V3` được chọn và bị từ chối trên phiên bản kế hoạch 1. Hai bước đầu có biên nhận đọc. Tác vụ khôi phục và hậu kiểm phụ thuộc đều `rejected`. Ca tổng ở `partial` vì hai bước đầu đã thành công. |

Jev hỗ trợ nhận diện ý định và tra cứu ở các bước trước. Qwen soạn thư theo trạng thái đã ghi. Việc chọn mẫu kế hoạch, kiểm tra phiếu và gọi thao tác hosting do compiler, engine và các hàm xử lý nghiệp vụ thực hiện. [Mẫu tác vụ](../src/workflows/templates.py) · [Xử lý quyết định](../src/workflows/engine.py#L501)

## 5. Soạn, kiểm chứng và gửi email

- **Skill phản hồi** là file Markdown trong `data/skills`, quy định dữ kiện bắt buộc và nội dung phù hợp với tình huống. Agent chọn skill theo trạng thái tác vụ. Ví dụ có skill chờ thông tin, chờ duyệt, hỗ trợ kỹ thuật, kết quả xử lý và ngoài phạm vi. [Các skill](../data/skills) · [Chọn skill](../src/services/email_skills.py#L260)
- **Qwen `qwen2.5:3b` qua Ollama** nhận skill và dữ kiện đã thu thập để trả bản nháp có cấu trúc. Với `restore_status`, Qwen chọn một câu dẫn hoặc câu kết trong ba câu được phép rồi chọn vị trí. Agent chèn nguyên văn phần nghiệp vụ từ biên nhận. Cơ chế này áp dụng ở email phản hồi đầu và email kết quả khôi phục. [Skill khôi phục](../data/skills/restore_status.md) · [Soạn bằng model](../src/services/email_skills.py#L389)
- **Kiểm chứng bản nháp:** mã kiểm tra mã dữ kiện, con số, chỗ điền còn sót, và kiểm tra riêng câu được phép ở thư khôi phục. Bước này quyết định dùng bản nháp Qwen hay mẫu thay thế. Trong email phản hồi đầu, **Jev Noul** chấm từng câu có `fact_id` theo đoạn tra từ kho tri thức. Điểm Noul được ghi vào trace để đối chiếu. [Kiểm chứng bằng mã](../src/services/email_skills.py#L325) · [Jev Noul](../src/services/mail_pipeline.py#L228)
- **Outbox:** agent lưu thư chờ gửi vào SQLite, kiểm tra danh sách địa chỉ được phép nhận test, chống gửi trùng và gửi qua Gmail API. Email kết quả được tạo khi ca đạt trạng thái kết thúc phù hợp. Nhánh thư tự động, ngoài phạm vi hoặc thiếu dữ kiện có cách xử lý riêng tùy trạng thái. [Gửi thư](../src/services/outbox_dispatcher.py) · [Email kết quả](../src/runtime/agent.py#L177)

## 6. Bằng chứng để xác minh lượt test

| Điều cần xác minh | Trường cần xem |
|---|---|
| Jev trả kết quả phân loại | `intent_advisory.available=true`. `used` phản ánh nhãn có qua ngưỡng tin cậy. |
| Jev rà soát nhiều ý định | `intent_multi.available=true`. So sánh `rules_intents`, `model_intents`, `added_goals` và `needs_confirmation`. |
| Jev xếp hạng lại | `retrieval[].rerank.actual_arm=jev`. `weighted` kèm `fallback_reason` cho biết dùng nhánh thay thế. |
| Jev kiểm tra câu phản hồi đầu | `grounding_checks[]` có `fact_id`, `available`, `score` và `result` khi có câu đủ điều kiện. |
| Qwen soạn email | `draft` của phản hồi đầu và `result_draft` của kết quả có `actual_arm=llm`, `provider=ollama` và `model=qwen2.5:3b`. |
| Ba model được dùng đúng cấu hình | `model_check_reply` kiểm tra Jev Multi-Intent, Jev Score và Qwen ở phản hồi đầu của ca đã xử lý. `model_check_result` kiểm tra Qwen ở email kết quả. Terminal in `[model-check]` theo mã ca, gồm thành phần lỗi nếu có. |
| Nghiệp vụ đã thực thi | Đối chiếu phiếu duyệt, biên nhận thao tác, trạng thái từng tác vụ và HTTP/mã băm dữ liệu website. |

Lượt Gmail cuối ngày 30/11/2026 có 18 dấu vết xử lý thư vào xác nhận Jev Multi-Intent, Jev Score và Qwen `qwen2.5:3b`. Ca A `case_bc0ba15c0fbe` cho thấy kết quả kiểm tra và tra giá có thể trả trước duyệt, còn khôi phục V2 kết thúc sau khi Web Ops ghi quyết định và hậu kiểm đạt. [Bảng kết quả bản hiện hành](TEST_CAC_CA_CON_LAI.md#bằng-chứng-lượt-gmail-30112026)
