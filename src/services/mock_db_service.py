"""
Mock Database Service - Truy vấn dữ liệu khách hàng/hợp đồng/hóa đơn
"""

import json
import os
from typing import List, Dict, Optional

MOCK_DIR = os.path.join("data", "mock")


class MockDBService:
    """Đọc và truy vấn dữ liệu mock từ data/mock/*.json"""

    def __init__(self, mock_dir: str = MOCK_DIR):
        self.mock_dir = mock_dir
        self.customers = self._load("customers.json")
        self.contracts = self._load("contracts.json")
        self.invoices = self._load("invoices.json")

    def _load(self, filename: str) -> List[Dict]:
        filepath = os.path.join(self.mock_dir, filename)
        if not os.path.exists(filepath):
            return []
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)

    # ------------------------------------------------------------------
    # Customers
    # ------------------------------------------------------------------
    def get_customer(self, customer_id: str) -> Optional[Dict]:
        """Lấy thông tin khách hàng theo mã"""
        for c in self.customers:
            if c["customer_id"] == customer_id:
                return c
        return None

    def customer_exists(self, customer_id: str) -> bool:
        return self.get_customer(customer_id) is not None

    # ------------------------------------------------------------------
    # Contracts
    # ------------------------------------------------------------------
    def get_contract(self, contract_id: str) -> Optional[Dict]:
        """Lấy thông tin hợp đồng theo mã"""
        for c in self.contracts:
            if c["contract_id"] == contract_id:
                return c
        return None

    def contract_exists(self, contract_id: str) -> bool:
        return self.get_contract(contract_id) is not None

    def get_customer_contracts(self, customer_id: str) -> List[Dict]:
        """Lấy tất cả hợp đồng của một khách hàng"""
        return [c for c in self.contracts if c["customer_id"] == customer_id]

    # ------------------------------------------------------------------
    # Invoices
    # ------------------------------------------------------------------
    def get_customer_invoices(self, customer_id: str) -> List[Dict]:
        """Lấy tất cả hóa đơn của một khách hàng"""
        return [i for i in self.invoices if i["customer_id"] == customer_id]

    def get_invoice_by_period(self, customer_id: str, period: str) -> List[Dict]:
        """
        Tìm hóa đơn theo kỳ thanh toán.
        period có dạng "MM/YYYY" hoặc "YYYY-MM"
        """
        result = []
        for inv in self.get_customer_invoices(customer_id):
            issue_date = inv["issue_date"]  # YYYY-MM-DD
            year, month = issue_date[:4], issue_date[5:7]
            if period in (f"{month}/{year}", f"{year}-{month}", f"{month}-{year}"):
                result.append(inv)
        return result


# ============================================================================
# TEST
# ============================================================================

if __name__ == "__main__":
    print("=== Test Mock DB Service ===")
    db = MockDBService()

    print(f"Customers: {len(db.customers)}")
    print(f"Contracts: {len(db.contracts)}")
    print(f"Invoices:  {len(db.invoices)}")

    print(f"\nKH-001: {db.get_customer('KH-001')}")
    print(f"HD-001: {db.get_contract('HD-001')}")
    print(f"Contracts của KH-003: {[c['contract_id'] for c in db.get_customer_contracts('KH-003')]}")
    print(f"Invoices 09/2024 của KH-001: {len(db.get_invoice_by_period('KH-001', '09/2024'))}")
    print(f"Customer KH-999 tồn tại? {db.customer_exists('KH-999')}")
