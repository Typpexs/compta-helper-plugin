# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class SettlementItem:
    label: str
    reference: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class SettlementParseOutcome:
    date: date
    total: Decimal
    items: list[SettlementItem]
    printed_item_count: int | None
    confidence: float


@dataclass(slots=True)
class SettlementRow:
    page: int
    row_index: int
    source_kind: str
    text: str
    cells: list[str]
    bbox: list[float] | None = None
    polygon: list[list[float]] | None = None
    detection_polygon: list[list[float]] | None = None
    score: float | None = None
