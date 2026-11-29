"""
Policy điều kiện (đã rà gọn 06/11 - phương án B).

Lớp PDFDesk đã vô hiệu hoàn toàn. File này GIỮ LẠI đúng phần dùng chung:
- `ConditionType`: enum các loại điều kiện được phép (compiler chỉ chấp nhận
  điều kiện thuộc enum - KHÔNG eval, KHÔNG mã Python do LLM sinh).
- Các hàm `condition_*`: hàm thuần, test được, không đụng DB.

Toàn bộ nghiệp vụ (giá gói, 5 ngưỡng duyệt, mã chẩn đoán) đã chuyển sang
`hosting_policy.py` - đó là nơi duy nhất chứa quy tắc nghiệp vụ.
"""

from enum import Enum
from typing import Optional


class ConditionType(str, Enum):
    """Điều kiện có hỗ trợ - enum, không phải biểu thức tự do."""
    DIAGNOSIS_IS = "diagnosis_is"
    QUOTED_PRICE_LTE = "quoted_price_lte"
    GOAL_SUCCEEDED = "goal_succeeded"


# --------------------------------------------------------------- điều kiện
def condition_diagnosis_is(diagnosis: str, expected: str) -> bool:
    return str(diagnosis).upper() == str(expected).upper()


def condition_quoted_price_lte(quoted_vnd: Optional[int], budget_vnd: Optional[int]) -> bool:
    if quoted_vnd is None or budget_vnd is None:
        return False
    return int(quoted_vnd) <= int(budget_vnd)


def condition_goal_succeeded(goal_id: str, succeeded_goal_ids) -> bool:
    return goal_id in set(succeeded_goal_ids or [])
