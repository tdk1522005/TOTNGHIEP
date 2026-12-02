"""
P5 - Tầng ingestion email: interface Inbox + MockInbox (deterministic).

NGUYÊN TẮC (thiết kế E0-E4): mọi arm chạy TRÊN CÙNG tập email. Email phải
là đối tượng có kiểu + id ổn định (để DEDUP và trace) chứ không phải
chuỗi text trôi nổi. MockInbox = source mặc định cho test offline và
E0-E4 (tái lập được, không mạng). GmailAdapter (gmail_adapter.py) là
production layer - cùng interface, khác nguồn.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

@dataclass(frozen=True)
class EmailMessage:
    """Một email đã nhận (inbound). Frozen -> không đổi sau khi vào inbox."""
    msg_id: str                 # unique (dedup); Gmail: id message, Mock: msg-XXX
    sender: str                 # địa chỉ email người gửi
    body: str
    subject: str = ""
    received_at: str = ""       # ISO 8601
    in_reply_to: Optional[str] = None
    attachments: List[str] = field(default_factory=list)
    thread_id: Optional[str] = None

    def text(self) -> str:
        """Văn bản đầy đủ để layer understanding đọc (subject + body)."""
        parts = [self.subject, self.body]
        return "\n".join(p for p in parts if p)


class Inbox:
    """Hợp đồng nguồn email: 3 hành động (đọc, đánh dấu đã xử lý, trace)."""

    def list_unread(self) -> List[EmailMessage]:
        raise NotImplementedError

    def mark_processed(self, msg_id: str, case_id: str) -> None:
        raise NotImplementedError

    def case_for(self, msg_id: str) -> Optional[str]:
        """Trace: msg_id -> case_id (dedup idempotent, truy vết 1-1)."""
        raise NotImplementedError


class MockInbox(Inbox):
    """Inbox giả cho E0-E4 + test: deterministic, không mạng.

    Trật tự = thứ tự enqueue (FIFO) -> mỗi arm xử lý CÙNG DÃY email,
    cùng thứ tự -> số so arm công bằng. State: processed map (msg -> case).
    """

    def __init__(self, messages: Optional[List[EmailMessage]] = None):
        self._msgs: Dict[str, EmailMessage] = {}
        self._order: List[str] = []
        self._processed: Dict[str, str] = {}
        for m in (messages or []):
            self.enqueue(m)

    def enqueue(self, msg: EmailMessage) -> None:
        if msg.msg_id in self._msgs:
            raise ValueError(f"duplicate msg_id: {msg.msg_id}")
        self._msgs[msg.msg_id] = msg
        self._order.append(msg.msg_id)

    def list_unread(self) -> List[EmailMessage]:
        return [self._msgs[m] for m in self._order if m not in self._processed]

    def mark_processed(self, msg_id: str, case_id: str) -> None:
        if msg_id not in self._msgs:
            raise KeyError(msg_id)
        self._processed[msg_id] = case_id

    def case_for(self, msg_id: str) -> Optional[str]:
        return self._processed.get(msg_id)

    # -- tiện ích test
    def all_messages(self) -> List[EmailMessage]:
        return [self._msgs[m] for m in self._order]

    def processed_count(self) -> int:
        return len(self._processed)
