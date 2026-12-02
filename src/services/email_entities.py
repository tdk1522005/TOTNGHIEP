"""
P4 - Trích entity nghiệp vụ từ email (quy tắc + tra DB, KHÔNG bịa).

NGUYÊN TẮC: chỉ trích entity khi (1) khớp quy tắc RÕ RÀNG (regex domain,
tên gói) HOẶC (2) tra được trong CSDL (`site_domains`). KHÔNG suy diễn
KH-xxx từ HD-xxx, KHÔNG bịa instance (bài học qwen2.5 tuần 1). Không
khớp được -> entity vắng -> goal thiếu info -> engine CHỜ khách
(wait: customer_info), đúng SOP v2 bước 1.

Module thuần: không mạng, không LLM, tái lập được (test offline).
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional

# Tên gói như khách hay viết -> plan_id thật (catalog)
_PLAN_ALIAS = {
    "basic": "HOST-BASIC", "hosting basic": "HOST-BASIC",
    "pro": "HOST-PRO", "hosting pro": "HOST-PRO",
    "business": "HOST-BUSINESS", "hosting business": "HOST-BUSINESS",
    "vps": "HOST-VPS",
}
_DOMAIN_RE = re.compile(r"\b([a-z0-9][a-z0-9-]*\.(?:vn|com|net))\b", re.I)
# Match full hostnames, including aliases, without matching email addresses.
SITE_HOST_RE = re.compile(
    r"(?<![\w.@-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}"
    r"(?![\w-]|\.[a-z0-9-])", re.I
)
_BACKUP_ID_RE = re.compile(r"\b(?:bkp[-_][a-z0-9_-]+|safety_apr_[a-z0-9]+)\b", re.I)
_BACKUP_DATE_RE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})\b")
_BEFORE_RESTORE_RE = re.compile(
    r"\b(?:trước\s+(?:lần|đợt|lượt)\s+|hoàn tác\s+(?:(?:lần|đợt|lượt)\s+)?)"
    r"(?:khôi phục|phục hồi)(?:\s+dữ liệu)?\b",
    re.I,
)
_RECENT_RESTORE_RE = re.compile(r"^\s+(?:đó|vừa\s+(?:rồi|qua)|gần\s+nhất|mới\s+nhất|trước\s+đó)\b", re.I)
_QUOTED_REPLY_RE = re.compile(
    r"^[ \t]*(?:>|On[ \t]+[\s\S]{0,350}?\bwrote:|Vào[ \t]+[\s\S]{0,350}?\bđã viết:)", re.I | re.M
)


def unquoted_body(text: str) -> str:
    return _QUOTED_REPLY_RE.split(text, maxsplit=1)[0]


def mentioned_plan_ids(text: str) -> List[str]:
    text = SITE_HOST_RE.sub(" ", text)
    return list(dict.fromkeys(
        plan_id for alias, plan_id in _PLAN_ALIAS.items()
        if re.search(rf"\b{re.escape(alias)}\b", text, re.I)
    ))


def restore_selection(text: str) -> Dict[str, Any]:
    """Read backup IDs, dates, and unambiguous references to the last restore."""
    text = unquoted_body(text)
    ids = sorted(set(_BACKUP_ID_RE.findall(text.lower())))
    dates = sorted(set(_BACKUP_DATE_RE.findall(text)))
    if len(ids) > 1 or len(dates) > 1:
        return {"backup_selection_ambiguous": True}
    selection: Dict[str, Any] = {"restore_domains": sorted(set(_DOMAIN_RE.findall(text.lower())))}
    history_ref = _BEFORE_RESTORE_RE.search(text)
    if history_ref:
        if _RECENT_RESTORE_RE.match(text[history_ref.end():]):
            selection["backup_before_last_restore"] = True
        elif not ids:
            return {**selection, "backup_selection_ambiguous": True}
    if ids:
        selection["backup_id"] = ids[0]
    if dates:
        value = dates[0]
        try:
            day = (datetime.strptime(value, "%d/%m/%Y").date()
                   if "/" in value else date.fromisoformat(value))
        except ValueError:
            return {"backup_selection_ambiguous": True}
        local = timezone(timedelta(hours=7))
        date_key = "backup_before" if re.search(r"trước\s+(?:ngày\s+)?" + re.escape(value), text, re.I) else "backup_date"
        selection[date_key] = datetime.combine(day, time.min, local).isoformat()
    elif (not ids and not selection.get("backup_before_last_restore")
          and re.search(r"hôm qua|hôm kia|hôm nay", text, re.I)):
        return {"backup_selection_ambiguous": True}
    selection["backup_latest"] = bool(re.search(r"gần nhất|mới nhất|latest", text, re.I))
    return selection


def resolve_owned_instance(store, domain: str, customer_id: str) -> Optional[str]:
    row = store.connect().execute(
        "SELECT i.instance_id FROM site_domains d"
        " JOIN site_instances i ON i.instance_id = d.instance_id"
        " WHERE d.domain = ? AND i.customer_id = ?",
        (domain, customer_id),
    ).fetchone()
    return row[0] if row else None


def suggest_owned_domain(store, domain: str, customer_id: str) -> Optional[str]:
    """Suggest a unique owned domain if only hyphens differ and input is unregistered."""
    conn = store.connect()
    if conn.execute("SELECT 1 FROM site_domains WHERE domain=?", (domain,)).fetchone():
        return None
    matches = conn.execute(
        "SELECT d.domain FROM site_domains d JOIN site_instances i USING(instance_id)"
        " WHERE i.customer_id=? AND replace(d.domain, '-', '')=?",
        (customer_id, domain.replace("-", "")),
    ).fetchall()
    return matches[0][0] if len(matches) == 1 else None


def extract_entities(text: str, store, customer_id: Optional[str] = None, *, subject: str = ""
                     ) -> Dict[str, Dict[str, Any]]:
    """Trả dict {intent_key: entities} để gắn vào goals.

    - `tech_support`: instance_id (từ domain trong email, tra `site_domains`),
      customer_id (nếu có).
    - `order_purchase`: plan_id (từ alias gói).
    Nếu đã nêu tên miền mà không có tên miền nào thuộc tài khoản, giữ
    `unmatched_domains` để engine hỏi lại và tránh tự chọn website khác.
    """
    entities: Dict[str, Dict[str, Any]] = {}
    low = text.lower()

    # --- domain -> instance (tra DB, xác thực quyền sở hữu) ---
    if customer_id:
        support = entities.setdefault("tech_support", {"customer_id": customer_id})
        hosts = SITE_HOST_RE.findall(low) or SITE_HOST_RE.findall(subject.lower())
        domains = list(dict.fromkeys(hosts))
        if len(domains) > 1:
            support["ambiguous_domains"] = domains
        elif domains:
            instance_id = resolve_owned_instance(store, domains[0], customer_id)
            if instance_id:
                support["instance_id"] = instance_id
            else:
                support["unmatched_domains"] = domains
                suggested = suggest_owned_domain(store, domains[0], customer_id)
                if suggested:
                    support["suggested_domain"] = suggested

    # --- plan alias -> plan_id ---
    plan_ids = mentioned_plan_ids(low)
    if plan_ids:
        entities.setdefault("order_purchase", {})["plan_id"] = plan_ids[0]
        if entities.get("tech_support", {}).get("instance_id"):
            entities["tech_support"]["plan_id"] = plan_ids[0]

    return entities


def attach_to_goals(goals, entities: Dict[str, Dict[str, Any]]) -> None:
    """Gắn entity đúng goal (theo intent), giữ `source_texts` do P3 tạo."""
    for g in goals:
        key = g.intent.value
        if key in entities:
            g.entities.update(entities[key])
