"""
eval_retrieval.py - ablation retrieval v2 (tuần 11, P2).

Chạy 5 arm E0-E4 trên tập query CÓ LABEL (data/kb_v2/eval_queries.json)
và báo recall@5 + MRR cho mỗi arm.

    E0: BM25 thuần
    E1: dense thuần
    E2: BM25 + dense + RRF (không rerank)
    E3: E2 + rerank Jev (cần TYPESAFE_API_KEY, thiếu thì ghi "không chạy")
    E4: E2 + rerank weighted (deterministic, offline)

Lưu ý luận văn: dense mặc định dùng hash_embedding (proxy deterministic,
offline). Chạy --embed ollama để dùng nomic-embed-text thật (kết quả
nghiên cứu); run mặc định (hash) chỉ để kiểm chứng CƠ CHẾ pipeline.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.kb2 import KBRetrieverV2  # noqa: E402


# Harden output trên Windows (codepage cp1258 thiếu ký tự như 'ả'):
# không crash khi print -> ký tự không mã hoá được thay bằng '?'.
for _stream in ("stdout", "stderr"):
    _s = getattr(sys, _stream)
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(errors="replace")
        except Exception:
            pass


def load_queries(path: Path) -> list:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["queries"]


def recall_at_k(hits, must_process: str, k: int = 5) -> float:
    top = hits[:k]
    return 1.0 if any(h.process_id == must_process for h in top) else 0.0


def mrr(hits, must_process: str, k: int = 5) -> float:
    """MRR: 1/vị trí đầu tiên xuất hiện process đúng trong top-k."""
    for i, h in enumerate(hits[:k], 1):
        if h.process_id == must_process:
            return 1.0 / i
    return 0.0


def run_arm(queries, retriever_factory):
    recs, mrrs = [], []
    for item in queries:
        hits = retriever_factory(item["q"])
        recs.append(recall_at_k(hits, item["must_process"]))
        mrrs.append(mrr(hits, item["must_process"]))
    return (sum(recs) / len(recs), sum(mrrs) / len(mrrs))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ablation retrieval v2")
    ap.add_argument("--index", default="data/kb_v2/index.json")
    ap.add_argument("--queries", default="data/kb_v2/eval_queries.json")
    ap.add_argument("--embed", choices=["hash", "ollama"], default="hash",
                    help="hash = proxy deterministic (offline); "
                         "ollama = nomic-embed-text thật (cần Ollama chạy)")
    args = ap.parse_args(argv)

    embed_fn = None
    if args.embed == "ollama":
        try:
            from src.services.embedding_service import EmbeddingService
            _emb = EmbeddingService()

            def embed_fn(text):          # noqa: F811
                return _emb.embed(text)
            print("dense = nomic-embed-text (OLLAMA THẬT - số nghiên cứu)")
        except Exception as e:
            print(f"Không dùng được Ollama ({e}) -> fallback hash proxy.")
            embed_fn = None

    idx = Path(args.index)
    queries = load_queries(Path(args.queries))
    print(f"index : {idx}  |  queries: {len(queries)}")
    print("-" * 62)

    def mk(arm, **kw):
        # BUG-fix (P6): trước đây `arm` bị LẶNG (không truyền vào
        # KBRetrieverV2) -> cả 5 arm chạy cùng cấu hình default.
        # Giờ: arm E0/E1/E2 chọn nguồn qua `search(arm=...)`.
        if embed_fn is not None:
            kw.setdefault("embed_fn", embed_fn)
        def run(q, top_k=5):
            r = KBRetrieverV2(idx, expand=False, **kw)
            return r.search(q, top_k=top_k, arm=arm) if arm else r.search(q, top_k=top_k)
        return run

    arms = [
        ("E0", "BM25 thuần",     mk("bm25")),
        ("E1", "dense thuần",    mk("dense")),
        ("E2", "BM25+dense+RRF", mk("rrf")),
    ]
    # arm E3: cần Jev
    try:
        from src.config import Settings
        from src.services.decisions import JevArm
        settings = Settings()
        if not settings.jev_api_key:
            settings.jev_api_key = os.environ.get("TYPESAFE_API_KEY") or None
        if not settings.jev_api_key:
            arms.append(("E3", "E2+rerank Jev", None))
        else:
            arm_obj = JevArm(settings)
            arms.append(("E3", "E2+rerank Jev",
                         mk(None, reranker=arm_obj, reranker_mode="jev")))
    except Exception as e:
        print(f"(không build được arm E3: {e})")
        arms.append(("E3", "E2+rerank Jev", None))

    for tag, label, fac in arms:
        if fac is None:
            print(f"{tag} {label:16} -> KHÔNG CHẠY ĐƯỢC (thiếu Jev key)")
            continue
        rec, m = run_arm(queries, fac)
        print(f"{tag} {label:16} -> recall@5={rec:.3f}  MRR={m:.3f}")

    # E4: E2 + rerank weighted (deterministic offline)
    rec, m = run_arm(queries, mk(None, reranker_mode="weighted"))
    print(f"E4 {'E2+rerank weighted':16} -> recall@5={rec:.3f}  MRR={m:.3f}")
    print("-" * 62)
    print("GHI kết quả vào data card; so arm E2/E3 trên CÙNG tập query.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())