"""
P2 - Retrieval v2: BM25 (lexical) + dense (vector) -> RRF -> rerank -> top-5.

Kiến trúc 4 tầng (mỗi tầng thay thế được, không phụ thuộc tầng sau):
  T1 BM25 (rank_bm25)        -> danh sách xếp hạng theo TỪ
  T2 dense (cosine)          -> danh sách xếp hạng theo VECTOR
  T3 RRF (Reciprocal Rank Fusion, k=60) -> hợp nhất 2 danh sách
  T4 rerank (Jev Score hoặc weighted) -> xếp lại top-pool -> top-5

VÌ SAO RRF (không phải cộng điểm thô):
- Điểm BM25 (không chuẩn hoá) và điểm cosine (0..1) khác thang đo ->
  cộng thô phải chọn trọng số, tinh chỉnh theo tập dev.
- RRF chỉ dùng THỨ HẠNG: score = sum(1/(k + rank_i)), k=60. Không cần
  chuẩn hoá, không cần trọng số, ổn định khi thêm tầng mới. Đây là lý
  do chọn RRF làm tầng hợp nhất MẶC ĐỊNH (config retrieval_rrf_k=60).

ARM THỰC NGHIỆM (để chạy E0-E4 tuần 13):
  E0 = BM25 thuần
  E1 = dense thuần
  E2 = BM25 + dense + RRF
  E3 = E2 + rerank Jev
  E4 = E2 + rerank weighted (deterministic, offline)
Mỗi arm trả về cùng 1 cấu trúc -> so sánh được trên cùng tập query có
label (recall@k, MRR).

TÍNH TÁI LẬP: không có tầng nào phụ thuộc thứ tự dict/điểm float ngẫu
nhiên. Rerank Jev cần key -> thiếu key thì DEGRADE sang weighted và ghi
lý do (jev_reason), KHÔNG bịa điểm.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
import math

from src.kb.retrieval import KBRetriever
from src.kb2.embeddings import hash_embedding

RRF_K = 60


@dataclass
class ScoredChunk:
    chunk_id: str
    process_id: str
    version: str
    layer: str
    section: str
    text: str
    bm25_score: float = 0.0
    bm25_rank: int = 0
    dense_score: float = 0.0
    dense_rank: int = 0
    rrf_score: float = 0.0
    rerank_score: Optional[float] = None
    final_rank: int = 0
    expanded: bool = False
    jev_reason: str = ""

    def as_record(self) -> Dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "process_id": self.process_id,
            "version": self.version,
            "section": self.section,
            "bm25_score": round(self.bm25_score, 4),
            "dense_score": round(self.dense_score, 4),
            "rrf_score": round(self.rrf_score, 6),
            "rerank_score": (round(self.rerank_score, 4)
                             if self.rerank_score is not None else None),
            "final_rank": self.final_rank,
            "expanded": self.expanded,
            "jev_reason": self.jev_reason,
        }


class KBRetrieverV2:
    """Retrieval v2 trên index KB v2 (data/kb_v2/index.json)."""

    def __init__(self, index_path: Path, *, top_k: int = 5,
                 pool_k: int = 10, rrf_k: int = RRF_K,
                 use_bm25: bool = True, use_dense: bool = True,
                 use_rrf: bool = True, reranker: Optional[Any] = None,
                 reranker_mode: str = "weighted",
                 embed_fn=None, expand: bool = True, embed_documents=None):
        self.index_path = Path(index_path)
        self.top_k = top_k
        self.pool_k = pool_k
        self.rrf_k = rrf_k
        self.use_bm25 = use_bm25
        self.use_dense = use_dense
        self.use_rrf = use_rrf
        self.reranker = reranker
        self.reranker_mode = reranker_mode
        self.embed_fn = embed_fn or hash_embedding
        self.embed_documents = embed_documents
        self._last_rerank = {"actual_arm": "weighted", "model": "",
                             "latency_ms": None,
                             "fallback_reason": "weighted_configured"}
        self.expand = expand
        self._arm: Optional[str] = None
        # BM25 dùng lại lớp P1 (đã kiểm chứng) - không viết lại
        self._lex = KBRetriever(self.index_path, top_k=top_k, pool_k=pool_k,
                                expand=False)
        self.chunks: List[Dict[str, Any]] = self._lex.chunks
        self._vecs: Optional[List[List[float]]] = None

    # ------------------------------------------------------------- vectors
    def _embed_corpus(self) -> List[List[float]]:
        if self._vecs is None:
            texts = [chunk.get("text", "") for chunk in self.chunks]
            vectors = (self.embed_documents(texts) if self.embed_documents is not None
                       else [self.embed_fn(text) for text in texts])
            if len(vectors) != len(texts) or (vectors and (
                not vectors[0] or any(len(vector) != len(vectors[0]) for vector in vectors)
            )):
                raise ValueError("Invalid corpus embedding batch")
            self._vecs = vectors
        return self._vecs

    def _dense_scores(self, query: str) -> List[float]:
        import math
        qv = self.embed_fn(query)
        corpus = self._embed_corpus()
        if corpus and len(qv) != len(corpus[0]):
            raise ValueError("Query and corpus embeddings have different dimensions")
        nq = math.sqrt(sum(a * a for a in qv)) or 1.0
        out = []
        for v in corpus:
            dot = sum(a * b for a, b in zip(qv, v))
            nv = math.sqrt(sum(b * b for b in v)) or 1.0
            out.append(dot / (nq * nv))
        return out

    # -------------------------------------------------------------- search
    def search(self, query: str, *, top_k: Optional[int] = None,
               arm: Optional[str] = None,
               candidate_ids: Optional[set[str]] = None) -> List[ScoredChunk]:
        """arm: None = cấu hình hiện tại; 'bm25'|'dense'|'rrf' ép 1 arm
        (để chạy ablation E0/E1/E2 trên cùng tập query)."""
        k = top_k or self.top_k
        self._active_pool_size = max(self.pool_k, k)
        if arm is None:
            use_bm25, use_dense, use_rrf = self.use_bm25, self.use_dense, self.use_rrf
        elif arm == "bm25":       # E0: BM25 thuần
            use_bm25, use_dense, use_rrf = True, False, False
        elif arm == "dense":      # E1: dense thuần
            use_bm25, use_dense, use_rrf = False, True, False
        elif arm == "rrf":        # E2: BM25 + dense + RRF, KHÔNG rerank
            use_bm25, use_dense, use_rrf = True, True, True
        else:
            raise ValueError(f"arm chưa nhận: {arm}")
        self._arm = arm

        by_id: Dict[str, ScoredChunk] = {}

        # ---- T1: BM25
        bm25_rank: Dict[str, int] = {}
        bm25_score: Dict[str, float] = {}
        if use_bm25:
            hits = self._lex.search(query, top_k=len(self.chunks) or 1,
                                    expand=False)
            for h in hits:
                if candidate_ids is not None and h.chunk_id not in candidate_ids:
                    continue
                bm25_rank[h.chunk_id] = len(bm25_rank) + 1
                bm25_score[h.chunk_id] = h.score

        # ---- T2: dense
        dense_rank: Dict[str, int] = {}
        dense_score: Dict[str, float] = {}
        if use_dense:
            scores = self._dense_scores(query)
            eligible = (i for i, chunk in enumerate(self.chunks)
                        if candidate_ids is None or chunk["chunk_id"] in candidate_ids)
            order = sorted(eligible, key=lambda i: (-scores[i], i))
            for rank, i in enumerate(order[: max(self.pool_k, k)], 1):
                if scores[i] <= 0:
                    continue
                cid = self.chunks[i]["chunk_id"]
                dense_rank[cid] = rank
                dense_score[cid] = float(scores[i])

        # ---- T3: hợp nhất
        pool_ids: List[str] = []
        if use_rrf:
            rrf: Dict[str, float] = {}
            for cid, r in bm25_rank.items():
                rrf[cid] = rrf.get(cid, 0.0) + 1.0 / (self.rrf_k + r)
            for cid, r in dense_rank.items():
                rrf[cid] = rrf.get(cid, 0.0) + 1.0 / (self.rrf_k + r)
            # sort theo RRF, tie-break theo chunk_id (deterministic)
            pool_ids = sorted(rrf.keys(),
                              key=lambda c: (-rrf[c], c))[: max(self.pool_k, k)]
        elif use_bm25:
            pool_ids = sorted(bm25_rank.keys(),
                              key=lambda c: (bm25_rank[c], c))[: max(self.pool_k, k)]
        else:
            pool_ids = sorted(dense_rank.keys(),
                              key=lambda c: (dense_rank[c], c))[: max(self.pool_k, k)]

        for cid in pool_ids:
            c = self._chunk_by_id(cid)
            if c is None:
                continue
            by_id[cid] = ScoredChunk(
                chunk_id=cid, process_id=c["process_id"],
                version=c.get("version", ""), layer=c.get("layer") or "",
                section=c.get("section", ""), text=c.get("text", ""),
                bm25_score=bm25_score.get(cid, 0.0),
                bm25_rank=bm25_rank.get(cid, 0),
                dense_score=dense_score.get(cid, 0.0),
                dense_rank=dense_rank.get(cid, 0),
                rrf_score=(1.0 / (self.rrf_k + bm25_rank[cid]) if cid in bm25_rank else 0.0)
                + (1.0 / (self.rrf_k + dense_rank[cid]) if cid in dense_rank else 0.0),
            )

        pool = list(by_id.values())
        self._last_candidate_ids = list(pool_ids)
        if not pool:
            self._last_rerank = {"actual_arm": "none", "model": "", "latency_ms": None,
                                 "fallback_reason": "no_candidates"}
            return []

        # ---- T4: rerank
        self._rerank(query, pool)

        # xếp hạng cuối
        pool.sort(key=lambda s: (-(s.rerank_score if s.rerank_score is not None
                                  else s.rrf_score if use_rrf else
                                  s.bm25_score if use_bm25 else s.dense_score),
                                 s.chunk_id))
        for i, s in enumerate(pool, 1):
            s.final_rank = i
        top = pool[:k]

        # ---- graph expansion (P1) -> bổ sung sau top-k
        if self.expand and top and candidate_ids is None:
            top = self._expand(top, k)
        return top

    # -------------------------------------------------------------- rerank
    def _rerank(self, query: str, pool: List[ScoredChunk]) -> None:
        """T4. weighted = deterministic offline; jev = arm thực nghiệm.

        Arm E2 (ép arm="rrf") KHÔNG rerank: thứ tự theo RRF thuần. Nếu
        rerank chạy ở arm này thì tham số rrf_k bị phủ đè và ablation
        E0/E2 so sánh không còn đo đúng tầng hợp nhất.

        Weighted PHẢI chuẩn hoá điểm BM25 trong pool về [0,1] trước khi
        trộn với dense (dense vốn đã 0..1 còn BM25 là điểm thô, có thể
        >10). Không chuẩn hoá -> trọng số 0.3 của BM25 bị "nuốt" và arm
        weighted thực chất chỉ đo dense (sai so với nghĩa của nó).
        """
        if getattr(self, "_arm", None) == "rrf":
            return  # E2: xếp theo RRF thuần, không rerank
        if self.reranker_mode == "weighted" or self.reranker is None:
            self._rerank_weighted(pool)
            self._last_rerank = {"actual_arm": "weighted", "model": "",
                                 "latency_ms": None,
                                 "fallback_reason": "weighted_configured"}
            return
        self._last_rerank = {"actual_arm": "weighted", "model": "",
                             "latency_ms": None,
                             "fallback_reason": "jev_unavailable"}
        # arm Jev
        passages = [s.text for s in pool]
        try:
            try:
                dec = self.reranker.rerank(query, passages,
                                           request_id="kb-rerank")
            except TypeError as exc:
                if "request_id" not in str(exc):
                    raise
                dec = self.reranker.rerank(query, passages)
        except Exception as e:                      # pragma: no cover
            reason = f"EXC:{type(e).__name__}"
            for s in pool:
                s.jev_reason = reason
            self._last_rerank["fallback_reason"] = reason
            self._rerank_weighted(pool)
            return
        scores = getattr(dec, "scores", None)
        if not scores:
            scores = getattr(dec, "value", None)
        if not scores:
            scores = {}
        raw = [scores.get(str(i)) if isinstance(scores, dict) else None
               for i in range(len(pool))]
        available = bool(getattr(dec, "available", getattr(dec, "ok", False)))
        valid = (available and all(isinstance(value, (int, float))
                                   and math.isfinite(float(value))
                                   and 0.0 <= float(value) <= 9.0
                                   for value in raw))
        if not valid:
            reason = (getattr(dec, "reason", "") or getattr(dec, "typed_error", "")
                      or "jev_unavailable") if not available else \
                      "invalid_or_incomplete_scores"
            for chunk in pool:
                chunk.jev_reason = reason
            self._last_rerank.update({"fallback_reason": reason,
                                      "model": getattr(dec, "model", ""),
                                      "latency_ms": getattr(dec, "latency_ms", None)})
            self._rerank_weighted(pool)
            return
        for index, chunk in enumerate(pool):
            chunk.rerank_score = float(raw[index])
            chunk.jev_reason = ""
        self._last_rerank = {"actual_arm": "jev", "model": getattr(dec, "model", ""),
                             "latency_ms": getattr(dec, "latency_ms", None),
                             "fallback_reason": ""}
        return

    # ------------------------------------------------------------- helpers
    def _chunk_by_id(self, chunk_id: str) -> Optional[Dict[str, Any]]:
        for c in self.chunks:
            if c["chunk_id"] == chunk_id:
                return c
        return None

    def _expand(self, top: List[ScoredChunk], k: int) -> List[ScoredChunk]:
        """Kéo chunk đầu của process liên kết (bản ACTIVE trong index)."""
        by_pid: Dict[str, List[Dict[str, Any]]] = {}
        for c in self.chunks:
            by_pid.setdefault(c["process_id"], []).append(c)
        seen = {s.chunk_id for s in top}
        extra: List[ScoredChunk] = []
        for s in top:
            c = self._chunk_by_id(s.chunk_id)
            if not c:
                continue
            for rid in c.get("related_process_ids", []):
                cands = by_pid.get(rid) or []
                if not cands:
                    continue
                head = cands[0]
                if head["chunk_id"] in seen:
                    continue
                seen.add(head["chunk_id"])
                e = ScoredChunk(
                    chunk_id=head["chunk_id"], process_id=head["process_id"],
                    version=head.get("version", ""),
                    layer=head.get("layer") or "",
                    section=head.get("section", ""), text=head.get("text", ""),
                    rrf_score=s.rrf_score * 0.5, expanded=True,
                    rerank_score=0.0)
                extra.append(e)
                if len(extra) >= 2:
                    return top + extra
        return top + extra

    def _rerank_weighted(self, pool: List[ScoredChunk]) -> None:
        """weighted = 0.7*dense + 0.3*bm25_norm (chuẩn hoá BM25 theo max pool)."""
        max_bm25 = max((s.bm25_score for s in pool), default=0.0) or 1.0
        for s in pool:
            s.rerank_score = (0.7 * s.dense_score
                             + 0.3 * (s.bm25_score / max_bm25))
