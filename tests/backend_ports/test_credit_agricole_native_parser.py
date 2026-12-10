"""Column reading rules of the Credit Agricole native parser.

The pages are built word by word so the geometry under test is explicit: the
parser reads amounts by column position, and these tests pin what happens when
a line carries a number outside those columns.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers import ca as ca_module
from compta_helper_mcp.backend.services.bank_statement_native_parsing.parsers.ca import (
    CreditAgricoleParser,
)

DATE_OP_X = 19.0
DATE_VALUE_X = 50.0
LABEL_X = 79.0
DEBIT_X = 436.0
CREDIT_X = 518.0


def _word(text: str, x0: float, top: float, *, width: float | None = None) -> dict[str, Any]:
    return {
        "text": text,
        "x0": x0,
        "x1": x0 + (width if width is not None else len(text) * 5.5),
        "top": top,
        "bottom": top + 9.0,
    }


def _line(top: float, items: list[tuple[str, float]]) -> list[dict[str, Any]]:
    return [_word(text, x0, top) for text, x0 in items]


class _FakePage:
    def __init__(self, words: list[dict[str, Any]]) -> None:
        self._words = words

    def extract_words(self) -> list[dict[str, Any]]:
        return list(self._words)

    def extract_text(self) -> str:
        lines: dict[float, list[dict[str, Any]]] = {}
        for word in self._words:
            lines.setdefault(round(float(word["top"]), 1), []).append(word)
        return "\n".join(
            " ".join(str(w["text"]) for w in sorted(words, key=lambda w: float(w["x0"])))
            for _top, words in sorted(lines.items())
        )


class _FakePdf:
    def __init__(self, pages: list[_FakePage]) -> None:
        self.pages = pages

    def __enter__(self) -> "_FakePdf":
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False


@pytest.fixture()
def statement_page(monkeypatch: pytest.MonkeyPatch):
    def _build(extra_lines: list[list[dict[str, Any]]]) -> CreditAgricoleParser:
        words = [
            *_line(80.0, [("DATE", 610.0)]),
            *_line(90.0, [("DATE", 300.0), ("D'ARRETE", 340.0), (":", 400.0),
                          ("30", 410.0), ("AVRIL", 425.0), ("2026", 460.0)]),
            *_line(100.0, [
                ("DATE", DATE_OP_X), ("OPE", 33.0),
                ("DATE", DATE_VALUE_X), ("VALEUR", 64.0),
                ("LIBELLE", LABEL_X), ("DES", 120.0), ("OPERATIONS", 140.0),
                ("DEBIT", DEBIT_X), ("CREDIT", CREDIT_X),
            ]),
        ]
        for line in extra_lines:
            words.extend(line)

        monkeypatch.setattr(ca_module.pdfplumber, "open", lambda _path: _FakePdf([_FakePage(words)]))
        return CreditAgricoleParser()

    return _build


def _bank_rows(parser: CreditAgricoleParser):
    frame = parser.parse_pdf("statement.pdf")
    return frame[frame["compte"].astype(str) == "512000"]


def test_a_conversion_detail_line_does_not_replace_the_operation_amount(statement_page) -> None:
    # A card paid in a foreign currency prints the original amount inside the
    # wording. It sits nowhere near the amount columns, so reading it as the
    # operation amount silently books the wrong figure and the statement stops
    # adding up.
    parser = statement_page([
        _line(120.0, [
            ("01.04", DATE_OP_X), ("02.04", DATE_VALUE_X),
            ("Carte", LABEL_X), ("A0000", 117.0), ("Marchand", 145.0), ("15/05", 239.0),
            ("210,00", 438.0),
        ]),
        _line(132.0, [
            ("Mt", LABEL_X), ("initial", 92.0), (":", 120.0), ("180,00", 130.0),
            ("XYZ-taux", 165.0), ("de", 210.0), ("change", 225.0), (":", 255.0),
            ("1", 262.0), ("XYZ=1,16666", 272.0), ("Eur", 340.0),
        ]),
        _line(160.0, [
            ("TOTAL", LABEL_X), ("DES", 120.0), ("OPERATIONS", 140.0), ("210,00", 438.0),
        ]),
    ])

    rows = _bank_rows(parser)

    assert len(rows) == 1
    # The 512000 leg mirrors the operation, so a debit reads on its credit side.
    assert Decimal(str(rows.iloc[0]["credit"])) == Decimal("210.00")
    assert parser.native_control_totals.debit_total == Decimal("210.00")


def test_an_amount_that_drifted_out_of_its_column_is_still_read(statement_page) -> None:
    # The counterpart: on the line that opens an operation, a lone amount that
    # missed its column is still the operation amount, and that rescue has to
    # keep working.
    parser = statement_page([
        _line(120.0, [
            ("01.04", DATE_OP_X), ("02.04", DATE_VALUE_X),
            ("Virement", LABEL_X), ("recu", 130.0),
            ("120,00", 390.0),
        ]),
    ])

    rows = _bank_rows(parser)

    assert len(rows) == 1
    assert Decimal(str(rows.iloc[0]["credit"])) == Decimal("120.00")


def test_a_continuation_amount_fills_an_operation_that_has_none(statement_page) -> None:
    # An amount printed in its column one line below the dates still belongs to
    # the operation above it.
    parser = statement_page([
        _line(120.0, [
            ("01.04", DATE_OP_X), ("02.04", DATE_VALUE_X),
            ("Prelevement", LABEL_X), ("Machin", 160.0),
        ]),
        _line(132.0, [
            ("reference", LABEL_X), ("interne", 140.0), ("75,40", 438.0),
        ]),
    ])

    rows = _bank_rows(parser)

    assert len(rows) == 1
    assert Decimal(str(rows.iloc[0]["credit"])) == Decimal("75.40")
