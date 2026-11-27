from __future__ import annotations

import hashlib
import uuid

from app.modules.exports.models import MemberExport
from app.modules.exports.storage import PostgresExportStorage


def _exp() -> MemberExport:
    return MemberExport(
        id=uuid.uuid4(),
        member_id=uuid.uuid4(),
        requested_by_type="member",
        requested_by_id=uuid.uuid4(),
        export_type="full_record",
        format="csv",
        filters={},
        idempotency_key=uuid.uuid4().hex,
    )


def test_store_sets_bytes_size_checksum() -> None:
    exp = _exp()
    PostgresExportStorage().store(exp, b"hello")
    assert exp.file_bytes == b"hello"
    assert exp.file_size_bytes == 5
    assert exp.checksum == hashlib.sha256(b"hello").hexdigest()
    assert exp.checksum is not None
    assert len(exp.checksum) == 64


def test_load_returns_stored_bytes() -> None:
    exp = _exp()
    storage = PostgresExportStorage()
    assert storage.load(exp) is None
    storage.store(exp, b"payload")
    assert storage.load(exp) == b"payload"


def test_clear_nulls_bytes() -> None:
    exp = _exp()
    storage = PostgresExportStorage()
    storage.store(exp, b"hi")
    storage.clear(exp)
    assert exp.file_bytes is None
