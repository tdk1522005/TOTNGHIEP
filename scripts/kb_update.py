"""
kb_update.py - công cụ quản lý KB v2 (tuần 11, P1).

4 lệnh:
    list       liệt kê process trong registry
    verify     kiểm tra sức khỏe registry (thiếu file, related sai)
    add        thêm process MỚI (file markdown + registry)
    update     thêm PHIÊN BẢN MỚI cho process_id đã có (vô hiệu bản cũ)
    deprecate  vô hiệu hóa 1 process (active=false, giữ file để audit)

NGUYÊN TẮC BẤT DI BẤT DỊCH (đây là điểm kiểm chứng của P1):
- 1 process_id CHỈ có đúng 1 bản ACTIVE tại một thời điểm.
- `update` KHÔNG ghi đè bản cũ: bản cũ được đánh dấu active=false
  (giữ file + giữ entry trong registry để truy vết), bản mới có version
  cao hơn và liệt kê bản cũ trong `supersedes`.
- Vì vậy sau khi đổi chính sách, retrieval CHỈ thấy bản mới -> không
  câu nào trả lời bằng bản cũ (tiêu chí kiểm chứng P1).

CÁCH DÙNG:
    python -m scripts.kb_update list
    python -m scripts.kb_update verify
    python -m scripts.kb_update add --process-id rules_x_v1 --file f.md \\
        --title "..." --layer kb2 --effective-from 2026-11-01
    python -m scripts.kb_update update --process-id rules_warranty_v1 \\
        --file rules_warranty_v2.md --title "..." --version v2 \\
        --effective-from 2026-12-01
    python -m scripts.kb_update deprecate --process-id rules_x_v1
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path
import sys
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEFAULT_ROOT = Path("data/kb_v2")
REGISTRY_NAME = "registry.json"

LAYER_DIR = {"kb1": "sops", "kb2": "rules"}


def _load_registry(root: Path) -> Dict[str, Any]:
    p = root / REGISTRY_NAME
    if not p.exists():
        return {"processes": []}
    return json.loads(p.read_text(encoding="utf-8"))


def _save_registry(root: Path, reg: Dict[str, Any]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    p = root / REGISTRY_NAME
    p.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  cập nhật {p}")


def _find(reg: Dict[str, Any], process_id: str) -> List[Dict[str, Any]]:
    return [p for p in reg["processes"] if p["process_id"] == process_id]


def _active_of(reg: Dict[str, Any], process_id: str) -> List[Dict[str, Any]]:
    return [p for p in _find(reg, process_id) if p.get("active", True)]


def _next_version(reg: Dict[str, Any], process_id: str) -> str:
    """Số phiên bản tiếp theo: v1 -> v2 -> v3 ..."""
    nums = []
    for p in _find(reg, process_id):
        m = re.match(r"^v(\d+)$", str(p.get("version", "")))
        if m:
            nums.append(int(m.group(1)))
    return f"v{max(nums) + 1 if nums else 1}"


def _inject_front_matter(src: Path, dst: Path, meta: Dict[str, Any]) -> None:
    """Chèn front-matter vào file đích (thay front-matter cũ nếu có)."""
    text = src.read_text(encoding="utf-8")
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4:].lstrip("\n")
    lines = ["---"]
    for k in ("process_id", "title", "version", "effective_from", "active",
              "related_process_ids", "supersedes"):
        v = meta.get(k)
        if isinstance(v, bool):
            v = "true" if v else "false"
        elif isinstance(v, list):
            v = json.dumps(v, ensure_ascii=False)
        lines.append(f"{k}: {v}")
    lines.append("---")
    lines.append("")
    dst.write_text("\n".join(lines) + text, encoding="utf-8")


def _target_name(root: Path, d: Path, args) -> Path:
    """Lấy basename (an toàn cả khi --file là đường dẫn tuyệt đối)."""
    fname = Path(args.file).name
    if fname.endswith(".md") is False and Path(fname).suffix == "":
        fname = f"{fname}.md"
    return d / fname


# ------------------------------------------------------------------ commands
def cmd_list(root: Path, args) -> int:
    reg = _load_registry(root)
    print(f"KB root: {root}")
    for p in reg["processes"]:
        flag = "ACTIVE " if p.get("active", True) else "inactive"
        print(f"  [{flag}] {p['process_id']:32} {p.get('version', ''):4} "
              f"layer={p.get('layer', '?'):4} {p.get('title', '')}")
    return 0


def cmd_verify(root: Path, args) -> int:
    from src.kb.store import KBStore
    store = KBStore(root)
    rep = store.report()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if rep["problems"]:
        print("\nCÓ VẤN ĐỀ:")
        for x in rep["problems"]:
            print("  -", x)
        return 1
    print("\nOK: registry nhất quán.")
    return 0


def cmd_add(root: Path, args) -> int:
    reg = _load_registry(root)
    if _find(reg, args.process_id):
        print(f"LỖI: process_id '{args.process_id}' đã tồn tại. "
              f"Dùng lệnh 'update' để thêm phiên bản mới.")
        return 1
    layer = args.layer
    d = root / LAYER_DIR.get(layer, "rules")
    d.mkdir(parents=True, exist_ok=True)
    dst = _target_name(root, d, args)
    version = args.version or "v1"
    meta = {
        "process_id": args.process_id,
        "title": args.title,
        "version": version,
        "effective_from": args.effective_from or date.today().isoformat(),
        "active": True,
        "related_process_ids": args.related or [],
        "supersedes": [],
    }
    _inject_front_matter(Path(args.file), dst, meta)
    reg["processes"].append({
        "process_id": args.process_id,
        "path": str(dst.relative_to(root)).replace("\\", "/"),
        "title": args.title, "version": version,
        "effective_from": meta["effective_from"], "active": True,
        "layer": layer, "related_process_ids": args.related or [],
        "supersedes": [],
    })
    _save_registry(root, reg)
    print(f"  thêm {args.process_id} ({version}) -> {dst}")
    return 0


def cmd_update(root: Path, args) -> int:
    """Thêm PHIÊN BẢN MỚI: bản cũ -> active=false, bản mới -> active=true."""
    reg = _load_registry(root)
    olds = _find(reg, args.process_id)
    if not olds:
        print(f"LỖI: chưa có process '{args.process_id}'. Dùng 'add' trước.")
        return 1
    actives = _active_of(reg, args.process_id)
    if len(actives) > 1:
        print(f"LỖI: '{args.process_id}' đang có {len(actives)} bản active "
              f"-> vi phạm invariant 1 bản active/process. Sửa registry trước.")
        return 1
    old = actives[0] if actives else olds[-1]
    version = args.version or _next_version(reg, args.process_id)
    if version == old.get("version"):
        print(f"LỖI: version '{version}' đã tồn tại cho '{args.process_id}'.")
        return 1

    layer = old.get("layer", "kb2")
    d = root / LAYER_DIR.get(layer, "rules")
    d.mkdir(parents=True, exist_ok=True)
    dst = _target_name(root, d, args)
    supersedes = list(old.get("supersedes", [])) + [old["version"]]
    meta = {
        "process_id": args.process_id,
        "title": args.title or old.get("title", args.process_id),
        "version": version,
        "effective_from": args.effective_from or date.today().isoformat(),
        "active": True,
        "related_process_ids": (args.related if args.related is not None
                                else list(old.get("related_process_ids", []))),
        "supersedes": supersedes,
    }
    _inject_front_matter(Path(args.file), dst, meta)

    # bản cũ -> inactive (GIỮ file + GIỮ entry để truy vết)
    old["active"] = False
    old["superseded_by"] = version
    reg["processes"].append({
        "process_id": args.process_id,
        "path": str(dst.relative_to(root)).replace("\\", "/"),
        "title": meta["title"], "version": version,
        "effective_from": meta["effective_from"], "active": True,
        "layer": layer, "related_process_ids": meta["related_process_ids"],
        "supersedes": supersedes,
    })
    _save_registry(root, reg)
    print(f"  {args.process_id}: {old['version']} -> inactive, "
          f"{version} -> ACTIVE")
    return 0


def cmd_deprecate(root: Path, args) -> int:
    reg = _load_registry(root)
    actives = _active_of(reg, args.process_id)
    if not actives:
        print(f"LỖI: '{args.process_id}' không có bản active để vô hiệu.")
        return 1
    for p in actives:
        p["active"] = False
        p["deprecated_at"] = args.deprecated_at or date.today().isoformat()
        if args.reason:
            p["deprecation_reason"] = args.reason
    _save_registry(root, reg)
    print(f"  vô hiệu '{args.process_id}' ({len(actives)} bản). "
          f"File vẫn còn để truy vết.")
    return 0


# ----------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="kb_update")
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="liệt kê process trong registry")
    sub.add_parser("verify", help="kiểm tra sức khỏe registry")

    p = sub.add_parser("add", help="thêm process mới")
    p.add_argument("--process-id", required=True)
    p.add_argument("--file", required=True, help="file markdown nguồn (ngoài KB)")
    p.add_argument("--title", required=True)
    p.add_argument("--layer", default="kb2", choices=["kb1", "kb2"])
    p.add_argument("--version")
    p.add_argument("--effective-from")
    p.add_argument("--related", nargs="*", default=None)

    p = sub.add_parser("update", help="thêm phiên bản mới, vô hiệu bản cũ")
    p.add_argument("--process-id", required=True)
    p.add_argument("--file", required=True, help="file markdown nguồn (ngoài KB)")
    p.add_argument("--title")
    p.add_argument("--version")
    p.add_argument("--effective-from")
    p.add_argument("--related", nargs="*", default=None)

    p = sub.add_parser("deprecate", help="vô hiệu 1 process")
    p.add_argument("--process-id", required=True)
    p.add_argument("--reason")
    p.add_argument("--deprecated-at")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    fn = {"list": cmd_list, "verify": cmd_verify, "add": cmd_add,
          "update": cmd_update, "deprecate": cmd_deprecate}[args.cmd]
    return fn(args.root, args)


if __name__ == "__main__":
    raise SystemExit(main())
