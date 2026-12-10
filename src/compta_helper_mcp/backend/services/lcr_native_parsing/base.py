# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

import pandas as pd
import pdfplumber

from compta_helper_mcp.backend.services.lcr_native_parsing.accounting import (
    LcrEffect,
    LcrRemittance,
    to_money,
)


@dataclass(slots=True)
class LcrRemittanceDraft:
    """What one remittance printed, before its total is resolved."""

    settlement_date: datetime | None = None
    effects: list[LcrEffect] = field(default_factory=list)
    total_candidates: list[Decimal] = field(default_factory=list)


class BaseLcrParser(ABC):
    parser_version = "2.0"
    bank_label = "LCR"

    @abstractmethod
    def parse_pdf(self, pdf_path: str) -> pd.DataFrame:
        raise NotImplementedError

    # Hooks: a parser answers for one page, the walk below is common.
    def page_settlement_date(self, page: Any, text: str) -> datetime | None:
        return None

    def page_total_candidates(self, page: Any, text: str) -> list[Decimal]:
        return []

    def page_effects(self, page: Any, text: str) -> list[LcrEffect]:
        return []

    def page_text(self, page: Any) -> str:
        return page.extract_text(layout=True) or page.extract_text() or ""

    def collect_remittance_drafts(self, pdf_path: str) -> list[LcrRemittanceDraft]:
        """Cut the document where one remittance ends and the next begins.

        A PDF handed over by a client is rarely a single bordereau: it is the
        year's remittances printed one after the other. Read as one, the whole
        document takes the date and the total of whichever bordereau came
        first, so every effect is mis-dated and the total never balances.

        The cut is a change of settlement date: a bordereau states the date it
        settles on, and its continuation pages either repeat that date or state
        none. A subtotal carried from page to page therefore cuts nothing, and
        remittances that do settle on the same day stay together -- which
        changes no accounting, since they would be booked on that same date
        anyway.
        """
        drafts: list[LcrRemittanceDraft] = []
        current = LcrRemittanceDraft()

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = self.page_text(page)
                if not text:
                    continue
                settlement_date = self.page_settlement_date(page, text)
                effects = self.page_effects(page, text)
                candidates = self.page_total_candidates(page, text)
                if not (settlement_date or effects or candidates):
                    continue

                opens_a_new_remittance = (
                    settlement_date is not None
                    and current.settlement_date is not None
                    and settlement_date != current.settlement_date
                )
                if opens_a_new_remittance:
                    drafts.append(current)
                    current = LcrRemittanceDraft()

                if current.settlement_date is None and settlement_date is not None:
                    current.settlement_date = settlement_date
                current.effects.extend(effects)
                current.total_candidates.extend(candidates)

        if current.settlement_date is not None or current.effects or current.total_candidates:
            drafts.append(current)
        return drafts

    def resolve_remittance_total(
        self,
        *,
        effects: list[LcrEffect],
        candidates: list[Decimal],
    ) -> Decimal | None:
        """Pick, among the totals printed on the remittance, the one it means.

        A bordereau can print more than one figure next to the word total: a
        refused-effects line, a subtotal carried from page to page, or -- when
        several bordereaux of the same day were read together -- one total per
        bordereau. The candidate that matches what the listed effects add up
        to wins, and their sum is a candidate in its own right.
        """
        if not candidates:
            return None
        effects_total = sum((to_money(effect.amount) for effect in effects), Decimal("0.00"))
        for candidate in candidates:
            if abs(to_money(candidate) - effects_total) <= Decimal("0.01"):
                return to_money(candidate)
        if len(candidates) > 1:
            summed = sum((to_money(candidate) for candidate in candidates), Decimal("0.00"))
            if abs(summed - effects_total) <= Decimal("0.01"):
                return summed
        return to_money(candidates[0])

    def normalize_remittance_effects(self, effects: list[LcrEffect]) -> list[LcrEffect]:
        """Last say on the effects of one remittance before it is booked."""
        return effects

    def remittance_settlement_date(self, draft: LcrRemittanceDraft) -> datetime | None:
        """The date the remittance settles on, once its effects are known."""
        return draft.settlement_date

    def read_remittances(self, pdf_path: str) -> list[LcrRemittance]:
        """Read every remittance the PDF holds, and remember what was read.

        The `last_*` attributes keep the document-wide view the callers expect:
        the date the document opens on, all its effects, and what the whole of
        it adds up to.
        """
        drafts = self.collect_remittance_drafts(pdf_path)
        remittances: list[LcrRemittance] = []
        effects: list[LcrEffect] = []
        settlement_date: datetime | None = None
        missing_total = False
        for draft in drafts:
            draft.effects = self.normalize_remittance_effects(draft.effects)
            draft.settlement_date = self.remittance_settlement_date(draft)
            if settlement_date is None:
                settlement_date = draft.settlement_date
            if not draft.effects:
                continue
            effects.extend(draft.effects)
            total = self.resolve_remittance_total(
                effects=draft.effects,
                candidates=draft.total_candidates,
            )
            if total is None or draft.settlement_date is None:
                missing_total = missing_total or total is None
                continue
            remittances.append(
                LcrRemittance(
                    settlement_date=draft.settlement_date,
                    total_amount=total,
                    effects=draft.effects,
                )
            )

        total_amount: Decimal | None = None
        if remittances and not missing_total:
            total_amount = sum(
                (remittance.total_amount for remittance in remittances),
                Decimal("0.00"),
            )

        self.last_settlement_date = settlement_date
        self.last_effects = effects
        self.last_total_amount = total_amount

        if settlement_date is None:
            raise ValueError(f"{self.bank_label} LCR settlement date not found")
        if not effects:
            raise ValueError(f"{self.bank_label} LCR parser produced no effects")
        if total_amount is None:
            raise ValueError(f"{self.bank_label} LCR total amount not found")
        return remittances
