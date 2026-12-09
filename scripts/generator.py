import json
import random
from datetime import datetime, timedelta
from typing import List, Dict

# ============================================================================
# TEMPLATES - Các mẫu câu cho từng workflow
# ============================================================================

CHANGE_PAYMENT_TEMPLATES = [
    # Hoàn chỉnh
    "Tôi muốn thay đổi thông tin thanh toán cho hợp đồng {contract_id}. Mã khách hàng {customer_id}. Tài khoản ngân hàng mới: {bank_name}, số {account_number}, tên {account_holder}.",
    "Xin chào, tôi cần cập nhật địa chỉ thanh toán. Hợp đồng {contract_id}, khách hàng {customer_id}. Tài khoản ngân hàng mới: {bank_name}, STK: {account_number}, CTK: {account_holder}.",
    "Nhờ thay đổi thông tin thanh toán. Mã hợp đồng {contract_id}, mã KH {customer_id}. Ngân hàng {bank_name}, số tài khoản {account_number}, chủ tài khoản {account_holder}.",
    # Thiếu thông tin
    "Tôi muốn đổi tài khoản thanh toán. Hợp đồng {contract_id}.",
    "Xin chào, cần thay đổi thông tin thanh toán. Mã KH {customer_id}.",
    "Nhờ cập nhật tài khoản ngân hàng. Ngân hàng {bank_name}, STK {account_number}.",
    # Lỗi format
    "Tôi muốn thay đổi thanh toán. Mã KH {wrong_customer_id}, HĐ {contract_id}.",
    "Cần đổi TK. Ngân hàng {bank_name}, STK {account_number}, CTK {account_holder}.",
]

INVOICE_TEMPLATES = [
    # Hoàn chỉnh
    "Tôi cần xuất hóa đơn cho tháng {month}/{year}. Mã khách hàng {customer_id}. Mã số thuế: {tax_id}.",
    "Xin xuất hóa đơnVAT cho tháng {month}/{year}. Khách hàng {customer_id}, MST: {tax_id}.",
    "Nhờ xuất hóa đơn cho kỳ thanh toán tháng {month}/{year}. Mã KH {customer_id}.",
    # Thiếu thông tin
    "Tôi cần xuất hóa đơn cho tháng {month}/{year}.",
    "Xin hóa đơnVAT tháng {month}/{year}.",
    # Lỗi format
    "Cần xuất hóa đơn. Mã KH {wrong_customer_id}, MST {wrong_tax_id}.",
]

RENEW_TEMPLATES = [
    # Hoàn chỉnh
    "Tôi muốn gia hạn hợp đồng {contract_id}. Khách hàng {customer_id}. Thời hạn {months} tháng.",
    "Xin gia hạn dịch vụ. Hợp đồng {contract_id}, KH {customer_id}. Gia hạn {months} tháng.",
    "Nhờ продлить hợp đồng {contract_id}. Khách hàng {customer_id}. Thời hạn: {months} tháng.",
    # Thiếu thông tin
    "Tôi muốn gia hạn hợp đồng.",
    "Xin gia hạn dịch vụ. Khách hàng {customer_id}.",
    # Hết hạn
    "Hợp đồng đã hết hạn, tôi muốn gia hạn. HĐ {contract_id}.",
]

SUPPORT_TEMPLATES = [
    # Hoàn chỉnh
    "Tôi gặp vấn đề với dịch vụ {service_type}. Lỗi: {issue}. Khách hàng {customer_id}.",
    "Cần hỗ trợ kỹ thuật. Dịch vụ {service_type} bị {issue}. Mã KH {customer_id}.",
    "Website không truy cập được. Tên miền/dịch vụ: {service_type}. Khách hàng {customer_id}.",
    # Thiếu thông tin
    "Tôi cần hỗ trợ về dịch vụ.",
    "Gặp lỗi, cần help.",
    # Khẩn cấp
    "URGENT: Dịch vụ ngừng hoạt động! Khách hàng {customer_id}, dịch vụ {service_type}. Lỗi: {issue}",
    "Cần hỗ trợ gấp! Website down hoàn toàn. KH {customer_id}.",
]

# ============================================================================
# DATA SOURCES - Dữ liệu nền để generate
# ============================================================================

CUSTOMERS = ["KH-001", "KH-002", "KH-003"]
CONTRACTS = ["HD-001", "HD-002", "HD-003", "HD-004", "HD-005"]
BANKS = ["Vietcombank", "Techcombank", "ACB", "VietinBank", "BIDV"]
SERVICE_TYPES = ["cloud_hosting", "domain", "email_business", "ssl_certificate"]
ISSUES = ["không truy cập được", "load chậm", "lỗi kết nối", "SSL hết hạn", "email không gửi được"]
MONTHS = ["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "12"]
YEARS = ["2024", "2025"]
RENEWAL_MONTH = [1, 3, 6, 12]

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def generate_account_number():
    """Sinh số tài khoản ngẫu nhiên (6-19 số)"""
    length = random.randint(6, 19)
    return ''.join([str(random.randint(0, 9)) for _ in range(length)])

def generate_account_holder():
    """Sinh tên chủ tài khoản ngẫu nhiên"""
    first_names = ["Nguyen Van", "Tran Thi", "Le Hoang", "Pham Dinh", "Hoang Van"]
    last_names = ["Minh", "Lan", "Nam", "Hieu", "Trang"]
    return f"{random.choice(first_names)} {random.choice(last_names)}".upper()

def generate_wrong_custumer_id():
    """Sinh mã KH sai format"""
    patterns = ["KH1", "kh-001", "KH001", "KH1", "ABC-001"]
    return random.choice(patterns)

def generate_wrong_tax_id():
    """Sinh MST sai format"""
    return f"ABC{random.randint(100, 9999)}"

# ============================================================================
# GENERATORS
# ============================================================================

def generate_change_payment_samples(num_samples: int) -> List[Dict]:
    """Sinh mẫu thay đổi thanh toán"""
    samples = []
    templates = CHANGE_PAYMENT_TEMPLATES

    for i in range(num_samples):
        template = random.choice(templates)

        # Xác định loại template
        is_complete = "wrong_customer_id" not in template and "wrong" not in template.lower()

        sample = {
            "id": f"CP-{i+1:03d}",
            "intent": "change_payment_address",
            "text": template.format(
                customer_id=random.choice(CUSTOMERS),
                contract_id=random.choice(CONTRACTS),
                bank_name=random.choice(BANKS),
                account_number=generate_account_number(),
                account_holder=generate_account_holder(),
                wrong_customer_id=generate_wrong_custumer_id()
            ),
            "is_complete": is_complete,
            "has_typo": random.random() < 0.1
        }
        samples.append(sample)
    return samples

def generate_invoice_samples(num_samples: int) -> List[Dict]:
    """Sinh mẫu yêu cầu hóa đơn"""
    samples =[]

    for i in range(num_samples):
        template = random.choice(INVOICE_TEMPLATES)
        is_complete = "wrong" not in template.lower()

        sample = {
            "id": f"INV-{i+1:03d}",
            "intent": "request_invoice",
            "text": template.format(
                customer_id=random.choice(CUSTOMERS),
                month=random.choice(MONTHS),
                year=random.choice(YEARS),
                tax_id=f"{random.randint(1000000000, 9999999999)}",
                wrong_customer_id=generate_wrong_custumer_id(),
                wrong_tax_id=generate_wrong_tax_id()
            ),
            "is_complete": is_complete,
            "has_typo": random.random() < 0.1
        }
        samples.append(sample)
    return samples

def generate_renew_samples(num_samples: int) -> List[Dict]:
    """Sinh mẫu gia hạn hợp đồng"""
    samples = []

    for i in range(num_samples):
        template = random.choice(RENEW_TEMPLATES)
        is_complete = "wrong" not in template.lower()

        sample = {
            "id": f"RC-{i+1:03d}",
            "intent": "renew_contract",
            "text": template.format(
                customer_id=random.choice(CUSTOMERS),
                contract_id=random.choice(CONTRACTS),
                months=random.choice(RENEWAL_MONTH)
            ),
            "is_complete": is_complete,
            "has_typo": random.random() < 0.1
        }
        samples.append(sample)
    return samples


def generate_support_samples(num_samples: int) -> List[Dict]:
    """Sinh mẫu hỗ trợ kỹ thuật"""
    samples = []
    
    for i in range(num_samples):
        template = random.choice(SUPPORT_TEMPLATES)
        is_complete = "wrong" not in template.lower()
        
        sample = {
            "id": f"TS-{i+1:03d}",
            "intent": "technical_support",
            "text": template.format(
                customer_id=random.choice(CUSTOMERS),
                service_type=random.choice(SERVICE_TYPES),
                issue=random.choice(ISSUES)
            ),
            "is_complete": is_complete,
            "has_typo": random.random() < 0.1
        }
        samples.append(sample)
    
    return samples

# ============================================================================
# MAIN GENERATOR
# ============================================================================

def generate_dataset(
        num_change_payment: int = 55,
        num_invoice: int = 45,
        num_renew: int = 45,
        num_support: int = 45
) -> Dict:
    """Sinh dataset hoàn chỉnh"""
    dataset = {
        "generated_at": datetime.now().isoformat(),
        "total_samples": 0,
        "samples": []
    }

    # Sinh từng loại
    cp_samples = generate_change_payment_samples(num_change_payment)
    inv_samples = generate_invoice_samples(num_invoice)
    rc_samples = generate_renew_samples(num_renew)
    sp_samples = generate_support_samples(num_support)

    dataset["samples"] = cp_samples + inv_samples + rc_samples + sp_samples
    dataset["total_samples"] = len(dataset["samples"])

    return dataset

def save_dataset(dataset: Dict, filepath: str = "data/generated_dataset.json"):
    """Lưu dataset ra file"""
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=2)
    print(f"SAVED {dataset["total_samples"]} input sample {filepath}")

if __name__ == "__main__":
    dataset = generate_dataset()

    save_dataset(dataset)

    print("\n=== TOTAL ===")
    for intent in ["change_payment_address", "request_invoice", "renew_contract", "technical_support"]:
        count = len([s for s in dataset["samples"] if s["intent"] == intent])
        complete = len([s for s in dataset["samples"] if s["intent"] == intent and s["is_complete"]])
        print(f"{intent}: {count} sample ({complete} final)")
