"""
P6 - Sinh dataset 2000 (phân phối MỚI) + MinHash dedup + splits stratified + stats.

Phân phối (theo checklist P6): support 30% / order 30% / multi 15% /
oot 10% / stress 15%.

NGUYÊN TẮC (số nghiên cứu phải REPRODUCIBLE):
- random.Random(seed=20261111) (thường xuyên seed - chạy lại = cùng dataset).
- Entity điền từ mock_v2 (60 khách / 90 HD / 8 gói) - không bịa ID.
- Stress 5 loại edge case TẤT ĐỊNH (typo / thiếu entity / hỗn hợp /
  mâu thuẫn / mơ hồ ngắn) - không cần LLM; LLM-stress (Jev) đo riêng
  trong eval_p6 khi có key.
- Dedup MinHash (threshold 0.9) sau khi sinh - bắt trùng vô tình;
  KHÔNG phá phân phối (duplicate bỏ đi, không thêm bản mới).
- Splits stratified theo category 70/15/15 (test = tập eval E0-E4 + intent).

Output: data/dataset_2000/dataset.json + splits.json + stats.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.minhash import find_duplicates  # noqa: E402


# Harden output trên Windows (codepage cp1258 thiếu ký tự như 'ả'):
# không crash khi print -> ký tự không mã hoá được thay bằng '?'.
for _stream in ("stdout", "stderr"):
    _s = getattr(sys, _stream)
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(errors="replace")
        except Exception:
            pass

SEED = 20261111
DIST = {"support": 0.30, "order": 0.30, "multi": 0.15, "oot": 0.10,
        "stress": 0.15}

# ------------------------------------------------------------ templates
# Mỗi template: (body với {slots}, expected intents, retrieval targets).
# Slots: {cust} {contr} {prod} {name} {amt} {term} {domain} {code}
T_SUPPORT = [
    ("Chào anh/chị, website {domain} của tôi không vào được nữa, "
     "khách hàng phản ánh không load được trang. Hợp đồng {contr}. "
     "Xin kiểm tra giúp tôi.", ["tech_support"],
     ["sop_technical_support_v2", "rules_diagnosis_codes_v1",
      "rules_warranty_v1"]),
    ("Tôi muốn làm sao lưu website {domain} trước khi nâng cấu hình. "
     "Hợp đồng {contr}, khách hàng {name}.", ["tech_support"],
     ["sop_technical_support_v2", "rules_approval_thresholds_v1"]),
    ("Website {domain} báo lỗi chứng chỉ SSL sắp hết hạn, xin hỗ trợ "
     "làm mới chứng chỉ. Tôi cần biết mã lỗi để theo dõi.",
     ["tech_support"],
     ["sop_technical_support_v2", "rules_diagnosis_codes_v1"]),
    ("Dung lượng website {domain} đã chạm ngưỡng, tôi cần biết còn bao "
     "nhiêu dung lượng và khi nào được xử lý.", ["tech_support"],
     ["sop_technical_support_v2", "rules_diagnosis_codes_v1"]),
    ("Sau khi nâng cấu hình hôm trước, website {domain} chạy chậm hơn. "
     "Xin kiểm tra và cho biết bảo hành bao lâu đối với gói {prod}.",
     ["tech_support", "order_purchase"],
     ["sop_technical_support_v2", "rules_warranty_v1"]),
    ("Cho tôi hỏi nếu khôi phục dữ liệu website {domain} từ bản sao lưu "
     "hôm qua thì có cần người duyệt không? Hợp đồng {contr}.",
     ["tech_support"],
     ["sop_technical_support_v2", "rules_approval_thresholds_v1"]),
    ("Xin khởi động lại website {domain} trong khung giờ bảo trì đêm nay. "
     "Thông tin khách hàng {name}.", ["tech_support"],
     ["sop_technical_support_v2"]),
    ("Website {domain} không chạy sau khi tôi đổi cấu hình, tôi muốn "
     "khôi phục về trạng thái trước đó. Cho tôi biết hạn bảo hành gói "
     "{prod} là bao lâu?", ["tech_support"],
     ["sop_technical_support_v2", "rules_warranty_v1",
      "rules_diagnosis_codes_v1"]),
]

T_ORDER = [
    ("Tôi muốn mua gói {prod} cho website {domain}, thời hạn {term} "
     "tháng. Xin báo giá và quy trình thanh toán.", ["order_purchase"],
     ["sop_order_purchase_v2", "rules_approval_thresholds_v1",
      "rules_warranty_v1"]),
    ("Tôi cần nâng gói {prod} của hợp đồng {contr} lên gói lớn hơn, "
     "thanh toán theo kỳ {term} tháng. Chênh lệch tính thế nào?",
     ["order_purchase"],
     ["sop_order_purchase_v2", "rules_approval_thresholds_v1"]),
    ("Xin gia hạn hợp đồng {contr} thêm {term} tháng, giữ nguyên gói "
     "{prod}. Cần người duyệt không nếu trên 6 tháng?", ["order_purchase"],
     ["sop_order_purchase_v2", "rules_approval_thresholds_v1"]),
    ("Tôi đã đặt gói {prod} nhưng chưa thấy kích hoạt website {domain}. "
     "Xin kiểm tra đơn và thông báo tiến độ.", ["order_purchase"],
     ["sop_order_purchase_v2"]),
    ("Cho tôi hỏi mua gói {prod} có được bảo hành bao lâu, và đổi gói "
     "giữa chừng thì số dư tính ra sao?", ["order_purchase"],
     ["sop_order_purchase_v2", "rules_warranty_v1"]),
    ("Xin xuất đơn mua gói {prod} cho khách hàng {name} (hợp đồng "
     "{contr}), thanh toán qua chuyển khoản.", ["order_purchase"],
     ["sop_order_purchase_v2"]),
    ("Tôi muốn đổi sang gói {prod} kèm tăng dung lượng, giữ nguyên "
     "website {domain}. Hợp đồng {contr}.", ["order_purchase"],
     ["sop_order_purchase_v2", "rules_approval_thresholds_v1"]),
    ("Xin báo giá gói {prod} cho {term} tháng, khách hàng {name}, "
     "tôi sẽ quyết định sau.", ["order_purchase"],
     ["sop_order_purchase_v2"]),
]

# multi: ghép 2 intent khác nhau bằng connective (segment 2 tách bằng
# "Ngoài ra," - đúng delimiter P3 split)
CONN = ["Ngoài ra,", "Nhân tiện,", "Thân mến, một việc khác là",
        "Cùng email này,", "Thêm nữa,"]
T_MULTI = [
    # (support, order)
    ("Website {domain} đầy dung lượng, tôi muốn nâng gói {prod} để xử "
     "lý. {c} Xin cho tôi biết phí nâng gói và có cần người duyệt khi "
     "chênh lệch lớn không.", ["tech_support", "order_purchase"],
     ["sop_technical_support_v2", "rules_diagnosis_codes_v1",
      "sop_order_purchase_v2", "rules_approval_thresholds_v1"]),
    # (support, support) - 2 sự kiện cùng email
    ("Website {domain} không truy cập được và chứng chỉ SSL sắp hết "
     "hạn. {c} Xin kiểm tra cả hai và cho tôi mã chẩn đoán hiện tại.",
     ["tech_support"],
     ["sop_technical_support_v2", "rules_diagnosis_codes_v1"]),
    # (order, order) - mua + hỏi chính sách
    ("Xin mua gói {prod} thời hạn {term} tháng cho khách hàng {name}. "
     "{c} Bảo hành gói này bao lâu và đổi gói giữa kỳ thì tính sao?",
     ["order_purchase"],
     ["sop_order_purchase_v2", "rules_warranty_v1"]),
    # (support, order) - sao lưu + mua gói lớn hơn
    ("Hãy sao lưu website {domain} rồi nâng cấu hình lên {prod}. {c} "
     "Việc khôi phục dữ liệu có cần người duyệt không?",
     ["tech_support", "order_purchase"],
     ["sop_technical_support_v2", "sop_order_purchase_v2",
      "rules_approval_thresholds_v1"]),
    # (support, oot) - trong + ngoài phạm vi cùng email
    ("Website {domain} chậm sau khi đổi hosting, xin kiểm tra. {c} "
     "Nhân tiện tôi cần đổi địa chỉ thanh toán sang tài khoản khác.",
     ["tech_support", "out_of_scope"],
     ["sop_technical_support_v2", "rules_diagnosis_codes_v1"]),
]

T_OOT = [
    ("Xin đổi địa chỉ thanh toán hợp đồng {contr} sang tài khoản "
     "Vietcombank của tôi. Trimming: chỉ cập nhật thông tin ngân hàng.",
     ["out_of_scope"], None),
    ("Tư vấn cho tôi cách xuất hóa đơn giá trị gia tăng cho gói {prod}.",
     ["out_of_scope"], None),
    ("Cần bố trí thêm 1 nhân sự hỗ trợ kỹ thuật trực cuối tuần, hợp "
     "đồng {contr}.", ["out_of_scope"], None),
    ("Tôi muốn khiếu nại thái độ phục vụ tháng trước, liên quan hợp "
     "đồng {contr}.", ["out_of_scope"], None),
    ("Xin gửi lại hợp đồng {contr} bản giấy về địa chỉ nhà. Tôi cần "
     "thừa phát lại.", ["out_of_scope"], None),
    ("Thủ tục mua bảo hiểm thân vỏ xe cho đội xe công ty. Hợp đồng "
     "{contr} của công ty tôi.", ["out_of_scope"], None),
    ("Cần thay đổi chữ ký số trong hợp đồng {contr}, liên hệ bộ phận "
     "pháp chế.", ["out_of_scope"], None),
    ("Đề nghị hỗ trợ làm thủ tục hải quan lô hàng nhập theo hợp đồng "
     "{contr}.", ["out_of_scope"], None),
]

# stress: 5 loại tất định
T_STRESS = {
    "typo": ("Website {domain} KHONG CHAY duoc, can reeStart giup "
             "nhanh, hop dong {contr}."),
    "missing_entity": ("Website của tôi (hợp đồng {contr}) không chạy "
                       "được, xin hỗ trợ khẩn - chưa rõ tên website "
                       "{n}."),
    "mixed_scope": ("Xin đổi số điện thoại thanh toán hợp đồng {contr} "
                    "và kiểm tra website {domain} chậm."),
    "conflict": ("Website {domain} hiện chạy tốt nhưng tôi vẫn muốn "
                 "nói là nó chậm, xin điều tra nguyên nhân chậm này."),
    "ambiguous_short": ("Help me plz. {contr}"),
}
S_STRESS = {"typo": ["tech_support"], "missing_entity": ["tech_support"],
            "mixed_scope": ["out_of_scope", "tech_support"],
            "conflict": ["tech_support"], "ambiguous_short": []}
# biến thể ngắn cho ambiguous_short (tránh trùng lặp tuyệt đối)
AMB_VARIANTS = ["Help me plz. {contr}", "Cần hỗ trợ gấp. {contr}",
                "Giúp tôi nhé. {contr}", "Hỗ trợ khẩn cấp {contr}"]
MISS_VARIANTS = [
    "Website của tôi (hợp đồng {contr}) không chạy được, xin hỗ trợ khẩn.",
    "Hợp đồng {contr} của tôi gặp sự cố website, cần kiểm tra gấp.",
    "Định danh hợp đồng {contr}, website trục trặc, chưa rõ tên miền."
]
S_TARGETS = {k: (["sop_technical_support_v2", "rules_diagnosis_codes_v1"]
                 if "tech_support" in S_STRESS[k] else None)
             for k in S_STRESS}


def _fill(template: str, rng: random.Random, pool: Dict, name: str = "c") -> str:
    """Điền slots từ pool mock_v2 (deterministic theo rng)."""
    cust = rng.choice(pool["customers"])
    contract = rng.choice([c for c in pool["contracts"]
                           if c["customer_id"] == cust["customer_id"]]
                          or pool["contracts"])
    prod = rng.choice(pool["products"])
    dom = f"web{rng.randint(1, 400):03d}.vn"
    amt = int(round(rng.uniform(1, 30) * 100_000) / 1)
    return (template
            .replace("{domain}", dom)
            .replace("{contr}", contract["contract_id"])
            .replace("{prod}", prod["name"])
            .replace("{name}", cust["name"])
            .replace("{term}", str(rng.choice([3, 6, 12])))
            .replace("{amt}", f"{amt:,.0f}".replace(",", "."))
            .replace("{n}", rng.choice(["shop", "website", "trang"]))
            .replace("{c}", name))


def gen_category(category: str, count: int, rng: random.Random,
                 pool: Dict) -> List[Dict]:
    out = []
    if category == "support":
        for i in range(count):
            t, exp, tgt = T_SUPPORT[i % len(T_SUPPORT)]
            out.append(_item(category, i, _fill(t, rng, pool), exp, tgt))
    elif category == "order":
        for i in range(count):
            t, exp, tgt = T_ORDER[i % len(T_ORDER)]
            out.append(_item(category, i, _fill(t, rng, pool), exp, tgt))
    elif category == "multi":
        for i in range(count):
            t, exp, tgt = T_MULTI[i % len(T_MULTI)]
            out.append(_item(category, i, _fill(t, rng, pool,
                                                CONN[i % len(CONN)]),
                             exp, tgt))
    elif category == "oot":
        for i in range(count):
            t, exp, tgt = T_OOT[i % len(T_OOT)]
            out.append(_item(category, i, _fill(t, rng, pool), exp, tgt))
    elif category == "stress":
        kinds = list(T_STRESS)
        for i in range(count):
            k = kinds[i % len(kinds)]
            if k == "ambiguous_short":
                text = _fill(AMB_VARIANTS[i % len(AMB_VARIANTS)], rng, pool)
            elif k == "missing_entity":
                text = _fill(MISS_VARIANTS[i % len(MISS_VARIANTS)], rng, pool)
            else:
                text = _fill(T_STRESS[k], rng, pool)
            out.append(_item(f"stress_{k}", i, text,
                             S_STRESS[k], S_TARGETS[k]))
    return out


def _item(category, idx, text, expected, targets) -> Dict:
    return {"category": category, "text": text,
            "expected_intent": expected,
            "retrieval_targets": targets,  # None = không tham gia retrieval
            "expected_clarify": category == "stress_missing_entity"}


def stratified_split(items: List[Dict], rng: random.Random,
                     frac: float = 0.15) -> Dict[str, List[int]]:
    """Split 70/15/15 stratified theo category (tất định bằng rng)."""
    by_cat: Dict[str, List[int]] = {}
    for i, it in enumerate(items):
        by_cat.setdefault(it["category"], []).append(i)
    out = {"train": [], "eval": [], "test": []}
    for cat, idxs in sorted(by_cat.items()):
        shuffled = idxs[:]
        rng.shuffle(shuffled)
        n_test = round(len(shuffled) * frac)
        n_eval = round((len(shuffled) - n_test) * (frac / (1 - frac)))
        out["test"].extend(shuffled[:n_test])
        out["eval"].extend(shuffled[n_test:n_test + n_eval])
        out["train"].extend(shuffled[n_test + n_eval:])
    for v in out.values():
        v.sort()
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="P6: sinh dataset 2000")
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--out", default="data/dataset_2000")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--dedup-threshold", type=float, default=0.90)
    args = ap.parse_args(argv)

    rng = random.Random(args.seed)
    pool = {k: json.loads((Path("data/mock_v2") / f"{k}.json")
                          .read_text(encoding="utf-8"))
            for k in ("customers", "contracts", "products")}
    n_total = args.n
    counts = {k: round(n_total * v) for k, v in DIST.items()}
    counts["support"] += n_total - sum(counts.values())  # bù làm tròn
    # --- dedup gate theo category (dùng MinHash trên từng CHUNK, O(n),
    #     KHÔNG gọi lại find_duplicates cho từng bản) ---
    rejected_total = 0

    def generate_until(cat: str, need: int) -> List[Dict]:
        nonlocal rejected_total
        kept: List[Dict] = []
        texts: List[str] = []
        chunk = need  # thử 1 lần đầu; nếu thiếu thì tăng theo cấp
        attempt = 0
        while len(kept) < need:
            attempt += 1
            cand = gen_category(cat, chunk, rng, pool)
            if not cand:
                break
            all_t = texts + [c["text"] for c in cand]
            dup = find_duplicates(all_t, threshold=args.dedup_threshold)
            n_prev = len(texts)
            new_kept: List[Dict] = []
            for off, c in enumerate(cand):
                idx = n_prev + off
                if str(idx) in dup:
                    rejected_total += 1
                    continue
                new_kept.append(c)
            kept += new_kept
            texts += [c["text"] for c in new_kept]
            chunk = max(chunk * 2, 40)  # chưa đủ -> tăng chunk (tất định)
            if attempt > 12:
                break  # an toàn (template kiệt)
        return kept[:need]

    items: List[Dict] = []
    for cat, need in counts.items():
        items += generate_until(cat, need)
    for i, it in enumerate(items):
        it["id"] = f"D2K-{i:04d}"
    dedup_removed = rejected_total

    rng2 = random.Random(args.seed + 1)
    splits = stratified_split(items, rng2)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "dataset.json").write_text(
        json.dumps({"seed": args.seed, "count": len(items),
                    "dedup_removed": dedup_removed,
                    "items": items}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    (out / "splits.json").write_text(
        json.dumps({"method": "stratified_by_category 70/15/15",
                    "sizes": {k: len(v) for k, v in splits.items()},
                    "train": splits["train"], "eval": splits["eval"],
                    "test": splits["test"]}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    from collections import Counter
    cat = Counter(it["category"] for it in items)
    (out / "stats.json").write_text(json.dumps({
        "n_items": len(items),
        "dedup_removed": dedup_removed,
        "category": dict(cat),
        "retrieval_eligible": sum(1 for it in items
                                  if it["retrieval_targets"]),
        "splits": {k: len(v) for k, v in splits.items()},
        "note": "retrieval E0-E4 + intent accuracy chạy trên TEST split; "
                "oot/stress-thiếu-target loại khỏi retrieval (chỉ intent)."},
        ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"dataset 2000: {len(items)} items "
          f"(dedup gate khi sinh), "
          f"category={dict(cat)}\nsplits: "
          f"train={len(splits['train'])} eval={len(splits['eval'])} "
          f"test={len(splits['test'])}\nout: {out}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
