"""
Test P3 - multi-intent (1 email nhiều mục) + hợp nhất state.

Tất cả offline & deterministic (không Jev, không mạng).
"""

import json
from pathlib import Path

import pytest

from src.models.v2 import IntentGroup
from src.services.multi_intent import (
    classify_segments, is_inquiry, merge_goals, split_email_segments,
)
from src.storage.sqlite_store import new_id

# ------------------------------------------------------------ tách đoạn
def test_email_1_muc_chi_tao_1_doan():
    segs = split_email_segments("Website của tôi không hoạt động, giúp tôi.")
    assert len(segs) == 1


def test_email_2_muc_khác_intent():
    """1 sự cố + 1 câu hỏi giá -> 2 đoạn khác nhau."""
    email = ("Website của tôi không chạy, cần hỗ trợ ngay. "
             "Tiện thể cho tôi hỏi giá gói Pro bao nhiêu?")
    segs = split_email_segments(email)
    assert len(segs) == 2
    assert "không chạy" in segs[0]
    assert "gói Pro" in segs[1]


def test_email_3_muc_3_intent():
    email = ("Domain hết hạn, web đang down. "
             "Ngoài ra cho tôi hỏi giá nâng gói Pro. "
             "Và tôi muốn đặt hàng thêm một gói hosting mới.")
    segs = split_email_segments(email)
    assert len(segs) == 3


def test_cau_hoi_duoc_nhan_dang_inquiry():
    assert is_inquiry("cho tôi hỏi giá gói Pro")
    assert is_inquiry("bảo hành bao lâu?")
    assert not is_inquiry("website không hoạt động")


# -------------------------------------------------------- phân loại đoạn
def test_email_2_intent_tra_2_nhan():
    r = classify_segments(
        "Website của tôi không hoạt động. "
        "Tiện thể cho tôi hỏi giá nâng gói.")
    assert "tech_support" in r.intents
    assert "order_purchase" in r.intents
    assert len(r.segments) == 2


def test_email_1_muc_keo_mai_1_nhan():
    r = classify_segments("Website của tôi không hoạt động, giúp tôi.")
    assert r.intents == ["tech_support"]
    assert len(r.segments) == 1


def test_email_bat_luc_tra_unknown_va_nhan_cau_hoi_khách():
    r = classify_segments("Chào anh, tôi cần hỗ trợ.")
    # "hỗ trợ" -> tech_support (từ khoá khớp) - đổi một câu thật sự mơ hồ:
    r2 = classify_segments("Tao cần gì đó ở đây.")
    assert "unknown" in r2.intents
    assert r2.needs_clarification


def test_moi_doan_dau_cung_1_intent():
    r = classify_segments(
        "Website không chạy. Tiện thể hỏi giá gói Pro. Ngoài ra giúp tôi backup.")
    for s in r.segments:
        assert s.intent in IntentGroup, "mỗi đoạn phải có đúng 1 intent"


# ------------------------------------------------------------- hợp nhất
def test_merge_2_doan_cung_intent_gop_1_goal():
    """2 câu cùng về 1 sự cố website -> GỘP 1 goal (không chạy 2 lần)."""
    r = classify_segments("Website H1 không chạy. Tôi muốn làm sao cho web chạy lại.")
    goals = merge_goals(r.segments, new_id)
    assert len(goals) == 1
    assert goals[0].intent == IntentGroup.TECH_SUPPORT


def test_merge_2_intent_khác_tách_2_goals():
    r = classify_segments("Website không hoạt động. Tiện thể hỏi giá gói Pro.")
    goals = merge_goals(r.segments, new_id)
    intents = sorted(g.intent for g in goals)
    assert intents == [IntentGroup.ORDER_PURCHASE, IntentGroup.TECH_SUPPORT]
    # Goal inquiry phải mang requested_action "inquiry"
    g_inq = next(g for g in goals if g.intent == IntentGroup.ORDER_PURCHASE)
    assert g_inq.requested_action == "inquiry"


def test_merge_inquiry_tách_rẽ_vi_khác_loại():
    """Câu hỏi giá (inquiry) tách khỏi goal hành động mua cùng intent:
    không được ghép "hỏi giá" vào "mua gói" (hỏi != ghi dữ liệu)."""
    r = classify_segments("Tôi muốn mua gói hosting. Tiện thể cho hỏi giá bao nhiêu.")
    goals = merge_goals(r.segments, new_id)
    actions = {g.requested_action for g in goals}
    assert "inquiry" in actions, "inquiry phải là 1 goal riêng"


def test_email_1_muc_1_goal_có_entities():
    r = classify_segments("Website không hoạt động, giúp tôi.")
    goals = merge_goals(r.segments, new_id)
    assert len(goals) == 1
    assert goals[0].entities.get("source_texts"), "goal phải ghi lại nguồn"


def test_unknown_doan_tra_goal_cần_hỏi_khách():
    r = classify_segments("Tao cần gì đó ở đây.")
    goals = merge_goals(r.segments, new_id)
    assert len(goals) == 1
    assert goals[0].intent == IntentGroup.UNKNOWN
    assert "cần khách làm rõ" in goals[0].uncertainties


def test_result_có_metadata_as_record():
    r = classify_segments("Website không chạy. Tiện thể hỏi giá.")
    rec = r.as_record()
    assert rec["intents"]
    assert len(rec["segments"]) == 2