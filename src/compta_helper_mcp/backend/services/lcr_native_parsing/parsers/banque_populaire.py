# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import re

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
    normalize_lcr_reference,
    to_money,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.base import BaseLcrParser


class BanquePopulaireLCRParser(BaseLcrParser):
    parser_version = "2.0"
    bank_label = "Banque Populaire"

    DATE_REGLEMENT_RE = re.compile(
        r"DATE\s+DE\s+REGLEMENT\s*:\s*(\d{2}/\d{2}/\d{4})",
        flags=re.IGNORECASE,
    )
    AMOUNT_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ \u202f]\d{3})*,\d{2}|\d+,\d{2})(?!\d)")
    OPERATION_LINE_RE = re.compile(
        r"^\s*(?P<order>\d{7})\s+(?P<body>.+?)\s+"
        r"(?P<amount>\d{1,3}(?:[ \u202f]\d{3})*,\d{2}|\d+,\d{2})\s*"
        r"(?:€|EUR|EUROS)?\s+(?P<due>\d{2}/\d{2}/\d{2})\b",
        flags=re.IGNORECASE,
    )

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

    def _extract_settlement_date(self, text: str) -> datetime | None:
        match = self.DATE_REGLEMENT_RE.search(_normalize_text_keep_dates(text))
        if not match:
            return None
        return parse_date_ddmmyyyy(match.group(1))

    def _extract_effects(self, text: str) -> list[LcrEffect]:
        effects: list[LcrEffect] = []
        for raw_line in text.splitlines():
            effect = self._parse_effect_line(raw_line)
            if effect is not None:
                effects.append(effect)
        return effects

    def _parse_effect_line(self, raw_line: str) -> LcrEffect | None:
        line = re.sub(r"\s+", " ", str(raw_line or "")).strip()
        if not line or self._is_technical_row(line):
            return None
        match = self.OPERATION_LINE_RE.search(line)
        if not match:
            return None

        amount = parse_amount(match.group("amount"))
        if amount is None:
            return None

        body = match.group("body").strip()
        body = re.sub(r"\s+", " ", body)
        body_tokens = body.split()
        if body_tokens and body_tokens[-1].upper() in {"A", "B"}:
            body_tokens.pop()
        if not body_tokens:
            return None

        reference = ""
        if self._looks_like_reference(body_tokens[-1]):
            reference = normalize_lcr_reference(body_tokens.pop())
        drawer_label = " ".join(body_tokens).strip()
        if not drawer_label:
            return None
        return LcrEffect(drawer_label=drawer_label, reference=reference, amount=to_money(amount))

    def _extract_total_candidates(self, text: str) -> list[Decimal]:
        candidates: list[Decimal] = []
        lines = text.splitlines()
        for index, line in enumerate(lines):
            if "total releve" not in _normalize_text(line):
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
                _compact_label(effect.drawer_label),
                _compact_label(effect.reference),
                to_money(effect.amount),
            )
            if key in seen:
                continue
            seen.add(key)
            deduplicated.append(effect)
        return deduplicated

    def _looks_like_reference(self, text: str) -> bool:
        return bool(re.fullmatch(r"[0-9][0-9A-Za-z./_-]*", text))

    def _is_technical_row(self, text: str) -> bool:
        normalized = _normalize_text(text)
        markers = (
            "date d envoi",
            "date de reponse",
            "date de reglement",
            "ordre tireur",
            "ref tire",
            "total releve",
            "total refus",
            "signature",
            "accepte",
            "billet a ordre",
            "j ai une action",
        )
        return any(marker in normalized for marker in markers)


def _normalize_text(text: str) -> str:
    import unicodedata

    normalized = unicodedata.normalize("NFKD", text or "")
    normalized = "".join(character for character in normalized if not unicodedata.combining(character))
    normalized = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", normalized).strip().lower()


def _normalize_text_keep_dates(text: str) -> str:
    return re.sub(r"\s+", " ", text or "")


def _compact_label(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", _normalize_text(text))
