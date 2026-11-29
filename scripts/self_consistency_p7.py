"""
P7b - Self-consistency của arm LLM (Jev) + agreement rules-vs-Jev.

BỐI CẢNH (vì sao cần): P0 chốt "rules là đường CHUẨN, Jev chỉ ra tay khi
rules không chắc". Nhưng luận văn cần số cho CẢ HAI:
  * rules -> deterministic, tái lập 100% (self-consistency = 1.0 theo định
    nghĩa, nên KHÔNG cần đo - nói rõ trong luận văn).
  * Jev -> LLM, có tính xác suất. PHẢI đo độ ổn định: cùng input, chạy
    N lần, có ra cùng nhãn không? (self-consistency). Nếu không ổn định thì
    không thể dùng làm quyết định cuối - đó là bằng chứng cho thiết kế
    "rules chính, LLM phụ".

ĐO (trên cùng 1 tập con, N lần chạy):
  1. self_consistency_jev = tỷ lệ cặp (i,j) có CÙNG nhãn (hoặc mean
     pairwise agreement), theo từng query + tổng.
  2. agreement_rules_jev = tỷ lệ nhãn rules == nhãn Jev (đây là con số
     "LLM đồng ý với rules" dùng cho luận điểm "rules quyết, LLM đọc").
  3. So intent accuracy của Jev (majority vote) với rules -> arm nào mạnh
     hơn ở đâu.

CHI PHÍ: mỗi lần chạy = 1 Jev request / query. Mặc định N=3, tập con nhỏ
(--n) để kiểm soát quota. --dry-run = không gọi mạng (chỉ in kế hoạch).

Chạy:  python -m scripts.self_consistency_p7 --n 40 --runs 3
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.services.decisions import JevArm          # noqa: E402
from src.services.intent_router import classify_by_rules   # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "dataset_2000"
OUT = DATA / "self_consistency_p7.json"


def load_items(n: int, split: str) -> List[Dict]:
    items = json.loads((DATA / "dataset.json").read_text(encoding="utf-8"))["items"]
    sp = json.loads((DATA / "splits.json").read_text(encoding="utf-8"))
    test = [items[i] for i in sp[split]]
    # lấy N đầu, xen kẽ để phủ đều các category (không bị 1 category chiếm hết)
    test = sorted(test, key=lambda it: it["category"])
    picked = test[:: max(1, len(test) // max(1, n))][:n] if n else test
    return picked


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="P7b: self-consistency Jev")
    ap.add_argument("--n", type=int, default=40, help="số query (kiểm soát quota)")
    ap.add_argument("--runs", type=int, default=3, help="số lần chạy lại Jev")
    ap.add_argument("--split", default="test", choices=["test", "eval"])
    ap.add_argument("--dry-run", action="store_true", help="không gọi mạng")
    args = ap.parse_args(argv)

    items = load_items(args.n, args.split)
    n, runs = len(items), args.runs
    print(f"[P7b] {n} query x {runs} lần chạy "
          f"(tối đa {n * runs} Jev request)")
    if args.dry_run:
        print("[P7b] DRY-RUN (không gọi mạng). Kế hoạch trên các mẫu:")
        for it in items[:5]:
            print(f"  {it['category']:22} {it['text'][:60]}")
        return 0

    from src.config import Settings
    arm = JevArm(Settings())
    if arm._guard():
        print(f"[P7b] KHÔNG CHẠY: {arm._guard()} (cần TYPESAFE_API_KEY trong .env)")
        print("       -> KHÔNG BỊA số. Chạy lại khi có key.")
        return 0

    # ---- gọi Jev N lần cho mỗi query
    labels: Dict[str, List[Dict]] = {}
    fails: List[Dict] = []
    for it in items:
        per_run = []
        for r in range(runs):
            dec = arm.classify_intent(it["text"], request_id=f"p7b-{it['id']}-{r}")
            if not dec.available:
                per_run.append({"label": None, "reason": dec.reason,
                                "typed_error": dec.typed_error,
                                "confidence": None})
            else:
                per_run.append({"label": dec.label, "reason": "",
                                "typed_error": None,
                                "confidence": dec.confidence})
        labels[it["id"]] = per_run
        got = [p["label"] for p in per_run if p["label"]]
        print(f"  {it['category'][:20]:20} rules={_rule_label(it['text']):18} "
              f"jev={got}")

    # ---- (1) self-consistency: cặp (i,j) cùng nhãn
    pair_total = pair_same = 0
    per_query = []
    for it in items:
        labs = [p["label"] for p in labels[it["id"]]]
        valid = [x for x in labs if x]
        same = 0
        for i in range(len(valid)):
            for j in range(i + 1, len(valid)):
                pair_total += 1
                if valid[i] == valid[j]:
                    pair_same += 1
                    same += 1
        npair = len(valid) * (len(valid) - 1) // 2
        per_query.append({
            "id": it["id"], "category": it["category"],
            "expected": it["expected_intent"],
            "rules": _rule_label(it["text"]),
            "jev_runs": labs,
            "jev_usable": len(valid),
            "self_consistency": (same / npair) if npair else None,
            "majority": _majority(valid),
        })

    sc = (pair_same / pair_total) if pair_total else None

    # ---- (2) agreement rules-vs-jev (dùng nhãn majority của Jev)
    agree = comp = 0
    jev_correct = rules_correct = jev_major_correct = 0
    for q in per_query:
        maj = q["majority"]
        if maj is None:
            continue
        comp += 1
        if maj == q["rules"]:
            agree += 1
        exp = set(q["expected"])
        if exp == {q["rules"]}:
            rules_correct += 1
        if exp == {maj}:
            jev_major_correct += 1
        # Jev đơn lẻ đúng? (nhãn là STRING -> so {label} vs exp)
        if any(q["jev_runs"][i] and {q["jev_runs"][i]} == exp
               for i in range(len(q["jev_runs"]))):
            jev_correct += 1

    # ---- (3) Cohen's kappa rules vs Jev-majority (0 request thêm)
    kappa = _cohen_kappa([(q["rules"], q["majority"]) for q in per_query
                          if q["majority"]])

    report = {
        "n_queries": n, "runs": runs, "split": args.split,
        "cohen_kappa_rules_vs_jev": kappa,
        "kappa_note": (
            "Cohen's kappa giữa nhãn rules và nhãn Jev (majority vote). "
            "Kappa đo mức đỒNG THUẬN ngoài tình cờ: kappa ~0 = ngẫu nhiên, "
            "1 = hoàn hảo. Đây là kappa NỘI BỘ giữa 2 hệ thống, KHÔNG phải "
            "kappa với gold người đánh (label của tập là label tổng hợp)."),
        "self_consistency_jev": sc,
        "self_consistency_note": (
            "tỷ lệ cặp lần chạy có CÙNG nhãn. 1.0 = Jev ổn định tuyệt đối; "
            "<1.0 = Jev dao động -> bằng chứng cho thiết kế 'rules quyết, "
            "LLM chỉ đọc/đối chiếu' (và là hạn chế khi dùng Jev làm arm chính)."),
        "agreement_rules_jev": (agree / comp) if comp else None,
        "agreement_note": (
            "nhãn Jev (majority vote) == nhãn rules. Đây là con số cho luận "
            "điểm 'LLM đọc, rules quyết' - KHÔNG phải accuracy."),
        "accuracy_rules": (rules_correct / comp) if comp else None,
        "accuracy_jev_majority": (jev_major_correct / comp) if comp else None,
        "accuracy_jev_any_run": (jev_correct / comp) if comp else None,
        "accuracy_note": (
            "so nhãn 1-intent với expected_intent của tập (label tổng hợp, "
            "KHÔNG phải gold chuẩn người -> số này chỉ so sánh TƯƠNG ĐỐI "
            "giữa các arm, không phải độ đúng tuyệt đối)."),
        "per_query": per_query,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")

    print(f"\n[P7b] self_consistency_jev   = {sc}")
    print(f"[P7b] agreement_rules_jev    = {report['agreement_rules_jev']}")
    print(f"[P7b] cohen_kappa rules-jev  = {kappa}")
    print(f"[P7b] accuracy rules={report['accuracy_rules']} "
          f"jev_majority={report['accuracy_jev_majority']} "
          f"jev_any_run={report['accuracy_jev_any_run']}")
    print(f"[P7b] report -> {OUT}")
    return 0


def _cohen_kappa(pairs) -> float | None:
    """Cohen's kappa cho 2 bộ nhãn trên cùng các mẫu."""
    n = len(pairs)
    if n == 0:
        return None
    cats = sorted({a for a, _ in pairs} | {b for _, b in pairs})
    obs = sum(1 for a, b in pairs if a == b) / n
    ca, cb = {}, {}
    for a, _ in pairs:
        ca[a] = ca.get(a, 0) + 1
    for _, b in pairs:
        cb[b] = cb.get(b, 0) + 1
    exp = sum((ca.get(c, 0) / n) * (cb.get(c, 0) / n) for c in cats)
    if exp == 1.0:
        return 1.0
    return (obs - exp) / (1 - exp)


def _rule_label(text: str) -> str:
    return classify_by_rules(text).intent.value


def _majority(labels: List[str]):
    if not labels:
        return None
    counts: Dict[str, int] = {}
    for x in labels:
        counts[x] = counts.get(x, 0) + 1
    return max(counts.items(), key=lambda kv: kv[1])[0]


if __name__ == "__main__":
    raise SystemExit(main())
