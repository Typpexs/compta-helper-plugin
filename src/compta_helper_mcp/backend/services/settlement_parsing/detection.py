# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

import re
import unicodedata

from .models import SettlementRow


def normalized_settlement_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    normalized = "".join(character for character in normalized if not unicodedata.combining(character))
    normalized = normalized.encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"\s+", " ", normalized).strip()


def compact_settlement_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", normalized_settlement_text(text))


def detect_settlement_kind(rows: list[SettlementRow]) -> str | None:
    normalized = normalized_settlement_text(" ".join(row.text for row in rows))
    compact = compact_settlement_text(normalized)
    if (
        "debit differe" in normalized
        or "debits differes" in normalized
        or "carte a debit differe" in normalized
        or ("carte" in normalized and any(marker in compact for marker in ("totaladebiter", "montantadebiter")))
        or ("carte" in normalized and "totaldesmouvements" in compact)
    ):
        return "card_deferred"
    if any(
        marker in normalized
        for marker in (
            "lettres de change",
            "lettre de change",
            "releve lcr",
            "releve d'effets",
            "releve d effets",
        )
    ) or re.search(r"\blcr\b", normalized):
        return "lcr"
    return None
