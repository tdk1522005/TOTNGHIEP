from src.steps.orchestration_step import OrchestrationStep

TEST_CASES = [
    (
        "1. Hỗ trợ kỹ thuật đủ thông tin — dự kiến tự duyệt",
        "Dịch vụ hosting của tôi gặp lỗi trang trắng và không truy cập được. "
        "Mã khách hàng KH-001. Mô tả vấn đề: website hiển thị trang trắng.",
        "approved",
    ),
    (
        "2. Hỗ trợ kỹ thuật thiếu thông tin — dự kiến hỏi bổ sung",
        "Website của tôi không truy cập được sau khi cập nhật. "
        "Mã khách hàng KH-001. Lỗi hiển thị trang trắng.",
        "pending_approval",
    ),
    (
        "3. Đổi thanh toán đủ thông tin — dự kiến chờ xử lý",
        "Tôi muốn thay đổi thông tin thanh toán cho hợp đồng HD-001. "
        "Mã khách hàng KH-001. Ngân hàng Vietcombank, "
        "số tài khoản 1234567890, tên chủ tài khoản NGUYEN VAN MINH.",
        "pending_approval",
    ),
    (
        "4. Đổi thanh toán thiếu thông tin — dự kiến hỏi bổ sung",
        "Tôi muốn đổi tài khoản thanh toán cho hợp đồng HD-001, "
        "mã khách hàng KH-001.",
        "pending_approval",
    ),
    (
        "5. Mã khách hàng không tồn tại — dự kiến từ chối",
        "Dịch vụ hosting của tôi bị lỗi trang trắng. "
        "Mã khách hàng KH-999. Mô tả vấn đề: website không truy cập được.",
        "rejected",
    ),
    (
        "6. Xuất hóa đơn tháng có trong dữ liệu — dự kiến tự duyệt",
        "Tôi cần xuất hóa đơn GTGT cho kỳ 09/2024. "
        "Mã khách hàng KH-001, hợp đồng HD-001.",
        "approved",
    ),
    (
        "7. Gia hạn hợp đồng — dự kiến chờ quản lý duyệt",
        "Tôi muốn gia hạn hợp đồng HD-001 của khách hàng KH-001 thêm "
        "12 tháng. Thời hạn gia hạn là 12 tháng.",
        "pending_approval",
    ),
    (
        "8. Không liên quan đến 4 quy trình — dự kiến không xử lý được",
        "Hôm nay thời tiết đẹp quá.",
        "failed",
    ),
]

def main():
    step = OrchestrationStep()

    for name, text, expected in TEST_CASES:
        print("\n" + "=" * 75)
        print(name)
        print("-" * 75)
        print("Yêu cầu:", text)

        try:
            result = step.process(text, source="test")
            print("Intent:", result.intent.type.value)
            print("Độ tin cậy:", result.intent.confidence)
            print("Entities:", [(entity.name, entity.value) for entity in result.entities])
            actual = result.state.value
            print("Dự kiến :", expected)
            print("Thực tế :", actual)
            print("Kết quả :", "ĐÚNG" if actual == expected else "KHÁC DỰ KIẾN")
            print("Phản hồi:", result.final_decision)

            if result.verification and result.verification.issues:
                print("Các vấn đề xác minh:")
                for issue in result.verification.issues:
                    print(
                        f"  - [{issue.severity}] {issue.issue_type}, "
                        f"{issue.field}: {issue.message}"
                    )

        except Exception as error:
            print("LỖI khi chạy trường hợp này:", repr(error))

if __name__ == "__main__":
    main()
