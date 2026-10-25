"""FastAPI application for the business request pipeline."""

import logging
from functools import lru_cache
from pathlib import Path
from typing import Optional

import uvicorn
import yaml
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from ..models.request import ProcessedRequest
from ..pipeline import RequestPipeline


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}

    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        return yaml.safe_load(file) or {}


CONFIG = load_config()
API_CONFIG = CONFIG.get("api", {})

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("business_request_api")


class ProcessRequestBody(BaseModel):
    """Request body accepted by POST /api/v1/requests."""

    raw_text: str = Field(
        min_length=1,
        description="Nội dung yêu cầu của khách hàng",
    )
    source: str = Field(
        default="api",
        min_length=1,
        max_length=50,
        description="Kênh tiếp nhận, ví dụ api, email hoặc chat",
    )

    @field_validator("raw_text", "source")
    @classmethod
    def reject_blank_strings(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Giá trị không được để trống.")
        return cleaned


@lru_cache(maxsize=1)
def get_pipeline() -> RequestPipeline:
    """Create one pipeline instance and reuse it across API requests."""
    return RequestPipeline()


app = FastAPI(
    title="Vietnamese Business Request API",
    description="API tiếp nhận và xử lý yêu cầu doanh nghiệp tiếng Việt.",
    version="1.0.0",
)


@app.get("/api/v1/health")
def health_check() -> dict:
    """Report whether the API process is responding."""
    return {"status": "ok"}


@app.post(
    "/api/v1/requests",
    response_model=ProcessedRequest,
)
def process_request(body: ProcessRequestBody) -> ProcessedRequest:
    """Process one request and return its full processing result."""
    try:
        pipeline = get_pipeline()
        return pipeline.run(
            raw_text=body.raw_text,
            source=body.source,
        )
    except Exception:
        logger.exception("Request processing failed.")
        raise HTTPException(
            status_code=500,
            detail="Không thể xử lý yêu cầu do lỗi nội bộ.",
        )


if __name__ == "__main__":
    uvicorn.run(
        "src.api.main:app",
        host=API_CONFIG.get("host", "127.0.0.1"),
        port=int(API_CONFIG.get("port", 8000)),
        reload=False,
    )
