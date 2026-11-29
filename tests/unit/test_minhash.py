"""Test P6 - MinHash LSH dedup: bắt đúng bản trùng, không gộp bản khác,
deterministic (cùng input -> cùng kết quả)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.minhash import (  # noqa: E402
    find_duplicates, jaccard, minhash_signature)


def test_identical_docs_grouped():
    docs = ["xin khôi phục dữ liệu website shop-a.vn"] * 5
    dup = find_duplicates(docs, threshold=0.9)
    assert len(dup) == 4
    assert all(v == 0 for v in dup.values()), "chủ luôn là index đầu"


def test_distinct_docs_not_merged():
    docs = [f"web-{i}.vn bị lỗi SSL, khách {i} muốn nâng gói PRO."
            for i in range(60)]
    assert find_duplicates(docs, threshold=0.9) == {}


def test_close_paraphrase_caught_other_topic_not():
    # Paraphrase NHẸ (thêm 1 từ - j~0.91) -> bắt được; khác chủ đề -> không gộp
    a = "xin sao lưu website shop-b.vn trước khi nâng cấu hình"
    b = "xin sao lưu website shop-b.vn trước khi nâng cấu hình hôm nay"
    c = "tôi muốn mua gói hosting pro 12 tháng"
    assert jaccard(a, b) > 0.80
    dup = find_duplicates([a, b, c], threshold=0.80)
    assert str(1) in dup and dup["1"] == 0
    assert str(2) not in dup, "bản khác chủ đề không được gộp"


def test_signature_deterministic_across_calls():
    s1 = minhash_signature("chào bạn hợp đồng HD-001", b=64)
    s2 = minhash_signature("chào bạn hợp đồng HD-001", b=64)
    assert s1 == s2


def test_duplicate_and_near_duplicates_cluster():
    # 3 bản (2 trùng gần như tuyệt đối j>0.9) -> cùng cụm; chủ = index đầu
    a = "website shop-d.vn không truy cập được hợp đồng HD-010"
    b = "website shop-d.vn không truy cập được hợp đồng HD-010 nay"
    c = "xin xuất hoá đơn tháng này cho hợp đồng HD-011"
    assert jaccard(a, b) > 0.85
    dup = find_duplicates([a, b, c], threshold=0.85)
    assert dup.get("1") == 0, "a~b cùng cụm, chủ = 0"
    assert str(2) not in dup, "c khác chủ đề không được gộp"


def test_empty_and_short_inputs():
    assert find_duplicates([], threshold=0.9) == {}
    assert jaccard("", "") == 0.0
    assert find_duplicates(["x"], threshold=0.9) == {}
