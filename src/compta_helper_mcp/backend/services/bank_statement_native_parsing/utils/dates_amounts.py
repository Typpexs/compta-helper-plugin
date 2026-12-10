# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
from __future__ import annotations

from datetime import datetime


def parse_date_ddmmyyyy(raw: str) -> datetime | None:
    if not raw:
        return None
    raw = raw.strip()
    for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            pass
    return None


def parse_date(raw: str, year_hint: int | None = None) -> datetime | None:
    """Supporte '31.10' et '05.11.21'."""
    if not raw:
        return None

    raw = raw.strip()

    if len(raw) == 5 and raw[2] in (".", "/"):
        if year_hint is None:
            year_hint = datetime.now().year
        sep = raw[2]
        try:
            return datetime.strptime(f"{raw}{sep}{year_hint}", f"%d{sep}%m{sep}%Y")
        except ValueError:
            return None

    for fmt in ("%d.%m.%y", "%d.%m.%Y", "%d/%m/%y", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue

    return None


def format_date_ddmmyy(dt: datetime) -> str:
    return dt.strftime("%d/%m/%y")


def parse_amount(raw: str | None) -> float | None:
    if not raw:
        return None

    # Generic parser used across existing modules.
    txt = str(raw).replace("\u20ac", "").replace(" ", "").replace("\u202f", "")
    txt = txt.replace(",", ".")

    try:
        return float(txt)
    except ValueError:
        return None
