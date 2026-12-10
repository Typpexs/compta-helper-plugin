"""Le texte qu'ACD accepte en collage ou en import.

Repris de backend-compta-helper statement_exports/acd.py : une ligne par
écriture, colonnes séparées par une tabulation, pas d'en-tête, pas de
guillemets, CRLF, UTF-8 sans BOM.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from compta_helper_mcp.ecritures import Piece

SEPARATEUR = "\t"
FIN_DE_LIGNE = "\r\n"
FORMAT_DATE = "%d/%m/%Y"

# Une tabulation ou un saut de ligne dans un libellé ferait une colonne ou une
# écriture de plus.
_CONTROLE = {code: " " for code in (*range(0x00, 0x20), 0x7F)}


def lignes_acd(pieces: Iterable[Piece], premiere_piece: int = 1) -> list[list[str]]:
    """Colonnes ACD : date, pièce, compte, libellé, ext, débit, crédit."""
    rows: list[list[str]] = []
    for numero, piece in enumerate(pieces, start=premiere_piece):
        for ligne in piece:
            rows.append(
                [
                    ligne.date.strftime(FORMAT_DATE),
                    str(numero),
                    ligne.compte,
                    ligne.libelle,
                    ligne.ext,
                    f"{ligne.debit:.2f}",
                    f"{ligne.credit:.2f}",
                ]
            )
    return rows


def serialiser(rows: Iterable[Sequence[str]]) -> str:
    return "".join(
        SEPARATEUR.join(str(champ).translate(_CONTROLE) for champ in row) + FIN_DE_LIGNE
        for row in rows
    )
