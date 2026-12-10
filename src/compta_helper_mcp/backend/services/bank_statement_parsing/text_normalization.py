# Copié de backend-compta-helper 20ff72d — ne pas modifier à la main,
# relancer scripts/sync_backend.py
"""Text repairs that have to happen before a line is reduced to ASCII.

`_normalize_ascii` decomposes and then drops everything outside ASCII, which is
what makes the rest of the parsing predictable. A minus sign is collateral
damage there: statements print the sign of a debit with a real minus or a dash
just as often as with a hyphen, and dropping it leaves an unsigned amount that
reads as a credit. So the folding happens first, while the character is still
there.
"""

from __future__ import annotations


# U+2212 MINUS SIGN, U+2013 EN DASH, U+2014 EM DASH. NFKD leaves all three
# alone, so nothing downstream can recover them.
_DASHES = str.maketrans({"\u2212": "-", "\u2013": "-", "\u2014": "-"})


def fold_unicode_dashes(text: str) -> str:
    """Turn the dashes OCR returns for a printed minus into an ASCII hyphen."""
    return (text or "").translate(_DASHES)
