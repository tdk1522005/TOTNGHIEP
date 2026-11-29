"""
Sinh pool dữ liệu mock v2 (tuần 11 - H5/KB v2).

MỤC ĐÍCH: dataset v1 (136 mẫu) được sinh tay trên 3 khách hàng + 2 khoá
trong khoá duy nhất -> rất dễ bị "học thuộc" khi LLM điền entity. Pool
mock v2 sinh RA nhiều khách / hợp đồng / hoá đơn / gói / đơn hàng với
biến thiên có kiểm soát, để:
  (1) tầng DB-kiểm chứng (verification) có đối tượng thật để tra cứu;
  (2) tầng KB-3 (facts) truy vấn theo ID thật;
  (3) test được trường hợp "entity khách nói không tồn tại" (grounding bắt).

TÍNH TÁI LẬP: seed cố định (default 20261111) + random.Random(seed)
-> chạy lại ra CÙNG dữ liệu. Không dùng os.urandom, không dùng time.

QUY TẮC: file này CHỈ GHI vào data/mock_v2/. KHÔNG đụng data/mock/ cũ
(cũ đang được verification_step + orchestration_step đọc để test cũ xanh).

CÁCH DÙNG:
    python -m scripts.gen_mock_pool                 # sinh mặc định
    python -m scripts.gen_mock_pool --seed 42 --out data/mock_v2
    python -m scripts.gen_mock_pool --customers 60 --contracts 90 --invoices 90
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List

DEFAULT_SEED = 20261111
DEFAULT_OUT = Path("data/mock_v2")

# --------------------------------------------------------------- ngôn ngữ VN
HO = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Vũ", "Đặng", "Bùi", "Đỗ",
      "Hồ", "Ngô", "Dương", "Lý", "Phan", "Đinh"]
DEM = ["Văn Minh", "Thị Lan", "Hoàng Nam", "Thu Hà", "Đức Thắng", "Khánh Linh",
       "Quốc Bảo", "Thị Mai", "Hữu Phước", "Ngọc Ánh", "Tuấn Kiệt", "Thanh Hà"]
EMAIL_DOMAINS = ["example.vn", "company.vn", "business.com", "shop.vn",
                 "email.com", "biz.net"]
BANKS = ["Vietcombank", "Techcombank", "ACB", "VietinBank", "BIDV",
         "Agribank", "MB Bank", "TPBank"]
SERVICE_TYPES = ["cloud_hosting", "domain", "email", "ssl_certificate"]
STATUSES = ["active", "active", "active", "active", "expired", "terminated"]
INVOICE_STATUSES = ["paid", "paid", "paid", "paid", "unpaid", "overdue"]


def _money(rng: random.Random, lo: int, hi: int, step: int = 1000) -> int:
    """Số tiền làm tròn theo bước (tiền Việt Nam trả theo nghìn)."""
    return rng.randrange(lo // step, hi // step + 1) * step


def gen_customers(rng: random.Random, n: int) -> List[Dict[str, Any]]:
    out = []
    for i in range(1, n + 1):
        cid = f"KH-{i:03d}"
        name = f"{rng.choice(HO)} {rng.choice(DEM)}"
        dom = rng.choice(EMAIL_DOMAINS)
        out.append({
            "customer_id": cid,
            "name": name,
            "email": f"{cid.lower()}.{i}@{dom}",
            "phone": f"09{rng.randrange(10**7, 10**8 - 1):08d}",
            "tax_id": f"{rng.randrange(10**9, 10**10 - 1):010d}",
        })
    return out


def gen_contracts(rng: random.Random, n: int,
                  customers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for i in range(1, n + 1):
        cust = customers[(i - 1) % len(customers)]
        start = date(2024, 1, 1) + timedelta(days=rng.randrange(0, 500))
        end = start + timedelta(days=rng.choice([90, 180, 365, 365, 730]))
        out.append({
            "contract_id": f"HD-{i:03d}",
            "customer_id": cust["customer_id"],
            "service_type": rng.choice(SERVICE_TYPES),
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "status": rng.choice(STATUSES),
            "payment_info": {
                "bank_name": rng.choice(BANKS),
                "branch": f"Chi nhánh {rng.choice(['Hà Nội', 'TP.HCM', 'Đà Nẵng', 'Cần Thơ'])}",
                "account_number": f"{rng.randrange(10**11, 10**13 - 1):014d}"[:14],
                "account_holder": cust["name"].upper(),
            },
            "monthly_fee": _money(rng, 150_000, 5_000_000),
        })
    return out


def gen_invoices(rng: random.Random, n: int,
                 contracts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for i in range(1, n + 1):
        c = contracts[(i - 1) % len(contracts)]
        issue = date(2024, 1, 1) + timedelta(days=rng.randrange(0, 600))
        out.append({
            "invoice_id": f"INV-{i:03d}",
            "customer_id": c["customer_id"],
            "contract_id": c["contract_id"],
            "amount": c["monthly_fee"],
            "issue_date": issue.isoformat(),
            "status": rng.choice(INVOICE_STATUSES),
        })
    return out


def gen_products(rng: random.Random, n: int) -> List[Dict[str, Any]]:
    """Gói dịch vụ (dùng cho KB-1 SOP và KB-2 rules)."""
    out = []
    for i in range(1, n + 1):
        storage = rng.choice([10, 20, 50, 100, 200, 500])
        out.append({
            "product_id": f"HOST-{i:03d}",
            "name": f"Hosting Storage {storage}GB",
            "service_type": "cloud_hosting",
            "monthly_price_vnd": _money(rng, 150_000, 3_500_000),
            "storage_gb": storage,
            "site_limit": rng.choice([1, 1, 5, 10, 20, 50]),
            "active": True,
        })
    return out


def gen_orders(rng: random.Random, n: int,
               customers: List[Dict[str, Any]],
               products: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for i in range(1, n + 1):
        c = customers[rng.randrange(len(customers))]
        p = products[rng.randrange(len(products))]
        months = rng.choice([1, 1, 1, 3, 6, 12, 12, 24])
        out.append({
            "order_id": f"ORD-{i:04d}",
            "customer_id": c["customer_id"],
            "product_id": p["product_id"],
            "order_type": rng.choice(["new", "new", "upgrade", "renew"]),
            "amount_vnd": p["monthly_price_vnd"] * months,
            "currency": "VND",
            "status": rng.choice(["awaiting_payment", "paid", "paid", "cancelled"]),
            "term_months": months,
            "created_at": (date(2025, 1, 1)
                           + timedelta(days=rng.randrange(0, 300))).isoformat(),
        })
    return out


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    print(f"  ghi {path}  ({len(data)} bản ghi)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--customers", type=int, default=60)
    ap.add_argument("--contracts", type=int, default=90)
    ap.add_argument("--invoices", type=int, default=90)
    ap.add_argument("--products", type=int, default=8)
    ap.add_argument("--orders", type=int, default=90)
    args = ap.parse_args(argv)

    rng = random.Random(args.seed)
    print(f"[gen_mock_pool] seed={args.seed} out={args.out}")

    customers = gen_customers(rng, args.customers)
    contracts = gen_contracts(rng, args.contracts, customers)
    invoices = gen_invoices(rng, args.invoices, contracts)
    products = gen_products(rng, args.products)
    orders = gen_orders(rng, args.orders, customers, products)

    write_json(args.out / "customers.json", customers)
    write_json(args.out / "contracts.json", contracts)
    write_json(args.out / "invoices.json", invoices)
    write_json(args.out / "products.json", products)
    write_json(args.out / "orders.json", orders)

    print("[gen_mock_pool] xong. Tái lập được: chạy lại cùng --seed -> "
          "cùng dữ liệu.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())