"""Storage abstraction for export artifacts.

v1 keeps the artifact bytes inline on the `member_exports` row (Postgres
bytea). The `ExportStorage` protocol is the seam for a future S3/object-store
impl — only the three methods below would change, not the service/beat.
"""
from __future__ import annotations

import hashlib
from typing import Protocol

from app.modules.exports.models import MemberExport


class ExportStorage(Protocol):
    def store(self, export: MemberExport, data: bytes) -> None: ...
    def load(self, export: MemberExport) -> bytes | None: ...
    def clear(self, export: MemberExport) -> None: ...


class PostgresExportStorage:
    """v1 storage: the artifact lives in member_exports.file_bytes."""

    def store(self, export: MemberExport, data: bytes) -> None:
        export.file_bytes = data
        export.file_size_bytes = len(data)
        export.checksum = hashlib.sha256(data).hexdigest()

    def load(self, export: MemberExport) -> bytes | None:
        return export.file_bytes

    def clear(self, export: MemberExport) -> None:
        export.file_bytes = None
