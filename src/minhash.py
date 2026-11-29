"""
P6 - MinHash + LSH thuần Python (không phụ thuộc datasketch/numpy).

NGUYÊN TẮC:
- Mọi hash = SHA-1 (chuẩn, cross-platform, cross-python) -> signature
  DETERMINISTIC: cùng nội dung + cùng b/bands/rows = cùng kết quả,
  chạy lại bất kỳ lúc nào cũng ra số như nhau (yêu cầu reproducible).
- MinHash ước lượng Jaccard trên tập shingle (word 1-2-3 gram). KHÔNG
  dùng char n-gram: (a) đắt ở tập lớn, (b) gần-đủ - cùng trigram word
  đã bắt typo tiếng Việt phổ biến ('khong chay' vs 'không chạy' khác
  trigram -> không gộp sai, 'vị trí' vs 'vịtrí' - chấp nhận không bắt,
  vì mục tiêu là dedup NÉO (bản sao/paraphrase nhẹ từ generator), không
  phải dedup typo học thuật.
- LSH (banding) chỉ GOM CẶP ƯỚNG VIÊN, caller VERIFY bằng Jaccard thật
  (LSH không dùng để kết luận trùng - tránh false negative âm tính).
- Hiệu năng: cache tập shingle/doc, LSH 16 bands x 4 rows (b=64).
"""

from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Sequence, Set, Tuple

_WORD = re.compile(r"[a-zà-ỹ0-9]+")


def normalize(text: str) -> str:
    """Lowercase + ép khoảng trắng (giữ dấu tiếng Việt)."""
    return " ".join((text or "").lower().split())


def shingles(text: str, cache: Dict[str, Set[str]] | None = None) -> Set[str]:
    """Tập shingle word 1/2/3-gram. Cache theo bản text đã chuẩn hoá
    (dataset có câu lặp lại: 'Trân trọng' x N thư -> tính 1 lần)."""
    norm = normalize(text)
    if cache is not None:
        hit = cache.get(norm)
        if hit is not None:
            return hit
    words = norm.split()
    if not words:
        if cache is not None:
            cache[norm] = set()
        return set()
    s: Set[str] = set()
    for n in (1, 2, 3):
        for i in range(max(0, len(words) - n + 1)):
            s.add("##".join(words[i:i + n]))
    if cache is not None:
        cache[norm] = s
    return s


_M = 1 << 61  # 2^61 (chuẩn minhash, tránh so sánh tràn)


def minhash_signature(text: str, b: int = 64,
                      cache: Dict[str, Set[str]] | None = None) -> List[int]:
    """Signature b giá trị: min H_s(x) của mỗi shingle x qua b hàm băm
    H_s(x) = int(sha1(f'{s}:{x}'),16) mod 2^61. Deterministic."""
    sh = shingles(text, cache)
    sig: List[int] = []
    for s in range(b):
        best = _M
        for x in sh:
            h = int(hashlib.sha1(f"{s}:{x}".encode("utf-8")).hexdigest(), 16) % _M
            if h < best:
                best = h
        sig.append(best)
    return sig


def jaccard(a: str, b: str,
            cache: Dict[str, Set[str]] | None = None) -> float:
    """Jaccard thật trên tập shingle (bước VERIFY của LSH)."""
    A, B = shingles(a, cache), shingles(b, cache)
    union = len(A | B)
    return (len(A & B) / union) if union else 0.0


def lsh_candidates(sigs: Dict[str, List[int]],
                   bands: int = 16, rows: int = 4) -> List[Tuple[str, str]]:
    """Gom cặp ứng viên (không phải kết luận trùng). b phải = bands*rows.
    Bucket theo (band, hash(dải rows)) -> 2 doc giống nhau (J>=threshold)
    có xác suất cao rơi cùng bucket ít nhất 1 band."""
    keys: Dict[Tuple[int, int], List[str]] = {}
    for doc_id, sig in sigs.items():
        if len(sig) != bands * rows:
            raise ValueError(f"signature phải có {bands * rows} giá trị")
        for bi in range(bands):
            key = (bi, hash(tuple(sig[bi * rows:(bi + 1) * rows])))
            keys.setdefault(key, []).append(doc_id)
    out: List[Tuple[str, str]] = []
    seen: set = set()
    for ids in keys.values():
        if len(ids) < 2:
            continue
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                p = (ids[i], ids[j])
                p = p if ids[i] <= ids[j] else (ids[j], ids[i])
                if p not in seen:
                    seen.add(p)
                    out.append(p)
    return out


def find_duplicates(items: Sequence[str], *,
                    threshold: float = 0.85, b: int = 64,
                    bands: int = 16, rows: int = 4) -> Dict[str, int]:
    """Trả {index_con: index_chu}: các doc (gần) trùng, chỉ giữ index
    nhỏ nhất làm chủ. LSH rút gọn + VERIFY Jaccard + union-find gộp
    cụm (khi A~B, B~C -> cùng cụm; chủ = index đầu). Deterministic:
    cùng input -> cùng mapping, vì union theo thứ tự index tăng.
    """
    n = len(items)
    cache: Dict[str, Set[str]] = {}
    sigs = {str(i): minhash_signature(items[i], b, cache) for i in range(n)}
    cands = lsh_candidates(sigs, bands, rows)

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[max(rx, ry)] = min(rx, ry)   # index nhỏ làm chủ

    for ia, ib in cands:
        i, j = int(ia), int(ib)
        if jaccard(items[i], items[j], cache) >= threshold:
            union(i, j)

    dup: Dict[str, int] = {}
    for i in range(n):
        r = find(i)
        if r != i:
            dup[str(i)] = r
    return dup
