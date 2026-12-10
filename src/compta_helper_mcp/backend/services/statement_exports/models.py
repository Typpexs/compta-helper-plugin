# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


# The label an export writes for each of the two accounts it books on, and
# that Quadra or Cegid opens the account under when the dossier does not hold
# it yet. A bank statement has a bank line and a counterparty; a LCR has
# neither, it balances on the pivot account and details the effects, so the
# two documents cannot share a default.
DEFAULT_BANK_STATEMENT_ACCOUNT_LABEL_BANK = "BANQUE"
DEFAULT_BANK_STATEMENT_ACCOUNT_LABEL_COUNTERPARTY = "CONTREPARTIE"
DEFAULT_LCR_ACCOUNT_LABEL_BANK = "COMPTE PIVOT"
DEFAULT_LCR_ACCOUNT_LABEL_COUNTERPARTY = "COMPTE EFFETS"


@dataclass(slots=True)
class StatementExportOptions:
    bank_account: str = "512000"
    counterparty_account: str = "471000"
    bank_code: str | None = None
    branch_code: str | None = None
    account_number: str | None = None
    iban: str | None = None
    bic: str | None = None
    rib_key: str | None = None
    currency_code: str | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    delimiter: str = "semicolon"
    include_header: bool = True
    include_currency: bool = False
    date_format: str = "dd/mm/yyyy"
    decimal_separator: str = "dot"
    encoding: str = "utf-8-sig"
    journal_code: str | None = None
    piece_prefix: str = ""
    account_label_bank: str = DEFAULT_BANK_STATEMENT_ACCOUNT_LABEL_BANK
    account_label_counterparty: str = DEFAULT_BANK_STATEMENT_ACCOUNT_LABEL_COUNTERPARTY
    company_code: str = ""


@dataclass(slots=True)
class AccountingEntryLine:
    entry_date: date
    piece: int
    account: str
    label: str
    debit: Decimal
    credit: Decimal
    currency: str
    ext: str = ""


@dataclass(slots=True)
class StatementExportArtifact:
    filename: str
    content: bytes


def format_decimal(value: Decimal) -> str:
    return f"{value:.2f}"
