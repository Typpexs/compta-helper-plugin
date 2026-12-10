# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

import pandas as pd

from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import (
    parse_amount,
    parse_date_ddmmyyyy,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.accounting import (
    LCR_EFFECTS_ACCOUNT,
    LCR_PIVOT_ACCOUNT,
    LcrAccountingConfig,
    LcrEffect,
    build_lcr_remittance_entries_dataframe,
    to_money,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.base import BaseLcrParser


CALcrOperation = LcrEffect


class CALCRParser(BaseLcrParser):
    bank_label = "Credit Agricole"

    REGLEMENT_RE = re.compile(
        r"Date\s+de\s+r.glement\s*:\s*(\d{2}[./]\d{2}[./]\d{4})",
        flags=re.IGNORECASE,
    )
    TOTAL_RE = re.compile(r"\bTotal\s+([0-9][0-9 \u202f]*,[0-9]{2})", flags=re.IGNORECASE)
    DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
    EFFET_RE = re.compile(r"^\d{8}$")
    ACC_RE = re.compile(r"^[012]$")
    AVIS_RE = {"P", "R", "S"}

    def __init__(
        self,
        compte_pivot: str = LCR_PIVOT_ACCOUNT,
        compte_effets: str = LCR_EFFECTS_ACCOUNT,
        accounting_config: LcrAccountingConfig | None = None,
    ) -> None:
        self.accounting_config = accounting_config or LcrAccountingConfig(
            pivot_account=compte_pivot,
            effects_account=compte_effets,
        )
        self.last_settlement_date: datetime | None = None
        self.last_total_amount = None
        self.last_effects: list[LcrEffect] = []

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        return build_lcr_remittance_entries_dataframe(
            remittances=self.read_remittances(pdf_path),
            config=self.accounting_config,
        )

    def page_settlement_date(self, page: object, text: str) -> datetime | None:
        return self._extract_settlement_date(text)

    def page_total_candidates(self, page: object, text: str) -> list[Decimal]:
        return self._extract_total_candidates(text)

    def page_effects(self, page: object, text: str) -> list[LcrEffect]:
        effects: list[LcrEffect] = []
        for raw_line in text.splitlines():
            operation = self._parse_operation_line(raw_line)
            if operation is not None:
                effects.append(operation)
        return effects

    def _extract_settlement_date(self, text: str) -> datetime | None:
        match = self.REGLEMENT_RE.search(text)
        if not match:
            return None
        return parse_date_ddmmyyyy(match.group(1).replace(".", "/"))

    def _extract_total_candidates(self, text: str) -> list[Decimal]:
        candidates: list[Decimal] = []
        for match in self.TOTAL_RE.finditer(text):
            amount = parse_amount(match.group(1))
            if amount is not None:
                candidates.append(to_money(amount))
        return candidates

    def _parse_operation_line(self, raw_line: str) -> LcrEffect | None:
        line = re.sub(r"\s+", " ", str(raw_line or "")).strip()
        line = re.sub(r"([A-Za-z0-9])(\d{2}/\d{2}/\d{4})", r"\1 \2", line)
        line = re.sub(r"(\d{2}/\d{2}/\d{4})([0-9])", r"\1 \2", line)
        if not line:
            return None

        upper = line.upper()
        if upper.startswith("NOM DU TIREUR") or upper.startswith("NOMBRE D'EFFET"):
            return None

        tokens = line.split(" ")
        if len(tokens) < 8:
            return None

        avis_idx = -1
        for index in range(len(tokens) - 2, -1, -1):
            token = tokens[index]
            if token in self.AVIS_RE and self.EFFET_RE.fullmatch(tokens[index + 1]):
                avis_idx = index
                break
        if avis_idx < 4 or avis_idx + 2 >= len(tokens):
            return None

        left = tokens[:avis_idx]
        date_idx = -1
        for index, token in enumerate(left):
            if self.DATE_RE.fullmatch(token):
                date_idx = index
                break
        if date_idx <= 2:
            return None

        amount = parse_amount(" ".join(left[date_idx + 1 :]).strip())
        if amount is None:
            return None

        prefix = left[:date_idx]
        effet_idx = -1
        for index, token in enumerate(prefix):
            if (
                self.EFFET_RE.fullmatch(token)
                and index + 1 < len(prefix)
                and self.ACC_RE.fullmatch(prefix[index + 1])
            ):
                effet_idx = index
                break
        if effet_idx < 0:
            return None

        drawer_label = " ".join(prefix[:effet_idx]).strip()
        if not drawer_label:
            return None

        reference = " ".join(prefix[effet_idx + 2 :]).strip()
        return LcrEffect(drawer_label=drawer_label, reference=reference, amount=to_money(amount))
