"""
Step 1: Input Processing
Tiếp nhận và xử lý yêu cầu đầu vào
"""
import uuid
from datetime import datetime
from typing import Dict, Optional
import re

from ..models.request import Request

class InputStep:
    """
    Step 1: Input Processing
    
    - Tiếp nhận yêu cầu từ email/Zalo
    - Chuẩn hóa Unicode
    - Gán request_id duy nhất
    - Tách thông tin cá nhân (PII)
    """
    def __init__(self):
        self.name = "InputStep"

    def process(self, raw_text: str, source: str = "unknown", customer_id: Optional[str] = None) -> Request:
        """
        Xử lý yêu cầu đầu vào
        
        Args:
            raw_text: Text gốc từ khách hàng
            source: Nguồn (email, zalo, web)
            customer_id: Mã khách hàng (nếu có)
        
        Returns:
            Request object đã được xử lý
        """
        # 1. Tạo request_id duy nhất
        request_id = self._generate_request_id()

        # 2. Chuẩn hóa text
        normalized_text = self._normalize_text(raw_text)

        # 3. Tạo Request object
        request = Request(
            request_id=request_id,
            source=source,
            raw_text=normalized_text,
            timestamp=datetime.now(),
            customer_id=customer_id
        )
        return request

    def _generate_request_id(self) -> str:
        """Tạo request_id duy nhất"""
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        unique_id = str(uuid.uuid4())[:8]
        return f"REQ-{timestamp} - {unique_id}"

    def _normalize_text(self, text: str) -> str:
        """
        Chuẩn hóa text:
        - Loại bỏ khoảng trắng thừa
        - Chuẩn hóa Unicode
        - Loại bỏ ký tự đặc biệt không cần thiết
        """
        # Loại bỏ khoảng trắng thừa
        text = re.sub(r'\s+', ' ', text)

        # Loại bỏ ký tự điều khiển
        text = re.sub(r'[\x00-\x1f\x7f-\x9f]', '',text)

        # Strip leading/trailing whitespace
        text = text.strip()

        return text

    def _extract_pii(self, text: str) -> Dict[str, str]:
        """
        Tách thông tin cá nhân (PII) từ text
        
        Args:
            text: Text cần xử lý
        
        Returns:
            Dictionary chứa PII đã trích xuất
        """
        pii = {}

        # Email pattern
        email_match = re.search(r'[\w\.-]+@[\w\.-]+\.\w+', text)
        if email_match:
            pii["email"] = email_match.group(0)

        # Phone pattern (VN)
        phone_match = re.search(r'(0\d{9,10})', text)
        if phone_match:
            pii["phone"] = phone_match.group(1)

        return pii
# ============================================================================
# TEST
# ============================================================================
if __name__ == "__main__":
    print("=== Test Input Step ===")

    step = InputStep()

    # Test case 1
    raw_text = "  Tôi   muốn  đổi  thanh toán.  KH-001  "
    request = step.process(raw_text, source="email")

    print(f"Request ID: {request.request_id}")
    print(f"Source: {request.source}")
    print(f"Raw text: {request.raw_text}")
    print(f"Timestamp: {request.timestamp}")

     # Test case 2: Có PII
    raw_text2 = "Tôi là Minh, email minh@email.com, SDT 0901234567"
    pii = step._extract_pii(raw_text2)
    print(f"\nPII extracted: {pii}")