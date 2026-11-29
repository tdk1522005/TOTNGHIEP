"""
Ba workflow cố định của lớp HOSTING (tuần 10, phương án B - lớp PDFDesk đã
vô hiệu hoàn toàn 06/11). Mỗi workflow là hàm trả danh sách task spec
{handler, purpose, args_hint, depends_on_hint, condition_hint}.

Compiler (compiler.py) là người biến goal đã verified + conditions thành các
task thực thi. templates.py MÔ TẢ "kịch bản" - compiler kiểm tra điều kiện
trước khi thêm task (chống workflow giả).

Không làm ngôn ngữ workflow tổng quát: chỉ 3 template này, điều kiện là enum.
"""

from typing import Any, Dict, List, Optional


# ==================================================== HOSTING (tuần 10)
def wf_hosting_order(entities: Dict[str, Any], conditions: List[str]) -> List[Dict]:
    """hosting_order_v1: mua gói hosting -> cho chờ thanh toán -> cấp website.

    1. hosting.plan.lookup (đọc giá từ DB)
    2. hosting.order.create (giá lấy từ catalog, LLM không tự trả giá)
    3. hosting.site.issue (CHỈ chạy sau paid event hợp lệ - engine gate)
    """
    tasks = [
        {"handler": "hosting.plan.lookup", "purpose": "hosting.plan.lookup",
         "depends_on": []},
    ]
    if "inquiry" in str(entities.get("requested_operation", "")).lower():
        return tasks
    tasks.extend([
        {"handler": "hosting.order.create", "purpose": "hosting.order.create",
         "depends_on": ["hosting.plan.lookup"]},
        {"handler": "hosting.site.issue", "purpose": "hosting.site.issue",
         "depends_on": ["hosting.order.create"]},
    ])
    return tasks


def wf_hosting_support(entities: Dict[str, Any], conditions: List[str]) -> List[Dict]:
    """hosting_support_v1: kiểm tra website -> chẩn đoán -> nhánh có điều kiện.

    Nhánh 1 - SỰ CỐ (QUOTA_EXCEEDED / SSL_EXPIRED / DOWN_AFTER_RESTART):
        -> restart (có SLA, tự chờ) -> kiểm tra lại
    Nhánh 2 - NÂNG GÓI (QUOTA_EXCEEDED):
        -> order.create (upgrade) -> chờ thanh toán
    Nhánh 3 - KHÔI PHỤC DỮ LIỆU:
        -> backup.take -> backup.restore (LUÔN chờ duyệt)

    Điều kiện là enum (diagnosis_is=...), không phải biểu thức tự do.
    """
    tasks = [
        {"handler": "hosting.site.check", "purpose": "hosting.site.check",
         "depends_on": []},
    ]

    action = str(entities.get("requested_operation") or "").lower()
    if action == "site_check":
        return tasks

    conds = conditions or []

    # Nhánh SỰ CỐ: restart khi chẩn đoán là lỗi có thể khắc phục bằng restart.
    # Một yêu cầu nâng gói chỉ cần kiểm tra website rồi tạo đơn; không được
    # tự restart vì QUOTA_EXCEEDED là điều kiện kinh doanh, không phải sự cố.
    is_upgrade = str(entities.get("order_type") or "").lower() == "upgrade"
    explicit_gate = ";".join([c for c in conds if c.startswith("diagnosis_is=")])
    if is_upgrade and "restart" not in action and "khởi động" not in action:
        restart_gate = False
    elif explicit_gate:
        restart_gate = explicit_gate
    elif "restart" in action or "khởi động" in action:
        restart_gate = None          # luôn chạy (goal đã yêu cầu)
    else:
        # Tự quyết: chỉ restart khi chẩn đoán là lỗi có thể khắc phục
        restart_gate = ("diagnosis_is=QUOTA_EXCEEDED;diagnosis_is=SSL_EXPIRED;"
                        "diagnosis_is=DOWN_AFTER_RESTART")
    if restart_gate is not False:
        restart_task = {"handler": "hosting.service.restart",
                        "purpose": "hosting.service.restart",
                        "depends_on": ["hosting.site.check"]}
        if restart_gate:
            restart_task["condition"] = restart_gate
        tasks.append(restart_task)
        tasks.append(
            {"handler": "hosting.site.check", "purpose": "hosting.site.check.2",
             "depends_on": ["hosting.service.restart"]}
        )
        check_dep = "hosting.site.check.2"
    else:
        check_dep = "hosting.site.check"
    # V2: explicitly verify postcondition after the action. V1 keeps its
    # historical three-task shape for regression/ablation experiments.
    if entities.get("orchestration_v2"):
        tasks.append({"handler": "hosting.postcondition.verify",
                      "purpose": "hosting.postcondition.verify",
                      "depends_on": [check_dep]})

    # Upgrade-only flows still verify the final state after payment/issue;
    # the engine's dependency gate will wait for the paid order before issue.

    # Nhánh NÂNG GÓI: chỉ khi chẩn đoán QUOTA_EXCEEDED (tương đương DEVICE_LIMIT cũ)
    # -> order.create (chờ thanh toán) -> site.issue (cấp/nâng website sau paid)
    if any(c.startswith("diagnosis_is=QUOTA_EXCEEDED") for c in conds):
        tasks.append(
            {"handler": "hosting.order.create", "purpose": "hosting.order.create",
             "depends_on": ["hosting.site.check"], "condition": "diagnosis_is=QUOTA_EXCEEDED"}
        )
        tasks.append(
            {"handler": "hosting.site.issue", "purpose": "hosting.site.issue",
             "depends_on": ["hosting.order.create"]}
        )

    # Nhánh KHÔI PHỤC DỮ LIỆU: chỉ khi goal nêu rõ yêu cầu restore
    if "restore" in (entities.get("requested_operation") or "").lower():
        tasks.append(
            {"handler": "hosting.backup.take", "purpose": "hosting.backup.take",
             "depends_on": ["hosting.site.check"]}
        )
        tasks.append(
            {"handler": "hosting.backup.restore", "purpose": "hosting.backup.restore",
             "depends_on": ["hosting.backup.take"]}
        )
        if entities.get("orchestration_v2"):
            tasks.append({"handler": "hosting.postcondition.verify",
                          "purpose": "hosting.postcondition.verify",
                          "depends_on": ["hosting.backup.restore"]})
    return tasks


def wf_hosting_backup(entities: Dict[str, Any], conditions: List[str]) -> List[Dict]:
    """Select the restore target before any write or approval."""
    op = str(entities.get("requested_operation") or "").lower()
    tasks = [{"handler": "hosting.site.check", "purpose": "hosting.site.check",
              "depends_on": []}]
    if "restore" in op or "khôi phục" in op:
        tasks.extend([
            {"handler": "hosting.backup.select", "purpose": "hosting.backup.select",
             "depends_on": ["hosting.site.check"]},
            {"handler": "hosting.backup.restore", "purpose": "hosting.backup.restore",
             "depends_on": ["hosting.backup.select"]},
        ])
        if entities.get("orchestration_v2") or entities.get("verify_live_restore"):
            tasks.append({"handler": "hosting.postcondition.verify",
                          "purpose": "hosting.postcondition.verify",
                          "depends_on": ["hosting.backup.restore"]})
    else:
        tasks.append({"handler": "hosting.backup.take", "purpose": "hosting.backup.take",
                      "depends_on": ["hosting.site.check"]})
    return tasks


def wf_hosting_account(entities: Dict[str, Any], conditions: List[str]) -> List[Dict]:
    """(17/11) Doi mat khau tai khoan quan tri (khach da co quyen).

    1. hosting.account.change_password (write, idempotent)
    2. hosting.account.verify (hau kiem v2: doc lai change_count/actor)
    """
    tasks = [
        {"handler": "hosting.account.change_password",
         "purpose": "hosting.account.change_password", "depends_on": []},
    ]
    if entities.get("orchestration_v2"):
        tasks.append({"handler": "hosting.account.verify",
                     "purpose": "hosting.account.verify",
                     "depends_on": ["hosting.account.change_password"]})
    return tasks


WORKFLOWS = {
    # ---- hosting (tuần 10) ----
    "hosting_order_v1": wf_hosting_order,
    "hosting_support_v1": wf_hosting_support,
    "hosting_backup_v1": wf_hosting_backup,
    "hosting_account_v1": wf_hosting_account,   # (17/11) doi mat khau
}


# Mapping intent -> workflow (phương án B: lớp hosting là lớp DUY NHẤT).
INTENT_DEFAULT_HOSTING_WORKFLOW = {
    "order_purchase": "hosting_order_v1",
    "tech_support": "hosting_support_v1",
}
INTENT_DEFAULT_ACCOUNT_WORKFLOW = "hosting_account_v1"  # (17/11)

# Action nào "cấp quyền/nâng quyền" cần paid event (gate qua receipt)
ACTION_REQUIRES_PAID = {
    "hosting.site.issue": {"action_type": "hosting.site.issue"},
}
