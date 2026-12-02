"""
Settings tập trung cho hệ thống v2 (đọc tài liệu bàn giao §12, §15).

Nguyên tắc:
- Mọi đường dẫn được tính từ PROJECT_ROOT (thư mục gốc dự án), KHÔNG phụ thuộc
  working directory (bài học từ lỗi "chạy từ cwd khác" - acceptance case A27).
- Secret chỉ lấy từ environment / .env, KHÔNG commit.
- Alias cũ trong config.yaml (retrirval) được nhận diện và cảnh báo, không
  làm hỏng v1 baseline.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# --- config.yaml cũ (v1) ---------------------------------------------------
LEGACY_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def _load_legacy_config(path: Path = LEGACY_CONFIG_PATH) -> dict:
    """Đọc config.yaml legacy nếu có; không raise để v2 chạy được không cần file."""
    try:
        import yaml
    except ImportError:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except (OSError, ValueError):
        return {}


def _warn_legacy_aliases(cfg: dict) -> list:
    """Phát hiện key sai chính tả trong config.yaml legacy và trả về cảnh báo."""
    warnings = []
    if "retrirval" in cfg and "retrieval" not in cfg:
        warnings.append(
            "config.yaml: key 'retrirval' sai chính tả (thiếu 'e'). "
            "V2 dùng settings riêng; key này chỉ còn ý nghĩa cho baseline v1."
        )
    return warnings


def _env(name: str, default: Optional[str] = None) -> Optional[str]:
    """Đọc biến môi trường, hỗ trợ file .env đơn giản (KEY=VALUE)."""
    val = os.environ.get(name)
    if val:
        return val
    env_file = PROJECT_ROOT / ".env"
    if env_file.exists():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                if key.strip() == name:
                    value = value.strip().strip('"').strip("'")
                    if value:
                        return value
        except OSError:
            pass
    return default


@dataclass
class Settings:
    """Cấu hình tập trung cho toàn hệ thống v2."""

    # --- đường dẫn ---
    project_root: Path = PROJECT_ROOT
    db_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "runtime" / "app.db")
    kb_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "kb_v2")
    rules_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "rules_v2")
    fixtures_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "fixtures_v2")

    # --- provider LLM ---
    # fake = deterministic cho test; ollama = baseline local; hosted = API có key
    llm_provider: str = field(default_factory=lambda: _env("DATN_LLM_PROVIDER", "fake"))
    llm_model: str = field(default_factory=lambda: _env("DATN_LLM_MODEL", "qwen2.5:3b"))
    llm_base_url: str = field(default_factory=lambda: _env("DATN_LLM_BASE_URL", "http://localhost:11434"))
    llm_api_key: Optional[str] = field(default_factory=lambda: _env("DATN_LLM_API_KEY"))
    llm_timeout: int = 120
    llm_max_output_tokens: int = 2048
    # Cách soạn email trả khách (P4 constrained drafting):
    #   template = tất định (mặc định, tái lập được - dùng cho test/offline)
    #   llm      = arm Ollama (dùng khi root .env DATN_DRAFT_MODE=llm + provider sẵn)
    # Arm LLM luôn DỨT ĐIỂM qua grounding check; vi phạm/lỗi -> fallback template.
    draft_mode: str = field(default_factory=lambda: _env("DATN_DRAFT_MODE", "template").lower())

    # --- embedding ---
    embedding_provider: str = field(default_factory=lambda: _env("DATN_EMBEDDING_PROVIDER", "ollama"))
    embedding_model: str = field(default_factory=lambda: _env("DATN_EMBEDDING_MODEL", "nomic-embed-text"))
    embedding_dimension: int = 768

    # --- Jev (decision model, API-only) ---
    # Key: ưu tiên TYPESAFE_API_KEY (chuẩn của typesafe_sdk), fallback DATN_JEV_API_KEY
    jev_api_key: Optional[str] = field(
        default_factory=lambda: _env("TYPESAFE_API_KEY") or _env("DATN_JEV_API_KEY"))
    # SDK tự thêm route /v1/systemone -> base_url là API ROOT, không kèm path
    jev_base_url: str = field(
        default_factory=lambda: _env("TYPESAFE_BASE_URL", "https://api.typesafe.ai")
    )
    # Pin model. Đổi version -> re-test threshold (best practice §4b).
    jev_model: str = field(default_factory=lambda: _env("DATN_JEV_MODEL", "jev-latest"))
    jev_timeout: int = 60
    # Bật/tắt arm Jev. Mainline vẫn deterministic; Jev là arm thực nghiệm (P2/P3).
    jev_enabled: bool = field(
        default_factory=lambda: (_env("DATN_JEV_ENABLED", "1") or "1").lower()
        not in ("0", "false", "no"))
    jev_multi_enabled: bool = field(default_factory=lambda: _env("DATN_JEV_MULTI_ENABLED", "0").lower() in ("1", "true", "yes"))

    require_jev_routing: bool = False

    # --- retrieval ---
    retrieval_candidates_per_branch: int = 20
    retrieval_rerank_pool: int = 10
    retrieval_final_sections: int = 5
    retrieval_rrf_k: int = 60

    # --- reranker ---
    # weighted = deterministic (mặc định, offline); jev = arm thực nghiệm
    reranker_mode: str = field(default_factory=lambda: _env("DATN_RERANKER_MODE", "weighted"))
    verifier_mode: str = field(default_factory=lambda: _env("DATN_VERIFIER_MODE", "deterministic"))

    # --- engine ---
    max_attempts: int = 3
    retry_delay_seconds: int = 60
    payment_timeout_seconds: int = 24 * 3600
    approval_timeout_seconds: int = 24 * 3600
    restart_probe_seconds: int = field(default_factory=lambda: int(_env("DATN_RESTART_PROBE_SECONDS", "0")))
    challenge_timeout_seconds: int = 600

    # --- clock ---
    # "fixed" để test deterministic; "system" để chạy thật
    clock_mode: str = field(default_factory=lambda: _env("DATN_CLOCK_MODE", "fixed"))
    fixed_now: str = "2026-11-05T00:00:00Z"

    # --- email ---
    # mock = chỉ ghi outbox; gmail = gửi thật (chỉ tới allowlist test)
    email_backend: str = field(default_factory=lambda: _env("DATN_EMAIL_BACKEND", "mock"))
    email_send_mode: str = field(default_factory=lambda: _env("DATN_EMAIL_SEND_MODE", "outbox"))
    email_test_recipients: str = field(default_factory=lambda: _env("DATN_EMAIL_TEST_RECIPIENTS", ""))
    gmail_credentials_path: Optional[str] = field(
        default_factory=lambda: _env("DATN_GMAIL_CREDENTIALS")
    )
    gmail_poll_seconds: int = 30

    # --- simulation ---
    simulation_enabled: bool = field(
        default_factory=lambda: (_env("DATN_SIMULATION_ENABLED", "1") or "1") not in ("0", "false", "False")
    )
    simulation_token: Optional[str] = field(default_factory=lambda: _env("DATN_SIMULATION_TOKEN"))

    # --- runtime ---
    environment: str = field(default_factory=lambda: _env("DATN_ENVIRONMENT", "simulation"))
    api_host: str = "127.0.0.1"
    api_port: int = 8000

    # --- VPS backend (17/11: hosting "thật" - SSH restart + HTTP health) ---
    # off = chi DB (mac dinh, test xanh khong can VPS); ssh = thao tac that.
    vps_backend: str = field(default_factory=lambda: _env("DATN_VPS_BACKEND", "off"))
    vps_host: str = field(default_factory=lambda: _env("DATN_VPS_HOST", ""))
    vps_user: str = field(default_factory=lambda: _env("DATN_VPS_USER", "root"))
    vps_ssh_key: Optional[str] = field(default_factory=lambda: _env("DATN_VPS_SSH_KEY"))
    # Ten systemd service tren VPS cho tung instance (mac dinh theo instance_id)
    vps_service_template: str = field(
        default_factory=lambda: _env("DATN_VPS_SERVICE", "datn-{instance}"))
    vps_ssh_timeout: int = 20
    vps_health_timeout: int = 15
    # (19/11) Backend 'localweb' (web THẬT local, HTTP 127.0.0.1 - 0 cloud):
    # DATN_VPS_BACKEND=localweb + DATN_LOCAL_HOSTING_URL (mặc định 8090).
    local_hosting_url: str = field(
        default_factory=lambda: _env("DATN_LOCAL_HOSTING_URL", "http://127.0.0.1:8090"))

    # --- schema versions ---
    schema_version: str = "2"
    policy_version: str = "pdfdesk-policy-v1"
    template_version: str = "pdfdesk-workflows-v1"
    orchestration_v2: bool = field(default_factory=lambda: _env("DATN_ORCHESTRATION_V2", "0").lower() in ("1", "true", "yes"))

    warnings: list = field(default_factory=list)

    def __post_init__(self) -> None:
        legacy = _load_legacy_config()
        self.warnings = _warn_legacy_aliases(legacy)
        self.db_path = Path(self.db_path)
        self.kb_dir = Path(self.kb_dir)
        self.rules_dir = Path(self.rules_dir)
        self.fixtures_dir = Path(self.fixtures_dir)

    # --- tiện ích ---
    @property
    def test_recipient_list(self) -> list:
        raw = (self.email_test_recipients or "").strip()
        if not raw:
            return []
        return [x.strip() for x in raw.split(",") if x.strip()]

    def ensure_runtime_dir(self) -> Path:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return self.db_path.parent

    def describe(self) -> dict:
        """Tóm tắt cấu hình (không lộ secret)."""
        return {
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model,
            "draft_mode": self.draft_mode,
            "embedding_provider": self.embedding_provider,
            "embedding_model": self.embedding_model,
            "reranker_mode": self.reranker_mode,
            "verifier_mode": self.verifier_mode,
            "clock_mode": self.clock_mode,
            "email_backend": self.email_backend,
            "email_send_mode": self.email_send_mode,
            "environment": self.environment,
            "simulation_enabled": self.simulation_enabled,
            "jev_configured": bool(self.jev_api_key),
            "jev_enabled": self.jev_enabled,
            "jev_multi_enabled": self.jev_multi_enabled,
            "hosted_configured": bool(self.llm_api_key),
            "gmail_configured": bool(self.gmail_credentials_path),
            "db_path": str(self.db_path),
            "warnings": list(self.warnings),
        }


def get_settings() -> Settings:
    """Điểm vào singleton cho settings (không cache để test được override)."""
    return Settings()
