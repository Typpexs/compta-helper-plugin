# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Sequence

import pandas as pd


CENT = Decimal("0.01")

LCR_PIVOT_ACCOUNT = "472000"
LCR_EFFECTS_ACCOUNT = "471000"


@dataclass(slots=True)
class LcrEffect:
    drawer_label: str
    reference: str
    amount: Decimal

    def __post_init__(self) -> None:
        self.reference = normalize_lcr_reference(self.reference)


@dataclass(slots=True)
class LcrRemittance:
    """One remittance: the effects it lists, the total it prints, its date.

    A PDF often holds several of them end to end. Each carries its own
    settlement date and its own total, so each has to be booked on its own
    date and balanced against its own total.
    """

    settlement_date: date | datetime
    total_amount: Decimal
    effects: list["LcrEffect"]


@dataclass(frozen=True, slots=True)
class LcrAccountingConfig:
    """The two accounts a remittance is booked on.

    The pivot account carries the line for the remittance total, the effects
    account one line per effect. A LCR is booked the other way round from a
    bank statement, where the bank account carries the movement and 471000 the
    counterparty.
    """

    pivot_account: str = LCR_PIVOT_ACCOUNT
    effects_account: str = LCR_EFFECTS_ACCOUNT
    tolerance: Decimal = CENT
    effect_label_prefix: str = "LCR"
    total_label_prefix: str = "LCR TOTAL"


def to_money(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def normalize_lcr_reference(value: object) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    compact = re.sub(r"[\s./_-]+", "", text)
    if compact and set(compact) == {"0"}:
        return ""
    return text


def build_lcr_entries_dataframe(
    *,
    settlement_date: date | datetime,
    effects: Sequence[LcrEffect],
    total_amount: object,
    config: LcrAccountingConfig | None = None,
) -> pd.DataFrame:
    return build_lcr_remittance_entries_dataframe(
        remittances=[
            LcrRemittance(
                settlement_date=settlement_date,
                total_amount=to_money(total_amount),
                effects=list(effects),
            )
        ],
        config=config,
    )


def build_lcr_remittance_entries_dataframe(
    *,
    remittances: Sequence[LcrRemittance],
    config: LcrAccountingConfig | None = None,
) -> pd.DataFrame:
    config = config or LcrAccountingConfig()
    if not any(remittance.effects for remittance in remittances):
        raise ValueError("LCR parser produced no effects")

    rows: list[dict[str, object]] = []
    for remittance in remittances:
        rows.extend(_remittance_rows(remittance, config=config))
    return pd.DataFrame(rows, columns=["date", "piece", "compte", "libelle", "ext", "debit", "credit"])


def _remittance_rows(
    remittance: LcrRemittance,
    *,
    config: LcrAccountingConfig,
) -> list[dict[str, object]]:
    if not remittance.effects:
        raise ValueError("LCR parser produced no effects")

    normalized_total = to_money(remittance.total_amount)
    validate_lcr_balance(
        effects=remittance.effects,
        total_amount=normalized_total,
        tolerance=config.tolerance,
    )

    settlement_date = remittance.settlement_date
    entry_date = settlement_date.date() if isinstance(settlement_date, datetime) else settlement_date
    date_text = entry_date.strftime("%d/%m/%Y")
    rows: list[dict[str, object]] = []

    for effect in remittance.effects:
        reference = normalize_lcr_reference(effect.reference)
        label = " ".join(
            part
            for part in [
                config.effect_label_prefix,
                effect.drawer_label.strip(),
                reference,
            ]
            if part
        )
        rows.append(
            {
                "date": date_text,
                "piece": "",
                "compte": config.effects_account,
                "libelle": label,
                "ext": "",
                "debit": float(to_money(effect.amount)),
                "credit": 0.0,
            }
        )

    rows.append(
        {
            "date": date_text,
            "piece": "",
            "compte": config.pivot_account,
            "libelle": f"{config.total_label_prefix} {date_text}",
            "ext": "",
            "debit": 0.0,
            "credit": float(normalized_total),
        }
    )
    return rows


def validate_lcr_balance(
    *,
    effects: Sequence[LcrEffect],
    total_amount: object,
    tolerance: Decimal = CENT,
) -> None:
    effects_total = sum((to_money(effect.amount) for effect in effects), Decimal("0.00"))
    normalized_total = to_money(total_amount)
    if abs(effects_total - normalized_total) > tolerance:
        raise ValueError(
            "LCR effects total does not match document total "
            f"(effects={effects_total:.2f}, total={normalized_total:.2f})"
        )
