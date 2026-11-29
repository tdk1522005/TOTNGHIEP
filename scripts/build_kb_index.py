"""
build_kb_index.py - xây INDEX CHUNG cho KB v2 (tuần 11, P1).

Một index duy nhất cho CẢ KB-1 (SOP) lẫn KB-2 (rules) vì retrieval v2
(P2: BM25 + RRF + rerank) phải so được "sự phù hợp" của mọi chunk với
nhau, không chia index riêng theo tầng.

Mỗi dòng index = 1 chunk + metadata đầy đủ để P2/P3 dùng:
    chunk_id, process_id, version, layer, section, text,
    related_process_ids, effective_from, supersedes

CHỈ index process ACTIVE (registry quyết định) -> đây là cơ chế
"0 câu trả lời dùng bản cũ" của P1. File output: data/kb_v2/index.json.

KHÔNG cần mạng / FAISS (dense vectors là phần của P2).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.kb.store import KBStore  # noqa: E402

DEFAULT_ROOT = Path("data/kb_v2")


def build(root: Path) -> int:
    store = KBStore(root)
    rep = store.report()
    if rep["problems"]:
        print("WARNING - registry chưa nhất quán:")
        for x in rep["problems"]:
            print("  -", x)

    rows = []
    for c in store.all_chunks():
        doc = store.get_doc(c.process_id)
        rows.append({
            "chunk_id": c.chunk_id,
            "process_id": c.process_id,
            "version": c.version,
            "layer": getattr(doc, "layer", None) if doc else None,
            "section": c.section,
            "text": c.text,
            "related_process_ids": list(c.related_process_ids),
            "effective_from": doc.effective_from if doc else "",
            "supersedes": doc.supersedes if doc else [],
        })
    out = root / "index.json"
    out.write_text(json.dumps({"root": str(root), "chunks": rows},
                              ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"[build_kb_index] {len(rows)} chunks -> {out}")
    for r in rows[:3]:
        print(f"  - {r['chunk_id']} ({r['version']})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = ap.parse_args(argv)
    return build(args.root)


if __name__ == "__main__":
    raise SystemExit(main())