"""Turn quota responses into retry guidance without exposing provider payloads."""

import math
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Mapping


def quota_guidance(payload: object, headers: Mapping[str, str] | None = None) -> tuple[str, int | None]:
    data = payload if isinstance(payload, dict) else {}
    error = data.get("error", data)
    error = error if isinstance(error, dict) else {}
    details = error.get("details")
    details = details if isinstance(details, list) else []
    delay = None
    if headers:
        raw = headers.get("retry-after") or headers.get("Retry-After") or ""
        if re.fullmatch(r"[0-9]{1,8}", raw):
            delay = int(raw)
        elif raw:
            try:
                retry_at = parsedate_to_datetime(raw)
                if retry_at.tzinfo:
                    delay = max(0, math.ceil((retry_at - datetime.now(timezone.utc)).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                pass
    daily = str(error.get("code", "")).casefold() == "quota_exceeded"
    daily = daily or bool(re.search(r"per.?day|daily quota", str(error.get("message", "")), re.IGNORECASE))
    for detail in details:
        if not isinstance(detail, dict):
            continue
        if str(detail.get("@type", "")).endswith("RetryInfo"):
            retry = str(detail.get("retryDelay", ""))
            if re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,9})?s", retry):
                delay = max(delay or 0, math.ceil(float(retry[:-1])))
        violations = detail.get("violations")
        for violation in violations if isinstance(violations, list) else []:
            if isinstance(violation, dict) and re.search(
                r"per.?day", f"{violation.get('quotaId', '')} {violation.get('quotaMetric', '')}", re.IGNORECASE,
            ):
                daily = True
    if daily:
        message = "Gemini báo đã chạm hạn mức ngày. Hạn mức lượt gọi đặt lại lúc 00:00 giờ Pacific (14:00 hoặc 15:00 giờ Việt Nam, tùy mùa)."
        if delay and delay >= 300:
            message += f" Google đề nghị thử lại sau khoảng {math.ceil(delay / 60)} phút."
        return message, delay if delay and delay >= 300 else None
    if delay is not None and delay > 0:
        return f"Gemini đang giới hạn lượt gọi. Hãy thử lại sau khoảng {max(1, math.ceil(delay / 60))} phút.", delay
    return "Gemini đang giới hạn lượt gọi hoặc hạn mức. Kiểm tra Rate Limits trong Google AI Studio để biết giới hạn đang áp dụng.", None
