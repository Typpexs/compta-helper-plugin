# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.bank_statement_native_parsing.utils.dates_amounts import (
    parse_amount,
    parse_date_ddmmyyyy,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.accounting import (
    LCR_EFFECTS_ACCOUNT,
    LCR_PIVOT_ACCOUNT,
    LcrAccountingConfig,
    LcrEffect,
    LcrRemittance,
    build_lcr_remittance_entries_dataframe,
    to_money,
)
from compta_helper_mcp.backend.services.lcr_native_parsing.base import (
    BaseLcrParser,
    LcrRemittanceDraft,
)


DATE_REGLEMENT_RE = re.compile(
    r"DATE\s+DE\s*\n\s*REGLEMENT\s*\n\s*\d+\s+\d{2}\.\d{2}\.\d{4}\s+(\d{2}\.\d{2}\.\d{4})",
    flags=re.IGNORECASE,
)
ANY_AMOUNT_RE = re.compile(
    r"(?<![\d.])((?:\d{1,3}(?:[ \u202f]\d{3})*,\d{2})|(?:\d+,\d{2}))(?!\d)"
)
TOTAL_MARKER_RE = re.compile(r"(?:S/)?TOTAL\s+DU\s+RELEVE", flags=re.IGNORECASE)
ORDER_RE = re.compile(r"^\d{6}$")
AMOUNT_RE = re.compile(r"^(?:\d{1,3}(?:[ \u202f]\d{3})*,\d{2}|\d+,\d{2})$")


LclLcrEffect = LcrEffect


class LCLLCRParser(BaseLcrParser):
    bank_label = "LCL"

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
        self.last_total_amount: float | None = None
        self.last_effects: list[LclLcrEffect] = []

    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        drafts = self.collect_remittance_drafts(pdf_path)
        settlement_date: datetime | None = None
        effects: list[LclLcrEffect] = []
        totals: list[Decimal] = []
        remittances: list[LcrRemittance] = []

        for draft in drafts:
            if settlement_date is None:
                settlement_date = draft.settlement_date
            if not draft.effects:
                continue
            total = self.resolve_remittance_total(
                effects=draft.effects,
                candidates=draft.total_candidates,
            )
            effects.extend(draft.effects)
            totals.append(total)
            if draft.settlement_date is not None:
                remittances.append(
                    LcrRemittance(
                        settlement_date=draft.settlement_date,
                        total_amount=total,
                        effects=draft.effects,
                    )
                )

        self.last_settlement_date = settlement_date
        self.last_effects = effects
        self.last_total_amount = float(sum(totals, Decimal("0.00"))) if totals else None

        if not remittances:
            return _empty_dataframe()

        return build_lcr_remittance_entries_dataframe(
            remittances=remittances,
            config=self.accounting_config,
        )

    def page_text(self, page: object) -> str:
        text = page.extract_text() or ""
        # Only the copy kept by the drawee lists the effects; every other sheet
        # of the remittance repeats headings that would be read as data.
        if "EXEMPLAIRE A CONSERVER PAR LE TIRE" not in text.upper():
            return ""
        return text

    def page_settlement_date(self, page: object, text: str) -> datetime | None:
        return self._extract_settlement_date(text)

    def page_total_candidates(self, page: object, text: str) -> list[Decimal]:
        return [to_money(candidate) for candidate in self._extract_total_candidates(text)]

    def page_effects(self, page: object, text: str) -> list[LclLcrEffect]:
        return self._extract_effects(page)

    def resolve_remittance_total(
        self,
        *,
        effects: list[LclLcrEffect],
        candidates: list[Decimal],
    ) -> Decimal:
        return to_money(
            self._resolve_total_amount(effects, [float(candidate) for candidate in candidates])
        )

    def _extract_settlement_date(self, text: str) -> datetime | None:
        match = DATE_REGLEMENT_RE.search(text)
        if not match:
            return None
        return parse_date_ddmmyyyy(match.group(1))

    def _extract_total_candidates(self, text: str) -> list[float]:
        totals: list[float] = []
        for marker in TOTAL_MARKER_RE.finditer(text):
            chunk = text[marker.end() :]
            match = ANY_AMOUNT_RE.search(chunk)
            if not match:
                continue
            amount = parse_amount(match.group(1))
            if amount is not None:
                totals.append(float(amount))
        return totals

    def _resolve_total_amount(self, effects: list[LclLcrEffect], total_candidates: list[float]) -> float:
        sum_effects = float(sum(effect.amount for effect in effects))
        tolerance = 0.02
        for candidate in total_candidates:
            if abs(candidate - sum_effects) <= tolerance:
                return candidate
        if total_candidates:
            return max(total_candidates)
        return sum_effects

    def _extract_effects(self, page: pdfplumber.page.Page) -> list[LclLcrEffect]:
        words = page.extract_words() or []
        if not words:
            return []
        headers = self._find_header_positions(words)
        if headers is None:
            return []

        nom_start_x, ref_x0, echeance_x0, montant_x0, refus_x0 = headers
        lines = self._group_lines(words)

        effects: list[LclLcrEffect] = []
        for line_words in lines:
            ordered = sorted(line_words, key=lambda word: word["x0"])
            if not ordered:
                continue
            order_word = next(
                (
                    word
                    for word in ordered
                    if ORDER_RE.fullmatch(str(word.get("text", "")).strip())
                    and float(word.get("x0", 0.0)) < nom_start_x
                ),
                None,
            )
            if order_word is None:
                continue

            amount = self._extract_amount_in_range(ordered, montant_x0, refus_x0)
            if amount is None:
                continue

            drawer_tokens = [
                str(word.get("text", "")).strip()
                for word in ordered
                if nom_start_x <= float(word.get("x0", 0.0)) < ref_x0
            ]
            reference_tokens = [
                str(word.get("text", "")).strip()
                for word in ordered
                if ref_x0 <= float(word.get("x0", 0.0)) < echeance_x0
                and str(word.get("text", "")).strip().upper() not in {"A", "B", "NEANT"}
            ]
            drawer_label = " ".join(token for token in drawer_tokens if token).strip()
            reference = " ".join(token for token in reference_tokens if token).strip()
            if not drawer_label:
                continue
            effects.append(LclLcrEffect(drawer_label=drawer_label, reference=reference, amount=to_money(amount)))

        return effects

    def _find_header_positions(self, words: list[dict]) -> tuple[float, float, float, float, float] | None:
        ordre = next((word for word in words if str(word.get("text", "")).upper() == "ORDRE"), None)
        nom = next((word for word in words if str(word.get("text", "")).upper() == "NOM"), None)
        reference = next((word for word in words if str(word.get("text", "")).upper() == "REFERENCE"), None)
        echeance = next((word for word in words if str(word.get("text", "")).upper() == "ECHEANCE"), None)
        montant = next((word for word in words if str(word.get("text", "")).upper() == "MONTANT"), None)
        refus = next((word for word in words if str(word.get("text", "")).upper() == "REFUS"), None)
        if not ordre or not nom or not reference or not echeance or not montant:
            return None

        refus_x0 = float(refus["x0"]) if refus else float(montant["x1"]) + 120.0
        nom_start_x = float(ordre["x1"]) + 2.0
        return (
            nom_start_x,
            float(reference["x0"]),
            float(echeance["x0"]),
            float(montant["x0"]),
            refus_x0,
        )

    def _group_lines(self, words: list[dict], y_tol: float = 1.6) -> list[list[dict]]:
        clusters: list[list[dict]] = []
        for word in words:
            top = float(word.get("top", 0.0))
            placed = False
            for cluster in clusters:
                if abs(float(cluster[0].get("top", 0.0)) - top) <= y_tol:
                    cluster.append(word)
                    placed = True
                    break
            if not placed:
                clusters.append([word])
        clusters.sort(key=lambda cluster: float(cluster[0].get("top", 0.0)))
        return clusters

    def _extract_amount_in_range(self, words: list[dict], x0: float, x1: float) -> float | None:
        amount_tokens = [
            str(word.get("text", "")).strip()
            for word in words
            if x0 <= float(word.get("x0", 0.0)) < x1
            and any(character.isdigit() for character in str(word.get("text", "")))
        ]
        if not amount_tokens:
            return None

        idx_dec = None
        for index in range(len(amount_tokens) - 1, -1, -1):
            if "," in amount_tokens[index]:
                idx_dec = index
                break

        if idx_dec is not None:
            parts = [amount_tokens[idx_dec]]
            cursor = idx_dec - 1
            while cursor >= 0 and re.fullmatch(r"\d{1,3}", amount_tokens[cursor]):
                parts.insert(0, amount_tokens[cursor])
                cursor -= 1
            amount = parse_amount(" ".join(parts))
            if amount is not None:
                return float(amount)

        for token in reversed(amount_tokens):
            if AMOUNT_RE.fullmatch(token):
                amount = parse_amount(token)
                if amount is not None:
                    return float(amount)
        return None


def _empty_dataframe() -> pd.DataFrame:
    return pd.DataFrame(columns=["date", "piece", "compte", "libelle", "ext", "debit", "credit"])
