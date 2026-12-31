"""Pure export renderers: (export_type, format, context) -> (bytes, name, mime).

No DB, no I/O beyond in-memory buffers. `context` is the dict produced by
reporting's MemberStatementService.build_context (member + savings/shares/loans/
fees sections). Section selection per export_type lives in SECTIONS_FOR.

The confidentiality watermark is stamped on every format (PDF footer, XLSX A1
header, CSV leading comment) so a leaked artifact carries who it was issued to.
Money is DECIMAL(19,4)-formatted via `_money`, never float.

CSV/XLSX flatten each section's nested statement shape into primitive columns
mirroring the PDF layout — the generic object graph is never emitted raw.
"""
from __future__ import annotations

import io
from decimal import Decimal
from typing import Any

import openpyxl

from app.modules.reporting._base import render_csv as _csv_bytes
from app.modules.reporting._base import render_pdf

SECTIONS_FOR: dict[str, tuple[str, ...]] = {
    "savings_statement": ("savings",),
    "loan_statement": ("loans",),
    "share_statement": ("shares",),
    "full_record": ("savings", "shares", "loans", "fees"),
}
_SHEET_TITLE = {
    "savings": "Savings",
    "shares": "Shares",
    "loans": "Loans",
    "fees": "Fees",
}
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_BOM = b"\xef\xbb\xbf"


def _base_name(export_type: str, ext: str) -> str:
    return f"{export_type}.{ext}"


def _money(value: Any) -> str:
    if isinstance(value, Decimal | int | float):
        return f"{value:,.4f}"
    return ""


def _date(value: Any) -> str:
    strftime = getattr(value, "strftime", None)
    return strftime("%Y-%m-%d") if callable(strftime) else ""


def _savings_table(items: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    headers = [
        "Product", "Opening Balance", "Closing Balance",
        "Txn Date", "Type", "Narration", "Amount", "Running Balance",
    ]
    rows: list[list[Any]] = []
    for s in items:
        base = [s["account"].product_name, _money(s["opening_balance"]), _money(s["closing_balance"])]
        lines = s.get("lines") or []
        if not lines:
            rows.append([*base, "", "", "", "", ""])
            continue
        for ln in lines:
            txn = ln["txn"]
            rows.append([
                *base, _date(txn.posted_at), ln["type"],
                txn.narration or "", _money(txn.amount), _money(ln["running"]),
            ])
    return headers, rows


def _shares_table(items: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    headers = [
        "Product", "Total Quantity", "Total Value",
        "Txn Date", "Type", "Quantity", "Amount",
    ]
    rows: list[list[Any]] = []
    for sh in items:
        base = [sh["product_name"], sh["total_quantity"], _money(sh["total_value"])]
        txns = sh.get("txns") or []
        if not txns:
            rows.append([*base, "", "", "", ""])
            continue
        for txn in txns:
            rows.append([
                *base, _date(txn.posted_at),
                "REVERSAL_DEBIT" if txn.id in sh["reversals"] else txn.transaction_type,
                txn.quantity, _money(txn.amount),
            ])
    return headers, rows


def _loans_table(items: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    headers = [
        "Loan Ref", "Status", "Principal", "Outstanding", "Interest Owed", "Penalties Owed",
        "Installment #", "Due Date", "Principal Due", "Interest Due",
        "Total Due", "Installment Status",
    ]
    rows: list[list[Any]] = []
    for item in items:
        loan = item["loan"]
        base = [
            loan.loan_reference, loan.status,
            _money(loan.principal_amount), _money(loan.outstanding_principal),
            _money(loan.accrued_interest), _money(loan.accrued_penalties),
        ]
        installments = item.get("installments") or []
        if not installments:
            rows.append([*base, "", "", "", "", "", ""])
            continue
        for i in installments:
            rows.append([
                *base, i.period_number, _date(i.due_date),
                _money(i.principal_due), _money(i.interest_due),
                _money(i.total_due), i.status,
            ])
    return headers, rows


def _fees_table(items: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    headers = ["Assessed", "Fee", "Amount", "Status", "Waived"]
    rows: list[list[Any]] = [
        [_date(f["assessment"].assessed_at), f["fee_name"],
         _money(f["assessment"].amount), f["assessment"].status,
         _money(f["assessment"].waived_amount or Decimal("0"))]
        for f in items
    ]
    return headers, rows


_SECTION_TABLE = {
    "savings": _savings_table,
    "shares": _shares_table,
    "loans": _loans_table,
    "fees": _fees_table,
}


def _section_table(section: str, context: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    return _SECTION_TABLE[section](context.get(section) or [])


def _render_csv(export_type: str, context: dict[str, Any], watermark: str) -> bytes:
    # Multi-section CSV: watermark comment, then per-section header + rows.
    # render_csv() prefixes its own BOM; strip inner BOMs so only a single
    # leading one remains (decode("utf-8-sig") then yields clean text).
    parts: list[bytes] = [("# " + watermark + "\n").encode()]
    for section in SECTIONS_FOR[export_type]:
        headers, rows = _section_table(section, context)
        parts.append((f"# {_SHEET_TITLE[section]}\n").encode())
        parts.append(_csv_bytes(headers, rows))
    return _BOM + b"".join(p.removeprefix(_BOM) for p in parts)


def _render_xlsx(export_type: str, context: dict[str, Any], watermark: str) -> bytes:
    wb = openpyxl.Workbook()
    default_sheet = wb.active
    if default_sheet is not None:
        wb.remove(default_sheet)
    for section in SECTIONS_FOR[export_type]:
        ws = wb.create_sheet(title=_SHEET_TITLE[section])
        ws["A1"] = watermark
        headers, rows = _section_table(section, context)
        ws.append([])
        ws.append(headers)
        if rows:
            for r in rows:
                ws.append([str(v) if v is not None else "" for v in r])
        else:
            ws.append(["(no records)"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _render_pdf(export_type: str, context: dict[str, Any], watermark: str) -> bytes:
    ctx = {**context, "watermark": watermark, "sections": SECTIONS_FOR[export_type]}
    # Reuse the reporting member_statement template; it lays out only the
    # `sections` passed here and renders a {{ watermark }} footer when supplied.
    return render_pdf("member_statement.html", ctx)


def render_export(
    *, export_type: str, format: str, context: dict[str, Any], watermark: str
) -> tuple[bytes, str, str]:
    if export_type not in SECTIONS_FOR:
        raise ValueError(f"unknown export_type {export_type!r}")
    if format == "csv":
        return (
            _render_csv(export_type, context, watermark),
            _base_name(export_type, "csv"),
            "text/csv",
        )
    if format == "xlsx":
        return (
            _render_xlsx(export_type, context, watermark),
            _base_name(export_type, "xlsx"),
            _XLSX_MIME,
        )
    if format == "pdf":
        return (
            _render_pdf(export_type, context, watermark),
            _base_name(export_type, "pdf"),
            "application/pdf",
        )
    raise ValueError(f"unknown format {format!r}")
