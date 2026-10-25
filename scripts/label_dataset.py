"""
Label Dataset Script - Gán nhãn Ground Truth cho dataset
"""

import json
import re
from typing import Dict, List

# ============================================================================
# GROUND TRUTH - Nhãn đúng cho từng mẫu
# ============================================================================

# Dictionary chứa ground truth entities cho mỗi loại template
# Key = pattern trong text, Value = entities trích xuất

GROUND_TRUTH_PATTERNS = {
    # CHANGE_PAYMENT patterns
    r"KH-\d{3}": {"entity": "customer_id", "type": "extracted"},
    r"HD-\d{3}": {"entity": "contract_id", "type": "extracted"},
    r"(Vietcombank|Techcombank|ACB|VietinBank|BIDV|Agribank|MB Bank|TPBank|Shinhan Bank|Standard Chartered)": {"entity": "bank_name", "type": "extracted"},
    r"số\s*(\d+)": {"entity": "account_number", "type": "extracted", "group": 1},
    r"(NGUYEN VAN TRAN|LE HOANG|PHAM DINH)\s+(MINH|LAN|NAM|HIEU|TRANG)": {"entity": "account_holder", "type": "extracted"},
    
    # INVOICE patterns  
    r"tháng\s*(\d{2})": {"entity": "billing_month", "type": "extracted", "group": 1},
    r"năm\s*(\d{4})": {"entity": "billing_year", "type": "extracted", "group": 1},
    r"MST[:\s]*(\d+)": {"entity": "tax_id", "type": "extracted", "group": 1},
    r"mã số thuế[:\s]*(\d+)": {"entity": "tax_id", "type": "extracted", "group": 1},
    
    # RENEW patterns
    r"(\d+)\s*tháng": {"entity": "renewal_period", "type": "extracted", "group": 1},
    
    # SUPPORT patterns
    r"(cloud_hosting|domain|email_business|ssl_certificate)": {"entity": "service_type", "type": "extracted"},
    r"lỗi[:\s]*(.+?)(?:\.|$)": {"entity": "issue_description", "type": "extracted", "group": 1},
}

# ============================================================================
# LABELING FUNCTIONS
# ============================================================================

def extract_entities(text: str, intent: str) -> List[Dict]:
    """Trích xuất entities từ text dựa trên intent"""
    entities = []
    seen = set()
    
    for pattern, config in GROUND_TRUTH_PATTERNS.items():
        matches = re.finditer(pattern, text, re.IGNORECASE)
        for match in matches:
            if "group" in config:
                value = match.group(config["group"])
            else:
                value = match.group(0)
            
            entity_key = f"{config['entity']}:{value}"
            if entity_key not in seen:
                seen.add(entity_key)
                entities.append({
                    "name": config["entity"],
                    "value": value.strip(),
                    "confidence": 1.0,  # Ground truth = 100%
                    "source": "ground_truth"
                })
    
    return entities

def determine_intent(text: str) -> str:
    """Xác định intent từ text"""
    text_lower = text.lower()
    
    if any(word in text_lower for word in ["thay đổi", "đổi", "cập nhật", "thông tin thanh toán", "tài khoản"]):
        return "change_payment_address"
    elif any(word in text_lower for word in ["hóa đơn", "xuất hóa đơn", "xuất hóa đơn vat", "invoice"]):
        return "request_invoice"
    elif any(word in text_lower for word in ["gia hạn", " продлить", " продлить", " продлить"]):
        return "renew_contract"
    elif any(word in text_lower for word in ["hỗ trợ", "kỹ thuật", "lỗi", "problem", "help"]):
        return "technical_support"
    else:
        return "unknown"

def label_sample(sample: Dict) -> Dict:
    """Gán nhãn cho 1 mẫu"""
    text = sample.get("text", "")
    intent = sample.get("intent", determine_intent(text))
    
    # Trích xuất entities
    entities = extract_entities(text, intent)
    
    # Xác định completeness
    required_entities = {
        "change_payment_address": ["customer_id", "contract_id", "bank_name", "account_number", "account_holder"],
        "request_invoice": ["customer_id", "billing_month", "billing_year"],
        "renew_contract": ["customer_id", "contract_id", "renewal_period"],
        "technical_support": ["customer_id", "service_type"]
    }
    
    required = required_entities.get(intent, [])
    entity_names = {e["name"] for e in entities}
    missing = set(required) - entity_names
    
    completeness = "complete" if len(missing) == 0 else "partial" if len(missing) < len(required) else "incomplete"
    
    return {
        **sample,
        "intent": intent,
        "entities": entities,
        "ground_truth": {
            "intent": intent,
            "entities": entities,
            "completeness": completeness,
            "missing_entities": list(missing)
        }
    }

def main():
    # Đọc dataset đã sinh
    with open("data/generated_dataset.json", "r", encoding="utf-8") as f:
        dataset = json.load(f)
    
    samples = dataset["samples"]
    
    print(f"Tổng số mẫu: {len(samples)}")
    
    # Gán nhãn tất cả
    labeled_samples = []
    for sample in samples:
        labeled = label_sample(sample)
        labeled_samples.append(labeled)
    
    # Thống kê
    print("\n=== THỐNG KÊ SAU KHI GÁN NHÃN ===")
    
    for intent in ["change_payment_address", "request_invoice", "renew_contract", "technical_support"]:
        intent_samples = [s for s in labeled_samples if s["ground_truth"]["intent"] == intent]
        complete = len([s for s in intent_samples if s["ground_truth"]["completeness"] == "complete"])
        partial = len([s for s in intent_samples if s["ground_truth"]["completeness"] == "partial"])
        
        print(f"\n{intent}:")
        print(f"  Tổng: {len(intent_samples)} mẫu")
        print(f"  Complete: {complete}")
        print(f"  Partial: {partial}")
    
    # Lưu dataset đã gán nhãn
    labeled_dataset = {
        **dataset,
        "samples": labeled_samples,
        "labeled": True,
        "labeling_method": "rule_based"
    }
    
    with open("data/dataset_labeled.json", "w", encoding="utf-8") as f:
        json.dump(labeled_dataset, f, ensure_ascii=False, indent=2)
    
    print("\nĐã lưu vào data/dataset_labeled.json")

if __name__ == "__main__":
    main()