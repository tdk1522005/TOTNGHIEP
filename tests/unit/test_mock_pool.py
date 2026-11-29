"""
Test pool dữ liệu mock v2 (tuần 11 - P0).

Yêu cầu: pool phải ĐỦ LỚN + TÁI LẬP ĐƯỢC + không có quan hệ mồ côi
(mọi hợp đồng phải trỏ tới khách có thật, mọi hoá đơn trỏ tới hợp đồng
có thật) - vì tầng DB-kiểm chứng và KB-3 sẽ tra cứu trực tiếp vào đây.
"""

import json
from pathlib import Path

import pytest

MOCK_V2 = Path("data/mock_v2")


def _load(name):
    p = MOCK_V2 / name
    if not p.exists():
        pytest.skip(f"chưa sinh {p} - chạy: python -m scripts.gen_mock_pool")
    return json.loads(p.read_text(encoding="utf-8"))


def test_pool_đủ_số_lượng():
    assert len(_load("customers.json")) == 60
    assert len(_load("contracts.json")) == 90
    assert len(_load("invoices.json")) == 90
    assert len(_load("products.json")) >= 4
    assert len(_load("orders.json")) == 90


def test_id_độc_nhất():
    for name, key in [("customers.json", "customer_id"),
                      ("contracts.json", "contract_id"),
                      ("invoices.json", "invoice_id"),
                      ("orders.json", "order_id")]:
        rows = _load(name)
        ids = [r[key] for r in rows]
        assert len(ids) == len(set(ids)), f"{name}: id trùng"


def test_không_có_quan_hệ_mồ_côi():
    cust = {c["customer_id"] for c in _load("customers.json")}
    contracts = _load("contracts.json")
    invoices = _load("invoices.json")
    orders = _load("orders.json")
    con_ids = {c["contract_id"] for c in contracts}

    assert all(c["customer_id"] in cust for c in contracts)
    assert all(i["customer_id"] in cust for i in invoices)
    assert all(i["contract_id"] in con_ids for i in invoices)
    assert all(o["customer_id"] in cust for o in orders)


def test_định_dạng_id_đúng_pattern_luật():
    import re
    for c in _load("customers.json"):
        assert re.match(r"^KH-[0-9]{3}$", c["customer_id"])
    for c in _load("contracts.json"):
        assert re.match(r"^HD-[0-9]{3}$", c["contract_id"])
    for i in _load("invoices.json"):
        assert re.match(r"^INV-[0-9]{3}$", i["invoice_id"])


def test_thông_tin_ngân_hàng_theo_pattern_luật():
    import re
    for c in _load("contracts.json"):
        pi = c["payment_info"]
        assert re.match(r"^[0-9]+$", pi["account_number"])
        assert 6 <= len(pi["account_number"]) <= 19
        assert pi["bank_name"]


def test_số_tiền_hợp_lệ():
    for c in _load("contracts.json"):
        assert c["monthly_fee"] > 0
    for o in _load("orders.json"):
        assert o["amount_vnd"] > 0
        assert o["currency"] == "VND"


def test_tái_lập_được_cùng_seed(tmp_path):
    """Chạy lại cùng seed -> cùng dữ liệu."""
    import scripts.gen_mock_pool as gmp
    out = tmp_path / "pool"
    gmp.main(["--seed", "20261111", "--out", str(out),
              "--customers", "60", "--contracts", "90",
              "--invoices", "90", "--orders", "90"])
    a = json.loads((out / "customers.json").read_text(encoding="utf-8"))
    b = json.loads((MOCK_V2 / "customers.json").read_text(encoding="utf-8"))
    assert a == b, "cùng seed phải cho cùng dữ liệu"


def test_không_đụng_data_mock_cũ():
    """Pool v2 ghi vào data/mock_v2/, KHÔNG ghi đè data/mock/ cũ
    (file cũ đang được verification_step + orchestration_step đọc)."""
    old = Path("data/mock/customers.json")
    if not old.exists():
        pytest.skip("không có data/mock cũ")
    old_rows = json.loads(old.read_text(encoding="utf-8"))
    assert all("contracts" in r for r in old_rows), \
        "data/mock/customers.json cũ phải giữ nguyên cấu trúc 'contracts'"