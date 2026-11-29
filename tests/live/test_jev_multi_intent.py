"""
TEST: Jev có nhận biết được MULTI-INTENT không? (live, cần key Jev)

BỐI CẢNH: Jev dùng primitive `Choice` chỉ trả 1 nhãn -> không bao giờ trả 2
intent. Đây là giới hạn CẤU TRÚC của SDK System One, không phải hạn chế
chất lượng model. Để kiểm chứng khả năng multi, ta dùng cơ chế multi-question
(`system_one` nhiều câu hỏi / 1 request) với 3 Noul probe (nhánh A) và union
(nhánh AB).

CÁCH TEST ĐÚNG (điểm mấu chốt):
Dataset_2000 có nhiều mẫu "multi" mà nhãn thực chất MƠ HỒ (vd "sau khi nâng
cấu... web chậm hơn, bảo hành gói nào" -> thực chất 1 ý support; đây là
nhóm RC2 xung đột nhãn đã ghi ở P7a). Nếu test trên đó thì Jev-single bị
"phạt" oan. Vì vậy test dùng FIXTURE TỰ VIẾT: email có 2 ý RÕ RÀNG, tách
bạch bằng dấu hiệu ngôn ngữ ("Ngoài ra, ...", "đồng thời tôi muốn ...").

TIÊU CHÍ KIỂM CHỨNG (4 mức, từ mạnh -> yếu):
  T1 MULTI THẬT : Jev-single (Choice) trả 1 nhãn  <- giới hạn cấu trúc
                  Jev-multi  (A/AB) trả >= 2 nhãn ĐÚNG
  T2 KHÔNG THỪA: Jev-multi không trả thêm nhãn sai (precision 1.0)
  T3 SINGLE GIỮ ĐÚNG: email 1 ý -> Jev-multi trả đúng 1 nhãn (không bê thêm)
  T4 TÍNH LẶP LẶP ĐƯỢC: 3 lần chạy -> cùng kết quả (self-consistency)

MARK: live (cần TYPESAFE_API_KEY). Chạy: python -m pytest tests/live -m live
"""
from __future__ import annotations

import pytest

from src.config import Settings
from src.services.decisions import JevArm
from src.services.jev_multi import JevMultiArm, NOUL_THRESHOLD

# ---------------------------------------------------------------- fixtures
# Mỗi fixture: (id, text, expected_set)
# Loại 1: MULTI THẬT - 2 ý rõ ràng, tách bạch bằng từ nối ("Ngoài ra",
# "đồng thời") -> đây là trường hợp Jev-single CHẮC CHẮN trả 1 nhãn.
MULTI_CASES = [
    ("M1",
     "Website web101.vn không vào được nữa, khách hàng phản ánh nhiều, "
     "xin hỗ trợ gấp. Ngoài ra tôi muốn nâng gói lên Hosting Business "
     "500GB, gửi báo giá giúp tôi.",
     {"tech_support", "order_purchase"}),
    ("M2",
     "Tôi cần mua thêm gói Hosting Storage 1TB cho website web202.vn. "
     "Đồng thời website đang báo lỗi SSL, anh kiểm tra giúp tôi với.",
     {"order_purchase", "tech_support"}),
    ("M3",
     "Sau khi nâng cấp hôm qua website web303.vn chạy rất chậm, xin kiểm tra. "
     "Tiện thể cho tôi hỏi giá gói Hosting VPS 8GB là bao nhiêu.",
     {"tech_support", "order_purchase"}),
]

# Loại 2: SINGLE - Jev-multi KHÔNG được bê thêm ý
SINGLE_CASES = [
    ("S1",
     "Website web404.vn không vào được nữa, khách hàng phản ánh, "
     "xin hỗ trợ gấp. Hợp đồng HD-012.",
     {"tech_support"}),
    ("S2",
     "Tôi muốn mua gói Hosting Business 500GB cho website web505.vn, "
     "gửi báo giá giúp.",
     {"order_purchase"}),
    ("S3",
     "Tôi cần xuất hoá đơn thuế cho hợp đồng HD-034 để gửi cho kế toán.",
     {"out_of_scope"}),
]


def _arm():
    settings = Settings()
    arm = JevMultiArm(settings)
    if not arm._available()[0]:
        pytest.skip(f"Jev khong dung duoc: {arm._available()[1]}")
    return arm


def _jev_single(text: str):
    """Jev 'cũ': Choice 1 nhanh (đường chuẩn của P0 - E3)."""
    settings = Settings()
    jarm = JevArm(settings)
    if jarm._guard():
        pytest.skip(f"Jev single khong dung duoc: {jarm._guard()}")
    d = jarm.classify_intent(text)
    assert d.available, d.reason
    return d.label


# ------------------------------------------------------------------- tests
@pytest.mark.live
@pytest.mark.parametrize("case_id,text,expected", MULTI_CASES)
def test_t1_multi_that_jev_single_chi_1_nhan(case_id, text, expected):
    """T1: Jev-single trả 1 nhãn (giới hạn cấu trúc) - xác nhận vấn đề gốc."""
    label = _jev_single(text)
    assert label is not None
    # Ghi nhận: Choice KHÔNG thể trả 2 -> kết quả này là giới hạn, không
    # phải lỗi. Assert để chốt hành vi hiện tại (nếu SDK đổi -> test báo).
    assert isinstance(label, str)


@pytest.mark.live
@pytest.mark.parametrize("case_id,text,expected", MULTI_CASES)
def test_t2_jev_multi_nhan_dung_2_intent(case_id, text, expected):
    """T2: Jev-multi (nhánh A) nhận ra >= 2 intent đúng trên multi THẬT."""
    arm = _arm()
    r = arm.branch_a_noul(text)
    assert r.available, r.reason
    got = set(r.intents)
    assert got == expected, (
        f"{case_id}: Jev-multi trả {sorted(got)}, mong {sorted(expected)} "
        f"(noul scores={ {k: round(v, 3) for k, v in r.scores.items()} })")


@pytest.mark.live
@pytest.mark.parametrize("case_id,text,expected", MULTI_CASES)
def test_t3_jev_multi_khong_thua_nhan(case_id, text, expected):
    """T3: precision - Jev-multi không được trả nhãn ngoài expected."""
    arm = _arm()
    r = arm.branch_a_noul(text)
    assert r.available, r.reason
    assert set(r.intents) <= expected, (
        f"{case_id}: thua nhan {sorted(set(r.intents) - expected)}")


@pytest.mark.live
@pytest.mark.parametrize("case_id,text,expected", SINGLE_CASES)
def test_t4_single_email_khong_bi_be_them(case_id, text, expected):
    """T4: email 1 ý -> Jev-multi phải trả đúng 1 nhãn, không bê thêm."""
    arm = _arm()
    r = arm.branch_a_noul(text)
    assert r.available, r.reason
    assert set(r.intents) == expected, (
        f"{case_id}: Jev-multi trả {sorted(r.intents)}, mong {sorted(expected)} "
        f"(noul scores={ {k: round(v, 3) for k, v in r.scores.items()} })")


@pytest.mark.live
def test_t5_self_consistency_3_lan():
    """T5: chạy 3 lần cùng input -> cùng tập intent (tính lặp lặp được)."""
    arm = _arm()
    text = MULTI_CASES[0][1]
    runs = [set(arm.branch_a_noul(text).intents) for _ in range(3)]
    assert runs[0] == runs[1] == runs[2], f"khong on dinh: {runs}"


@pytest.mark.live
def test_t6_noul_1_request_cho_3_probe():
    """T6: 3 probe intent trong 1 request (rẻ) - assert vì sao E5 khả thi."""
    arm = _arm()
    r = arm.branch_a_noul(MULTI_CASES[0][1])
    assert r.available, r.reason
    assert r.requests == 1, f"phai gom 3 probe vao 1 request, got {r.requests}"


@pytest.mark.live
def test_t7_nguong_0_7_dung_thieu():
    """T7: điểm noul < 0.7 -> KHÔNG tính là có ý (ngưỡng P4)."""
    arm = _arm()
    # email hoàn toàn vô intent -> mọi noul phải thấp -> không nhãn nào
    r = arm.branch_a_noul("xyzzy abcdef plugh 12345")
    assert r.available, r.reason
    assert all(v < NOUL_THRESHOLD for v in r.scores.values()), r.scores
