from __future__ import annotations

EXPORT_TYPES: tuple[str, ...] = (
    "savings_statement", "loan_statement", "share_statement", "full_record",
)
FORMATS: tuple[str, ...] = ("pdf", "xlsx", "csv")
EXPORT_STATUSES: tuple[str, ...] = (
    "queued", "processing", "ready", "failed", "expired", "cancelled",
)
RETENTION_DAYS: int = 30
