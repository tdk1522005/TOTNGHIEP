"""
Lớp nghiệp vụ - PHƯƠNG ÁN B (06/11): chỉ còn lớp HOSTING.

Lớp PDFDesk (licenses / devices / catalog PDFDesk / orders chung) đã bị vô
hiệu hoàn toàn: không còn code nào đăng ký action cho nó, không còn template
nào dùng nó. Toàn bộ quy tắc nghiệp vụ nằm trong `hosting_policy.py`.
"""

from .hosting import HostingService
from .hosting_policy import (
    CURRENCY,
    HOSTING_PLANS,
    POLICY_VERSION,
    SiteDiagnosis,
    InstanceStatus,
)
from .policy import ConditionType

__all__ = [
    "HostingService",
    "HOSTING_PLANS",
    "SiteDiagnosis",
    "InstanceStatus",
    "ConditionType",
    "CURRENCY",
    "POLICY_VERSION",
]
