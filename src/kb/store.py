"""
KB v2 - Kho tri thức 3 tầng (tuần 11, P1).

KB-1 : SOP (markdown) - quy trình xử lý từng nhóm nghiệp vụ
KB-2 : Rules (markdown) - điều kiện nghiệp vụ có VERSION (ngưỡng duyệt,
       mã chẩn đoán, gói dịch vụ, bảo hành...)
KB-3 : Facts - KHÔNG vector: giá/quota/hạn hợp đồng tra SQL theo ID
       (bảng hosting_plans/site_instances). Tầng này không nằm trong file
       này, chỉ được MÔ TẢ trong KB-2 để retrieval không bịa số.

Mỗi file KB = 1 "process" có front-matter:
    ---
    process_id: rules_warranty_v1
    version: v1
    effective_from: 2026-01-01
    active: true
    related_process_ids: []
    supersedes: []
    ---

NGUYÊN TẮC VERSION (bắt buộc cho luận văn): 1 process_id CHỈ có 1 phiên
bản active. `kb_update` CLI thêm bản mới + vô hiệu bản cũ (active: false
+ rút khỏi registry). Retrieval chỉ nhìn thấy chunk của process active
-> "đổi chính sách 12 -> 24 tháng: 0 câu trả lời dùng bản cũ".

Chunking: mỗi mục `##` là 1 chunk (kèm metadata process_id + version),
để khi graph expansion kéo thêm chunk đầu của process liên kết, hệ thống
biết "đoạn này thuộc quy trình nào, phiên bản nào".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

REGISTRY_NAME = "registry.json"

_FM_KEY_RE = re.compile(r"^([a-z_]+):\s*(.*)$")


def parse_front_matter(text: str) -> tuple[Dict[str, Any], str]:
    """Tách front-matter YAML-thuần (key: value, list JSON) khỏi body.

    Chỉ dùng syntax con tập YAML (không cần thư viện): các key chốt trong
    schema KB, value là chuỗi / số / true/false / list JSON (vd []).
    File không có front-matter -> metadata rỗng, toàn bộ là body.
    """
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if lines[0].strip() != "---":
        return {}, text
    meta: Dict[str, Any] = {}
    body_start = len(lines)
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            body_start = i + 1
            break
        m = _FM_KEY_RE.match(lines[i].strip())
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        if v.startswith("["):
            meta[k] = json.loads(v) if v != "[]" else []
        elif v in ("true", "false"):
            meta[k] = (v == "true")
        else:
            try:
                meta[k] = int(v)
            except ValueError:
                meta[k] = v
    return meta, "\n".join(lines[body_start:])


@dataclass
class KBChunk:
    chunk_id: str
    process_id: str
    version: str
    section: str
    text: str
    related_process_ids: List[str] = field(default_factory=list)
    active: bool = True


@dataclass
class KBDoc:
    process_id: str
    title: str
    version: str
    effective_from: str
    active: bool
    related_process_ids: List[str]
    supersedes: List[str]
    chunks: List[KBChunk]
    layer: str = "kb2"


class KBStore:
    """Đọc registry + các file KB (CHỈ process active).

    `root` = thư mục KB (mặc định data/kb_v2). Test hermetic: trỏ vào
    thư mục tạm, KHÔNG đụng KB thật trong repo.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self.registry = self._load_registry()
        self.docs: Dict[str, KBDoc] = {}
        self._load_docs()

    # ---------------------------------------------------------------- load
    def _load_registry(self) -> List[Dict[str, Any]]:
        p = self.root / REGISTRY_NAME
        if not p.exists():
            return []
        data = json.loads(p.read_text(encoding="utf-8"))
        return data.get("processes", [])

    def _load_docs(self) -> None:
        for entry in self.registry:
            # REGISTRY là nguồn sự thật về active (kb_update chỉ sửa registry;
            # front-matter có thể lệch khi chạy deprecate -> không tin nó).
            if not entry.get("active", True):
                continue  # đã deprecate -> KHÔNG index (audit vẫn giữ file)
            pid = entry["process_id"]
            fpath = self.root / entry["path"]
            if not fpath.exists():
                continue  # registry trỏ file thiếu -> bỏ qua (ghi report)
            text = fpath.read_text(encoding="utf-8")
            meta, body = parse_front_matter(text)
            chunks = self._chunk(pid, entry.get("version", ""),
                                  meta.get("related_process_ids", []),
                                  body)
            self.docs[pid] = KBDoc(
                process_id=pid,
                title=meta.get("title", entry.get("title", pid)),
                version=meta.get("version", entry.get("version", "")),
                effective_from=meta.get("effective_from",
                                        entry.get("effective_from", "")),
                active=True,
                related_process_ids=list(meta.get("related_process_ids", [])),
                supersedes=list(meta.get("supersedes", [])),
                chunks=chunks,
                layer=str(entry.get("layer", "kb2")),
            )

    @staticmethod
    def _chunk(pid: str, version: str, related: List[str],
               body: str) -> List[KBChunk]:
        """Mỗi `##` mục = 1 chunk; phần dẫn (trước `##` đầu) = intro."""
        parts: List[tuple[str, str]] = []
        cur_title, cur_buf = "intro", []
        for line in body.splitlines():
            if line.startswith("## "):
                if cur_buf and any(x.strip() for x in cur_buf):
                    parts.append((cur_title, "\n".join(cur_buf).strip()))
                cur_title = line[3:].strip()
                cur_buf = []
            elif line.startswith("# ") and not cur_buf and not parts:
                continue  # tiêu đề chính của file, bỏ
            else:
                cur_buf.append(line)
        if cur_buf and any(x.strip() for x in cur_buf):
            parts.append((cur_title, "\n".join(cur_buf).strip()))
        out = []
        for i, (title, text) in enumerate(p for p in parts if p[1]):
            out.append(KBChunk(
                chunk_id=f"{pid}::{title}",
                process_id=pid,
                version=version,
                section=title,
                text=text,
                related_process_ids=list(related),
            ))
        return out

    # ------------------------------------------------------------ truy vấn
    def all_chunks(self) -> List[KBChunk]:
        return [c for d in self.docs.values() for c in d.chunks]

    def get_doc(self, process_id: str) -> Optional[KBDoc]:
        return self.docs.get(process_id)

    def active_process_ids(self) -> List[str]:
        return sorted(self.docs.keys())

    def expand_related(self, chunk_ids: List[str],
                       max_new: int = 2) -> List[KBChunk]:
        """Graph expansion: từ top-k chunks, kéo CHUNK ĐẦU (intro) của các
        process liên kết đang active. Giới hạn max_new để không pha loãng."""
        seen = set(chunk_ids)
        out: List[KBChunk] = []
        for cid in chunk_ids:
            src = next((c for c in self.all_chunks() if c.chunk_id == cid), None)
            if src is None:
                continue
            for rid in src.related_process_ids:
                doc = self.docs.get(rid)
                if doc is None or not doc.chunks:
                    continue  # process liên kết không active -> không kéo
                head = doc.chunks[0]
                if head.chunk_id not in seen:
                    seen.add(head.chunk_id)
                    out.append(head)
                    if len(out) >= max_new:
                        return out
        return out

    def report(self) -> Dict[str, Any]:
        """Báo cáo toàn vẹn registry (cho kb_update + luận văn)."""
        problems = []
        pids = [x["process_id"] for x in self.registry]
        for e in self.registry:
            fpath = self.root / e["path"]
            if not fpath.exists():
                problems.append(f"thiếu file: {fpath}")
            for rid in e.get("related_process_ids", []):
                if rid not in pids:
                    problems.append(
                        f"related_process_id không tồn tại: {rid}")
        return {
            "processes": len(self.registry),
            "active": len(self.docs),
            "chunks": len(self.all_chunks()),
            "problems": problems,
        }