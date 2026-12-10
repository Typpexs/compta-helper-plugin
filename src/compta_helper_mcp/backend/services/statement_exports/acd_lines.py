# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
"""Écritures d'une opération de relevé, extraites de statement_exports/csv.py."""

from __future__ import annotations

from decimal import Decimal

from compta_helper_mcp.backend.services.bank_statement_parsing.models import (
    ParsedBankStatement,
    ParsedBankStatementOperation,
)
from compta_helper_mcp.backend.services.statement_exports.models import (
    AccountingEntryLine,
    StatementExportOptions,
)


class ValidationError(ValueError):
    """Remplace core.errors.ValidationError du backend."""


def generic_accounting_lines_for_operation(
    *,
    operation: ParsedBankStatementOperation,
    statement: ParsedBankStatement,
    options: StatementExportOptions,
) -> list[AccountingEntryLine]:
    amount = operation.signed_amount
    if amount == Decimal("0"):
        raise ValidationError(f"Operation {operation.index} has a zero amount and cannot be exported")

    currency = operation.currency or statement.currency or "EUR"
    absolute_amount = abs(amount)

    if operation.counterparty_entries and amount < 0:
        counterparty_lines: list[AccountingEntryLine] = []
        counterparty_total = Decimal("0.00")
        for entry in operation.counterparty_entries:
            entry_amount = abs(entry.amount)
            if entry_amount == Decimal("0"):
                continue
            counterparty_total += entry_amount
            counterparty_lines.append(
                AccountingEntryLine(
                    entry_date=operation.operation_date,
                    piece=operation.index,
                    account=options.counterparty_account,
                    label=entry.label,
                    debit=entry_amount,
                    credit=Decimal("0.00"),
                    currency=entry.currency or currency,
                )
            )
        residual = (absolute_amount - counterparty_total).quantize(Decimal("0.01"))
        if residual > Decimal("0.00"):
            counterparty_lines.append(
                AccountingEntryLine(
                    entry_date=operation.operation_date,
                    piece=operation.index,
                    account=options.counterparty_account,
                    label=operation.label,
                    debit=residual,
                    credit=Decimal("0.00"),
                    currency=currency,
                )
            )
        elif residual < Decimal("0.00"):
            counterparty_lines.append(
                AccountingEntryLine(
                    entry_date=operation.operation_date,
                    piece=operation.index,
                    account=options.counterparty_account,
                    label=operation.label,
                    debit=Decimal("0.00"),
                    credit=abs(residual),
                    currency=currency,
                )
            )
        bank_line = AccountingEntryLine(
            entry_date=operation.operation_date,
            piece=operation.index,
            account=options.bank_account,
            label=operation.label,
            debit=Decimal("0.00"),
            credit=absolute_amount,
            currency=currency,
        )
        return [*counterparty_lines, bank_line]

    if amount < 0:
        return [
            AccountingEntryLine(
                entry_date=operation.operation_date,
                piece=operation.index,
                account=options.bank_account,
                label=operation.label,
                debit=Decimal("0.00"),
                credit=absolute_amount,
                currency=currency,
            ),
            AccountingEntryLine(
                entry_date=operation.operation_date,
                piece=operation.index,
                account=options.counterparty_account,
                label=operation.label,
                debit=absolute_amount,
                credit=Decimal("0.00"),
                currency=currency,
            ),
        ]
    return [
        AccountingEntryLine(
            entry_date=operation.operation_date,
            piece=operation.index,
            account=options.bank_account,
            label=operation.label,
            debit=absolute_amount,
            credit=Decimal("0.00"),
            currency=currency,
        ),
        AccountingEntryLine(
            entry_date=operation.operation_date,
            piece=operation.index,
            account=options.counterparty_account,
            label=operation.label,
            debit=Decimal("0.00"),
            credit=absolute_amount,
            currency=currency,
        ),
    ]
