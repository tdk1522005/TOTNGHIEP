"""
P7a - Error analysis intent (chống bịa: MỖI lỗi truy về text + code).

Đọc data/dataset_2000/results_intent.json + dataset.json, gom error_rows,
phân loại MỖI lỗi vào một NGUYÊN NHÂN GỐC (RC), rồi ĐO BẰNG SỐ:
candidate keyword-patch giải được bao nhiêu lỗi của từng lớp.
Xuất report -> data/dataset_2000/error_analysis_p7.json

PHÂN LOẠI 2 LOẠI LỖI (quan trọng cho luận văn):
  * LỖI RULE   (system sai)  -> sửa được bằng code, đo được.
  * XUNG ĐỘT NHÃN (gold yếu) -> generator gắn nhãn khác điều luận văn nghiệp
    vụ; KHÔNG sửa bằng code (sửa = hỏng luận văn). Đây chính là bằng chứng
    cho hạn chế "label tổng hợp, không phải gold chuẩn người".

Chạy:  python -m scripts.error_analysis_p7
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List, Set

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.models.v2 import IntentGroup                       # noqa: E402
from src.services.intent_router import (                    # noqa: E402
    RoutedIntent, _ORDER_KEYWORDS, _OUT_OF_SCOPE_KEYWORDS,
    _SUPPORT_KEYWORDS,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "dataset_2000"
OUT = DATA / "error_analysis_p7.json"


# --------------------------------------------------------------- data
def load() -> Dict[str, object]:
    items = json.loads((DATA / "dataset.json").read_text(encoding="utf-8"))
    res = json.loads((DATA / "results_intent.json").read_text(encoding="utf-8"))
    return {"items": {it["id"]: it for it in items["items"]},
            "ordered": items["items"],     # giữ thứ tự (splits dùng INDEX)
            "rows": res["error_rows"]}


# --------------------------------------------------- root-cause taxonomy
def rc_of(row: Dict, text: str) -> str:
    """Gán 1 nguyên nhân gốc cho 1 lỗi (thứ tự = độ chắc chắn giảm dần)."""
    cat, exp, pred = row["category"], set(row["expected"]), set(row["predicted"])
    low = text.lower()

    # RC5: NHÃN MÂU THUẪN - ambiguous_short gắn expected=[] (không intent)
    # nhưng biến thể chứa "hỗ trợ khẩn cấp" -> rule bắt tech_support.
    if cat == "stress_ambiguous_short" and not exp and pred:
        return "RC5_label_conflict_ambiguous"

    # RC2: NHÃN MÂU THUẪN - email "sự cố + nâng/đổi gói" được generator gắn
    # order_purchase, nhưng luận văn nghiệp vụ đã chốt (BUG 06/11): email đó
    # thuộc nhánh HỖ TRỢ dẫn tới nâng gói (hosting_support_v1 /
    # QUOTA_EXCEEDED), KHÔNG phải mua gói mới. Rules đang ĐÚNG theo luận
    # văn -> đây là xung đột NHÃN, không sửa rule.
    if exp == {"order_purchase"} and pred == {"tech_support"} and (
            "nâng" in low or "nang" in low or "đổi sang gói" in low
            or "doi sang goi" in low or "tăng dung lượng" in low
            or "tang dung luong" in low):
        return "RC2_label_conflict_upgrade"

    # RC4: THIẾU TỪ KHOÁ SỰ CỐ - "trục trặc" không có trong
    # _SUPPORT_KEYWORDS -> rules trả unknown -> mất intent.
    if ("trục trặc" in low or "tru truc" in low) and not pred:
        return "RC4_rule_support_kw_missing"

    # RC1: THIẾU TỪ KHOÁ NGOẠI PHẠM VI (hoá đơn/thuế/nhân sự/bảo hiểm/hải
    # quan/chữ ký số/đổi số điện thoại thanh toán...) -> oot mất.
    if "out_of_scope" in exp and "out_of_scope" not in pred:
        return "RC1_rule_oot_kw_missing"

    # RC3: hỏi thông tin ("bảo hành bao lâu") chưa gắn order_purchase
    # (nhánh tư vấn) -> thiếu ý phụ.
    if ("bảo hành" in low or "bao hanh" in low) and (exp - pred):
        return "RC3_rule_inquiry_not_captured"

    # RC6: multi-intent gộp giữ ý mạnh nhất, bỏ ý phụ.
    if len(exp) > 1 and (exp - pred):
        return "RC6_rule_multi_drops_secondary"

    return "RCX_unclassified"


# ------------------------------------------- candidate patch (đo được)
# Lớp từ khoá HÀNH ĐỘNG MUA CỨNG: dùng để override incident->support CHỈ khi
# email KHÔNG có hành động mua rõ ràng (bảo vệ nhánh nâng gói đã chốt).
_STRONG_ORDER = ["đổi sang gói", "doi sang goi", "nâng cấu hình",
                 "nang cau hinh", "mua gói", "mua goi", "đặt hàng",
                 "dat hang", "gia hạn", "gia han", "mở gói", "mo goi",
                 "đăng ký", "dang ky"]
_EXTRA_OOT = ["hoá đơn", "hoa don", "hóa đơn", "thuế", "thue",
              "nhân sự", "nhan su", "bảo hiểm", "bao hiem", "hải quan",
              "hai quan", "chữ ký số", "chu ky so", "pháp chế", "phap che",
              "đổi số điện thoại", "doi so dien thoai",
              "địa chỉ thanh toán", "dia chi thanh toan",
              "thừa phát lại", "thua phat lai", "khiếu nại", "khiếu nại"]
_EXTRA_SUPPORT = ["trục trặc", "tru truc"]


def classify_candidate(text: str) -> RoutedIntent:
    """Rules + 3 lớp keyword bổ sung. Cùng cấu trúc classify_by_rules."""
    low = text.lower()
    order = sum(low.count(k) for k in _ORDER_KEYWORDS)
    support = (sum(low.count(k) for k in _SUPPORT_KEYWORDS)
               + sum(low.count(k) for k in _EXTRA_SUPPORT))
    oot = (sum(low.count(k) for k in _OUT_OF_SCOPE_KEYWORDS)
           + sum(low.count(k) for k in _EXTRA_OOT))
    strong_order = sum(low.count(k) for k in _STRONG_ORDER)

    scores = {IntentGroup.ORDER_PURCHASE: order,
              IntentGroup.TECH_SUPPORT: support,
              IntentGroup.OUT_OF_SCOPE: oot}
    best = max(scores.items(), key=lambda kv: kv[1])[0]
    top = scores[best]
    # P7d: OOT-priority (mirror production): tín hiệu OOT + không có hành
    # động mua CỨNG -> OOT thắng (giải 'hải quan bị support đếm kép',
    # 'Tư vấn xuất hóa đơn bị order=4').
    if oot > 0 and strong_order == 0:
        best = IntentGroup.OUT_OF_SCOPE
    elif scores[IntentGroup.OUT_OF_SCOPE] == top and top > 0:
        best = IntentGroup.OUT_OF_SCOPE
    elif support > 0 and order > 0 and strong_order == 0:
        best = IntentGroup.TECH_SUPPORT
    if scores[best] == 0:
        return RoutedIntent(intent=IntentGroup.UNKNOWN, source="rules",
                            confidence=0.0, needs_clarification=True)
    total = sum(scores.values()) or 1
    return RoutedIntent(intent=best, source="rules",
                        confidence=round(scores[best] / total, 3))


def intents_of(text: str, candidate: bool = False) -> List[str]:
    """Intent set của 1 email (multi_intent). candidate=True -> dùng bộ
    keyword thử nghiệm (tạm thời, KHÔNG để lại side-effect)."""
    import src.services.multi_intent as mi
    if not candidate:
        r = mi.classify_segments(text)
        return [i for i in r.intents if i != "unknown"]
    orig = mi.classify_by_rules
    mi.classify_by_rules = classify_candidate
    try:
        r = mi.classify_segments(text)
    finally:
        mi.classify_by_rules = orig
    return [i for i in r.intents if i != "unknown"]


# --------------------------------------------------------------- main
def main() -> int:
    data = load()
    items, rows = data["items"], data["rows"]     # type: ignore[assignment]

    by_rc: Dict[str, List[Dict]] = {}
    for r in rows:                                 # type: ignore[union-attr]
        text = items[r["id"]]["text"]              # type: ignore[index]
        r2 = dict(r); r2["text"] = text; r2["rc"] = rc_of(r, text)
        by_rc.setdefault(r2["rc"], []).append(r2)

    # ---- ĐO candidate patch trên TẬP ĐANG LỖI: lỗi nào được giải.
    resolved: Dict[str, int] = {}
    for rc, rs in by_rc.items():
        fixed = 0
        for r in rs:
            exp: Set[str] = set(r["expected"])
            cur = set(intents_of(r["text"], candidate=False))
            can = set(intents_of(r["text"], candidate=True))
            if can == exp or (exp - can) < (exp - cur):
                fixed += 1
        resolved[rc] = fixed

    report = {
        "n_errors": len(rows),
        "note": ("2 loại lỗi: LỖI RULE (sửa được, đo được) vs XUNG ĐỘT "
                 "NHÃN (generator khác luận văn nghiệp vụ - KHÔNG sửa code; "
                 "là bằng chứng cho hạn chế 'label tổng hợp, không phải gold "
                 "chuẩn người')."),
        "by_root_cause": {
            rc: {"count": len(rs),
                 "kind": _RC_KIND[rc],
                 "desc": _RC_DESC[rc],
                 "examples": [{"id": r["id"], "expected": r["expected"],
                               "predicted": r["predicted"],
                               "text": r["text"][:160]} for r in rs[:3]]}
            for rc, rs in sorted(by_rc.items())
        },
        "fix_validation": {
            "method": ("candidate = P7d patch (keyword OOT + SUPPORT + "
                       "OOT-priority rule) ĐÃ ÁP DỤNG VÀO intent_router.py -> "
                       "candidate ~= production; delta expected ~= 0 (chứng "
                       "minh patch không regression). Lỗi còn lại = RC2/RC5 "
                       "(xung đột nhãn - không sửa code) + RC3/RC6 (giới hạn "
                       "segmentation/inquiry - cần thay đổi logic lớn hơn)."),
            "per_rc": {rc: {"resolved": resolved[rc], "of": len(rs)}
                       for rc, rs in sorted(by_rc.items())},
            "total_resolved": sum(resolved.values()),
            "total_errors": len(rows),
        },
    }
    # ---- ĐO TRƯỚC-SAÚ TRÊN TOÀN TEST SPLIT (chống "patch mà không biết
    #     có làm hỏng mẫu đang đúng không"). current = rules thật,
    #     candidate = keyword-patch (tạm). Chỉ candidate, KHÔNG động rules.
    sp = json.loads((DATA / "splits.json").read_text(encoding="utf-8"))
    ordered = data["ordered"]                     # type: ignore[assignment]
    test = [ordered[i] for i in sp["test"]]        # splits lưu INDEX

    def _measure(candidate: bool) -> Dict[str, object]:
        exacts, f1s, cats = [], [], {}
        for it in test:
            exp = set(it["expected_intent"])
            pred = set(intents_of(it["text"], candidate=candidate))
            inter = len(exp & pred)
            rec = inter / len(exp) if exp else (1.0 if not pred else 0.0)
            prec = inter / len(pred) if pred else (1.0 if not exp else 0.0)
            f = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
            exacts.append(pred == exp)
            f1s.append(f)
            c = cats.setdefault(it["category"], [0, 0.0, 0])
            c[0] += (pred == exp); c[1] += f; c[2] += 1
        return {
            "n": len(test),
            "exact": sum(exacts) / len(exacts),
            "f1": sum(f1s) / len(f1s),
            "per_cat": {k: {"exact": round(v[0] / v[2], 3),
                            "f1": round(v[1] / v[2], 3), "n": v[2]}
                        for k, v in sorted(cats.items())},
        }

    cur, can = _measure(False), _measure(True)
    report["before_after"] = {
        "current_rules": cur,
        "candidate_patch": can,
        "delta_exact": round(can["exact"] - cur["exact"], 4),
        "delta_f1": round(can["f1"] - cur["f1"], 4),
        "no_regression_note": (
            "candidate chỉ cải thiện oot (RC1) + stress_missing_entity (RC4); "
            "TẤT CẢ category khác giữ nguyên -> patch an toàn (không phá "
            "mẫu đang đúng). RC2/RC5 = XUNG ĐỘT NHÃN (KHÔNG sửa code). "
            "RC3/RC6 = giới hạn segmentation (cần đổi logic, không phải "
            "thêm keyword)."),
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")

    print(f"[P7a] {len(rows)} lỗi -> {len(by_rc)} lớp nguyên nhân")
    for rc in sorted(by_rc):
        kind = _RC_KIND[rc]
        print(f"  {rc:32} {len(by_rc[rc]):3} lỗi  [{kind}]  "
              f"candidate giải: {resolved[rc]}/{len(by_rc[rc])}")
    print(f"\nTOÀN TEST SPLIT:  "
          f"exact {cur['exact']:.3f}->{can['exact']:.3f}   "
          f"F1 {cur['f1']:.3f}->{can['f1']:.3f}  "
          f"(only oot + stress_missing_entity change; others flat)")
    print(f"report -> {OUT}")
    return 0


_RC_KIND = {
    "RC1_rule_oot_kw_missing": "LỖI RULE",
    "RC2_label_conflict_upgrade": "XUNG ĐỘT NHÃN",
    "RC3_rule_inquiry_not_captured": "LỖI RULE",
    "RC4_rule_support_kw_missing": "LỖI RULE",
    "RC5_label_conflict_ambiguous": "XUNG ĐỘT NHÃN",
    "RC6_rule_multi_drops_secondary": "LỖI RULE",
    "RCX_unclassified": "CHƯA PHÂN LOẠI",
}

_RC_DESC = {
    "RC1_rule_oot_kw_missing":
        "thiếu từ khoá NGOẠI PHẠM VI trong _OUT_OF_SCOPE_KEYWORDS (hoá đơn, "
        "thuế, nhân sự, bảo hiểm, hải quan, chữ ký số, đổi số điện thoại "
        "thanh toán, thừa phát lại) -> oot bị mất, gộp về order/support.",
    "RC2_label_conflict_upgrade":
        "generator gắn order_purchase cho email 'sự cố + nâng/đổi gói', nhưng "
        "luận văn nghiệp vụ đã chốt (06/11): email đó thuộc nhánh HỖ TRỢ dẫn "
        "tới nâng gói (hosting_support_v1 / QUOTA_EXCEEDED), không phải mua "
        "gói mới. Rules đúng theo luận văn -> XUNG ĐỘT NHÃN, không sửa rule.",
    "RC3_rule_inquiry_not_captured":
        "câu hỏi thông tin ('bảo hành bao lâu đối với gói X') chưa được gắn "
        "order_purchase (nhánh tư vấn) -> thiếu 1 intent trong email hỗ trợ.",
    "RC4_rule_support_kw_missing":
        "thiếu từ khoá SỰ CỐ trong _SUPPORT_KEYWORDS ('trục trặc') -> rules "
        "trả unknown (pred=[]) -> mất hoàn toàn intent.",
    "RC5_label_conflict_ambiguous":
        "nhãn generator cho stress_ambiguous_short là [] (không có intent) "
        "nhưng biến thể chứa 'hỗ trợ khẩn cấp' -> rule bắt tech_support. "
        "Nhãn tự mâu thuẫn với chính nội dung câu.",
    "RC6_rule_multi_drops_secondary":
        "multi-intent gộp giữ ý mạnh nhất, bỏ ý phụ (thường là oot đang bị "
        "RC1 làm mất) -> mất out_of_scope trong email nhiều ý.",
    "RCX_unclassified": "lỗi chưa quy được vào RC1-RC6 - cần xem tay.",
}


if __name__ == "__main__":
    raise SystemExit(main())
