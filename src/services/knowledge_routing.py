"""Map ranked, approved SOP sections to operations already implemented in code."""

from ..models.v2 import IntentGroup


_SUPPORT = "sop_technical_support_v2::"
_ORDER = "sop_order_purchase_v2::"
_CHECK = _SUPPORT + "Bước 2 - Đọc trạng thái thật trong CSDL"
_DIAGNOSE = _SUPPORT + "Bước 3 - Chọn nhánh xử lý theo mã chẩn đoán"
_BACKUP = _SUPPORT + "Bước 4 - Sao lưu và khôi phục"
_APPROVAL = "rules_approval_thresholds_v1::Ngưỡng 4 - Khôi phục dữ liệu ghi đè"
_QUOTE = _ORDER + "Bước 2 - Đọc giá gói từ CSDL"
_PURCHASE = _ORDER + "Bước 1 - Xác định loại đơn"
_PAYMENT = _ORDER + "Bước 4 - Tạo đơn và chờ thanh toán"


def routing_candidates(goal):
    """Limit search to sections that can support the customer's verified request."""
    operation = goal.entities.get("requested_operation") or goal.requested_action
    if goal.intent is IntentGroup.ORDER_PURCHASE:
        if goal.requested_action == "inquiry":
            return "giá gói hosting", {_QUOTE: "inquiry"}
        return "xác định loại đơn và thanh toán", {
            _PURCHASE: goal.requested_action, _PAYMENT: goal.requested_action,
        }
    if goal.intent is not IntentGroup.TECH_SUPPORT:
        return None
    if operation == "restore":
        return "khôi phục dữ liệu bản sao và phê duyệt", {_BACKUP: operation, _APPROVAL: operation}
    if operation == "backup":
        return "sao lưu dữ liệu bản sao", {_BACKUP: operation}
    if operation == "restart":
        return "khởi động lại website", {_DIAGNOSE: operation}
    if operation == "site_check":
        return "kiểm tra trạng thái website", {_CHECK: operation}
    if operation == "change_password":
        return None  # The current KB has no account-management SOP.
    choices = {_DIAGNOSE: operation}
    if operation == "support" and not goal.conditions and not goal.entities.get("plan_id"):
        choices[_CHECK] = "site_check"
    return "kiểm tra trạng thái website và chẩn đoán sự cố", choices


def route_from_ranking(goal, candidates, ranked, *, apply):
    """Use the highest ranked compatible section when creating a new plan."""
    for hit in ranked:
        if hit.expanded or hit.chunk_id not in candidates:
            continue
        operation = candidates[hit.chunk_id]
        if apply and operation == "site_check":
            goal.requested_action = operation
            goal.entities["requested_operation"] = operation
        return {
            "selected_chunk": hit.chunk_id,
            "operation": operation,
            "used_for_planning": apply,
        }
    return None
