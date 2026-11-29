"""
P8-E5c: SELF-CONSISTENCY cho Jev multi-intent (arm đánh giá E5).

VẤN ĐỀ: nhánh A (3 Noul probe / 1 request) có F1 multi-only 0.838, còn AB
(union A+B) đạt 0.954 nhưng tốn 3 request/mẫu (A + choice theo đoạn).
Câu hỏi: có cách nào RẺ HƠN mà vẫn F1 cao?

CÁCH LÀM: chạy MỖI probe N=3 lần -> majority theo probe (>=2/3 lần >= nguong
0.7 -> probe đó 'có') -> union các probe 'có'. Vẫn 1 request/lần chạy nhưng
lặp N lần => N request/mẫu; đổi lại ổn định hơn A đơn lần (A đơn lần có
thể rớt vì noul chỉ 0.05 vs 0.98 ngay cạnh ngưỡng).

CHI PHÍ: pilot 95 mẫu x 3 lượt x 1 request = 285 request Jev thật.
NGUYÊN TẮC: thiếu key -> available=False + reason (không bịa số). Số đo ghi
đầy đủ raw scores mỗi lượt để tái lập/kiểm chứng.

CHẠY: python -m scripts.eval_jev_multi_sc_p8 --n 95 --runs 3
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
from src.services.jev_multi import (             # noqa: E402
    INTENT_ORDER, NOUL_THRESHOLD, JevMultiArm,
)
from scripts.eval_jev_multi_p8 import (         # noqa: E402
    OUT as E5_OUT, p3_labels, pick_items, set_metrics,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "dataset_2000"
OUT = DATA / "jev_multi_sc_p8.json"


def majority_probe(runs: List[Dict[str, float]]) -> Dict[str, Any]:
    """Mỗi probe: >= ceil(n/2) lượt đạt ngưỡng -> 'có'. Ghi cả median để báo cáo."""
    out: Dict[str, Any] = {}
    for name in INTENT_ORDER:
        vals = [r.get(name) for r in runs if r.get(name) is not None]
        if not vals:
            continue
        hit = sum(1 for v in vals if v >= NOUL_THRESHOLD)
        out[name] = {
            "votes": len(vals),
            "hits": hit,
            "yes": hit * 2 >= len(vals),          # majority >= n/2
            "mean": round(sum(vals) / len(vals), 4),
            "min": round(min(vals), 4),
            "max": round(max(vals), 4),
        }
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="P8-E5c: Jev multi + self-consistency")
    ap.add_argument("--n", type=int, default=95)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--threshold", type=float, default=NOUL_THRESHOLD)
    args = ap.parse_args(argv)

    settings = Settings()
    arm = JevMultiArm(settings)
    ok, reason = arm._available()
    if not ok:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({"available": False, "reason": reason,
                                   "note": "khong co key Jev -> khong co so"},
                                  ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"[E5c] KHÔNG CHẠY: {reason} -> không có số (không bịa)")
        return 1

    items = pick_items(args.n)
    total_req = len(items) * args.runs
    print(f"[E5c] {len(items)} mẫu x {args.runs} lượt = {total_req} "
          f"Jev request thật")

    per: Dict[str, Any] = {}
    t0 = time.time()
    for idx, it in enumerate(items, 1):
        runs: List[Dict[str, float]] = []
        errs = 0
        for r in range(args.runs):
            res = arm.branch_a_noul(it["text"], request_id=f"e5c-{it['id']}-{r}")
            if res.available:
                runs.append(res.scores)
            else:
                errs += 1
        maj = majority_probe(runs)
        intents = [n for n in INTENT_ORDER
                   if maj.get(n, {}).get("yes")]
        per[it["id"]] = {
            "id": it["id"], "category": it["category"],
            "expected": it["expected_intent"],
            "p3": p3_labels(it["text"]),
            "E5c": {"intents": intents, "probe": maj,
                    "runs": len(runs), "errors": errs},
        }
        if idx % 10 == 0:
            (OUT.with_suffix(".partial.json")).write_text(
                json.dumps(per, ensure_ascii=False, indent=2), encoding="utf-8")
        if idx % 15 == 0:
            print(f"  ...{idx}/{len(items)} "
                  f"({(time.time() - t0) / max(1, idx):.1f}s/mẫu)")

    # ------------------------------------------------------ đo
    exps = [set(it["expected_intent"]) for it in items]
    table: Dict[str, Any] = {}
    for b, get in (("p3", lambda d: d["p3"]),
                   ("E5c", lambda d: d["E5c"]["intents"])):
        preds = [set(get(per[it["id"]])) for it in items]
        m = set_metrics(preds, exps)
        m["unavailable"] = sum(1 for it in items
                               if b != "p3" and per[it["id"]][b]["errors"])
        table[b] = m
    table["E5c"]["total_requests"] = total_req
    table["E5c"]["runs"] = args.runs
    table["E5c"]["threshold"] = args.threshold

    # multi-only (nơi multi có ý nghĩa)
    multi_ids = [it["id"] for it in items if len(it["expected_intent"]) > 1]
    for b, get in (("p3", lambda d: d["p3"]),
                   ("E5c", lambda d: d["E5c"]["intents"])):
        sp = [set(get(per[i])) for i in multi_ids]
        se = [set(per[i]["expected"]) for i in multi_ids]
        table[b]["multi_only"] = set_metrics(sp, se)

    # so với E5 (A đơn lần) và AB nếu file E5 tồn tại -> so sánh công bằng
    cmp_ref = {}
    if E5_OUT.exists():
        e5 = json.loads(E5_OUT.read_text(encoding="utf-8"))
        cmp_ref["E5"] = e5.get("results", {})

    report = {
        "n": len(items), "runs": args.runs, "threshold": args.threshold,
        "available": True,
        "note": ("E5c = nhánh A chạy N lần, majority >= n/2 theo probe, "
                 "union các probe 'có'. Đơn vị so sánh: số request/mẫu = "
                 "runs (A đơn lần = 1, AB = 3). multi_only = chỉ mẫu đa ý."),
        "results": table, "reference_e5": cmp_ref, "per_item": per,
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")

    print("\n[P8-E5c] Kết quả toàn pilot:")
    print(f"{'arm':10} {'exact':>7} {'prec':>7} {'rec':>7} {'F1':>7} "
          f"{'req/mẫu':>9}")
    for b in ("p3", "E5c"):
        t = table[b]
        rq = t.get("total_requests", 0) / len(items) if b != "p3" else 0
        print(f"{b:10} {t['exact']:7.3f} {t['precision']:7.3f} "
              f"{t['recall']:7.3f} {t['f1']:7.3f} {rq:9.1f}")
    if cmp_ref:
        print("\n[so sánh - multi_only F1, req/mẫu]:")
        print(f"  p3 (rules)      F1={table['p3']['multi_only']['f1']:.3f}   0.0 req")
        for b in ("A", "B", "AB"):
            t = cmp_ref.get(b, {})
            mo = t.get("multi_only", {})
            if mo:
                rq = t.get("total_requests", 0) / len(items)
                print(f"  E5-{b:<12} F1={mo['f1']:.3f}   {rq:.1f} req")
        mo = table["E5c"]["multi_only"]
        print(f"  E5c (A x{args.runs})   F1={mo['f1']:.3f}   "
              f"{args.runs:.1f} req")
    print(f"\n[P8-E5c] report -> {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
