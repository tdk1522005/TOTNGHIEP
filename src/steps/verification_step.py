"""
Step 4: Verification
Kiểm tra tính hợp lệ của yêu cầu trước khi xử lý
"""

import json
import os
import re
import unicodedata
from datetime import datetime
from typing import Dict, List, Optional

from ..models.request import (
    Request, Intent, Entity, Evidence,
    VerificationIssue, VerificationResult, IntentType
)
from ..services.mock_db_service import MockDBService
from ..services.llm_service import LLMService


class VerificationStep:
    """
    Step 4: Verification

    - Kiểm tra format của entities (regex rules)
    - Kiểm tra entity có tồn tại trong DB không
    - Kiểm tra đủ required fields của SOP chưa
    - Kiểm tra business constraints
    - Quyết định: verified / cần hỏi lại / reject
    """

    def __init__(
        self,
        db_service: Optional[MockDBService] = None,
        llm_service: Optional[LLMService] = None
    ):
        self.name = "VerificationStep"
        self.db = db_service or MockDBService()
        self.llm = llm_service or LLMService()
        self.rules = self._load_rules()
        self.sops = self._load_sops()

    # ------------------------------------------------------------------
    # Load data
    # ------------------------------------------------------------------
    def _load_rules(self) -> Dict:
        path = os.path.join("data", "rules", "business_rules.json")
        if not os.path.exists(path):
            return {}
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _load_sops(self) -> Dict:
        sops = {}
        sops_dir = os.path.join("data", "sops")
        if not os.path.exists(sops_dir):
            return sops
        for filename in os.listdir(sops_dir):
            if filename.endswith(".json"):
                with open(os.path.join(sops_dir, filename), "r", encoding="utf-8") as f:
                    sop = json.load(f)
                    sops[sop.get("workflow", "")] = sop
        return sops

    # ------------------------------------------------------------------
    # Main process
    # ------------------------------------------------------------------
    def process(
        self,
        request: Request,
        intent: Intent,
        entities: List[Entity],
        evidence: Optional[List[Evidence]] = None
    ) -> VerificationResult:
        """
        Kiểm tra yêu cầu

        Args:
            request: Request gốc
            intent: Intent đã phân loại
            entities: Entities đã trích xuất
            evidence: Evidence từ Step 3 (optional)

        Returns:
            VerificationResult
        """
        issues: List[VerificationIssue] = []

        # Gom entities thành dict cho dễ tra cứu
        entity_map = {e.name: e.value for e in entities}

        # Chuẩn hóa tên field: gộp các biến thể (new_account_number ↔ account_number)
        entity_map = self._normalize_field_names(entity_map)

        # 1. Kiểm tra format
        issues.extend(self._check_format(entity_map))

        # 2. Kiểm tra entity có thực sự nằm trong text gốc (chống hallucination)
        issues.extend(self._check_grounding(request.raw_text, entity_map))

        # 3. Kiểm tra tồn tại trong DB
        issues.extend(self._check_existence(entity_map))

        # 4. Kiểm tra đủ required fields
        issues.extend(self._check_completeness(intent.type, entity_map))

        # 5. Kiểm tra business constraints
        issues.extend(self._check_constraints(intent.type, entity_map))

        # 5. Tính kết quả
        errors = [i for i in issues if i.severity == "error"]
        warnings = [i for i in issues if i.severity == "warning"]

        is_verified = len(errors) == 0
        confidence = max(0.0, 1.0 - len(errors) * 0.25 - len(warnings) * 0.1)

        return VerificationResult(
            is_verified=is_verified,
            issues=issues,
            confidence=round(confidence, 3)
        )

    # ------------------------------------------------------------------
    # Field name normalization
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_field_names(entity_map: Dict[str, str]) -> Dict[str, str]:
        """
        Gộp các biến thể tên field về một tên chuẩn.

        SOP dùng tên "new_account_number" còn LLM có thể trả "account_number"
        hoặc ngược lại. Gộp lại để check không báo thiếu oan.
        """
        # canonical name -> các tên được coi là tương đương
        groups = [
            ("bank_name", {"bank_name", "new_bank_name"}),
            ("account_number", {"account_number", "new_account_number"}),
            ("account_holder", {"account_holder", "new_account_holder"}),
            ("contract_id", {"contract_id", "contract_number"}),
            ("customer_id", {"customer_id", "customer_code"}),
        ]

        normalized = dict(entity_map)

        for canonical, variants in groups:
            for variant in variants:
                if variant in normalized and variant != canonical:
                    # Ưu tiên giá trị đã có sẵn ở tên canonical
                    if canonical not in normalized:
                        normalized[canonical] = normalized[variant]
                    normalized.pop(variant, None)

        return normalized

    # ------------------------------------------------------------------
    # 1. Format validation
    # ------------------------------------------------------------------
    def _check_format(self, entity_map: Dict[str, str]) -> List[VerificationIssue]:
        """Kiểm tra format của từng entity theo validation_rules"""
        issues = []
        validation_rules = self.rules.get("validation_rules", {})

        for field, rule in validation_rules.items():
            value = entity_map.get(field)
            if not value:
                continue  # Thiếu → xử lý ở _check_completeness

            if "pattern" in rule:
                if not re.match(rule["pattern"], value):
                    issues.append(VerificationIssue(
                        field=field,
                        issue_type="invalid_format",
                        message=rule.get("error_message", f"Format {field} không hợp lệ"),
                        severity="error"
                    ))

            if "allowed_values" in rule:
                # So khớp không phân biệt hoa thường và bỏ dấu
                allowed = rule["allowed_values"]
                value_cmp = self._strip_accents(value.lower())
                allowed_cmp = {self._strip_accents(a.lower()) for a in allowed}
                if value_cmp not in allowed_cmp:
                    issues.append(VerificationIssue(
                        field=field,
                        issue_type="unsupported_value",
                        message=(
                            f"{rule.get('error_message', f'Giá trị {field} không được hỗ trợ')}. "
                            f"Giá trị nhận được: '{value}'"
                        ),
                        severity="error"
                    ))

            if "min_length" in rule and len(value) < rule["min_length"]:
                issues.append(VerificationIssue(
                    field=field,
                    issue_type="too_short",
                    message=rule.get("error_message", f"{field} quá ngắn"),
                    severity="error"
                ))

            if "max_length" in rule and len(value) > rule["max_length"]:
                issues.append(VerificationIssue(
                    field=field,
                    issue_type="too_long",
                    message=rule.get("error_message", f"{field} quá dài"),
                    severity="error"
                ))

        return issues

    # ------------------------------------------------------------------
    # 2. Grounding check (chống hallucination)
    # ------------------------------------------------------------------
    def _check_grounding(self, raw_text: str, entity_map: Dict[str, str]) -> List[VerificationIssue]:
        """
        Kiểm tra giá trị entity có thực sự xuất hiện trong text gốc hay không.

        LLM đôi khi "tự sửa" giá trị không có trong yêu cầu (ví dụ đổi
        "Ngân hàng XYZ" thành "Vietcombank", hoặc suy ra KH-001 từ HD-001).
        Kiểm tra này đảm bảo mọi entity đều có căn cứ trong text gốc.

        Mức độ nghiêm trọng phụ thuộc vào loại field:
        - Mã định danh (KH-xxx, HD-xxx, số tài khoản): error - không thể
          tự suy diễn, phải do khách hàng cung cấp
        - Field mềm (tên ngân hàng, tên chủ TK): warning - có thể do
          ngữ cảnh gợi ý, nhưng cần xác nhận lại
        """
        issues = []
        text_lower = raw_text.lower()

        # Field tự do (mô tả) được phép diễn đạt lại, không cần xuất hiện nguyên văn
        free_text_fields = {"issue_description", "service_type", "reasoning"}

        for field, value in entity_map.items():
            if not value:
                continue

            # Bỏ qua các field không so sánh trực tiếp với text
            if field in ("billing_period", "renewal_period"):
                continue

            if field in free_text_fields:
                continue

            value_lower = str(value).lower().strip()

            # Tìm giá trị trong text (bỏ qua dấu cách thừa, không phân biệt hoa thường)
            normalized_text = re.sub(r'\s+', ' ', text_lower)
            normalized_value = re.sub(r'\s+', ' ', value_lower)

            if normalized_value in normalized_text:
                continue

            # Thử bỏ dấu tiếng Việt để so khớp
            if self._strip_accents(normalized_value) in self._strip_accents(normalized_text):
                continue

            issues.append(VerificationIssue(
                field=field,
                issue_type="not_in_source",
                message=(
                    f"Giá trị '{value}' của {field} không xuất hiện trong yêu cầu gốc. "
                    f"Có thể AI đã tự suy diễn - cần xác nhận lại với khách hàng"
                ),
                severity="error"
            ))

        return issues

    @staticmethod
    def _strip_accents(text: str) -> str:
        """Bỏ dấu tiếng Việt để so sánh"""
        from unicodedata import normalize
        nfd = normalize('NFD', text)
        return ''.join(c for c in nfd if not unicodedata.combining(c))

    # ------------------------------------------------------------------
    # 3. Existence check
    # ------------------------------------------------------------------
    def _check_existence(self, entity_map: Dict[str, str]) -> List[VerificationIssue]:
        """Kiểm tra customer_id / contract_id có tồn tại trong DB không"""
        issues = []

        customer_id = entity_map.get("customer_id")
        if customer_id and re.match(r'^KH-[0-9]{3}$', customer_id):
            if not self.db.customer_exists(customer_id):
                issues.append(VerificationIssue(
                    field="customer_id",
                    issue_type="not_found",
                    message=f"Không tìm thấy khách hàng {customer_id} trong hệ thống",
                    severity="error"
                ))

        contract_id = entity_map.get("contract_id")
        if contract_id and re.match(r'^HD-[0-9]{3}$', contract_id):
            if not self.db.contract_exists(contract_id):
                issues.append(VerificationIssue(
                    field="contract_id",
                    issue_type="not_found",
                    message=f"Không tìm thấy hợp đồng {contract_id} trong hệ thống",
                    severity="error"
                ))
            elif customer_id and self.db.customer_exists(customer_id):
                contract = self.db.get_contract(contract_id)
                if contract["customer_id"] != customer_id:
                    issues.append(VerificationIssue(
                        field="contract_id",
                        issue_type="mismatch",
                        message=(
                            f"Hợp đồng {contract_id} không thuộc về khách hàng {customer_id}. "
                            f"Thuộc về {contract['customer_id']}"
                        ),
                        severity="error"
                    ))

        return issues

    # ------------------------------------------------------------------
    # 3. Completeness check
    # ------------------------------------------------------------------
    def _check_completeness(self, intent_type: IntentType, entity_map: Dict[str, str]) -> List[VerificationIssue]:
        """Kiểm tra đã đủ required fields của SOP chưa"""
        issues = []
        workflow = intent_type.value if isinstance(intent_type, IntentType) else str(intent_type)
        sop = self.sops.get(workflow, {})
        required = sop.get("required_fields", [])

        # Map tên field trong SOP -> tên entity trong hệ thống
        field_alias = {
            "new_bank_name": "bank_name",
            "new_account_number": "account_number",
            "new_account_holder": "account_holder",
        }

        for field in required:
            # LLM có thể dùng tên gốc ("new_account_number") hoặc tên rút gọn
            # ("account_number") trong khi SOP quy định tên gốc
            lookup = field_alias.get(field, field)
            if entity_map.get(field) or entity_map.get(lookup):
                continue
            issues.append(VerificationIssue(
                field=field,
                issue_type="missing_field",
                message=f"Thiếu thông tin bắt buộc: {field}",
                severity="warning"
            ))

        return issues

    # ------------------------------------------------------------------
    # 4. Business constraints
    # ------------------------------------------------------------------
    def _check_constraints(self, intent_type: IntentType, entity_map: Dict[str, str]) -> List[VerificationIssue]:
        """Kiểm tra các ràng buộc nghiệp vụ"""
        issues = []
        constraints = self.rules.get("business_constraints", {})
        workflow = intent_type.value if isinstance(intent_type, IntentType) else str(intent_type)

        # change_payment: phải còn >= 30 ngày trước khi hết hạn
        if workflow == "change_payment":
            contract_id = entity_map.get("contract_id")
            rule = constraints.get("change_payment", {})
            if contract_id and self.db.contract_exists(contract_id):
                contract = self.db.get_contract(contract_id)
                end_date = datetime.strptime(contract["end_date"], "%Y-%m-%d")
                days_left = (end_date - datetime.now()).days
                min_days = rule.get("min_days_before_renewal", 30)
                if days_left < min_days:
                    issues.append(VerificationIssue(
                        field="contract_id",
                        issue_type="constraint_violation",
                        message=(
                            f"Hợp đồng {contract_id} chỉ còn {days_left} ngày "
                            f"(cần >= {min_days} ngày). {rule.get('reason', '')}"
                        ),
                        severity="warning"
                    ))

        # invoice: chỉ xuất cho 90 ngày gần nhất
        if workflow == "request_invoice":
            customer_id = entity_map.get("customer_id")
            period = entity_map.get("billing_period")
            rule = constraints.get("invoice", {})
            if customer_id and period and self.db.customer_exists(customer_id):
                invoices = self.db.get_invoice_by_period(customer_id, period)
                if not invoices:
                    issues.append(VerificationIssue(
                        field="billing_period",
                        issue_type="constraint_violation",
                        message=(
                            f"Không tìm thấy hóa đơn cho kỳ {period} của khách hàng {customer_id}. "
                            f"{rule.get('reason', '')}"
                        ),
                        severity="warning"
                    ))

        # renew: thời hạn gia hạn trong khoảng cho phép
        if workflow == "renew_contract":
            period = entity_map.get("renewal_period")
            rule = constraints.get("renewal", {})
            if period:
                try:
                    months = int(str(period).strip().replace("tháng", "").strip())
                except ValueError:
                    issues.append(VerificationIssue(
                        field="renewal_period",
                        issue_type="invalid_format",
                        message="Không đọc được số tháng gia hạn",
                        severity="error"
                    ))
                else:
                    min_m = rule.get("min_period_months", 1)
                    max_m = rule.get("max_period_months", 36)
                    if months < min_m or months > max_m:
                        issues.append(VerificationIssue(
                            field="renewal_period",
                            issue_type="constraint_violation",
                            message=(
                                f"Thời hạn gia hạn {months} tháng nằm ngoài khoảng "
                                f"{min_m}-{max_m} tháng. {rule.get('reason', '')}"
                            ),
                            severity="error"
                        ))

        return issues


# ============================================================================
# TEST
# ============================================================================

if __name__ == "__main__":
    print("=== Test Verification Step ===")

    from .input_step import InputStep
    from .understanding_step import UnderstandingStep
    from .retrieval_step import RetrievalStep

    step_input = InputStep()
    step_understanding = UnderstandingStep()
    step_retrieval = RetrievalStep()
    step_verification = VerificationStep()

    test_cases = [
        ("Test 1 - Đầy đủ, hợp lệ",
         "Tôi muốn thay đổi thông tin thanh toán cho hợp đồng HD-001. "
         "Mã khách hàng KH-001. Ngân hàng Vietcombank, số tài khoản 1234567890, "
         "tên NGUYEN VAN MINH."),

        ("Test 2 - Thiếu thông tin",
         "Tôi muốn đổi tài khoản thanh toán. Hợp đồng HD-001."),

        ("Test 3 - KH không tồn tại",
         "Tôi muốn đổi thanh toán. KH-999, hợp đồng HD-001, "
         "Vietcombank, 1234567890, NGUYEN VAN MINH."),

        ("Test 4 - HD không thuộc KH",
         "Tôi muốn đổi thanh toán. KH-002, hợp đồng HD-001, "
         "Vietcombank, 1234567890, TRAN THI LAN."),

        ("Test 5 - Ngân hàng không hỗ trợ",
         "Tôi muốn đổi thanh toán. KH-001, hợp đồng HD-001, "
         "Ngân hàng XYZ, 1234567890, NGUYEN VAN MINH."),

        ("Test 6 - LLM tự suy diễn (hallucination)",
         "Tôi muốn đổi thanh toán. KH-001, hợp đồng HD-001, "
         "1234567890, NGUYEN VAN MINH."),
    ]

    for name, text in test_cases:
        print(f"\n{'='*60}")
        print(name)
        print('='*60)

        request = step_input.process(text, source="test")
        understanding = step_understanding.process(request)
        evidence = step_retrieval.process(
            request, intent_type=understanding["intent"].type.value
        )
        result = step_verification.process(
            request,
            understanding["intent"],
            understanding["entities"],
            evidence
        )

        print(f"Intent: {understanding['intent'].type.value}")
        print(f"Verified: {result.is_verified}  |  Confidence: {result.confidence}")
        if result.issues:
            for issue in result.issues:
                print(f"  [{issue.severity.upper()}] {issue.field}: {issue.message}")
        else:
            print("  (Không có vấn đề)")
