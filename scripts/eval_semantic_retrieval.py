"""Compare hash and Ollama embeddings at RRF and optionally after Jev reranking."""

import argparse
import json
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from src.config import Settings
from src.kb2 import KBRetrieverV2
from src.services.decisions import JevArm
from src.services.embedding_service import EmbeddingService


def _matches(chunk_id, query):
    if "must_chunk" in query:
        return chunk_id == query["must_chunk"]
    return chunk_id.split("::", 1)[0] == query["must_process"]


def evaluate(query_path, index_path, models, reranker=None):
    queries = json.loads(query_path.read_text(encoding="utf-8"))["queries"]
    results = {}
    for label, options in models.items():
        retriever = KBRetrieverV2(index_path, pool_k=10, top_k=5 if reranker else 10,
                                 rrf_k=60, expand=False, reranker=reranker,
                                 reranker_mode="jev" if reranker else "weighted", **options)
        warmup_start = perf_counter()
        retriever.search(queries[0]["q"], arm="rrf")
        warmup_ms = round((perf_counter() - warmup_start) * 1000, 2)
        rows = []
        for query in queries:
            start = perf_counter()
            hits = retriever.search(query["q"], arm=None if reranker else "rrf")
            latency_ms = round((perf_counter() - start) * 1000, 2)
            candidate_rank = next((i for i, chunk_id in enumerate(retriever._last_candidate_ids, 1)
                                   if _matches(chunk_id, query)), None)
            rerank = retriever._last_rerank if reranker else {"actual_arm": "rrf"}
            rank = next((i for i, hit in enumerate(hits, 1) if _matches(hit.chunk_id, query)), None)
            rows.append({**query, "candidate_rank": candidate_rank, "rank": rank,
                         "rerank": rerank, "latency_ms": latency_ms})

        expected_arm = "jev" if reranker else "rrf"
        valid = [row for row in rows if row["rerank"]["actual_arm"] == expected_arm]
        ranks = [row["rank"] or 11 for row in valid]
        results[label] = {
            "top10_hits": sum(row["candidate_rank"] is not None for row in rows),
            "valid_final_rankings": len(valid),
            "top5_hits": sum(rank <= 5 for rank in ranks),
            "mrr_at5": round(mean(1 / rank if rank <= 5 else 0 for rank in ranks), 4) if valid else None,
            "warmup_ms": warmup_ms,
            "median_ms": round(median(row["latency_ms"] for row in rows), 2),
            "queries": rows,
        }
    return {"n": len(queries), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="nomic-embed-text")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--jev", action="store_true", help="Rerank the 28 chunk-labeled queries with Jev for both providers")
    args = parser.parse_args()

    settings = Settings()
    if args.jev and (not settings.jev_enabled or not settings.jev_api_key):
        parser.error("--jev requires Jev enabled and a TypeSafe API key")
    reranker = JevArm(settings) if args.jev else None
    kb = settings.kb_dir
    index = kb / "index.json"
    embedder = EmbeddingService(model=args.model, base_url=args.base_url)
    models = {"hash": {}, args.model: {"embed_fn": embedder.embed_query,
                                        "embed_documents": embedder.embed_documents}}
    report = {"stage": "Jev Score after RRF" if reranker else "BM25 + cosine + RRF, before rerank",
              "pool_size": 10, "rrf_k": 60}
    datasets = ("eval_semantic_queries.json",) if reranker else ("eval_semantic_queries.json", "eval_queries.json")
    for filename in datasets:
        report[filename] = evaluate(kb / filename, index, models, reranker)
        result = report[filename]
        for name, values in result["results"].items():
            print(f"{filename} | {name}: top10={values['top10_hits']}/{result['n']} "
                  f"top5={values['top5_hits']}/{values['valid_final_rankings']} "
                  f"MRR@5={values['mrr_at5']} "
                  f"median={values['median_ms']:.2f}ms", flush=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
