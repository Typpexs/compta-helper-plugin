# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID


ENTRY_ROLE_EFFECT = "effect"
ENTRY_ROLE_REMITTANCE_TOTAL = "remittance_total"


@dataclass(slots=True)
class ParsedLcrEntry:
    date: date
    piece: str
    account: str
    label: str
    debit: Decimal
    credit: Decimal
    # Set by the parsers that know which line is which. Results stored before
    # it existed carry none and keep being read by their side.
    role: str | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedLcrEntry:
        return cls(
            date=date.fromisoformat(str(payload["date"])),
            piece=str(payload.get("piece") or ""),
            account=str(payload["account"]),
            label=str(payload["label"]),
            debit=Decimal(str(payload["debit"])),
            credit=Decimal(str(payload["credit"])),
            role=str(payload["role"]) if payload.get("role") else None,
        )

    def to_dict(self) -> dict[str, str]:
        payload = {
            "date": self.date.isoformat(),
            "piece": self.piece,
            "account": self.account,
            "label": self.label,
            "debit": _format_decimal(self.debit),
            "credit": _format_decimal(self.credit),
        }
        if self.role:
            payload["role"] = self.role
        return payload

    @property
    def is_remittance_total(self) -> bool:
        """Whether this line balances a remittance instead of carrying an effect.

        A remittance is booked as one debit line per effect and a single credit
        line for the total it prints, so the side an entry sits on says which of
        the two accounts it belongs to -- and it keeps saying so on a result
        parsed before those accounts changed. A line that names its role is
        taken at its word: a card refund is a credit line that still belongs to
        the effects account, and only the role tells it apart from a total.
        """
        if self.role is not None:
            return self.role == ENTRY_ROLE_REMITTANCE_TOTAL
        return self.credit > self.debit


@dataclass(slots=True)
class ParsedLcrEffect:
    drawer_label: str
    reference: str
    amount: Decimal
    # Filled by the vision read only. `due_date` is a LCR effect's own due date
    # ("échéance"), `operation_date` a card payment's date; neither is the date
    # the entries are booked on, which is the remittance's settlement date.
    due_date: date | None = None
    operation_date: date | None = None
    source_page: int | None = None
    remittance_index: int | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedLcrEffect:
        return cls(
            drawer_label=str(payload["drawer_label"]),
            reference=str(payload.get("reference") or ""),
            amount=Decimal(str(payload["amount"])),
            due_date=_optional_date(payload.get("due_date")),
            operation_date=_optional_date(payload.get("operation_date")),
            source_page=int(payload["source_page"]) if payload.get("source_page") is not None else None,
            remittance_index=(
                int(payload["remittance_index"]) if payload.get("remittance_index") is not None else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "drawer_label": self.drawer_label,
            "reference": self.reference,
            "amount": _format_decimal(self.amount),
        }
        if self.due_date is not None:
            payload["due_date"] = self.due_date.isoformat()
        if self.operation_date is not None:
            payload["operation_date"] = self.operation_date.isoformat()
        if self.source_page is not None:
            payload["source_page"] = self.source_page
        if self.remittance_index is not None:
            payload["remittance_index"] = self.remittance_index
        return payload


@dataclass(slots=True)
class ParsedLcrRemittanceSummary:
    """One remittance, or one card statement, of a settlement document.

    The printed total and count sit beside what was read, so a remittance that
    does not add up can be located and checked without re-reading the file.
    """

    index: int
    kind: str
    source_pages: list[int]
    reference: str | None = None
    settlement_date: date | None = None
    period_start: date | None = None
    period_end: date | None = None
    printed_total: Decimal | None = None
    computed_total: Decimal = Decimal("0.00")
    printed_effect_count: int | None = None
    effect_count: int = 0
    review_reasons: list[str] = field(default_factory=list)
    unreadable_lines: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedLcrRemittanceSummary:
        return cls(
            index=int(payload["index"]),
            kind=str(payload["kind"]),
            source_pages=[int(page) for page in payload.get("source_pages") or []],
            reference=payload.get("reference"),
            settlement_date=_optional_date(payload.get("settlement_date")),
            period_start=_optional_date(payload.get("period_start")),
            period_end=_optional_date(payload.get("period_end")),
            printed_total=(
                Decimal(str(payload["printed_total"])) if payload.get("printed_total") is not None else None
            ),
            computed_total=Decimal(str(payload.get("computed_total") or "0.00")),
            printed_effect_count=(
                int(payload["printed_effect_count"]) if payload.get("printed_effect_count") is not None else None
            ),
            effect_count=int(payload.get("effect_count") or 0),
            review_reasons=[str(reason) for reason in payload.get("review_reasons") or []],
            unreadable_lines=[dict(line) for line in payload.get("unreadable_lines") or []],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "kind": self.kind,
            "source_pages": list(self.source_pages),
            "reference": self.reference,
            "settlement_date": self.settlement_date.isoformat() if self.settlement_date else None,
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "printed_total": _format_decimal(self.printed_total) if self.printed_total is not None else None,
            "computed_total": _format_decimal(self.computed_total),
            "printed_effect_count": self.printed_effect_count,
            "effect_count": self.effect_count,
            "review_reasons": list(self.review_reasons),
            "unreadable_lines": [dict(line) for line in self.unreadable_lines],
        }


@dataclass(slots=True)
class ParsedLcrDocument:
    document_id: UUID
    parser_key: str
    parser_version: str
    detected_bank_key: str
    settlement_date: date | None
    effect_count: int
    total_amount: Decimal
    entries: list[ParsedLcrEntry]
    effects: list[ParsedLcrEffect]
    is_empty: bool = False
    needs_review: bool = False
    review_reasons: list[str] = field(default_factory=list)
    printed_total_amount: Decimal | None = None
    printed_effect_count: int | None = None
    document_family: str | None = None
    remittances: list[ParsedLcrRemittanceSummary] | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ParsedLcrDocument:
        settlement_date = payload.get("settlement_date")
        return cls(
            document_id=UUID(str(payload["document_id"])),
            parser_key=str(payload["parser_key"]),
            parser_version=str(payload["parser_version"]),
            detected_bank_key=str(payload["detected_bank_key"]),
            settlement_date=date.fromisoformat(str(settlement_date)) if settlement_date else None,
            effect_count=int(payload["effect_count"]),
            total_amount=Decimal(str(payload["total_amount"])),
            entries=[ParsedLcrEntry.from_dict(entry) for entry in payload["entries"]],
            effects=[ParsedLcrEffect.from_dict(effect) for effect in payload["effects"]],
            is_empty=bool(payload.get("is_empty", False)),
            needs_review=bool(payload.get("needs_review", False)),
            review_reasons=[str(reason) for reason in payload.get("review_reasons") or []],
            printed_total_amount=(
                Decimal(str(payload["printed_total_amount"]))
                if payload.get("printed_total_amount") is not None
                else None
            ),
            printed_effect_count=(
                int(payload["printed_effect_count"]) if payload.get("printed_effect_count") is not None else None
            ),
            document_family=str(payload["document_family"]) if payload.get("document_family") else None,
            remittances=(
                [ParsedLcrRemittanceSummary.from_dict(remittance) for remittance in payload["remittances"]]
                if payload.get("remittances")
                else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "document_id": str(self.document_id),
            "parser_key": self.parser_key,
            "parser_version": self.parser_version,
            "detected_bank_key": self.detected_bank_key,
            "settlement_date": self.settlement_date.isoformat() if self.settlement_date else None,
            "effect_count": self.effect_count,
            "total_amount": _format_decimal(self.total_amount),
            "entries": [entry.to_dict() for entry in self.entries],
            "effects": [effect.to_dict() for effect in self.effects],
        }
        if self.is_empty:
            payload["is_empty"] = True
        if self.needs_review:
            payload["needs_review"] = True
            payload["review_reasons"] = list(self.review_reasons)
        if self.printed_total_amount is not None:
            payload["printed_total_amount"] = _format_decimal(self.printed_total_amount)
        if self.printed_effect_count is not None:
            payload["printed_effect_count"] = self.printed_effect_count
        if self.document_family is not None:
            payload["document_family"] = self.document_family
        if self.remittances:
            payload["remittances"] = [remittance.to_dict() for remittance in self.remittances]
        return payload


def with_lcr_accounting_accounts(
    parsed_result: dict[str, Any],
    *,
    pivot_account: str,
    effects_account: str,
) -> dict[str, Any]:
    """Restate a stored LCR result on the accounts an accounting export would use.

    The accounts were frozen when the document was analysed, so a screen reading
    the stored result and a file produced today part ways as soon as the pair
    changes. Everything else the result holds is left exactly as stored.
    """
    raw_entries = parsed_result.get("entries") or []
    if not raw_entries:
        return parsed_result

    restated = dict(parsed_result)
    restated["entries"] = [
        {
            **raw_entry,
            "account": (
                pivot_account
                if ParsedLcrEntry.from_dict(raw_entry).is_remittance_total
                else effects_account
            ),
        }
        for raw_entry in raw_entries
    ]
    return restated


def _format_decimal(value: Decimal) -> str:
    return f"{value:.2f}"


def _optional_date(value: object) -> date | None:
    return date.fromisoformat(str(value)) if value else None
