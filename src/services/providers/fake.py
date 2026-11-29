"""
FakeProvider: deterministic, KHÔNG gọi mạng (A28). Dùng fixture mapping để
chứng minh đường Understanding/Response mà không cần LLM thật.

Mọi test/demo offline dùng provider này. Không dùng kết quả fake làm kết quả
đánh giá LLM (chế độ fake != kết quả nghiên cứu).
"""

from typing import Any, Dict, List, Optional
from .base import LLMProvider, GenerationResult


class FakeProvider(LLMProvider):
    name = "fake"

    def __init__(self, understanding_map: Dict[str, Any] = None,
                 response_map: Dict[str, Any] = None,
                 model: str = "fake-deterministic"):
        # understanding_map: {request_id hoặc key -> UnderstandingResult dict}
        # response_map:     {request_id hoặc key -> ResponseDraft dict}
        self.understanding_map = understanding_map or {}
        self.response_map = response_map or {}
        self.model = model

    def understanding(self, key: str) -> Dict[str, Any]:
        if key not in self.understanding_map:
            return {"goals": [], "unresolved_fragments": []}
        return self.understanding_map[key]

    def response(self, key: str) -> Dict[str, Any]:
        if key not in self.response_map:
            return {"subject": "", "greeting": "", "items": [],
                    "next_steps": [], "closing": ""}
        return self.response_map[key]

    def generate_structured(self, messages, response_schema, *,
                            request_id: str, timeout: Optional[int] = None) -> GenerationResult:
        """M2 sẽ nối Understanding/Response vào đây. M1 chỉ cần tồn tại provider
        deterministic; chưa có prompt thực nên trả empty có hợp lệ."""
        return GenerationResult(
            parsed_data={"goals": [], "unresolved_fragments": []},
            provider=self.name, model=self.model,
            model_version="v0", finish="stop",
        )
