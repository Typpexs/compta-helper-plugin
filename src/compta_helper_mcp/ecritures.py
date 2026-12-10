"""Une ligne d'écriture, et une pièce : les lignes équilibrées qui vont ensemble."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class Ligne:
    date: date
    compte: str
    libelle: str
    debit: Decimal
    credit: Decimal
    ext: str = ""


Piece = list[Ligne]
