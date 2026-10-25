"""
Step 2: Understanding
Trích xuất Intent và Entities từ yêu cầu
"""

import re
from typing import Dict, List, Optional
from ..models.request import Request, Intent, Entity, IntentType
from ..services.llm_service import LLMService

class UnderstandingStep:
    """
    Step 2: Understanding
    
    - Trích xuất Intent (phân loại yêu cầu)
    - Trích xuất Entities (thông tin quan trọng)
    - Xử lý lỗi chính tả, từ viết tắt
    """

    SYSTEM_PROMPT = """Bạn là chuyên gia phân tích yêu cầu khách hàng.

Nhiệm vụ:
1. Xác định INTENT từ một trong 5 loại:
   - change_payment_address: Yêu cầu thay đổi thông tin thanh toán
   - request_invoice: Yêu cầu xuất hóa đơn
   - renew_contract: Yêu cầu gia hạn hợp đồng
   - technical_support: Yêu cầu hỗ trợ kỹ thuật
   - unknown: Yêu cầu không thuộc bốn loại nghiệp vụ trên

   Nếu nội dung chỉ trò chuyện thông thường hoặc không liên quan đến
   thanh toán, hóa đơn, gia hạn hợp đồng hay hỗ trợ kỹ thuật, phải chọn
   intent là "unknown". Không ép yêu cầu vào một loại nghiệp vụ.

2. Trích xuất ENTITIES (thông tin quan trọng):
   - customer_id: Mã khách hàng (format: KH-XXX)
   - contract_id: Mã hợp đồng (format: HD-XXX)
   - bank_name: Tên ngân hàng
   - account_number: Số tài khoản
   - account_holder: Tên chủ tài khoản
   - billing_period: Kỳ thanh toán (tháng/năm)
   - invoice_type: Loại hóa đơn, ví dụ GTGT
   - tax_id: Mã số thuế
   - renewal_period: Thời hạn gia hạn (số tháng)
   - service_type: Loại dịch vụ, ví dụ hosting, domain, email, SSL
   - issue_description: Mô tả lỗi hoặc vấn đề khách hàng nêu

   QUY TẮC BẮT BUỘC cho entity:
   - Nếu văn bản nêu rõ hosting, domain, email hoặc SSL, hãy trích xuất
     giá trị đó thành service_type.
   - Nếu văn bản có mô tả sự cố, hãy trích xuất nội dung đó thành
     issue_description. Giữ đúng ý câu gốc, không tự thêm chi tiết.
   - Nếu văn bản nói "hóa đơn GTGT", hãy trích xuất invoice_type là "GTGT".
   - Chỉ trích xuất thông tin CÓ THẬT trong yêu cầu. TUYỆT ĐỐI không tự điền,
     không suy đoán, không thay thế bằng giá trị có vẻ hợp lý.
     Ví dụ: nếu khách hàng nói "Ngân hàng XYZ" thì bank_name phải là "XYZ",
     không được đổi thành "Vietcombank". Nếu không có mã khách hàng trong
     yêu cầu thì KHÔNG tạo entity customer_id.
   - Với yêu cầu change_payment_address, dùng ĐÚNG các tên entity sau:
     customer_id, contract_id, bank_name, account_number, account_holder
     (KHÔNG thêm tiền tố "new_")

3. Đánh giá COMPLETENESS (độ hoàn thiện):
   - complete: Đủ thông tin cần thiết
   - partial: Thiếu một phần
   - incomplete: Thiếu nhiều thông tin quan trọng

Trả lời theo format JSON như ví dụ:"""

    USER_PROMPT_TEMPLATE =  """Yêu cầu: {text}

Phân tích và trả lời JSON:"""

    EXAMPLE_JSON = """{
    "intent": "change_payment_address",
    "confidence": 0.95,
    "entities": [
        {"name": "customer_id", "value": "KH-001", "confidence": 1.0},
        {"name": "contract_id", "value": "HD-001", "confidence": 1.0},
        {"name": "bank_name", "value": "Vietcombank", "confidence": 0.9}
    ],
    "completeness": "partial",
    "reasoning": "Có đủ mã KH, mã HĐ và tên ngân hàng nhưng thiếu số tài khoản"
}"""

    def __init__(self, llm_service: Optional[LLMService] = None):
        self.name = "UnderstandingStep"
        self.llm = llm_service or LLMService()

    def process(self, request: Request) -> Dict:
        """
        Xử lý yêu cầu để trích xuất Intent và Entities
        
        Args:
            request: Request object từ Step 1
        
        Returns:
            Dictionary chứa intent, entities, completeness
        """
        # Gọi LLM để phân tích
        result = self._call_llm(request.raw_text)

        # Chuyển đổi sang model objects
        intent = self._parse_intent(result)
        entities = self._parse_entities(result)
        entities = self._supplement_explicit_entities(
            request.raw_text, entities
        )
        completeness = result.get("completeness", "unknown")

        return{
            "intent": intent,
            "entities": entities,
            "completeness": completeness,
            "raw_result": result
        }

    def _call_llm(self, text: str) -> Dict:
        """Gọi LLM để phân tích yêu cầu"""
        prompt = self.USER_PROMPT_TEMPLATE.format(text=text)
        full_prompt = f"{self.SYSTEM_PROMPT}\n\n{self.EXAMPLE_JSON}\n\n{self.USER_PROMPT_TEMPLATE.format(text=text)}"

        result = self.llm.extract_json(full_prompt)
        return result

    def _parse_intent(self, result: Dict) -> Intent:
        intent_str = result.get("intent", "unknown")
        confidence = result.get("confidence", 0.0)
        reasoning = result.get("reasoning", "")

        # Map string to IntentType
        try:
            intent_type = IntentType(intent_str)
        except ValueError:
            intent_type = IntentType.UNKNOWN

        return Intent(
            type=intent_type,
            confidence=confidence,
            reasoning=reasoning
        )

    def _parse_entities(self, result: Dict)-> List[Entity]:
        entities = []

        for ent in result.get("entities", []):
            entity = Entity(
                name=ent.get("name", ""),
                value=ent.get("value", ""),
                confidence=ent.get("confidence", 0.0),
                source="llm"
            )
            entities.append(entity)

        return entities

    def _supplement_explicit_entities(
        self,
        text: str,
        entities: List[Entity],
    ) -> List[Entity]:
        """
        Recover clearly stated technical-support fields from the source text.

        This supplements LLM extraction. It does not invent a value:
        service type must match a known word in the text, and the issue
        description must follow an explicit description label.
        """
        entity_map = {entity.name: entity for entity in entities}

        # Recover service_type only when the service name appears explicitly.
        if "service_type" not in entity_map:
            service_patterns = [
                ("hosting", r"\bhosting\b"),
                ("domain", r"\bdomain\b"),
                ("email", r"\bemail\b"),
                ("SSL", r"\bSSL\b"),
            ]

            for value, pattern in service_patterns:
                if re.search(pattern, text, flags=re.IGNORECASE):
                    entity_map["service_type"] = Entity(
                        name="service_type",
                        value=value,
                        confidence=1.0,
                        source="rule",
                    )
                    break

        # Recover issue_description only from an explicit label.
        if "issue_description" not in entity_map:
            issue_match = re.search(
                r"(?:mô tả vấn đề|mô tả lỗi)\s*[:：]?\s*"
                r"(.+?)(?=[.!?](?:\s|$)|$)",
                text,
                flags=re.IGNORECASE,
            )

            if issue_match:
                value = issue_match.group(1).strip(" \t\r\n.,;:!?")
                if value:
                    entity_map["issue_description"] = Entity(
                        name="issue_description",
                        value=value,
                        confidence=1.0,
                        source="rule",
                    )

        return list(entity_map.values())

    def _rules_based_intent(self, text: str) -> Dict:
        """
        Fallback: Xác định intent bằng rules (nếu LLM fail)
        """
        text_lower = text.lower()

        # Heuristics
        if any(word in text_lower for word in ["thay đổi", "đổi", "cập nhật", "thông tin thanh toán", "tài khoản ngân hàng"]):
            return {"intent": "change_payment_address", "confidence": 0.8}
        elif any(word in text_lower for word in ["hóa đơn", "xuất hóa đơn", "invoice"]):
            return {"intent": "request_invoice", "confidence": 0.8}
        elif any(word in text_lower for word in ["gia hạn", "gia han", "gia han"]):
            return {"intent": "renew_contract", "confidence": 0.8}
        elif any(word in text_lower for word in ["hỗ trợ", "kỹ thuật", "lỗi", "help"]):
            return {"intent": "technical_support", "confidence": 0.8}

        return {"intent": "unknown", "confidence": 0.0}

# ============================================================================
# TEST
# ============================================================================

if __name__ == "__main__":
    print("=== Test Understanding Step ===")
    from .input_step import InputStep

    step_understanding = UnderstandingStep()
    step_input = InputStep()

     # Test case
    raw_text = "Tôi muốn thay đổi thông tin thanh toán cho hợp đồng HD-001. Mã khách hàng KH-001. Ngân hàng Vietcombank, số tài khoản 1234567890, tên NGUYEN VAN MINH."

    # Step 1
    request = step_input.process(raw_text, source="test")
    print(f"\n[Step 1] Request: {request.raw_text}")

    # Step 2
    print("\n[Step 2] Đang phân tích...")
    result = step_understanding.process(request)

    print(f"\nIntent: {result['intent'].type.value}")
    print(f"Confidence: {result['intent'].confidence}")
    print(f"Completeness: {result['completeness']}")
    print(f"\nEntities:")
    for ent in result['entities']:
        print(f"  - {ent.name}: {ent.value} ({ent.confidence})")