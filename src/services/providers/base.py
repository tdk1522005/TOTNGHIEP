"""
Provider interface v2 (tài liệu bàn giao §12): 1 interface chung cho
generative LLM. Understanding/Response không import SDK nhà cung cấp trực tiếp;
đi qua factory. 3 chế độ: fake (deterministic, test), ollama (baseline),
hosted (API có key). Jev là adapter riêng (decision, không sinh văn).

Không hứa mọi API OpenAI-compatible hỗ trợ JSON Schema giống nhau.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class GenerationResult:
    parsed_data: Optional[Dict[str, Any]] = None
    typed_error: Optional[str] = None
    provider: str = ""
    model: str = ""
    model_version: Optional[str] = None
    usage: Dict[str, int] = field(default_factory=dict)
    latency_ms: Optional[int] = None
    finish: str = "stop"
    raw: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.typed_error is None and self.parsed_data is not None


class LLMProvider:
    """Hợp đồng: generate_structured. Trả GenerationResult có typed error,
    không nuốt lỗi thành unknown/OOS."""

    name: str = "base"

    def generate_structured(self, messages, response_schema, *,
                            request_id: str, timeout: Optional[int] = None) -> GenerationResult:
        raise NotImplementedError
