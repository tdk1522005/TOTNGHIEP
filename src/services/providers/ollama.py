"""
OllamaProvider (baseline): gọi Ollama local. Chỉ khởi tạo khi dùng (lazy),
test fake không chạm Ollama (A28). Chưa có client -> typed_error.
"""

from typing import Any, Dict, List, Optional
from .base import LLMProvider, GenerationResult


def _validate_against_schema(parsed: Any, schema: Any) -> None:
    """Validate either a pydantic model class or a JSON-schema dict."""
    if isinstance(schema, dict):
        from jsonschema import validate
        validate(instance=parsed, schema=schema)
    else:
        schema(**parsed)


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, model: str = "qwen2.5:3b",
                 base_url: str = "http://localhost:11434", timeout: int = 120):
        self.model = model
        self.base_url = base_url
        self.timeout = timeout
        self._client = None

    def _get_client(self):
        if self._client is None:
            import ollama  # lazy import: không import khi dùng provider khác
            self._client = ollama.Client(host=self.base_url, timeout=self.timeout)
        return self._client

    def generate_structured(self, messages, response_schema, *,
                            request_id: str, timeout: Optional[int] = None) -> GenerationResult:
        import json, time
        t0 = time.time()
        try:
            resp = self._get_client().chat(
                model=self.model,
                messages=messages,
                format=response_schema if isinstance(response_schema, dict) else "json",
                options={"temperature": 0.1},
            )
            text = resp["message"]["content"]
            try:
                parsed = json.loads(text) if text.strip() else {}
                # Validate với response_schema (pydantic class HOẶC dict JSON schema)
                if response_schema is not None:
                    _validate_against_schema(parsed, response_schema)
                return GenerationResult(parsed_data=parsed, provider=self.name,
                                        model=self.model,
                                        usage={"prompt": resp.get("prompt_eval_count", 0),
                                               "completion": resp.get("eval_count", 0)},
                                        latency_ms=int((time.time() - t0) * 1000),
                                        raw=text)
            except Exception as e:
                return GenerationResult(typed_error=f"INVALID_JSON:{type(e).__name__}",
                                        provider=self.name, model=self.model,
                                        latency_ms=int((time.time() - t0) * 1000),
                                        raw=text, finish="error")
        except Exception as e:
            return GenerationResult(typed_error=f"PROVIDER:{e}",
                                    provider=self.name, model=self.model,
                                    latency_ms=int((time.time() - t0) * 1000),
                                    finish="error")
