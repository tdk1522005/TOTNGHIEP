"""
Clock cho engine v2.

Tài liệu bàn giao §3: "Clock test cố định, ví dụ 2026-11-05T00:00:00Z. Seed và
clock được truyền vào service; không hardcode datetime.now() sâu trong logic
nghiệp vụ."

Vì vậy business logic nhận `now` qua tham số hoặc qua Clock object; không gọi
datetime.now() trong engine/business handlers.
"""

from datetime import datetime, timezone
from typing import Optional


def parse_iso(value: str) -> datetime:
    """Parse ISO-8601, coi timestamp không có timezone là UTC."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class Clock:
    """Nguồn thời gian duy nhất. Hai chế độ: fixed (test) và system (chạy thật)."""

    def __init__(self, mode: str = "fixed", fixed_now: str = "2026-11-05T00:00:00Z"):
        self.mode = mode
        self._fixed = parse_iso(fixed_now)

    def now(self) -> datetime:
        if self.mode == "system":
            return datetime.now(timezone.utc)
        return self._fixed

    def advance(self, seconds: int) -> None:
        """Chỉ dùng trong test để mô phỏng thời gian trôi qua."""
        from datetime import timedelta
        self._fixed = self._fixed + timedelta(seconds=seconds)

    def isoformat(self) -> str:
        return self.now().isoformat()


def get_clock(settings=None) -> Clock:
    if settings is None:
        from .config import get_settings
        settings = get_settings()
    return Clock(mode=settings.clock_mode, fixed_now=settings.fixed_now)
