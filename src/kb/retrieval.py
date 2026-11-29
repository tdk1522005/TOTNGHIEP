"""
KB v2 - retrieval tầng KB (tuần 11, P1).

3 bước, tất cả deterministic (offline, tái lập được):
  1. BM25 (rank_bm25) trên index CHUNG của KB-1 + KB-2 -> top-10.
  2. Lọc theo PHIÊN BẢN: index chỉ chứa process active đúng bản.
  3. Graph expansion: kéo chunk đầu của các process liên kết.

Vì sao BM25 chứ không phải dense-only: truy vấn tiếng Việt nghiệp vụ
("bảo hành bao nhiêu tháng") cần khớp TỪ (12 tháng, 24 tháng, mã chẩn
đoán) - BM25 làm việc này tốt hơn embedding và tái lập được 100%.
Dense (FAISS + RRF + rerank Jev) là phần của P2; module này đã tách
riêng để P2 ghép vào mà không phải viết lại.

Mỗi RetrievalHit mang metadata đầy đủ để tầng trên kiểm chứng được
"câu trả lời này dùng bản nào" (đó là tiêu chí P1).
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_STOP = {
    "va", "cua", "cho", "toi", "khach", "hang", "khong", "co", "la", "vao",
    "de", "bi", "the", "voi", "mot", "nhu", "thi", "nay", "do",
}


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


def tokenize(text: str) -> List[str]:
    """Tách từ: bỏ dấu + lowercase để 'bảo hành' ~ 'bao hanh'."""
    toks = _TOKEN_RE.findall(_strip_accents(text).lower())
    return [w for w in toks if w not in _STOP and len(w) > 1]


@dataclass
class RetrievalHit:
    chunk_id: str
    process_id: str
    version: str
    layer: str
    section: str
    text: str
    score: float = 0.0
    bm25_rank: int = 0
    expanded: bool = False            # True = do graph expansion kéo vào
    related_process_ids: List[str] = field(default_factory=list)
    effective_from: str = ""
    supersedes: List[str] = field(default_factory=list)

    def as_record(self) -> Dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "process_id": self.process_id,
            "version": self.version,
            "layer": self.layer,
            "section": self.section,
            "score": round(self.score, 4),
            "bm25_rank": self.bm25_rank,
            "expanded": self.expanded,
            "effective_from": self.effective_from,
        }


class KBRetriever:
    """BM25 + lọc version + graph expansion trên index KB v2."""

    def __init__(self, index_path: Path, top_k: int = 5,
                 pool_k: int = 10, expand: bool = True,
                 max_expand: int = 2):
        self.index_path = Path(index_path)
        self.top_k = top_k
        self.pool_k = pool_k
        self.expand = expand
        self.max_expand = max_expand
        self.chunks: List[Dict[str, Any]] = []
        self._bm25 = None
        self._load()

    # ------------------------------------------------------------- loading
    def _load(self) -> None:
        if not self.index_path.exists():
            raise FileNotFoundError(
                f"không có KB index: {self.index_path}. "
                f"Chạy: python -m scripts.build_kb_index")
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        self.chunks = data.get("chunks", [])
        self._build_bm25()

    def _build_bm25(self) -> None:
        try:
            from rank_bm25 import BM25Okapi
        except ImportError:
            raise ImportError("thiếu rank-bm25. Chạy: pip install rank-bm25")
        corpus = [tokenize(c.get("text", "")) for c in self.chunks]
        if not corpus or not any(corpus):
            self._bm25 = None
            return
        self._bm25 = BM25Okapi(corpus)

    # ------------------------------------------------------------ searching
    def search(self, query: str, *, top_k: Optional[int] = None,
               expand: Optional[bool] = None) -> List[RetrievalHit]:
        k = top_k or self.top_k
        do_expand = self.expand if expand is None else expand
        if self._bm25 is None:
            return []
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        scores = self._bm25.get_scores(q_tokens)
        # top-pool theo điểm BM25
        order = sorted(range(len(self.chunks)),
                       key=lambda i: (-float(scores[i]), i))
        pool = order[: max(self.pool_k, k)]
        hits: List[RetrievalHit] = []
        for rank, i in enumerate(pool, 1):
            if float(scores[i]) <= 0:
                continue
            hits.append(self._to_hit(self.chunks[i], float(scores[i]), rank))
        # cắt top-k chunk GỐC (theo điểm BM25)
        hits = hits[:k]
        # graph expansion SAU top-k: kéo chunk đầu của process liên kết.
        # Kết quả = top_k + tối đa max_expand (giới hạn để không pha loãng).
        if do_expand and hits:
            hits = self._expand(hits, k)
        return hits

    def _to_hit(self, c: Dict[str, Any], score: float,
                rank: int) -> RetrievalHit:
        return RetrievalHit(
            chunk_id=c["chunk_id"], process_id=c["process_id"],
            version=c.get("version", ""), layer=c.get("layer") or "",
            section=c.get("section", ""), text=c.get("text", ""),
            score=score, bm25_rank=rank,
            related_process_ids=list(c.get("related_process_ids", [])),
            effective_from=c.get("effective_from", ""),
            supersedes=list(c.get("supersedes", [])),
        )

    def _expand(self, hits: List[RetrievalHit], k: int) -> List[RetrievalHit]:
        """Kéo chunk đầu (intro) của process liên kết đang active.

        Process liên kết phải ACTIVE trong index (index chỉ build bản
        active). Bản cũ đã vô hiệu không có trong index -> không thể vô
        tình kéo lại nội dung bản cũ (điều kiện để "0 câu dùng bản cũ").
        """
        by_pid: Dict[str, List[Dict[str, Any]]] = {}
        for c in self.chunks:
            by_pid.setdefault(c["process_id"], []).append(c)
        seen = {h.chunk_id for h in hits}
        extra: List[RetrievalHit] = []
        for h in hits:
            for rid in h.related_process_ids:
                cands = by_pid.get(rid) or []
                if not cands:
                    continue
                head = cands[0]
                if head["chunk_id"] in seen:
                    continue
                seen.add(head["chunk_id"])
                e = self._to_hit(head, h.score * 0.5,
                                 len(hits) + len(extra) + 1)
                e.expanded = True
                extra.append(e)
                if len(extra) >= self.max_expand:
                    return hits + extra
        return hits + extra