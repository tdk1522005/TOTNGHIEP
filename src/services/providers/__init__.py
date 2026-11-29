"""
Provider factory (tài liệu §12): chọn provider qua config. Bước
Understanding/Response không import SDK nhà cung cấp trực tiếp.
"""

from typing import Optional

from .base import LLMProvider, GenerationResult
from .fake import FakeProvider
from .ollama import OllamaProvider
from .jev import JevClient


class ProviderNotConfigured(RuntimeError):
    pass


def make_provider(settings, understanding_map=None, response_map=None) -> LLMProvider:
    """Trả LLMProvider theo settings.llm_provider.

    - fake: FakeProvider (deterministic, không mạng)
    - ollama: OllamaProvider (baseline local)
    - hosted: cần DATN_LLM_API_KEY; thiếu -> ProviderNotConfigured (không
      silent fallback, không fake kết quả)
    """
    if settings.llm_provider == "fake":
        return FakeProvider(understanding_map=understanding_map,
                            response_map=response_map, model=settings.llm_model)
    if settings.llm_provider == "ollama":
        return OllamaProvider(model=settings.llm_model, base_url=settings.llm_base_url,
                              timeout=settings.llm_timeout)
    if settings.llm_provider == "hosted":
        if not settings.llm_api_key:
            raise ProviderNotConfigured(
                "llm_provider=hosted cần DATN_LLM_API_KEY. Không silent fallback; "
                "dùng Ollama (baseline) hoặc fake (test) nếu thiếu key.")
        # Provider hosted thật (API được chọn khi có key) - M7 nối cụ thể.
        raise ProviderNotConfigured(
            "hosted provider chưa nối ở mốc này; cần key + capability check. "
            "Chạy Ollama làm baseline.")
    raise ProviderNotConfigured(f"llm_provider chưa nhận dạng: {settings.llm_provider}")


def make_jev(settings) -> JevClient:
    """Jev adapter (decision model System One qua typesafe_sdk).

    Không key -> client.configured=False; method trả typed_error 'NO_KEY'
    (test live SKIPPED - KHÔNG báo đã kiểm chứng). Có key -> gọi API thật.
    """
    return JevClient(api_key=settings.jev_api_key,
                     base_url=settings.jev_base_url, model=settings.jev_model,
                     timeout=settings.jev_timeout)
