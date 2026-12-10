# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from compta_helper_mcp.backend.services.lcr_native_parsing.accounting import (
    LcrAccountingConfig,
    LcrEffect,
    build_lcr_entries_dataframe,
    normalize_lcr_reference,
    to_money,
)
from compta_helper_mcp.backend.services.settlement_parsing import SettlementParseOutcome

from .models import ParsedLcrDocument, ParsedLcrEffect, ParsedLcrEntry


def build_parsed_lcr_from_settlement(
    *,
    document_id: UUID,
    outcome: SettlementParseOutcome,
    parser_key: str,
    parser_version: str,
    detected_bank_key: str,
    accounting_config: LcrAccountingConfig,
) -> ParsedLcrDocument:
    if not outcome.items and to_money(outcome.total) == Decimal("0.00"):
        # Proven empty settlement: nothing to book, no accounting entries.
        return ParsedLcrDocument(
            document_id=document_id,
            parser_key=parser_key,
            parser_version=parser_version,
            detected_bank_key=detected_bank_key,
            settlement_date=outcome.date,
            effect_count=0,
            total_amount=Decimal("0.00"),
            entries=[],
            effects=[],
            is_empty=True,
        )
    effects = [
        LcrEffect(
            drawer_label=item.label,
            reference=item.reference,
            amount=item.amount,
        )
        for item in outcome.items
    ]
    dataframe = build_lcr_entries_dataframe(
        settlement_date=outcome.date,
        effects=effects,
        total_amount=outcome.total,
        config=accounting_config,
    )
    entries = [
        ParsedLcrEntry(
            date=outcome.date,
            piece=str(getattr(row, "piece", "") or ""),
            account=str(getattr(row, "compte")),
            label=str(getattr(row, "libelle", "") or ""),
            debit=to_money(getattr(row, "debit", 0.0) or 0.0),
            credit=to_money(getattr(row, "credit", 0.0) or 0.0),
        )
        for row in dataframe.itertuples(index=False)
    ]
    parsed_effects = [
        ParsedLcrEffect(
            drawer_label=item.label,
            reference=normalize_lcr_reference(item.reference),
            amount=to_money(item.amount),
        )
        for item in outcome.items
    ]
    return ParsedLcrDocument(
        document_id=document_id,
        parser_key=parser_key,
        parser_version=parser_version,
        detected_bank_key=detected_bank_key,
        settlement_date=outcome.date,
        effect_count=len(parsed_effects),
        total_amount=to_money(outcome.total),
        entries=entries,
        effects=parsed_effects,
    )
