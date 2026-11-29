"""
Chính sách domain hosting (tuần 10, H1-H4).

Tách riêng thành 1 file vì đây là nơi chứa TOÀN BỘ quy tắc nghiệp vụ mà
thầy hướng dẫn yêu cầu "giới hạn thao tác": mỗi giới hạn = 1 hằng số có tên.
Khi bảo vệ đồ án, đọc file này là đủ - không cần đọc code.

4 gói dịch vụ và 5 ngưỡng phải người duyệt đã chốt 03/03.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional

POLICY_VERSION = "anphu-hosting-policy-v1"
CURRENCY = "VND"

# ------------------------------------------------------------------ gói dịch vụ
@dataclass(frozen=True)
class HostingPlan:
    plan_id: str
    name: str
    price_vnd: int
    duration_days: int
    storage_mb: int
    site_limit: int
    supports_vps: bool = False
    requires_approval: bool = False


HOSTING_PLANS = {
    "HOST-BASIC": HostingPlan(
        "HOST-BASIC", "Hosting Basic", 150_000, 365, 10 * 1024, 1),
    "HOST-PRO": HostingPlan(
        "HOST-PRO", "Hosting Pro", 450_000, 365, 50 * 1024, 5),
    "HOST-BUSINESS": HostingPlan(
        "HOST-BUSINESS", "Hosting Business", 1_200_000, 365, 200 * 1024, 20),
    "HOST-VPS": HostingPlan(
        "HOST-VPS", "Hosting VPS", 3_500_000, 365, 500 * 1024, 50,
        supports_vps=True, requires_approval=True),
}

# ------------------------------------------------- ngưỡng phải người duyệt
# Mỗi ngưỡng = 1 hằng số. 5 ngưỡng đã chốt 03/03:
APPROVAL_MIN_MONTHS_VPS = 12         # (1) VPS hoặc hợp đồng >= 12 tháng
APPROVAL_UPGRADE_DIFF_VND = 2_000_000  # (2) nâng gói chênh > 2tr/tháng
APPROVAL_RENEW_MONTHS = 24           # (3) gia hạn >= 24 tháng
APPROVAL_RESTORE_ALWAYS = True        # (4) backup.restore ghi đè - LUÔN duyệt
APPROVAL_PAYMENT_CHANGE_DAYS = 30     # (5) đổi phương thức thanh toán: >=30 ngày

# ------------------------------------------------------------- giới hạn thao tác
import os as _os
RESTART_COOLDOWN_HOURS = 24          # restart tối đa 1 lần / 24h
BACKUP_COOLDOWN_HOURS = 24          # backup tự động 1 lần / ngày
BACKUP_RETENTION_COUNT = 7          # giữ 7 bản sao lưu gần nhất
# (19/11) SLA restart: mặc định 5 phút mô phỏng; override bằng env
# DATN_RESTART_SLA_MINUTES (demo local: đặt nhỏ, vd 1 -> thấy kết quả nhanh).
# Test không set env -> vẫn = 5 (hành vi test không đổi).
RESTART_SLA_MINUTES = int(_os.environ.get("DATN_RESTART_SLA_MINUTES", "5"))
ORDER_EXPIRY_HOURS = 24             # đơn chờ thanh toán tự hết hạn sau 24h

# ------------------------------------------------------- mã chẩn đoán (có kiểu)
class SiteDiagnosis(str, Enum):
    """Mã trạng thái chẩn đoán từ trạng thái thực trong DB (không suy đoán)."""

    UNKNOWN_CONTRACT = "UNKNOWN_CONTRACT"
    EXPIRED = "EXPIRED"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"   # tương đương DEVICE_LIMIT cũ
    ALREADY_ACTIVE = "ALREADY_ACTIVE"
    ELIGIBLE = "ELIGIBLE"
    SSL_EXPIRED = "SSL_EXPIRED"
    DOWN_AFTER_RESTART = "DOWN_AFTER_RESTART"
    IN_RESTART_WINDOW = "IN_RESTART_WINDOW"


class InstanceStatus(str, Enum):
    ACTIVE = "active"
    RESTARTING = "restarting"
    DOWN = "down"
    NONE = "none"


# ---------------------------------------------------------- hàm quyết định thuần
def plan_of(plan_id: str) -> Optional[HostingPlan]:
    return HOSTING_PLANS.get(plan_id)


def months_between(start, end) -> int:
    """Số tháng giữa 2 mốc (làm tròn xuống). Dùng cho ngưỡng 12/24 tháng."""
    if end is None or start is None:
        return 0
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return max(0, months)


def needs_approval_for_plan(plan_id: str, term_months: int) -> bool:
    """Ngưỡng (1): gói VPS hoặc hợp đồng >= 12 tháng."""
    plan = plan_of(plan_id)
    if plan is not None and plan.requires_approval:
        return True
    return term_months >= APPROVAL_MIN_MONTHS_VPS


def needs_approval_for_upgrade(diff_vnd: int) -> bool:
    """Ngưỡng (2): nâng gói chênh lệch > 2.000.000đ/tháng."""
    return int(diff_vnd) > APPROVAL_UPGRADE_DIFF_VND


def needs_approval_for_renew(term_months: int) -> bool:
    """Ngưỡng (3): gia hạn >= 24 tháng."""
    return int(term_months) >= APPROVAL_RENEW_MONTHS


def needs_approval_for_payment_change(days_before_expiry: int) -> bool:
    """Ngưỡng (5): đổi phương thức thanh toán chỉ khi còn >= 30 ngày."""
    return int(days_before_expiry) >= APPROVAL_PAYMENT_CHANGE_DAYS


def restart_allowed(last_restart_at, now) -> bool:
    """Giới hạn: restart tối đa 1 lần / 24h."""
    if last_restart_at is None:
        return True
    from datetime import timedelta
    return now - last_restart_at >= timedelta(hours=RESTART_COOLDOWN_HOURS)


def backup_allowed(last_backup_at, now) -> bool:
    """Giới hạn: backup tự động 1 lần / ngày."""
    if last_backup_at is None:
        return True
    from datetime import timedelta
    return now - last_backup_at >= timedelta(hours=BACKUP_COOLDOWN_HOURS)