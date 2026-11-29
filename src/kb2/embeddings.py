"""
P2 - layer embedding cho retrieval v2.

Ba chế độ (chọn qua parameter, KHÔNG hard-code):
- OllamaEmbedder (src/services/embedding_service.py): embedding thật
  nomic-embed-text (768d) - dùng khi chạy ablation nghiên cứu (tuần 13).
- hash_embedding (file này): embedding DETERMINISTIC 64d dựa trên hash
  token. Mục đích: (1) pipeline P2 chạy OFFLINE (test không cần Ollama),
  (2) arm "dense" trong ablation vẫn có thứ để so, (3) chứng minh cơ
  chế RRF độc lập với chất lượng model.

Lưu ý luận văn: kết quả so giữa arm dense phải nêu rõ dùng embedding nào
(ollama nomic-embed-text hay hash-proxy) - hash là proxy, không phải số
nghiên cứu (giống nguyên tắc "fake != kết quả nghiên cứu" của provider).
"""

from __future__ import annotations

import hashlib
import math
from typing import List

from src.kb.retrieval import tokenize

DIM = 64


def hash_embedding(text: str, dim: int = DIM) -> List[float]:
    """Embedding proxy: đếm token (đã bỏ dấu) -> vec dim chiều, normalize.

    Deterministic: cùng text -> cùng vec ở mọi máy (cần cho test
    reproducible). Hai đoạn chia sẻ nhiều token -> cos similarity cao
    (đủ để dense + BM25 có tương quan, phục vụ RRF)."""
    vec = [0.0] * dim
    for tok in tokenize(text):
        h = hashlib.md5(tok.encode("utf-8")).digest()
        i = int.from_bytes(h[:4], "big") % dim
        sign = 1.0 if h[4] % 2 == 0 else -1.0
        vec[i] += sign
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / n for x in vec]