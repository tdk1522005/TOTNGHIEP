"""
Test KB v2 (tuần 11, P1) - kho tri thức 3 tầng.

Đây là file test QUAN TRỌNG NHẤT của P1 vì nó kiểm chứng đúng tiêu chí
đã chốt: khi đổi chính sách (bảo hành 12 tháng -> 24 tháng), sau khi
update thì KHÔNG câu trả lời nào dùng bản cũ.

Mọi test dùng KB TẠM (tmp_path) -> không đụng KB thật trong repo.
"""

import json
import shutil
from pathlib import Path

import pytest

from src.kb import KBStore
from src.kb.retrieval import KBRetriever, tokenize

REPO_ROOT = Path(__file__).resolve().parents[2]
KB_SRC = REPO_ROOT / "data" / "kb_v2"


@pytest.fixture
def kb_copy(tmp_path):
    """Copy KB thật sang thư mục tạm -> test đổi chính sách không đụng repo."""
    dst = tmp_path / "kb"
    shutil.copytree(KB_SRC, dst)
    return dst


# ------------------------------------------------------------------ tầng KB
def test_kb_3_tầng_khoá_rõ():
    """KB-1 SOP + KB-2 rules phải là 2 nhóm process khác nhau."""
    store = KBStore(KB_SRC)
    layers = {d.layer for d in store.docs.values()}
    assert layers == {"kb1", "kb2"}, f"phải có đúng 2 tầng văn bản, thấy {layers}"
    # KB-3 (facts) KHÔNG nằm trong file văn bản -> không process nào chứa
    # bảng giá cụ thể (giá là dữ liệu, tra SQL - không được bịa vào KB)
    for c in store.all_chunks():
        assert "150000" not in c.text.replace(".", "").replace(",", ""), \
            "giá gói là dữ liệu (KB-3), không được viết cứng trong KB-1/KB-2"


def test_registry_nhất_quán():
    rep = KBStore(KB_SRC).report()
    assert rep["problems"] == [], rep["problems"]
    assert rep["active"] == rep["processes"] == 5
    assert rep["chunks"] >= 30


def test_chunk_mang_metadata_đầy_đủ():
    store = KBStore(KB_SRC)
    for c in store.all_chunks():
        assert c.process_id and c.version and c.section
        assert c.chunk_id.startswith(c.process_id)


def test_đồ_thị_liên_kết_2_chiều():
    """SOP mua <-> SOP hỗ trợ phải trỏ lẫn nhau (đồ thị không đứt)."""
    store = KBStore(KB_SRC)
    a = store.get_doc("sop_order_purchase_v2")
    b = store.get_doc("sop_technical_support_v2")
    assert "sop_technical_support_v2" in a.related_process_ids
    assert "sop_order_purchase_v2" in b.related_process_ids


# --------------------------------------------------------------- retrieval
def test_bm25_tìm_đúng_policy_bảo_hành():
    r = KBRetriever(KB_SRC / "index.json")
    hits = r.search("bảo hành bao nhiêu tháng")
    assert hits, "phải ra kết quả"
    assert hits[0].process_id == "rules_warranty_v1"
    assert "12 tháng" in hits[0].text


def test_bm25_tìm_đúng_ngưỡng_duyệt():
    r = KBRetriever(KB_SRC / "index.json")
    hits = r.search("nâng gói chênh lệch bao nhiêu thì cần người duyệt")
    assert hits[0].process_id == "rules_approval_thresholds_v1"
    assert "2.000.000" in hits[0].text


def test_bm25_tìm_đúng_mã_chẩn_đoán():
    r = KBRetriever(KB_SRC / "index.json")
    hits = r.search("mã chẩn đoán QUOTA_EXCEEDED nghĩa là gì")
    assert any("QUOTA_EXCEEDED" in h.text for h in hits)


def test_tokenize_bỏ_dấu():
    assert tokenize("Bảo hành") == tokenize("bao hanh")
    assert "12" in tokenize("12 tháng")


def test_graph_expansion_kéo_process_liên_kết():
    """Chunk top-1 của warranty phải kéo được intro của SOP hỗ trợ
    (related_process_ids) -> bổ sung ngữ cảnh quy trình."""
    r = KBRetriever(KB_SRC / "index.json")
    hits = r.search("bảo hành bao nhiêu tháng")
    expanded = [h for h in hits if h.expanded]
    assert expanded, "phải có chunk mở rộng từ đồ thị"
    assert expanded[0].process_id == "sop_technical_support_v2"


def test_expansion_không_kéo_bản_cũ():
    """Chunk mở rộng phải là bản ACTIVE (v2 của SOP hỗ trợ), không phải v1."""
    r = KBRetriever(KB_SRC / "index.json")
    hits = r.search("bảo hành bao nhiêu tháng")
    for h in hits:
        if h.expanded:
            assert h.version == "v2", \
                f"mở rộng kéo nhầm bản {h.version} - phải là bản active"


# ============================================================ TIÊU CHÍ P1
def test_đổi_chính_sách_0_câu_dùng_bản_cũ(kb_copy):
    """TIÊU CHÍ KIỂM CHỨNG CHÍNH CỦA P1.

    B1: trước khi đổi -> câu hỏi bảo hành trả về 12 tháng (bản v1).
    B2: dùng kb_update update -> tạo bản v2, vô hiệu bản v1.
    B3: sau đó -> câu hỏi bảo hành trả về 24 tháng, và KHÔNG chunk nào
         còn chứa "12 tháng" của bản cũ.
    """
    from scripts.kb_update import main as kb_main

    # --- B1: trước khi đổi
    r1 = KBRetriever(kb_copy / "index.json")
    before = r1.search("bảo hành bao nhiêu tháng")
    assert before[0].version == "v1"
    assert "12 tháng" in before[0].text

    # --- B2: đổi chính sách bằng CLI
    new_md = kb_copy.parent / "rules_warranty_v2_src.md"
    new_md.write_text(
        "# Chính sách bảo hành dịch vụ hosting\n\n"
        "## Thời hạn bảo hành\n"
        "Thời hạn bảo hành tiêu chuẩn của mọi gói dịch vụ hosting là 24 tháng "
        "kể từ ngày cấp website. Khách được gia hạn bảo hành khi hợp đồng "
        "còn hiệu lực và đã thanh toán đầy đủ kỳ gia hạn.\n",
        encoding="utf-8")
    rc = kb_main(["--root", str(kb_copy), "update",
                  "--process-id", "rules_warranty_v1",
                  "--file", str(new_md),
                  "--title", "Chính sách bảo hành dịch vụ hosting",
                  "--version", "v2",
                  "--effective-from", "2026-12-01"])
    assert rc == 0

    # invariant: đúng 1 bản active
    reg = json.loads((kb_copy / "registry.json").read_text(encoding="utf-8"))
    actives = [p for p in reg["processes"]
               if p["process_id"] == "rules_warranty_v1" and p.get("active", True)]
    assert len(actives) == 1, f"phải còn đúng 1 bản active, thấy {len(actives)}"
    assert actives[0]["version"] == "v2"
    olds = [p for p in reg["processes"] if p["process_id"] == "rules_warranty_v1"]
    assert len(olds) == 2, "phải giữ cả bản cũ (active=false) để truy vết"
    assert olds[0]["active"] is False
    assert olds[0]["superseded_by"] == "v2"

    # rebuild index
    from scripts.build_kb_index import build
    build(kb_copy)

    # --- B3: sau khi đổi
    r2 = KBRetriever(kb_copy / "index.json")
    after = r2.search("bảo hành bao nhiêu tháng")
    assert after[0].version == "v2"
    assert "24 tháng" in after[0].text
    assert "12 tháng" not in after[0].text
    for c in r2.chunks:
        if c["process_id"] == "rules_warranty_v1":
            assert c["version"] == "v2", "index còn sót bản cũ"
            assert "12 tháng" not in c["text"], "còn nội dung bản cũ"


def test_update_không_xóa_file_bản_cũ(kb_copy):
    """Yêu cầu truy vết: bản cũ phải còn trên đĩa (audit được)."""
    from scripts.kb_update import main as kb_main
    old_file = kb_copy / "rules" / "rules_warranty_v1.md"
    assert old_file.exists()
    new_md = kb_copy.parent / "w2.md"
    new_md.write_text("# T\n\n## A\nNội dung mới 24 tháng.\n", encoding="utf-8")
    kb_main(["--root", str(kb_copy), "update",
             "--process-id", "rules_warranty_v1", "--file", str(new_md),
             "--title", "T", "--version", "v2"])
    assert old_file.exists(), "file bản cũ phải còn để truy vết"
    assert "12 tháng" in old_file.read_text(encoding="utf-8")


def test_deprecate_làm_process_biến_khỏi_index(kb_copy):
    from scripts.kb_update import main as kb_main
    rc = kb_main(["--root", str(kb_copy), "deprecate",
                  "--process-id", "rules_diagnosis_codes_v1",
                  "--reason", "thay bằng v2"])
    assert rc == 0
    from scripts.build_kb_index import build
    build(kb_copy)
    r = KBRetriever(kb_copy / "index.json")
    assert not any(c["process_id"] == "rules_diagnosis_codes_v1"
                   for c in r.chunks), "process đã deprecate phải biến khỏi index"
    store = KBStore(kb_copy)
    assert store.get_doc("rules_diagnosis_codes_v1") is None


def test_kb_update_add_tạo_process_mới(kb_copy):
    from scripts.kb_update import main as kb_main
    src = kb_copy.parent / "new_rule.md"
    src.write_text("# Quy tắc mới\n\n## Mục 1\nNội dung quy tắc mới.\n",
                   encoding="utf-8")
    rc = kb_main(["--root", str(kb_copy), "add",
                  "--process-id", "rules_new_v1", "--file", str(src),
                  "--title", "Quy tắc mới", "--layer", "kb2",
                  "--effective-from", "2026-12-01"])
    assert rc == 0
    store = KBStore(kb_copy)
    assert store.get_doc("rules_new_v1") is not None
    assert len(store.get_doc("rules_new_v1").chunks)