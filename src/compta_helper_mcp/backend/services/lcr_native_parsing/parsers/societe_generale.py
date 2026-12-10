# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import re

import pandas as pd

from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import (
    parse_amount,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.accounting import (
    LCR_EFFECTS_ACCOUNT,
    LCR_PIVOT_ACCOUNT,
    LcrAccountingConfig,
    LcrEffect,
    build_lcr_remittance_entries_dataframe,
    to_money,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.base import (
    BaseLcrParser,
    LcrRemittanceDraft,
)


class SocieteGeneraleLCRParser(BaseLcrParser):
    parser_version = "2.0"
    bank_label = "Societe Generale"

    SETTLEMENT_HEADER_RE = re.compile(r"\b\d{10}\s+(\d{6})\b")
    AMOUNT_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ \u202f]\d{3})*,\d{2}|\d+,\d{2})(?!\d)")
    EFFECT_DATE_RE = re.compile(r"\b(\d{6})\b")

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
        self.last_total_amount: Decimal | None = None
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
        return self._extract_effects(text)

    def normalize_remittance_effects(self, effects: list[LcrEffect]) -> list[LcrEffect]:
        return self._deduplicate_effects(effects)

    def remittance_settlement_date(self, draft: LcrRemittanceDraft) -> datetime | None:
        if draft.settlement_date is not None or not draft.effects:
            return draft.settlement_date
        # The header this bank dates a remittance with is not always read; the
        # effects carry the same date inside their reference.
        return self._date_from_effect_line(draft.effects[0].reference)

    def _extract_settlement_date(self, text: str) -> datetime | None:
        match = self.SETTLEMENT_HEADER_RE.search(text)
        if not match:
            return None
        return self._parse_compact_date(match.group(1))

    def _extract_effects(self, text: str) -> list[LcrEffect]:
        effects: list[LcrEffect] = []
        for raw_line in text.splitlines():
            effect = self._parse_effect_line(raw_line)
            if effect is not None:
                effects.append(effect)
        return effects

    def _parse_effect_line(self, raw_line: str) -> LcrEffect | None:
        line = re.sub(r"\s+", " ", str(raw_line or "")).strip()
        if not line:
            return None
        normalized = _normalize_text(line)
        if any(marker in normalized for marker in ("total du releve", "tireur reference", "code etabt")):
            return None

        amount_match = None
        for match in self.AMOUNT_RE.finditer(line):
            amount_match = match
        if amount_match is None:
            return None
        amount = parse_amount(amount_match.group(1))
        if amount is None:
            return None

        before_amount = line[: amount_match.start()].strip()
        date_matches = list(self.EFFECT_DATE_RE.finditer(before_amount))
        if not date_matches:
            return None
        date_match = date_matches[-1]
        before_date = before_amount[: date_match.start()].strip()
        before_date = re.sub(r"^\d{5}\s+", "", before_date).strip()
        if not before_date:
            return None

        segments = [part.strip() for part in re.split(r"\s{2,}", before_date) if part.strip()]
        if not segments:
            return None
        drawer_label = segments[0]
        reference = " ".join(segments[1:]).strip()
        if not drawer_label or drawer_label.isdigit():
            return None
        return LcrEffect(drawer_label=drawer_label, reference=reference, amount=to_money(amount))

    def _extract_total_candidates(self, text: str) -> list[Decimal]:
        candidates: list[Decimal] = []
        lines = text.splitlines()
        for index, line in enumerate(lines):
            normalized = _normalize_text(line)
            if "total du releve" not in normalized:
                continue
            for candidate in lines[index : index + 3]:
                candidates.extend(self._amounts_in_text(candidate))
        return candidates

    def _amounts_in_text(self, text: str) -> list[Decimal]:
        amounts: list[Decimal] = []
        for match in self.AMOUNT_RE.finditer(text):
            amount = parse_amount(match.group(1))
            if amount is not None:
                amounts.append(to_money(amount))
        return amounts

    def _deduplicate_effects(self, effects: list[LcrEffect]) -> list[LcrEffect]:
        deduplicated: list[LcrEffect] = []
        seen: set[tuple[str, str, Decimal]] = set()
        for effect in effects:
            key = (
                _normalize_text(effect.drawer_label),
                _normalize_text(effect.reference),
                to_money(effect.amount),
            )
            if key in seen:
                continue
            seen.add(key)
            deduplicated.append(effect)
        return deduplicated

    def _date_from_effect_line(self, text: str) -> datetime | None:
        match = self.EFFECT_DATE_RE.search(text)
        if not match:
            return None
        return self._parse_compact_date(match.group(1))

    def _parse_compact_date(self, text: str) -> datetime | None:
        try:
            return datetime.strptime(text, "%d%m%y")
        except ValueError:
            return None


def _normalize_text(text: str) -> str:
    import unicodedata

    normalized = unicodedata.normalize("NFKD", text or "")
    normalized = "".join(character for character in normalized if not unicodedata.combining(character))
    normalized = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", normalized).strip().lower()
