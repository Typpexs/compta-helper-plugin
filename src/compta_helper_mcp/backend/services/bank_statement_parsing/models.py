# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID


@dataclass(slots=True)
class NormalizedOcrRow:
    page: int
    row_index: int
    source_kind: str
    text: str
    cells: list[str]
    bbox: list[float] | None = None
    polygon: list[list[float]] | None = None
    detection_polygon: list[list[float]] | None = None
    score: float | None = None


@dataclass(slots=True)
class ParsedBankStatementTotals:
    debit: Decimal
    credit: Decimal

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedBankStatementTotals:
        return cls(
            debit=Decimal(str(payload["debit"])),
            credit=Decimal(str(payload["credit"])),
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "debit": format_decimal(self.debit),
            "credit": format_decimal(self.credit),
        }


@dataclass(slots=True)
class ParsedBankStatementControlTotals:
    """What the bank itself printed, kept beside what the parser read.

    A statement flagged for review is only actionable if the two can be
    compared, so the printed figures travel with the parse instead of being
    dropped once they have been checked.
    """

    debit: Decimal | None = None
    credit: Decimal | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedBankStatementControlTotals:
        def value(key: str) -> Decimal | None:
            raw = payload.get(key)
            return Decimal(str(raw)) if raw is not None else None

        return cls(
            debit=value("debit"),
            credit=value("credit"),
            opening_balance=value("opening_balance"),
            closing_balance=value("closing_balance"),
        )

    def to_dict(self) -> dict[str, str | None]:
        return {
            "debit": format_decimal(self.debit) if self.debit is not None else None,
            "credit": format_decimal(self.credit) if self.credit is not None else None,
            "opening_balance": (
                format_decimal(self.opening_balance) if self.opening_balance is not None else None
            ),
            "closing_balance": (
                format_decimal(self.closing_balance) if self.closing_balance is not None else None
            ),
        }


@dataclass(slots=True)
class ParsedBankStatementCounterpartyEntry:
    label: str
    amount: Decimal
    currency: str = "EUR"
    source_page: int | None = None
    raw_row_text: str = ""

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedBankStatementCounterpartyEntry:
        return cls(
            label=str(payload["label"]),
            amount=Decimal(str(payload["amount"])),
            currency=str(payload.get("currency") or "EUR"),
            source_page=int(payload["source_page"]) if payload.get("source_page") is not None else None,
            raw_row_text=str(payload.get("raw_row_text") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "label": self.label,
            "amount": format_decimal(self.amount),
            "currency": self.currency,
            "raw_row_text": self.raw_row_text,
        }
        if self.source_page is not None:
            payload["source_page"] = self.source_page
        return payload


@dataclass(slots=True)
class ParsedBankStatementOperation:
    index: int
    operation_date: date
    booking_date: date | None
    label: str
    debit: Decimal | None
    credit: Decimal | None
    signed_amount: Decimal
    currency: str
    source_page: int
    raw_row_text: str
    counterparty_entries: list[ParsedBankStatementCounterpartyEntry] | None = None
    # Only a vision read fills these; OCR and native results never carried
    # them, which is why they are optional and serialised only when present.
    value_date: date | None = None
    reference: str | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedBankStatementOperation:
        booking_date = payload.get("booking_date")
        value_date = payload.get("value_date")
        debit = payload.get("debit")
        credit = payload.get("credit")
        counterparty_entries = payload.get("counterparty_entries") or None
        return cls(
            index=int(payload["index"]),
            operation_date=date.fromisoformat(payload["operation_date"]),
            booking_date=date.fromisoformat(booking_date) if booking_date else None,
            label=str(payload["label"]),
            debit=Decimal(str(debit)) if debit is not None else None,
            credit=Decimal(str(credit)) if credit is not None else None,
            signed_amount=Decimal(str(payload["signed_amount"])),
            currency=str(payload["currency"]),
            source_page=int(payload["source_page"]),
            raw_row_text=str(payload["raw_row_text"]),
            counterparty_entries=[
                ParsedBankStatementCounterpartyEntry.from_dict(entry)
                for entry in counterparty_entries
            ]
            if counterparty_entries
            else None,
            value_date=date.fromisoformat(value_date) if value_date else None,
            reference=str(payload["reference"]) if payload.get("reference") is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "index": self.index,
            "operation_date": self.operation_date.isoformat(),
            "booking_date": self.booking_date.isoformat() if self.booking_date else None,
            "label": self.label,
            "debit": format_decimal(self.debit) if self.debit is not None else None,
            "credit": format_decimal(self.credit) if self.credit is not None else None,
            "signed_amount": format_decimal(self.signed_amount),
            "currency": self.currency,
            "source_page": self.source_page,
            "raw_row_text": self.raw_row_text,
        }
        if self.counterparty_entries:
            payload["counterparty_entries"] = [
                entry.to_dict()
                for entry in self.counterparty_entries
            ]
        if self.value_date is not None:
            payload["value_date"] = self.value_date.isoformat()
        if self.reference is not None:
            payload["reference"] = self.reference
        return payload


@dataclass(slots=True)
class ParsedBankStatementSection:
    """One statement among the several a single file can hold.

    Each keeps its own pages, balances, printed totals and the totals of what
    was read on it, so a concatenated upload is checked statement by statement
    instead of against sums that would hide an error in one of them.
    """

    index: int
    source_pages: list[int]
    account_reference: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    printed_debit_total: Decimal | None = None
    printed_credit_total: Decimal | None = None
    computed_debit_total: Decimal = Decimal("0.00")
    computed_credit_total: Decimal = Decimal("0.00")
    operation_count: int = 0
    review_reasons: list[str] = field(default_factory=list)
    # Lines that were printed but could not be booked: their page, the fields
    # that could not be read and whatever wording was.
    unreadable_lines: list[dict[str, Any]] = field(default_factory=list)
    # The printed date column the movements were booked on: `operation_date`,
    # `booking_date`, or `value_date` for a table printing no other date.
    booked_date_column: str | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedBankStatementSection:
        return cls(
            index=int(payload["index"]),
            source_pages=[int(page) for page in payload.get("source_pages") or []],
            account_reference=payload.get("account_reference"),
            period_start=_optional_date(payload.get("period_start")),
            period_end=_optional_date(payload.get("period_end")),
            opening_balance=_optional_decimal(payload.get("opening_balance")),
            closing_balance=_optional_decimal(payload.get("closing_balance")),
            printed_debit_total=_optional_decimal(payload.get("printed_debit_total")),
            printed_credit_total=_optional_decimal(payload.get("printed_credit_total")),
            computed_debit_total=Decimal(str(payload.get("computed_debit_total") or "0.00")),
            computed_credit_total=Decimal(str(payload.get("computed_credit_total") or "0.00")),
            operation_count=int(payload.get("operation_count") or 0),
            review_reasons=[str(reason) for reason in payload.get("review_reasons") or []],
            unreadable_lines=[dict(line) for line in payload.get("unreadable_lines") or []],
            booked_date_column=payload.get("booked_date_column"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "booked_date_column": self.booked_date_column,
            "source_pages": list(self.source_pages),
            "account_reference": self.account_reference,
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "opening_balance": _format_optional_decimal(self.opening_balance),
            "closing_balance": _format_optional_decimal(self.closing_balance),
            "printed_debit_total": _format_optional_decimal(self.printed_debit_total),
            "printed_credit_total": _format_optional_decimal(self.printed_credit_total),
            "computed_debit_total": format_decimal(self.computed_debit_total),
            "computed_credit_total": format_decimal(self.computed_credit_total),
            "operation_count": self.operation_count,
            "review_reasons": list(self.review_reasons),
            "unreadable_lines": [dict(line) for line in self.unreadable_lines],
        }


@dataclass(slots=True)
class ParsedBankStatement:
    document_id: UUID
    parser_key: str
    parser_version: str
    detected_bank_key: str
    currency: str
    statement_start_date: date | None
    statement_end_date: date | None
    operation_count: int
    totals: ParsedBankStatementTotals
    operations: list[ParsedBankStatementOperation]
    needs_review: bool = False
    review_reasons: list[str] = field(default_factory=list)
    is_empty: bool = False
    control_totals: ParsedBankStatementControlTotals | None = None
    statement_sections: list[ParsedBankStatementSection] | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedBankStatement:
        statement_start_date = payload.get("statement_start_date")
        statement_end_date = payload.get("statement_end_date")
        return cls(
            document_id=UUID(str(payload["document_id"])),
            parser_key=str(payload["parser_key"]),
            parser_version=str(payload["parser_version"]),
            detected_bank_key=str(payload["detected_bank_key"]),
            currency=str(payload["currency"]),
            statement_start_date=date.fromisoformat(statement_start_date) if statement_start_date else None,
            statement_end_date=date.fromisoformat(statement_end_date) if statement_end_date else None,
            operation_count=int(payload["operation_count"]),
            totals=ParsedBankStatementTotals.from_dict(payload["totals"]),
            operations=[
                ParsedBankStatementOperation.from_dict(operation_payload)
                for operation_payload in payload["operations"]
            ],
            needs_review=bool(payload.get("needs_review", False)),
            review_reasons=[str(reason) for reason in payload.get("review_reasons") or []],
            is_empty=bool(payload.get("is_empty", False)),
            control_totals=(
                ParsedBankStatementControlTotals.from_dict(payload["control_totals"])
                if payload.get("control_totals")
                else None
            ),
            statement_sections=(
                [ParsedBankStatementSection.from_dict(section) for section in payload["statement_sections"]]
                if payload.get("statement_sections")
                else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "document_id": str(self.document_id),
            "parser_key": self.parser_key,
            "parser_version": self.parser_version,
            "detected_bank_key": self.detected_bank_key,
            "currency": self.currency,
            "statement_start_date": self.statement_start_date.isoformat() if self.statement_start_date else None,
            "statement_end_date": self.statement_end_date.isoformat() if self.statement_end_date else None,
            "operation_count": self.operation_count,
            "totals": self.totals.to_dict(),
            "operations": [operation.to_dict() for operation in self.operations],
        }
        if self.needs_review:
            payload["needs_review"] = True
            payload["review_reasons"] = list(self.review_reasons)
        if self.is_empty:
            payload["is_empty"] = True
        if self.control_totals is not None:
            payload["control_totals"] = self.control_totals.to_dict()
        if self.statement_sections:
            payload["statement_sections"] = [section.to_dict() for section in self.statement_sections]
        return payload

    def to_dataframe(self):  # type: ignore[no-untyped-def]
        import pandas as pd

        rows = [
            {
                "operation_index": operation.index,
                "operation_date": operation.operation_date.isoformat(),
                "booking_date": operation.booking_date.isoformat() if operation.booking_date else None,
                "label": operation.label,
                "debit": format_decimal(operation.debit) if operation.debit is not None else None,
                "credit": format_decimal(operation.credit) if operation.credit is not None else None,
                "signed_amount": format_decimal(operation.signed_amount),
                "currency": operation.currency,
                "source_page": operation.source_page,
                "raw_row_text": operation.raw_row_text,
            }
            for operation in self.operations
        ]
        return pd.DataFrame(rows)


def format_decimal(value: Decimal) -> str:
    return f"{value:.2f}"


def _format_optional_decimal(value: Decimal | None) -> str | None:
    return format_decimal(value) if value is not None else None


def _optional_decimal(value: object) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None


def _optional_date(value: object) -> date | None:
    return date.fromisoformat(str(value)) if value else None
