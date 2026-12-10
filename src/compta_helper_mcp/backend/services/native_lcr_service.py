# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import parse_date_ddmmyyyy
from compta_helper_mcp.backend.services.lcr_native_parsing.accounting import (
    LcrAccountingConfig,
    normalize_lcr_reference,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.generic import GenericNativeLcrParser
from compta_helper_mcp.backend.services.lcr_native_parsing.registry import (
    LcrNativeParserSpec,
    build_lcr_native_parser_registry,
)
from compta_helper_mcp.backend.services.lcr_parsing.models import (
    ParsedLcrDocument,
    ParsedLcrEffect,
    ParsedLcrEntry,
)


class NativeLcrService:
    def __init__(
        self,
        specs: list[LcrNativeParserSpec] | None = None,
        accounting_config: LcrAccountingConfig | None = None,
        generic_parser: GenericNativeLcrParser | None = None,
    ) -> None:
        self.specs = specs if specs is not None else build_lcr_native_parser_registry()
        self.specs_by_key = {spec.key: spec for spec in self.specs}
        self.accounting_config = accounting_config or LcrAccountingConfig()
        self.generic_parser = generic_parser or GenericNativeLcrParser(
            accounting_config=self.accounting_config,
        )

    def is_supported(self, bank_key: str | None) -> bool:
        return bool(bank_key) and bank_key in self.specs_by_key

    def parse_pdf(
        self,
        *,
        document_id: UUID,
        pdf_path: Path,
        detected_bank_key: str,
    ) -> ParsedLcrDocument:
        spec = self.specs_by_key.get(detected_bank_key)
        if spec is None:
            return self.generic_parser.parse_pdf(document_id=document_id, pdf_path=pdf_path)

        if issubclass(spec.parser_cls, GenericNativeLcrParser):
            settlement_parser = spec.parser_cls(accounting_config=self.accounting_config)
            return settlement_parser.parse_pdf(document_id=document_id, pdf_path=pdf_path)

        try:
            parser = spec.parser_cls(accounting_config=self.accounting_config)
        except TypeError:
            parser = spec.parser_cls()
        dataframe = parser.parse_pdf(str(pdf_path))
        if dataframe.empty:
            raise ValueError(f"Native LCR parser produced no rows for {detected_bank_key}")

        settlement_date = self._parse_settlement_date(getattr(parser, "last_settlement_date", None), dataframe)
        total_amount = self._parse_total_amount(getattr(parser, "last_total_amount", None), dataframe)
        effects = self._build_effects(getattr(parser, "last_effects", []))
        entries = self._build_entries(dataframe)
        self._validate_balance(total_amount=total_amount, effects=effects, entries=entries)

        return ParsedLcrDocument(
            document_id=document_id,
            parser_key=f"{detected_bank_key}_native_lcr_parser",
            parser_version=str(getattr(parser, "parser_version", "1.0")),
            detected_bank_key=detected_bank_key,
            settlement_date=settlement_date,
            effect_count=len(effects),
            total_amount=total_amount,
            entries=entries,
            effects=effects,
        )

    def _build_effects(self, raw_effects: list[object]) -> list[ParsedLcrEffect]:
        effects: list[ParsedLcrEffect] = []
        for raw_effect in raw_effects:
            effects.append(
                ParsedLcrEffect(
                    drawer_label=str(getattr(raw_effect, "drawer_label", "") or getattr(raw_effect, "tireur", "")),
                    reference=normalize_lcr_reference(
                        getattr(raw_effect, "reference", "") or getattr(raw_effect, "ref_tire", "")
                    ),
                    amount=Decimal(str(getattr(raw_effect, "amount", 0.0) or getattr(raw_effect, "montant", 0.0))).quantize(
                        Decimal("0.01")
                    ),
                )
            )
        return effects

    def _build_entries(self, dataframe) -> list[ParsedLcrEntry]:  # type: ignore[no-untyped-def]
        entries: list[ParsedLcrEntry] = []
        for row in dataframe.itertuples(index=False):
            entry_date = self._parse_entry_date(getattr(row, "date", None))
            if entry_date is None:
                raise ValueError("Unable to parse LCR entry date")
            entries.append(
                ParsedLcrEntry(
                    date=entry_date,
                    piece=str(getattr(row, "piece", "") or ""),
                    account=str(getattr(row, "compte")),
                    label=str(getattr(row, "libelle", "") or ""),
                    debit=Decimal(str(getattr(row, "debit", 0.0) or 0.0)).quantize(Decimal("0.01")),
                    credit=Decimal(str(getattr(row, "credit", 0.0) or 0.0)).quantize(Decimal("0.01")),
                )
            )
        return entries

    def _parse_entry_date(self, raw_value: object) -> date | None:
        if isinstance(raw_value, datetime):
            return raw_value.date()
        if isinstance(raw_value, date):
            return raw_value
        if raw_value is None:
            return None
        parsed = parse_date_ddmmyyyy(str(raw_value))
        return parsed.date() if parsed is not None else None

    def _parse_settlement_date(self, raw_value: object, dataframe) -> date | None:  # type: ignore[no-untyped-def]
        parsed = self._parse_entry_date(raw_value)
        if parsed is not None:
            return parsed
        first_value = dataframe.iloc[0]["date"] if not dataframe.empty else None
        return self._parse_entry_date(first_value)

    def _parse_total_amount(self, raw_value: object, dataframe) -> Decimal:  # type: ignore[no-untyped-def]
        if raw_value is not None:
            return Decimal(str(raw_value)).quantize(Decimal("0.01"))
        credit_total = Decimal("0.00")
        for row in dataframe.itertuples(index=False):
            credit_total += Decimal(str(getattr(row, "credit", 0.0) or 0.0)).quantize(Decimal("0.01"))
        return credit_total

    def _validate_balance(
        self,
        *,
        total_amount: Decimal,
        effects: list[ParsedLcrEffect],
        entries: list[ParsedLcrEntry],
    ) -> None:
        effect_total = sum((effect.amount for effect in effects), Decimal("0.00")).quantize(Decimal("0.01"))
        entry_debit_total = sum((entry.debit for entry in entries), Decimal("0.00")).quantize(Decimal("0.01"))
        entry_credit_total = sum((entry.credit for entry in entries), Decimal("0.00")).quantize(Decimal("0.01"))
        if effect_total != total_amount:
            raise ValueError(
                "Parsed LCR effects total does not match document total "
                f"(effects={effect_total:.2f}, total={total_amount:.2f})"
            )
        if entry_debit_total != total_amount or entry_credit_total != total_amount:
            raise ValueError(
                "Parsed LCR entries are not balanced "
                f"(debit={entry_debit_total:.2f}, credit={entry_credit_total:.2f}, total={total_amount:.2f})"
            )
