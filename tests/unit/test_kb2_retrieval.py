"""
Test Retrieval v2 (tuần 11, P2) - BM25 + dense + RRF + rerank.

Tất cả OFFLINE & deterministic: dense dùng hash_embedding (proxy), rerank
dùng arm giả (KHÔNG gọi API). Test arm Jev thật nằm ở tests/live.
"""

import json
from pathlib import Path

import pytest

from src.kb2 import KBRetrieverV2, hash_embedding
from src.kb2.retriever import RRF_K
from src.services.decisions import Decision
from src.services.embedding_service import EmbeddingService

REPO_ROOT = Path(__file__).resolve().parents[2]
KB_SRC = REPO_ROOT / "data" / "kb_v2"
IDX = KB_SRC / "index.json"


class FakeReranker:
    """Rerank giả - kiểm chứng THUẬT TOÁN dùng arm nào, không phải số Jev."""

    def __init__(self, scores=None, available=True, reason=""):
        self.scores = scores
        self.available = available
        self.reason = reason

    def rerank(self, query, passages, *, request_id=""):
        if not self.available:
            return Decision(available=False, reason=self.reason)
        if self.scores is None:
            # đảo thứ tự: đoạn cuối điểm cao nhất (kiểm chứng rerank CÓ tác
            # động thật, không phải đẳng nhau)
            n = len(passages)
            return Decision(available=True,
                            scores={str(i): float((n - i) * 9 / n) for i in range(n)})
        return Decision(available=True, scores=self.scores)


# ------------------------------------------------------------------ lớp dense
def test_hash_embedding_deterministic():
    a = hash_embedding("bảo hành hosting")
    b = hash_embedding("bảo hành hosting")
    assert a == b, "phải deterministic (test reproducible)"
    assert len(a) == 64
    assert hash_embedding("khác hoàn toàn") != a


def test_hash_embedding_similar_text_gần_giống_nhau():
    a = hash_embedding("bảo hành hosting bao nhiêu tháng")
    b = hash_embedding("bảo hành hosting bao nhiêu tháng vậy")
    c = hash_embedding("mã chẩn đoán QUOTA_EXCEEDED nghĩa là gì")
    sim_ab = sum(x * y for x, y in zip(a, b))
    sim_ac = sum(x * y for x, y in zip(a, c))
    assert sim_ab > sim_ac, "văn bản gần nhau phải cos similarity cao hơn"


# --------------------------------------------------------------------- BM25
def test_bm25_tìm_đúng_bảo_hành():
    r = KBRetrieverV2(IDX, use_dense=False, use_rrf=False, expand=False)
    hits = r.search("bảo hành bao nhiêu tháng")
    assert hits[0].process_id == "rules_warranty_v1"


def test_dense_tìm_đúng_bảo_hành():
    r = KBRetrieverV2(IDX, use_bm25=False, use_rrf=False, expand=False)
    hits = r.search("bảo hành bao nhiêu tháng")
    assert hits[0].process_id == "rules_warranty_v1"


def test_nomic_retriever_batches_documents_once_with_role_prefixes():
    class RecordingClient:
        def __init__(self):
            self.calls = []

        def embed(self, *, model, input):
            self.calls.append((model, input))
            return {"embeddings": [[1.0, 0.0] for _ in input]}

    embedder = EmbeddingService(model="nomic-embed-text:latest")
    client = RecordingClient()
    embedder._client = client
    retriever = KBRetrieverV2(IDX, embed_fn=embedder.embed_query,
                             embed_documents=embedder.embed_documents, expand=False)
    retriever.search("bản sao", arm="rrf")
    retriever.search("phục hồi", arm="rrf")

    assert [len(inputs) for _, inputs in client.calls] == [1, len(retriever.chunks), 1]
    assert client.calls[0][1] == ["search_query: bản sao"]
    assert all(text.startswith("search_document: ") for text in client.calls[1][1])
    assert client.calls[2][1] == ["search_query: phục hồi"]


def test_search_rejects_incompatible_corpus_and_query_vectors():
    retriever = KBRetrieverV2(IDX, embed_fn=lambda _: [1.0, 0.0],
                             embed_documents=lambda texts: [[1.0] for _ in texts])
    with pytest.raises(ValueError, match="different dimensions"):
        retriever.search("khôi phục", arm="rrf")


def test_empty_search_does_not_report_previous_jev_result():
    retriever = KBRetrieverV2(IDX, reranker=FakeReranker(), reranker_mode="jev",
                             use_dense=False, expand=False)
    assert retriever.search("khôi phục dữ liệu")
    assert retriever._last_rerank["actual_arm"] == "jev"
    assert retriever.search("") == []
    assert retriever._last_rerank["actual_arm"] == "none"


# ---------------------------------------------------------------------- RRF
def test_rrf_hợp_nhất_2_list_khác_nhau():
    """RRF phải ra chunk thuộc CẢ 2 list (không chỉ 1 list)."""
    r = KBRetrieverV2(IDX, use_rrf=True, expand=False)
    hits = r.search("nâng gói chênh lệch cần người duyệt")
    both = [h for h in hits if h.bm25_rank and h.dense_rank]
    assert both, "phải có chunk đứng trong cả BM25 lẫn dense"
    for h in both:
        assert h.rrf_score > 0


def test_rrf_k_đúng_giá_trị_chốt():
    assert RRF_K == 60
    r = KBRetrieverV2(IDX, expand=False)
    assert r.rrf_k == 60


def test_rrf_công_thức_đúng():
    """rrf = 1/(k+bm25_rank) + 1/(k+dense_rank) - kiểm tra bằng số tay."""
    r = KBRetrieverV2(IDX, expand=False)
    hits = r.search("ngưỡng duyệt VPS 12 tháng")
    h = hits[0]
    expect = (1.0 / (60 + h.bm25_rank) if h.bm25_rank else 0.0) \
        + (1.0 / (60 + h.dense_rank) if h.dense_rank else 0.0)
    assert h.rrf_score == pytest.approx(expect, rel=1e-9)


def test_rrf_k_ảnh_hưởng_điểm_rrf():
    """rrf_k khác -> điểm RRF khác (chứng minh công thức thực sự dùng k)."""
    a = KBRetrieverV2(IDX, rrf_k=60, expand=False).search("khôi phục dữ liệu")
    b = KBRetrieverV2(IDX, rrf_k=1, expand=False).search("khôi phục dữ liệu")
    assert [h.rrf_score for h in a] != [h.rrf_score for h in b]


def test_arm_rrf_không_bị_rerank_phủ_đè():
    """Arm E2 (arm='rrf') xếp theo RRF THUẦN -> rrf_k phải đổi được thứ tự.

    Nếu rerank chạy ở arm này, tham số rrf_k bị phủ đè và ablation
    E0/E2/E3 không đo đúng tầng hợp nhất nữa.
    """
    a = KBRetrieverV2(IDX, rrf_k=60, expand=False).search("nâng gói VPS",
                                                          arm="rrf")
    b = KBRetrieverV2(IDX, rrf_k=1, expand=False).search("nâng gói VPS",
                                                         arm="rrf")
    assert [h.chunk_id for h in a] != [h.chunk_id for h in b], \
        "rrf_k phải ảnh hưởng thứ tự ở arm E2"
    assert all(h.rerank_score is None for h in a), \
        "arm E2 không được rerank"


# ------------------------------------------------------------------ rerank
def test_rerank_weighted_deterministic():
    r1 = KBRetrieverV2(IDX, reranker_mode="weighted", expand=False)
    r2 = KBRetrieverV2(IDX, reranker_mode="weighted", expand=False)
    a = [h.chunk_id for h in r1.search("bảo hành bao nhiêu tháng")]
    b = [h.chunk_id for h in r2.search("bảo hành bao nhiêu tháng")]
    assert a == b


def test_rerank_weighted_dùng_đúng_trọng_số():
    """weighted = 0.7*dense + 0.3*bm25_norm (đã chuẩn hoá BM25 về [0,1])."""
    r = KBRetrieverV2(IDX, reranker_mode="weighted", expand=False)
    hits = r.search("bảo hành bao nhiêu tháng")
    max_bm25 = max(h.bm25_score for h in hits) or 1.0
    for h in hits:
        expect = 0.7 * h.dense_score + 0.3 * (h.bm25_score / max_bm25)
        assert h.rerank_score == pytest.approx(expect, rel=1e-6)


def test_rerank_jev_đảo_thứ_tự_xếp_hạng():
    """Rerank arm Jev phải THAY ĐỔI thứ tự (không phải trang trí)."""
    r_no = KBRetrieverV2(IDX, reranker_mode="weighted", expand=False)
    r_jev = KBRetrieverV2(IDX, reranker=FakeReranker(),
                          reranker_mode="jev", expand=False)
    q = "bảo hành bao nhiêu tháng"
    a = [h.chunk_id for h in r_no.search(q)]
    b = [h.chunk_id for h in r_jev.search(q)]
    assert a != b, "rerank Jev phải đảo thứ tự so với weighted"


def test_rerank_jev_không_khả_dụng_degrade_sang_weighted():
    """Thiếu key -> DEGRADE sang weighted + GHI LÝ DO, không bịa điểm."""
    r = KBRetrieverV2(IDX, reranker=FakeReranker(available=False,
                                                reason="no_api_key"),
                      reranker_mode="jev", expand=False)
    hits = r.search("bảo hành bao nhiêu tháng")
    assert hits, "phải vẫn ra kết quả"
    assert all(h.jev_reason == "no_api_key" for h in hits)
    assert all(h.rerank_score is not None for h in hits)


def test_rerank_jev_dùng_scores_theo_index():
    """Điểm rerank phải lấy đúng index của passage tương ứng."""
    r = KBRetrieverV2(IDX, reranker=FakeReranker(scores={"0": 9.5}),
                      reranker_mode="jev", expand=False)
    hits = r.search("bảo hành bao nhiêu tháng")
    # Jev System One rubric is 0..9; out-of-range output must fall back.
    assert hits[0].rerank_score is not None
    assert all(h.jev_reason == "invalid_or_incomplete_scores" for h in hits)


def test_rerank_jev_requires_complete_finite_in_range_scores():
    cases = [({"0": 7.0}, False), ({str(i): 8.0 for i in range(10)}, True)]
    for scores, complete in cases:
        r = KBRetrieverV2(IDX, reranker=FakeReranker(scores=scores),
                          reranker_mode="jev", expand=False)
        hits = r.search("bảo hành bao nhiêu tháng")
        assert hits
        if complete:
            assert all(h.jev_reason == "" for h in hits)
            assert r._last_rerank["actual_arm"] == "jev"
        else:
            assert all(h.jev_reason == "invalid_or_incomplete_scores" for h in hits)
            assert r._last_rerank["actual_arm"] == "weighted"
        assert all(h.rerank_score is not None for h in hits)


def test_rerank_jev_rejects_non_finite_score():
    r = KBRetrieverV2(IDX, reranker=FakeReranker(
        scores={str(i): (float("nan") if i == 0 else 3.0) for i in range(10)}),
        reranker_mode="jev", expand=False)
    hits = r.search("bảo hành bao nhiêu tháng")
    assert all(h.jev_reason == "invalid_or_incomplete_scores" for h in hits)
    assert r._last_rerank["actual_arm"] == "weighted"
    import json
    json.dumps([h.as_record() for h in hits], allow_nan=False)
    assert all(h.rerank_score is not None for h in hits)
    assert r._last_rerank["fallback_reason"] == "invalid_or_incomplete_scores"


def test_rerank_jev_accepts_complete_valid_scores():
    scores = {str(i): float(i) for i in range(10)}
    r = KBRetrieverV2(IDX, reranker=FakeReranker(scores=scores),
                      reranker_mode="jev", expand=False)
    hits = r.search("bảo hành bao nhiêu tháng")
    assert hits
    assert all(h.jev_reason == "" for h in hits)
    assert r._last_rerank["actual_arm"] == "jev"
    assert all(h.rerank_score is not None for h in hits)
    import json
    json.dumps([h.as_record() for h in hits], allow_nan=False)


# ------------------------------------------------------------- version/đồ thị


# ------------------------------------------------------------- version/đồ thị
def test_không_trả_chunk_bản_cũ():
    """Mọi hit phải là bản active của process (index chỉ có bản active)."""
    r = KBRetrieverV2(IDX, expand=False)
    hits = r.search("bảo hành bao nhiêu tháng")
    for h in hits:
        assert h.version in ("v1", "v2")
        if h.process_id == "rules_warranty_v1":
            assert h.version == "v1"


def test_expansion_kéo_process_liên_kết():
    r = KBRetrieverV2(IDX, expand=True)
    hits = r.search("bảo hành bao nhiêu tháng")
    assert any(h.expanded for h in hits)


def test_kết_quả_có_metadata_đầy_đủ():
    r = KBRetrieverV2(IDX, expand=False)
    h = r.search("bảo hành bao nhiêu tháng")[0]
    rec = h.as_record()
    for k in ("chunk_id", "process_id", "version", "section", "bm25_score",
              "dense_score", "rrf_score", "rerank_score", "final_rank"):
        assert k in rec


# ------------------------------------------------------------------- ablation
def test_eval_script_chạy_được_trên_tập_có_label():
    """Script ablation phải chạy và cho số (không chỉ in thông báo)."""
    from scripts.eval_retrieval import load_queries, recall_at_k
    qs = load_queries(KB_SRC / "eval_queries.json")
    assert len(qs) >= 15
    r = KBRetrieverV2(IDX, expand=False)
    recs = [recall_at_k(r.search(q["q"]), q["must_process"]) for q in qs]
    assert 0.0 <= sum(recs) / len(recs) <= 1.0
    assert sum(recs) / len(recs) >= 0.8, "recall@5 tối thiểu 0.8 trên dev set"


def test_eval_queries_mỗi_câu_có_label():
    data = json.loads((KB_SRC / "eval_queries.json").read_text(encoding="utf-8"))
    pids = {c["process_id"] for c in
            json.loads(IDX.read_text(encoding="utf-8"))["chunks"]}
    for q in data["queries"]:
        assert q["q"].strip()
        assert q["must_process"] in pids, \
            f"label không tồn tại: {q['must_process']}"
