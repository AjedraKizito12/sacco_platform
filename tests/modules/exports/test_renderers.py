from __future__ import annotations

import io
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import openpyxl
import pytest

from app.modules.exports import renderers
from app.modules.exports.renderers import SECTIONS_FOR, render_export
from app.modules.reporting._base import render_html


class _M:  # minimal member stand-in (template reads full_name + member_number)
    full_name = "Ada Byte"
    member_number = "M-001"


def _context() -> dict[str, object]:
    """Mirror MemberStatementService.build_context's nested section shapes."""
    savings_txn = SimpleNamespace(
        posted_at=datetime(2026, 1, 1, 9, tzinfo=UTC),
        transaction_type="deposit",
        narration="Opening deposit",
        amount=Decimal("1500.0000"),
    )
    savings = [
        {
            "account": SimpleNamespace(product_name="Ordinary Savings"),
            "opening_balance": Decimal("0.0000"),
            "closing_balance": Decimal("1500.0000"),
            "lines": [{"txn": savings_txn, "type": "deposit", "signed": Decimal("1500"), "running": Decimal("1500.0000")}],
        }
    ]
    share_txn = SimpleNamespace(
        id="st-1",
        posted_at=datetime(2026, 1, 1, 10, tzinfo=UTC),
        transaction_type="purchase",
        quantity=10,
        amount=Decimal("500.0000"),
    )
    shares = [
        {
            "account": SimpleNamespace(id="sh-1"),
            "product_name": "Share Capital",
            "total_quantity": 10,
            "total_value": Decimal("500.0000"),
            "txns": [share_txn],
            "reversals": set(),
        }
    ]
    installment = SimpleNamespace(
        period_number=1,
        due_date=date(2026, 2, 1),
        principal_due=Decimal("100.0000"),
        interest_due=Decimal("10.0000"),
        total_due=Decimal("110.0000"),
        status="pending",
    )
    loans = [
        {
            "loan": SimpleNamespace(
                loan_reference="LN-001",
                status="active",
                principal_amount=Decimal("1200.0000"),
                outstanding_principal=Decimal("1100.0000"),
                accrued_interest=Decimal("20.0000"),
                accrued_penalties=Decimal("35.0000"),
            ),
            "installments": [installment],
        }
    ]
    fees = [
        {
            "assessment": SimpleNamespace(
                assessed_at=datetime(2026, 1, 3, tzinfo=UTC),
                amount=Decimal("25.0000"),
                status="assessed",
                waived_amount=None,
            ),
            "fee_name": "Annual membership",
        }
    ]
    return {
        "member": _M(),
        "from_date": None,
        "to_date": None,
        "generated_at": datetime(2026, 1, 2, tzinfo=UTC),
        "savings": savings,
        "shares": shares,
        "loans": loans,
        "fees": fees,
    }


WM = "Confidential — issued to ada@example.com on 2026-01-02"


def test_sections_for_type() -> None:
    assert SECTIONS_FOR["savings_statement"] == ("savings",)
    assert set(SECTIONS_FOR["full_record"]) == {"savings", "shares", "loans", "fees"}


def test_csv_full_record_has_watermark_and_real_figures() -> None:
    data, name, mime = render_export(
        export_type="full_record", format="csv", context=_context(), watermark=WM
    )
    text = data.decode("utf-8-sig")
    assert WM in text
    # Real figures, not object reprs:
    assert "Ordinary Savings" in text
    assert "1,500.0000" in text
    assert "LN-001" in text
    assert "Annual membership" in text
    assert "object at 0x" not in text
    assert name.endswith(".csv")
    assert mime == "text/csv"


def test_xlsx_has_sheet_watermark_and_headers() -> None:
    data, name, mime = render_export(
        export_type="savings_statement", format="xlsx", context=_context(), watermark=WM
    )
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert "Savings" in wb.sheetnames
    ws = wb["Savings"]
    assert ws["A1"].value == WM
    # Header row + a data row with the real product name present somewhere.
    cells = {c.value for row in ws.iter_rows() for c in row}
    assert "Product" in cells
    assert "Ordinary Savings" in cells
    assert name.endswith(".xlsx")
    assert mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_pdf_starts_with_magic() -> None:
    data, name, mime = render_export(
        export_type="full_record", format="pdf", context=_context(), watermark=WM
    )
    assert data[:4] == b"%PDF"
    assert mime == "application/pdf"
    assert name.endswith(".pdf")


@pytest.mark.parametrize("export_type", sorted(SECTIONS_FOR))
def test_pdf_contains_only_the_sections_of_its_type(
    export_type: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Capture the HTML handed to WeasyPrint: PDF text streams are compressed.
    monkeypatch.setattr(
        renderers, "render_pdf", lambda name, ctx: render_html(name, ctx).encode()
    )
    data, _name, _mime = render_export(
        export_type=export_type, format="pdf", context=_context(), watermark=WM
    )
    html = data.decode()
    marker = {
        "savings": ("<h2>Savings</h2>", "Ordinary Savings"),
        "shares": ("<h2>Shares</h2>", "Share Capital"),
        "loans": ("<h2>Loans</h2>", "LN-001"),
        "fees": ("<h2>Fees</h2>", "Annual membership"),
    }
    for section, texts in marker.items():
        for text in texts:
            assert (text in html) is (section in SECTIONS_FOR[export_type]), (section, text)
    assert WM in html


def test_empty_sections_render_without_crashing() -> None:
    empty = {**_context(), "savings": [], "shares": [], "loans": [], "fees": []}
    for fmt in ("csv", "xlsx", "pdf"):
        data, _name, _mime = render_export(
            export_type="full_record", format=fmt, context=empty, watermark=WM
        )
        assert data  # non-empty bytes


def test_unknown_type_and_format_raise() -> None:
    with pytest.raises(ValueError, match="unknown export_type"):
        render_export(export_type="nope", format="csv", context=_context(), watermark=WM)
    with pytest.raises(ValueError, match="unknown format"):
        render_export(export_type="full_record", format="docx", context=_context(), watermark=WM)
