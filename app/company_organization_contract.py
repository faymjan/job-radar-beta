"""Public contract for v0026 company nature and recruiting organizations."""

ENTERPRISE_NATURES = (
    "央企",
    "地方国企",
    "其他国有企业",
    "民营企业",
    "外商独资",
    "中外合资",
    "其他外资企业",
    "事业单位",
    "政府或公共机构",
    "集体企业",
    "其他",
)
PENDING_LABEL = "待确认"
PENDING_DISPLAY = "企业性质待确认"
EXPLICIT_STATUSES = (
    "MANUAL_CONFIRMED",
    "SAFE_NORMALIZED",
    "CONDITIONAL_NORMALIZED",
)
PENDING_STATUSES = (
    "PENDING_REVIEW",
    "BLOCKED_CONFLICT",
    "INVALID_SOURCE_ONLY",
)


def split_enterprise_natures(value):
    """Return valid exact values, preserving request order and OR semantics."""
    allowed = set(ENTERPRISE_NATURES) | {PENDING_LABEL}
    return tuple(dict.fromkeys(
        item.strip() for item in str(value or "").split(",")
        if item.strip() in allowed
    ))


def display_enterprise_nature(value, status):
    if status in EXPLICIT_STATUSES and value in ENTERPRISE_NATURES:
        return value
    return PENDING_DISPLAY
