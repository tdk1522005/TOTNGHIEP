# Tuần 10 minh hoạ làm gì — và luồng xử lý từ tuần 1 đến bây giờ

Tài liệu này dùng để **tự giải thích trước khi trình bày cho thầy**. Đọc xong bạn sẽ trả lời được:
"Tuần 10 em làm cái gì, nó nối vào cái gì đã có, và bây giờ hệ thống chạy thế nào từ lúc nhận email đến lúc cấp website."

---

## Phần 0 — Đọc nhanh: tuần 10 nằm ở đâu

```
Tuần 1-8   Xây "xương sống" hệ thống           Tuần 9    Engine v2 (điều phối)   Tuần 10   Lớp nghiệp vụ hosting
                                              ────────────────────────────────────────────────────────────
Tuần 1-8: hiểu yêu cầu, tìm SOP, kiểm chứng   Tuần 9: biến yêu cầu thành     Tuần 10: làm nghiệp vụ THẬT
            (Input→Understanding→Retrieval→       task có trạng thái, chờ,        (đơn hàng, website, backup,
             Verification)                          retry, approval                duyệt, phê duyệt)
                     ↑                                    ↑                              ↑
                     └──────────── CHƯA NỐI ────────────┘                              │
                     ┌──────────── ĐÃ NỐI (tuần 9) ────────────────────────────────────┘
```

**Điểm mấu chốt:** Tuần 1-8 và tuần 9 là hai "khối" tách rời. Tuần 10 là tuần **bắt đầu nối chúng lại**, và là tuần **chuyển nghiệp vụ từ "giả lập" (PDFDesk) sang "thật" (hosting website)**.

---

## Phần 1 — Trước tuần 10: hệ thống đã có gì, và thiếu gì

### 1.1. Tuần 1-8: pipeline 5 bước (v1)

```
Email/chat khách
      │
      ▼
┌─────────────────────────────────────────────────────────┐
│ Step 1  Input                                             │  Chuẩn hoá Unicode, tạo request_id, gỡ PII
├─────────────────────────────────────────────────────────┤
│ Step 2  Understanding                                     │  LLM (qwen2.5:3b) → intent + entities
├─────────────────────────────────────────────────────────┤
│ Step 3  Retrieval                                         │  Tìm SOP liên quan (FAISS + BM25 giả)
├─────────────────────────────────────────────────────────┤
│ Step 4  Verification                                      │  5 lớp kiểm chứng
├─────────────────────────────────────────────────────────┤
│ Step 5  Orchestration                                     │  Điều phối, sinh câu trả lời
└─────────────────────────────────────────────────────────┘
      │
      ▼
ProcessedRequest + logs/audit.jsonl
```

**5 lớp kiểm chứng (Step 4)** — đây là điểm mạnh đã có từ tuần 7:

| Lớp | Kiểm tra | Ví dụ fail |
|---|---|---|
| format | JSON đúng schema, đủ trường | thiếu `intent` |
| grounding | mọi câu phải trace được về nguồn | LLM bịa giá 500k trong khi SOP ghi 450k |
| DB | entity có thật trong DB không | `customer_id: KH-999` không tồn tại |
| completeness | thiếu thông tin bắt buộc chưa | thiếu `plan_id` thì không báo giá được |
| rules | vi phạm nghiệp vụ không | email khách nói "đã thanh toán" nhưng DB chưa có `paid` |

**Điểm yếu của tuần 1-8:** Step 5 chỉ "trả lời", **không hành động**. Không tạo đơn, không cấp website, không restart server. Mọi thứ là bước 1-4 + câu trả lời văn bản.

### 1.2. Tuần 9: engine điều phối v2 (M1)

Đây là bước ngoặt quan trọng: **tách "trả lời" khỏi "hành động"**.

```
Yêu cầu đã hiểu  →  Goal  →  Compiler  →  WorkflowPlan (tasks)  →  Engine  →  Action thật
                    │         │                                            │         (ghi receipt)
                    │         └─ chọn template theo intent                  │
                    └─ mục tiêu cụ thể của khách                           └─ 11 trạng thái, chờ, retry, approval
```

**11 trạng thái của 1 task** (`src/models/v2.py`):

```
PENDING ──► READY ──► RUNNING ──┬─► SUCCEEDED          (xong, bất biến)
                │                 ├─► WAITING            (chờ khách / chờ tiền / chờ duyệt / chờ SLA)
                │                 ├─► RETRY_SCHEDULED    (lỗi tạm thời, có lịch thử lại)
                │                 ├─► FAILED             (lỗi không phục hồi)
                │                 └─► OUTCOME_UNKNOWN    (đã gửi lệnh, chưa biết kết quả)
                └─► SKIPPED / REJECTED / CANCELLED
```

**4 quy tắc bất di bất dịch** (ghi trong docstring của `src/workflows/engine.py`):

1. `approved` **KHÔNG** có nghĩa `completed` — chỉ khi có receipt + hậu điều kiện đúng mới báo xong.
2. Event được ghi **TRƯỚC** khi xử lý (event đến trước khi task vào WAITING không bị mất).
3. `SUCCEEDED` là **bất biến** — sửa yêu cầu không đưa action đã thành công về PENDING.
4. Lỗi không phục hồi: giữ kết quả đã thành công, báo partial — **không rollback**.

**Cái vẫn thiếu sau tuần 9:** engine biết cách *điều phối*, nhưng **chưa có nghiệp vụ hosting nào để điều phối**. Action trong allowlist lúc đó vẫn là của lớp PDFDesk (`license.issue`, `device.transfer`...) — tức là "cấp giấy phép phần mềm", "chuyển máy", không phải "cấp website".

### 1.3. Bản chốt đầu tuần 10 — thầy nói đổi domain

Đề tài gốc (tuần 1-8) là **PDFDesk**: phần mềm quản lý giấy phép, mua/bán license, chuyển máy.

Cuối tuần 9, thầy góp ý: *"gom độ phủ xuống, quan trọng là hỗ trợ điều phối xử lý được; giới hạn thao tác, tránh biến thành đồ án quản trị máy chủ"*.

Bạn + thầy chốt: **đổi domain sang chuỗi hosting website**. Lý do ghi trong `PROJECT_STATE.md`:
- `data/mock/contracts.json` sẵn đã có `service_type: cloud_hosting` → tái dùng ~90-95% mock data.
- Hosting cho **workflow đa dạng hơn**: vừa bán hàng (order → payment → cấp), vừa hỗ trợ (check → restart), vừa dữ liệu (backup/restore), vừa cần duyệt người (5 ngưỡng).
- Rào "không quản trị máy chủ": mọi action chỉ là `SELECT`/`UPDATE` trên bảng SQLite, **không SSH, không cấu hình server**.

---

## Phần 2 — Tuần 10 làm gì: 4 công đoạn H1-H4

Tuần 10 chia làm **2 bước**, đều đã xong:

```
TUẦN 10 BƯỚC 1 (đã xong 03/11)          TUẦN 10 BƯỚC 2 (đã xong 06/11)
─────────────────────────────           ──────────────────────────────
Lớp NGHIỆP VỤ hosting                 Nối lớp nghiệp vụ vào ENGINE
(có dữ liệu riêng, chưa động vào)     (cho phép engine gọi được)
    │                                          │
    ▼                                          ▼
H1-H4 + 18 test                          7 action + 3 template
                                         + 11 test + 3 demo
    │                                          │
    └──────────────► HỘI ĐỘNG ◄───────────────┘
```

### 2.1. BƯỚC 1 — Lớp nghiệp vụ hosting (5 file MỚI, 0 file cũ bị sửa)

Nguyên tắc: **thêm bảng mới, không đổi tên bảng cũ**. Lý do: giữ 49 test cũ xanh (làm nhóm đối chứng E0 cho ablation tuần 13), và không phá DB đang chạy.

| File | Nội dung |
|---|---|
| `src/storage/migrations/002_hosting.sql` | 6 bảng mới: `contracts`, `invoices`, `hosting_plans`, `site_instances`, `backups`, `site_domains` |
| `src/business/hosting_policy.py` | 4 gói dịch vụ + **5 ngưỡng duyệt** + 7 mã chẩn đoán + giới hạn thao tác |
| `src/business/hosting.py` | `HostingService`: quote / quote_upgrade / inspect / diagnose / restart+settle / take_backup / restore / create_order / issue_instance / approval_reason |
| `src/seed_hosting.py` | 7 website fixture, mỗi cái ứng với 1 tình huống chẩn đoán |
| `tests/unit/test_hosting.py` | 18 test |

**4 gói dịch vụ** (từ `hosting_policy.py`):

| Mã | Tên | Giá | Kỳ hạn | Dung lượng | Số site |
|---|---|---|---|---|---|
| `HOST-BASIC` | Basic | 150.000/th | 30 ngày | 20 GB | 1 |
| `HOST-PRO` | Pro | 450.000/th | 90 ngày | 100 GB | 3 |
| `HOST-BUSINESS` | Business | 1.200.000/th | 180 ngày | 300 GB | 10 |
| `HOST-VPS` | VPS | 3.500.000/th | 365 ngày | 1000 GB | 50 |

**5 ngưỡng phải có người duyệt** (đây là "xương sống" của đề tài — chứng minh hệ thống phân biệt được việc tự làm và việc cần người):

| # | Ngưỡng | Mã lỗi | Vì sao cần duyệt |
|---|---|---|---|
| 1 | Gói VPS **hoặc** kỳ hạn ≥ 12 tháng | `PLAN_VPS_OR_LONG_TERM` | rủi ro tài chính lớn, cam kết dài |
| 2 | Nâng gói chênh lệch > 2.000.000/tháng | `UPGRADE_DIFF_ABOVE_THRESHOLD` | nâng gói đắt tiền, cần người xác nhận |
| 3 | Gia hạn ≥ 24 tháng | `RENEW_ABOVE_24_MONTHS` | cam kết dài, rủi ro thu hồi |
| 4 | `backup.restore` (ghi đè dữ liệu) | `RESTORE_DESTRUCTIVE` | **LUÔN** phá hủy dữ liệu đang chạy |
| 5 | Đổi phương thức thanh toán trước hạn ≥ 30 ngày | `PAYMENT_CHANGE_WITHIN_WINDOW` | rủi ro thu hồi doanh thu |

**7 mã chẩn đoán** — bảng tra cứu "chẩn đoán → hành động":

| Mã | Nghĩa | Hệ thống làm gì |
|---|---|---|
| `UNKNOWN_CONTRACT` | không tìm thấy hợp đồng | hỏi khách |
| `EXPIRED` | hợp đồng hết hạn | hỏi khách |
| `QUOTA_EXCEEDED` | hết dung lượng | **sinh nhánh nâng gói** (tương đương `DEVICE_LIMIT` cũ) |
| `ALREADY_ACTIVE` | website đang chạy tốt | không làm gì / chỉ báo cáo |
| `ELIGIBLE` | sẵn sàng xử lý | hành động |
| `SSL_EXPIRED` | chứng chỉ SSL hết hạn | restart |
| `DOWN_AFTER_RESTART` | restart xong vẫn down | restart / báo lỗi |
| `IN_RESTART_WINDOW` | đang trong cửa sổ restart | **chờ** |

**7 website fixture** (`seed_hosting.py`) — mỗi cái ứng với 1 tình huống:

| Mã | Khách | Tình huống | Chẩn đoán ra |
|---|---|---|---|
| `INST-H1` | KH-001 | bình thường | `ALREADY_ACTIVE` |
| `INST-H2` | KH-002 | quota 100% | `QUOTA_EXCEEDED` → nhánh nâng gói |
| `INST-H3` | KH-003 | SSL hết hạn | `SSL_EXPIRED` |
| `INST-H4` | KH-004 | đang restart | `IN_RESTART_WINDOW` → chờ |
| `INST-H5` | KH-005 | restart xong vẫn down | `DOWN_AFTER_RESTART` |
| `INST-H6` | KH-006 | hợp đồng hết hạn | `EXPIRED` |
| `INST-H7` | KH-001 | restart vừa xong 0 ngày | `RESTART_COOLDOWN_ACTIVE` → terminal error |

**2 cơ chế làm "nhánh chờ" THẬT (không giả lập):**

1. **Restart có SLA 5 phút.** `restart()` → website chuyển `restarting`, đặt `restart_ready_at = now + 5p`. Chưa qua SLA thì `settle_restart()` trả `SLA_NOT_ELAPSED`. Nhờ vậy nhánh "chờ" là hiện thực, không phải mô phỏng bằng `sleep`.
2. **Kết quả restart phụ thuộc `outcome_seed`** (case_id + mốc) → cùng đầu vào cho cùng kết quả → **tái lập được**, ghi được vào receipt để thầy kiểm chứng.

### 2.2. BƯỚC 2 — Nối vào engine (5 file ĐÃ SỬA + 1 file test MỚI)

Đây là bước biến "lớp nghiệp vụ tĩnh" thành "hệ thống biết hành động".

**7 action hosting** (đăng ký vào `ActionRegistry`):

| Action | Loại | Viết/Đọc | Làm gì |
|---|---|---|---|
| `hosting.plan.lookup` | read | đọc | đọc catalog gói + giá từ DB |
| `hosting.site.check` | read | đọc | inspect + **chẩn đoán** (đọc trạng thái thật trong DB) |
| `hosting.service.restart` | write | ghi | gửi lệnh restart (có SLA) → chờ → chốt |
| `hosting.backup.take` | write | ghi | tạo bản sao lưu (1 lần/24h, giữ 7 bản) |
| `hosting.backup.restore` | write | ghi | khôi phục — **luôn cần duyệt** |
| `hosting.order.create` | write | ghi | tạo đơn (giá lấy từ catalog) |
| `hosting.site.issue` | write | ghi | cấp website cho đơn **đã thanh toán** |

**3 template workflow** (`src/workflows/templates.py`):

```
hosting_order_v1:     plan.lookup → order.create → site.issue (chờ paid event)
hosting_support_v1:   site.check → [restart (gate theo chẩn đoán)] → site.check
                                → [order.create (chỉ khi QUOTA_EXCEEDED)]
                                → [backup.take → backup.restore (nếu có yêu cầu restore)]
hosting_backup_v1:    site.check → backup.take → [backup.restore]
```

**Định tuyến 2 lớp** (phương án A, tạm thời): `_is_hosting_goal()` trong `compiler.py` — goal nào nói về hosting thì đi workflow hosting, còn lại đi workflow cũ.

**3 quyết định kỹ thuật đáng chú ý nhất của BƯỚC 2:**

#### (i) `next_attempt_at` — tách "chờ" khỏi "retry"

Đây là chỗ tôi **mắc bug thật khi test** và đã sửa. Giải thích để bạn hiểu vì sao:

- `RETRY_SCHEDULED` là cho **lỗi tạm thời** (DB chết, network lỗi) → engine thử lại.
- Restart SLA 5 phút **KHÔNG phải lỗi** — nó là hậu điều kiện chưa tới hạn.

Nếu dùng chung `RETRY_SCHEDULED`, chuyện này sẽ xảy ra:

```
t=0     task gửi lệnh restart → website = restarting, next_attempt = t+60s (retry)
t=60s   engine thử lại → handler gọi restart() LẦN 2
        → restart_allowed() thấy vừa restart 60s trước < 24h
        → RESTART_COOLDOWN_ACTIVE → task FAILED ❌
```

Website lẽ ra đã lên được sau 5 phút, nhưng hệ thống báo lỗi. **Sửa:** thêm field `next_attempt_at` vào `HandlerOutcome`; task chờ SLA → trạng thái `WAITING` + mốc hẹn giờ; khi clock qua mốc → task chạy lại → handler **chốt** (`settle_restart`) chứ không gửi lệnh mới.

```
t=0     task gửi lệnh restart → website = restarting, receipt ghi ngay, task = WAITING (ready_at = t+5p)
t=5p+   clock qua mốc → task → READY → handler thấy status='restarting' → CHỐT → active ✅
```

#### (ii) Approval 2 con dấu chạy thật

`approvals` table có 2 trường khóa: `plan_revision` + `arguments_hash`. Bước 2 làm chúng **có tác dụng thật** trong `_approved_approval_for()`:

```sql
SELECT approval_id FROM approvals
WHERE case_id = ? AND decision = 'approved'
  AND plan_revision = ?        -- phải khớp revision kế hoạch hiện tại
  AND arguments_hash = ?       -- phải khớp hash(instance_id, backup_id)
```

- Khách đổi yêu cầu → revision tăng → **approval cũ không dùng được**.
- Đổi website hoặc đổi bản backup → hash khác → **approval cũ không dùng được**.

Test chứng minh: `test_H4_approval_hash_mismatch_is_not_reused` — sửa `arguments_hash` thành `deadbeef` → restore **không** chạy.

#### (iii) Nhánh nâng gói chỉ khi `QUOTA_EXCEEDED`

- **Restart** là hành động *chữa bệnh* → hợp lý mọi khi có lỗi → gate theo chẩn đoán.
- **Nâng gói** là hành động *kinh doanh* → tốn tiền khách → **chỉ** khi hết dung lượng.

Nếu không tách, hệ thống sẽ đề nghị nâng gói cho khách chỉ bị lỗi SSL — sai và mất tiền.

### 2.3. Kết quả BƯỚC 2 (đã verify trên máy bạn)

| Hạng mục | Kết quả |
|---|---|
| Test toàn bộ | **78 passed, 3 skipped** |
| 49 test PDFDesk cũ | không vỡ |
| 18 test hosting (BƯỚC 1) | không vỡ |
| 11 test workflow mới | xanh |
| 9 demo (6 cũ + 3 hosting) | chạy sạch |

---

## Phần 3 — Minh hoạ luồng xử lý từ đầu đến bây giờ

### 3.1. Luồng đầy đủ (nhìn từ góc "một email của khách")

```
  KHÁCH GỬI EMAIL: "Tôi muốn nâng gói HOST-BASIC lên HOST-PRO, website của tôi đã đầy dung lượng"
     │
     ▼
┌───────────────────────────────────────────────────────────────────────────┐
│ TUẦN 1-8: HIỂU + KIỂM CHỨNG (pipeline v1)                                │
│                                                                            │
│  Step 1 Input        chuẩn hoá, request_id, gỡ PII                        │
│  Step 2 Understanding intent=tech_support, entities={instance_id, plan_id}│
│  Step 3 Retrieval    tìm SOP hosting trong KB                             │
│  Step 4 Verification 5 lớp: format→grounding→DB→completeness→rules      │
│         └─ "đầy dung lượng" là lời khách nói, chưa phải fact              │
│            → phải hỏi DB: quota_used_pct = 100% mới kết luận             │
└───────────────────────────────────────────────────────────────────────────┘
     │
     ▼
┌───────────────────────────────────────────────────────────────────────────┐
│ TUẦN 9-10: ĐIỀU PHỐI (engine v2)                                        │
│                                                                            │
│  IntentRouter ──rules/Jev──► intent = tech_support                       │
│         │                                                                  │
│         ▼                                                                  │
│  Compiler: _is_hosting_goal()? ──► template hosting_support_v1           │
│         │  (có plan_id HOST-* → hosting; nếu không → PDFDesk)            │
│         ▼                                                                  │
│  WorkflowPlan (task + điều kiện):                                        │
│    task1 site.check          (luôn chạy)                                  │
│    task2 service.restart     (gate: QUOTA_EXCEEDED|SSL_EXPIRED|DOWN_...)  │
│    task3 site.check          (kiểm tra lại sau restart)                   │
│    task4 order.create        (gate: QUOTA_EXCEEDED → nâng gói)            │
│         │                                                                  │
│         ▼                                                                  │
│  Engine chạy task → ActionRegistry → HostingService → DB thật             │
│         │                                                                  │
│         ▼                                                                  │
│  Receipt ghi lại (bằng chứng) + TaskState cập nhật                        │
└───────────────────────────────────────────────────────────────────────────┘
     │
     ▼
┌───────────────────────────────────────────────────────────────────────────┐
│ TUẦN 11-12 (CHƯA LÀM): PHẢN HỒI KHÁCH                                  │
│                                                                            │
│  6 skills Markdown → soạn email có ràng buộc                             │
│  + grounding check: mọi câu phải map về ≥1 fact đã kiểm chứng           │
│  + cấm tự thêm giá/hạn                                                   │
└───────────────────────────────────────────────────────────────────────────┘
```

### 3.2. Ví dụ cụ thể: email "nâng gói" đi qua hệ thống

Trace **từng bước** với dữ liệu thật (`KH-002`, `INST-H2` — quota 100%):

| Bước | Thành phần | Input | Output | Nơi lưu bằng chứng |
|---|---|---|---|---|
| 1 | InputStep | text thô | `request_id`, text chuẩn hoá | `messages` table |
| 2 | IntentRouter | text | `intent=tech_support` (rules) hoặc Jev | `jev_reason` nếu fallback |
| 3 | Understanding | text | `entities={instance_id: INST-H2, plan_id: HOST-PRO, from_plan_id: HOST-BASIC}` | `goals` table |
| 4 | Compiler | goal | `hosting_support_v1` + 4 task + điều kiện | `plans` table (revision 1) |
| 5 | Engine: task1 | `hosting.site.check` | `diagnosis=QUOTA_EXCEEDED` (đọc `quota_used_pct=100` trong DB) | receipt `rcp_...` |
| 6 | Engine: task2 | gate `QUOTA_EXCEEDED` ✅ | `hosting.service.restart` → website=`restarting`, `ready_at=+5p` | receipt ghi ngay (đã gửi lệnh) |
| 6b | task2 chờ | `next_attempt_at` | task = `WAITING` | `tasks.next_attempt_at` |
| 7 | Engine: task4 | gate `QUOTA_EXCEEDED` ✅ | `hosting.order.create` → đơn 300.000 (chênh lệch PRO−BASIC) | receipt `rcp_...` |
| 8 | task3 | `hosting.site.issue` | đơn chưa paid → `WAITING` (reason=`payment`) | `tasks.wait_reason` |
| 9 | *(tuần 11)* | skill email | "Quý khách đã đăng ký nâng gói PRO, đơn XXX, số tiền 300.000đ..." | `logs/audit.jsonl` |

**Điểm hay nhất của luồng này:** ở bước 5, hệ thống **không tin lời khách** rằng "đã đầy dung lượng" — nó đọc `quota_used_pct` trong DB rồi mới kết luận. Và ở bước 8, email khách nói "chuyển khoản rồi" cũng **không** giúp được: chỉ `payment.paid` event hợp lệ mới thôi cấp website.

### 3.3. Bảng "trạng thái nghiệp vụ" — điểm khác biệt cốt lõi so với tuần 1-8

| | Tuần 1-8 (v1) | Tuần 9-10 (v2) |
|---|---|---|
| Đơn vị | câu trả lời văn bản | **task có trạng thái** |
| Hành động | không có | 7 action hosting ghi DB thật |
| Bằng chứng | log text | **receipt** (mỗi action 1 receipt) |
| Chờ | không có khái niệm | 4 lý do chờ riêng: `customer_info`/`payment`/`approval`/`dependency` |
| Duyệt | "quyết định duyệt" trong text | **approval có revision + arguments_hash**, chỉ dùng đúng phiên bản |
| Lỗi | trả về câu lỗi | phân biệt **retry được** vs **terminal**, không rollback thành công đã có |
| Tái lập được | không | cùng seed + cùng clock → cùng kết quả (`outcome_seed`) |

### 3.4. Timeline "đã có gì / chưa có gì"

```
TUẦN 1  ├─ cấu trúc dự án, git, mock DB (KH/HD/INV), 4 SOP, business rules
TUẦN 2  ├─ JSON Schema, SOP documents, business rules
TUẦN 3  ├─ scenario matrix, generator
TUẦN 4  ├─ dataset v1 (136 mẫu), dedup, gán nhãn, chia train/test 70/15/15
TUẦN 5  ├─ Ollama (qwen2.5:3b + nomic-embed-text), InputStep, UnderstandingStep v1
TUẦN 6  ├─ embedding service, FAISS index, RetrievalStep v1 (hybrid — CẦN SỬA)
TUẦN 7  ├─ VerificationStep v1 (5 lớp kiểm chứng)          ← điểm mạnh
TUẦN 8  ├─ OrchestrationStep v1 (chỉ trả lời, chưa hành động)
TUẦN 9  ├─ Pipeline 5 bước + AuditLogger + FastAPI
         ├─ Engine điều phối v2: 11 trạng thái, receipt, approval+revision, worker  ← M1
         ├─ API v2: /orchestration/*, /traces, /metrics, /events/payment, /intent/route
         ├─ Demo CLI 6 kịch bản
         ├─ Jev thật: JevClient (choice/noul/score) + JevArm + IntentRouter
TUẦN 10 ├─ BƯỚC 1: lớp nghiệp vụ hosting H1-H4 (6 bảng mới, 4 gói, 5 ngưỡng duyệt,
         │        7 fixture, 18 test)                                    ← XONG 03/11
         ├─ BƯỚC 2: 7 action + 3 template + định tuyến 2 lớp + chờ-SLA +
         │        11 test + 3 demo                                        ← XONG 06/11
TUẦN 11 ├─ ⬜ H5: multi-intent (N goal/email) + KB v2 3 tầng + retrieval v2 (recall@5≥0.85)
TUẦN 12 ├─ ⬜ 6 skills email + dataset 2000
TUẦN 13 ├─ ⬜ E0-E4 + arm Jev + bootstrap CI + ablation + error analysis
TUẦN 14-15 ⬜ luận văn + demo + slide bảo vệ
```

### 3.5. "Tuần 10 chứng minh được điều gì" — 5 câu trả lời cho thầy

1. **"Hệ thống có thực sự hành động chứ không chỉ trả lời?"** → Có. Demo 7: tạo đơn thật trong DB, sau đó cấp website thật (`site_instances` có row, `contracts` có row).

2. **"Nó có biết phân biệt lúc nào chờ và lúc nào làm không?"** → Có. Demo 8: restart xong lệnh nhưng **hệ thống không báo khách là xong** — task `WAITING` với mốc hẹn giờ, chỉ khi qua SLA mới chốt `active`.

3. **"Có thực sự chặn hành động nguy hiểm không?"** → Có. Demo 9: khôi phục dữ liệu **luôn** phải có người duyệt; chưa duyệt thì `restored_at` vẫn `None` — dữ liệu đang chạy không bị ghi đè.

4. **"Người duyệt có bị lợi dụng để bỏ qua kiểm soát không?"** → Không. Approval gắn `plan_revision` + `arguments_hash`; approval cũ hoặc sai thông số → **không dùng được**. Test `test_H4_approval_hash_mismatch_is_not_reused`.

5. **"Có tái lập được không — thầy chạy lại có ra kết quả giống không?"** → Có. Fixed clock + seed cố định + `outcome_seed` theo case_id → cùng đầu vào, cùng kết quả, không cần mạng (provider=fake).

---

## Phần 4 — Việc còn lại của tuần 10 (phương án B)

Hiện trạng: **2 lớp cùng tồn tại** (PDFDesk cũ + hosting mới). Đã quyết định chuyển sang **phương án B: vô hiệu hoàn toàn code PDFDesk**, giữ bảng DB (không viết migration DROP — để không mất đường lui).

| Việc | File | Ghi chú |
|---|---|---|
| Xoá 7 action cũ | `src/workflows/actions.py` | `catalog.lookup`, `license.inspect`, `activation.diagnose`, `activation.check`, `order.create`, `license.issue`, `license.upgrade`, `device.transfer` |
| Xoá 4 template cũ | `src/workflows/templates.py` | `product_inquiry_v1`, `purchase_or_upgrade_v1`, `activation_support_v1`, `device_transfer_v1` |
| Xoá service cũ | `src/business/licenses.py`, `devices.py` | + `DEFAULT_CATALOG` trong `policy.py` (chỉ giữ `ConditionType`) |
| Bỏ định tuyến 2 lớp | `src/workflows/compiler.py` | `_is_hosting_goal()` không còn cần → luôn chọn workflow hosting |
| Viết lại test cũ | `tests/orchestration/test_engine.py`, `tests/unit/test_business.py`, `tests/integration/test_api_v2.py` | giữ **tên test** (A02, A04, A06...) vì luận văn trích dẫn mã đó; đổi dữ liệu sang hosting |
| Sửa demo | `scripts/demo_orchestration.py` | 6 kịch bản cũ → 6 kịch bản hosting |
| Đổi intent router | `src/services/intent_router.py` | từ khoá "giấy phép/license/chuyển máy" → "website/vps/gói hosting/dung lượng" |

**Nguyên tắc giữ nguyên:** tên test (`test_A02_A03_...`), mã lỗi, và 4 quy tắc bất di bất dịch trong engine — vì đó là những thứ luận văn và slide đã trích dẫn. Đổi domain không được phá luận điểm.

**Chưa làm (tuần 11+):** phần LLM hiểu email → sinh goal hosting, KB v2, retrieval v2, 6 skills soạn email, dataset 2000.
