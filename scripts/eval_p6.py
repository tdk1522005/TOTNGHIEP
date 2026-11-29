"""
P6 - Số nghiên cứu CHÍNH THỨC: retrieval E0-E4 + intent accuracy trên
dataset 2000 (test split, stratified).

Trọng tâm (chống bịa số - "mỗi số phải truy được về code + dữ liệu"):
- CHỈ chạy trên TEST split (không dùng train/eval để chọn số).
- Retrieval: item có `retrieval_targets` (oot/thiếu-target LOẠI - đúng
  quyết định: oot không có quy trình để hit). Multi-target: hit khi >=1
  target trong top-5; MRR = vị trí đầu tiên của MỘT target.
- Intent: P0+P3 (rules) trên toàn bộ test items (kể cả oot/stress),
  so với `expected_intent` (tập hợp, đa intent) + cờ needs_clarification.
- Bootstrap CI (B=1000, seed cố định) cho recall@5/MRR/accuracy.
- E3 (Jev thật) chỉ chạy khi có key - KHÔNG bịa: thiếu key = "không
  chạy được" trong kết quả, không gán số.

Chạy:
    python -m scripts.eval_p6 --split test --n-bootstrap 1000
    python -m scripts.eval_p6 --embed ollama   # dense thật (cần Ollama)
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kb2.retriever import KBRetrieverV2  # noqa: E402


# Harden output trên Windows (codepage cp1258 thiếu ký tự như 'ả'):
# không crash khi print -> ký tự không mã hoá được thay bằng '?'.
for _stream in ("stdout", "stderr"):
    _s = getattr(sys, _stream)
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(errors="replace")
        except Exception:
            pass


def load_split(args) -> Dict:
    ds = json.loads(Path("data/dataset_2000/dataset.json")
                   .read_text(encoding="utf-8"))["items"]
    sp = json.loads(Path("data/dataset_2000/splits.json")
                    .read_text(encoding="utf-8"))
    idx = sp[args.split]
    return {"items": [ds[i] for i in idx], "names": [ds[i]["id"] for i in idx]}


# ----------------------------------------------------------- retrieval
def recall_top5(hits, targets: List[str]) -> float:
    top = [h.process_id for h in hits[:5]]
    return 1.0 if any(p in targets for p in top) else 0.0


def mrr_top5(hits, targets: List[str]) -> float:
    for i, h in enumerate(hits[:5], 1):
        if h.process_id in targets:
            return 1.0 / i
    return 0.0


def bootstrap_ci(values: List[float], b: int, seed: int = 20261111,
                 ) -> Dict[str, float]:
    """CI 95% (percentile) bằng bootstrap ALL-OVER (không đổi seed ->
    cùng kết quả mọi lần chạy)."""
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(b):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    lo = means[int(0.025 * b)]
    hi = means[min(b - 1, int(0.975 * b))]
    return {"mean": sum(values) / n, "ci95": [round(lo, 4), round(hi, 4)],
            "n": n}


def build_retrievers(embed_fn, settings):
    """Tạo 5 arm E0-E4 (E3 chỉ khi Jev key hiện diện - KHÔNG BỊA số).

    WIRING ĐÚNG (bug P2/P6: truyền `arm` vào constructor bị LẶNG):
    arm E0/E1/E2 chọn NGUỒN + cách hợp nhất qua `search(arm=...)`;
    E4/E3 dùng pool RRF + rerank ở mức RUNTIME (weighted/Jev).
    """
    idx = Path("data/kb_v2/index.json")
    base_kw = {"embed_fn": embed_fn} if embed_fn is not None else {}

    def mk(extra=None, search_kw=None, search_arm=None):
        kw = dict(base_kw)
        if extra:
            kw.update(extra)
        fac = lambda: (KBRetrieverV2(idx, expand=False, **kw),
                       dict(search_kw or {}, arm=search_arm))

        def run(q, top_k=5):
            r, skw = fac()
            return r.search(q, top_k=top_k, **skw)
        return run

    arms = {
        # E0: BM25 thuần (source đơn, sort theo rank bm25)
        "E0": ("BM25 thuần", mk(search_arm="bm25")),
        # E1: dense thuần (hash-proxy offline / Ollama thật nếu có)
        "E1": ("dense thuần (hash-proxy)" if embed_fn is None
               else "dense thuần (OLLAMA THẬT)", mk(search_arm="dense")),
        # E2: fusion RRF, KHÔNG rerank (search ép arm='rrf' -> _rerank skip)
        "E2": ("BM25+dense+RRF (no rerank)", mk(search_arm="rrf")),
    }
    # E3: Jev thật (pool RRF + rerank Jev) - chỉ build được khi có key
    try:
        from src.services.decisions import JevArm
        if not settings.jev_api_key:
            settings.jev_api_key = os.environ.get("TYPESAFE_API_KEY") or None
        if settings.jev_api_key:
            jarm = JevArm(settings)
            arms["E3"] = ("E2+rerank Jev (THẬT)",
                          mk(extra={"reranker": jarm, "reranker_mode": "jev"}))
        else:
            arms["E3"] = ("E2+rerank Jev", None)  # None = không chạy (không bịa)
    except Exception:
        arms["E3"] = ("E2+rerank Jev", None)
    # E4: pool RRF + rerank weighted tất định (offline, rerank lúc runtime)
    arms["E4"] = ("E2+rerank weighted (offline)",
                  mk(extra={"reranker_mode": "weighted"}))
    return arms


# -------------------------------------------------------------- intent
def intent_labels(text: str):
    """P0+P3: tập intent (loại unknown) + cờ clarify. Không cần LLM."""
    from src.services.multi_intent import classify_segments
    res = classify_segments(text)
    labels = [i for i in res.intents if i != "unknown"]
    return set(labels), res.needs_clarification


def score_intent(item: Dict) -> Dict[str, Any]:
    """So P0/P3 (rules) vs expected_intent (tập hợp). Trả điểm chi tiết
    để error analysis (tuần 13) đọc lại được."""
    expected = set(item["expected_intent"])
    pred, clarify = intent_labels(item["text"])
    inter = expected & pred
    recall = (len(inter) / len(expected)) if expected else (1.0 if not pred else 0.0)
    precision = (len(inter) / len(pred)) if pred else (1.0 if not expected else 0.0)
    exact = (pred == expected)
    row = {
        "id": item.get("id"), "category": item["category"],
        "expected": sorted(expected), "predicted": sorted(pred),
        "exact": exact, "intent_recall": recall, "intent_precision": precision,
        "f1": (2 * precision * recall / (precision + recall)
               if (precision + recall) > 0 else 0.0),
        "needs_clarify_expected": bool(item.get("expected_clarify")),
        "clarify_predicted": bool(clarify),
    }
    # clarify đúng: kỳ vọng clarify (thiếu entity) thì system phải hỏi
    row["clarify_ok"] = (not item.get("expected_clarify")) or bool(clarify)
    return row


# --------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="P6: số chính thức E0-E4 + intent")
    ap.add_argument("--split", default="test", choices=["test", "eval"])
    ap.add_argument("--n-bootstrap", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=20261111)
    ap.add_argument("--embed", choices=["hash", "ollama"], default="hash")
    ap.add_argument("--out-dir", default="data/dataset_2000",
                    help="thư mục ghi results_*.json")
    ap.add_argument("--no-jev", action="store_true",
                    help="ép E3 off (bỏ qua TYPESAFE_API_KEY/.env) -> "
                         "run DETERMINISTIC, 0 token. Dùng khi muốn số "
                         "offline tái lập được dù đã có key.")
    args = ap.parse_args(argv)

    from src.config import Settings
    settings = Settings()
    if not settings.jev_api_key:
        settings.jev_api_key = os.environ.get("TYPESAFE_API_KEY") or None
    if args.no_jev:
        settings.jev_api_key = None   # ép E3 off (deterministic, 0 token)

    embed_fn = None
    if args.embed == "ollama":
        try:
            from src.services.embedding_service import EmbeddingService
            _e = EmbeddingService()
            embed_fn = lambda t: _e.embed(t)
            print("[P6] dense = nomic-embed-text (OLLAMA THẬT)")
        except Exception as e:
            print(f"[P6] Ollama không chạy ({e}) -> fallback hash-proxy "
                  f"(ghi rõ trong số liệu)")
            embed_fn = None

    data = load_split(args)
    items = data["items"]
    ret_items = [it for it in items if it["retrieval_targets"]]
    print(f"[P6] split={args.split} items={len(items)} "
          f"retrieval_eligible={len(ret_items)} "
          f"intent_all={len(items)}")
    _stats = json.loads(Path("data/dataset_2000/stats.json")
                        .read_text(encoding="utf-8"))
    print(f"[P6] dedup: {_stats['dedup_removed']} bản trùng bị loại "
          "khi sinh (MinHash LSH, threshold 0.9)")

    # ---------------- RETRIEVAL E0-E4 (trên item có target)
    arms = build_retrievers(embed_fn, settings)
    per_arm: Dict[str, Dict[str, Any]] = {}
    per_item_scores: Dict[str, List[float]] = {"recall": {}, "mrr": {}}
    for tag in ("E0", "E1", "E2", "E3", "E4"):
        label, fac = arms[tag]
        if fac is None:
            print(f"  {tag} {label:30} -> KHÔNG CHẠY ĐƯỢC (thiếu Jev key)")
            per_arm[tag] = {"available": False, "label": label}
            continue
        recs, mrrs = [], []
        fb = []  # E3: truy fallback (Jev lỗi -> weighted) để KHÔNG bịa "E3 thật"
        for it in ret_items:
            hits = fac(it["text"], top_k=5)
            recs.append(recall_top5(hits, it["retrieval_targets"]))
            mrrs.append(mrr_top5(hits, it["retrieval_targets"]))
            if tag == "E3" and hits:
                fb.append(any(getattr(h, "jev_reason", "") == ""
                              for h in hits[:1]))
        per_item_scores["recall"][tag] = recs
        per_item_scores["mrr"][tag] = mrrs
        per_arm[tag] = {
            "available": True, "label": label,
            "recall_at5": bootstrap_ci(recs, args.n_bootstrap, args.seed),
            "mrr": bootstrap_ci(mrrs, args.n_bootstrap, args.seed),
        }
        print(f"  {tag} {label:30} recall@5={recs and sum(recs)/len(recs):.3f} "
              f"  MRR={sum(mrrs)/len(mrrs):.3f}")
        if tag == "E3":
            # fb[i]=True = query đó Jev trả điểm THẬT (top-1 không có
            # jev_reason fallback). fallback_ratio>0 -> số E3 không thuần
            # Jev: BẮT BUỘC ghi vào kết quả (chống "E3 mà thực ra weighted").
            ratio = (1 - sum(fb) / len(fb)) if fb else 0.0
            per_arm[tag]["fallback_ratio"] = round(ratio, 4)
            per_arm[tag]["note"] = ("0 = mọi query dùng điểm Jev thật; "
                                    ">0 = một phần query fallback weighted "
                                    "(Jev lỗi/trùng hợp) - số KHÔNG thuần Jev")
            print(f"        E3 fallback_ratio={ratio:.3f} "
                  f"({'thuần Jev' if ratio < 0.01 else 'TRỘN weighted - ghi rõ trong luận văn'})")

    # ---------------- INTENT (P0/P3 rules) trên TOÀN BỘ test items
    rows = [score_intent(it) for it in items]
    n = len(rows)
    exact = [r["exact"] for r in rows]
    f1s = [r["f1"] for r in rows]
    clr_ok = [r["clarify_ok"] for r in rows]
    # per-category
    by_cat: Dict[str, List[Dict]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)
    per_cat = {
        c: {"n": len(v),
            "exact": sum(1 for x in v if x["exact"]) / len(v),
            "f1_mean": sum(x["f1"] for x in v) / len(v)}
        for c, v in sorted(by_cat.items())
    }
    intent_boot = bootstrap_ci(f1s, args.n_bootstrap, args.seed)
    intent_exact_boot = bootstrap_ci([1.0 * e for e in exact],
                                     args.n_bootstrap, args.seed)
    print(f"\n[P6] INTENT (P0+P3 rules, offline tất định):")
    print(f"  exact={sum(exact)/n:.3f}  F1mean={sum(f1s)/n:.3f}  "
          f"clarify_ok={sum(clr_ok)/n:.3f}")
    for c, v in per_cat.items():
        print(f"    {c:22} exact={v['exact']:.2f} F1={v['f1_mean']:.2f} "
              f"(n={v['n']})")

    # ---------------- ghi kết quả (trace: số -> file -> code)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    # BẢO VỆ SỐ E3 (Jev thật): lần chạy --no-jev KHÔNG được ghi đè E3
    # đã chạy thật -> tách riêm trước khi ghi (bất biến 3).
    res_path = out / "results_retrieval.json"
    e3_path = out / "results_retrieval_e3_jev.json"
    if res_path.exists() and not e3_path.exists():
        try:
            _prev = json.loads(res_path.read_text(encoding="utf-8"))
            _e3 = (_prev.get("arms") or {}).get("E3") or {}
            if _e3.get("available") and _e3.get("fallback_ratio") == 0.0:
                e3_path.write_text(json.dumps({
                    "arm": "E3", "label": _e3.get("label"), "available": True,
                    "recall_at5": _e3.get("recall_at5"), "mrr": _e3.get("mrr"),
                    "fallback_ratio": _e3.get("fallback_ratio", 0.0),
                    "note": _e3.get("note"),
                    "source": "tự động tách khi chạy --no-jev (bảo vệ số E3)",
                    "reproduce": "python -m scripts.eval_p6 --n-bootstrap 1000",
                }, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"[p6] ĐÃ TÁCH E3 (Jev thật) -> {e3_path.name} "
                      "(tránh bị ghi đè bởi lần chạy --no-jev)")
        except Exception as e:
            print(f"[p6] (cảnh báo) không tách được E3: {type(e).__name__}")
    res_path.write_text(json.dumps({
        "split": args.split, "n_retrieval_items": len(ret_items),
        "embed": "ollama" if embed_fn is not None else "hash-proxy",
        "bootstrap": {"B": args.n_bootstrap, "seed": args.seed},
        "arms": per_arm,
        "note": "E3 chỉ có số khi TYPESAFE_API_KEY hiện diện; "
                "không có key = available=false (không bịa số).",
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    out.joinpath("results_intent.json").write_text(json.dumps({
        "split": args.split, "n_items": n,
        "system": "P0 rules + P3 multi-intent (offline tất định)",
        "exact_match": sum(exact) / n,
        "f1_mean": sum(f1s) / n,
        "f1_ci95": intent_boot["ci95"],
        "exact_ci95": intent_exact_boot["ci95"],
        "clarify_ok": sum(clr_ok) / n,
        "per_category": per_cat,
        "error_rows": [r for r in rows if not r["exact"]][:200],
        "limitations": {
            "kappa": ("expected_intent do GENERATOR tạo (không phải nhãn người) "
                      "-> kappa/rules-vs-Jev chỉ đo NẤT QUÁN trên label tổng hợp, "
                      "KHÔNG phải độ đúng so với vàng người. Luận văn phải tự "
                      "khai báo hạn chế này (gold standard = heuristics thiết kế)."),
            "self_consistency": ("P0+P3 là rules tất định -> self-consistency = 1.0 "
                                 "(cùng input luôn cùng output, không có LLM). Với arm "
                                 "LLM (Jev/Ollama) khi có key: chạy 3 lần, đếm nhất "
                                 "trả intent rồi mới báo số - KHÔNG bỏ qua bước này."),
            "llm_stress": ("5 loại stress hiện chạy TẤT ĐỊNH (offline). Stress cần "
                           "LLM (mơ hồ, lóng tiếng Việt) chỉ đo được khi Ollama/Jev "
                           "chạy trên máy người dùng (tuần 13)."),
            "dense": ("hash-proxy CHỨNG MINH CƠ CHẾ, KHÔNG phải số nghiên cứu. "
                      "Số chính thức = --embed ollama (nomic-embed-text) + E3 Jev key."),
        },
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[p6] kết quả -> {out/'results_retrieval.json'}, "
          f"{out/'results_intent.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
