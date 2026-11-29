"""
P8-E5: ĐÁNH GIÁ khả năng MULTI-INTENT của Jev (arm E5, CHƯA vào production).

KHÁI QUÁT
- P7b phát hiện: Jev (Choice, 1 nhãn) MẤT multi-intent 7/7 mẫu.
- Nguyên nhân CẤU TRÚC: SDK System One không có multi-select; Choice trả 1.
- Cách làm (src/services/jev_multi.py):
    A  "noul-per-intent"  : 3 câu hỏi nhị phân (có ý X không?) -> union >=0.7
    B  "choice-per-segment": P3 tách đoạn -> 1 Choice/đoạn -> union
    AB "union(A,B)"
  Mỗi nhánh = 1 request (A,B) / 2 (AB) - dùng cơ chế multi-question của
  client.system_one (đã smoke test 11/11 trên máy thật: A trả {order,support}
  cho mẫu multi, B rớt 1 ý).

PHẠM VI: arm ĐÁNH GIÁ E5 (không sửa P3/rules - P0 vẫn 'rules quyết, LLM đọc').

CHI PHÍ (không bịa - CLAUDE.md bất biến 5): ~95 mẫu pilot
  = A 95 + B 95 + AB 190 = 380 request Jev thật (300-600ms/request).
Thiếu key -> report all available=False, KHÔNG có số.

CHẠY:  python -m scripts.eval_jev_multi_p8            # pilot 95 mẫu, 3 nhánh
       python -m scripts.eval_jev_multi_p8 --n 45      # mini-pilot (45 mẫu)
       python -m scripts.eval_jev_multi_p8 --branches A   # chỉ nhánh A
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config import Settings                    # noqa: E402
from src.services.jev_multi import JevMultiArm    # noqa: E402
from src.services.multi_intent import classify_segments  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "dataset_2000"
OUT = DATA / "jev_multi_p8.json"


def pick_items(n: int) -> List[Dict]:
    """Pilot: đủ multi (phần việc chính) + oot (kiểm over-trigger) + single
    (kiểm không rớt intent duy nhất). Chọn xen kẽ theo category."""
    items = json.loads((DATA / "dataset.json").read_text(encoding="utf-8"))["items"]
    sp = json.loads((DATA / "splits.json").read_text(encoding="utf-8"))
    test = [items[i] for i in sp["test"]]
    multi = [i for i in test if len(i["expected_intent"]) > 1]
    oot = [i for i in test if i["expected_intent"] == ["out_of_scope"]]
    single = [i for i in test if len(i["expected_intent"]) == 1
              and i["expected_intent"][0] != "out_of_scope"]
    # lấy: tất cả multi (đó là mục tiêu), còn lại chia đều oot/single
    left = max(0, n - len(multi))
    n_oot = min(len(oot), left // 2)
    n_single = min(len(single), left - n_oot)
    single = single[:: max(1, len(single) // max(1, n_single))][:n_single]
    oot = oot[:n_oot]
    picked = multi + oot + single
    picked.sort(key=lambda x: x["id"])
    return picked[:n]


def p3_labels(text: str) -> List[str]:
    """Baseline P3 (rules, deterministic, 0 request)."""
    return [i for i in classify_segments(text).intents if i != "unknown"]


def set_metrics(preds: List[set], exps: List[set]) -> Dict[str, float]:
    """F1/recall/precision theo TẬP (multi-friendly)."""
    if not exps:
        return {}
    tp = fp = fn = exact = 0
    for p, e in zip(preds, exps):
        tp += len(p & e)
        fp += len(p - e)
        fn += len(e - p)
        exact += p == e
    prec = tp / (tp + fp) if tp + fp else (1.0 if fp == 0 else 0.0)
    rec = tp / (tp + fn) if tp + fn else (1.0 if fn == 0 else 0.0)
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"exact": exact / len(exps), "precision": prec, "recall": rec,
            "f1": f1}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="P8-E5: Jev multi-intent arms")
    ap.add_argument("--n", type=int, default=95,
                    help="số mẫu pilot (mặc định 95: multi + oot + single)")
    ap.add_argument("--branches", default="A,B,AB",
                    help="nhánh chạy: A, B, AB (phẩy, không khoảng trắng)")
    ap.add_argument("--split", default="test", choices=["test", "eval"])
    args = ap.parse_args(argv)

    settings = Settings()
    arm = JevMultiArm(settings)
    branches = [b.strip().upper() for b in args.branches.split(",") if b.strip()]
    items = pick_items(args.n)
    print(f"[E5] {len(items)} mẫu | nhánh: {branches} | "
          f"~{len(items) * sum(2 if b == 'AB' else 1 for b in branches)} "
          f"Jev request thật")

    got = {b: arm._available() for b in branches}
    if not all(ok for ok, _ in got.values()):
        bad = {b: r for b, (ok, r) in got.items() if not ok}
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(
            {"available": False, "reason": bad,
             "note": "không có key Jev -> KHÔNG có số (bất biến 1)"},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[E5] KHÔNG CHẠY: {bad} -> report rỗng (không bịa số)")
        return 1

    per: Dict[str, Dict[str, Any]] = {}
    t0 = time.time()
    for idx, it in enumerate(items, 1):
        row: Dict[str, Any] = {"id": it["id"], "category": it["category"],
                               "expected": it["expected_intent"]}
        row["p3"] = p3_labels(it["text"])
        for b in branches:
            fn = {"A": arm.branch_a_noul, "B": arm.branch_b_segments,
                  "AB": arm.branch_ab}[b]
            r = fn(it["text"], request_id=f"e5-{it['id']}-{b}")
            if r.available:
                row[b] = {"intents": r.intents,
                         "scores": {k: round(v, 3) for k, v in r.scores.items()}
                          if r.scores else None,
                         "requests": r.requests}
            else:
                row[b] = {"intents": None, "error": r.typed_error or r.reason,
                          "requests": r.requests}
        per[it["id"]] = row
        if idx % 10 == 0:
            OUT.parent.mkdir(parents=True, exist_ok=True)
            (OUT.with_suffix(".partial.json")).write_text(
                json.dumps(per, ensure_ascii=False, indent=2),
                encoding="utf-8")
        if idx % 15 == 0:
            print(f"  ...{idx}/{len(items)} ({(time.time() - t0) / max(1, idx):.1f}s/mẫu)")

    # ---------------- đo ----------------
    exps = [set(it["expected_intent"]) for it in items]
    table: Dict[str, Any] = {}
    for b in ["p3"] + branches:
        preds = []
        errs = 0
        reqs = 0
        for it in items:
            row = per[it["id"]]
            if b == "p3":
                preds.append(set(row["p3"]))
            else:
                cell = row.get(b, {})
                if cell.get("intents") is None:
                    errs += 1
                    preds.append(set())
                else:
                    preds.append(set(cell["intents"]))
                    reqs += cell.get("requests", 0)
        m = set_metrics(preds, exps)
        m["unavailable"] = errs
        if b != "p3":
            m["total_requests"] = reqs
        table[b] = m

    # chia theo multi vs single (nơi Jev-multi mới có ý nghĩa)
    multi_ids = [it["id"] for it in items if len(it["expected_intent"]) > 1]
    for b in branches:
        sub_preds, sub_exp = [], []
        for i in multi_ids:
            cell = per[i].get(b, {})
            if cell.get("intents") is not None:
                sub_preds.append(set(cell["intents"]))
                sub_exp.append(set(per[i]["expected"]))
        table.setdefault(b, {})["multi_only"] = set_metrics(sub_preds, sub_exp)

    report = {
        "n": len(items), "branches": branches, "split": args.split,
        "threshold": 0.7,
        "note": ("E5 = arm đánh giá Jev MULTI-INTENT (không vào production; "
                 "P0: rules quyết, LLM đọc). p3 = baseline rules deterministic "
                 "0-request. So 'multi_only': nơi Jev multi có ý nghĩa. "
                 "Kèm 'unavailable' = số mẫu lỗi API (không tính vào số, "
                 "ghi rõ)."),
        "results": table,
        "per_item": per,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")

    print("\n[P8-E5] Kết quả (toàn bộ pilot):")
    print(f"{'nhánh':8} {'exact':>7} {'prec':>7} {'recall':>7} {'F1':>7} "
          f"{'err':>5} {'req':>6}")
    for b in ["p3"] + branches:
        t = table[b]
        print(f"{b:8} {t['exact']:7.3f} {t['precision']:7.3f} "
              f"{t['recall']:7.3f} {t['f1']:7.3f} {t['unavailable']:5d} "
              f"{t.get('total_requests', '-'):>6}")
    print("\n[đa intent - chỉ mẫu multi]:")
    for b in branches:
        t = table[b].get("multi_only", {})
        if t:
            print(f"{b:8} exact={t['exact']:.3f} recall={t['recall']:.3f} "
                  f"F1={t['f1']:.3f}")
    print(f"\n[P8-E5] report -> {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
