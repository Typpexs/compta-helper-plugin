from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from compta_helper_mcp.backend.services.settlement_parsing import (
    GenericSettlementParser,
    SettlementInputNormalizer,
    SettlementParserRegistry,
    SettlementRow,
    detect_settlement_kind,
)


def _row(
    index: int,
    text: str,
    *,
    cells: list[str] | None = None,
    source_kind: str = "text_block",
    bbox: list[float] | None = None,
    polygon: list[list[float]] | None = None,
) -> SettlementRow:
    return SettlementRow(
        page=1,
        row_index=index,
        source_kind=source_kind,
        text=text,
        cells=cells or [text],
        bbox=bbox,
        polygon=polygon,
    )


def _token(index: int, text: str, *, x: float, base_y: float, width: float = 120.0) -> SettlementRow:
    slope = 0.05
    top_left_y = base_y + slope * x
    top_right_y = base_y + slope * (x + width)
    polygon = [
        [x, top_left_y],
        [x + width, top_right_y],
        [x + width, top_right_y + 12.0],
        [x, top_left_y + 12.0],
    ]
    return _row(
        index,
        text,
        source_kind="rec_text",
        bbox=[x, top_left_y, x + width, top_right_y + 12.0],
        polygon=polygon,
    )


def test_detector_distinguishes_lcr_and_deferred_card_settlements() -> None:
    assert detect_settlement_kind([_row(0, "RELEVE DE LETTRES DE CHANGE")]) == "lcr"
    assert detect_settlement_kind([_row(0, "AVIS DE DEBIT DIFFERE CARTE")]) == "card_deferred"
    assert detect_settlement_kind([_row(0, "DOCUMENT SANS REGLEMENT")]) is None


def test_registry_uses_specialized_parser_and_generic_fallback() -> None:
    generic = GenericSettlementParser()
    specialized = object()
    registry = SettlementParserRegistry(generic_parser=generic, specialized={"known_bank": specialized})

    assert registry.resolve("known_bank") is specialized
    assert registry.resolve("unknown_bank") is generic
    assert registry.resolve(None) is generic


def test_input_normalizer_preserves_v6_geometry_and_reconstructs_text_lines() -> None:
    raw_result = [
        {
            "ocr_layout": {
                "tokens": [
                    {
                        "text": "DATE DE DEBIT",
                        "bbox": [10, 20, 130, 32],
                        "rec_poly": [[10, 20], [130, 20], [130, 32], [10, 32]],
                        "score": 0.99,
                    },
                    {
                        "text": "15/02/2026",
                        "bbox": [150, 20, 240, 32],
                        "rec_poly": [[150, 20], [240, 20], [240, 32], [150, 32]],
                        "score": 0.98,
                    },
                ]
            }
        }
    ]

    rows = SettlementInputNormalizer().normalize_ocr(raw_result)

    tokens = [row for row in rows if row.source_kind == "rec_text"]
    lines = [row for row in rows if row.source_kind == "ocr_text_line"]
    assert tokens[0].polygon == [[10.0, 20.0], [130.0, 20.0], [130.0, 32.0], [10.0, 32.0]]
    assert tokens[0].score == 0.99
    assert [line.text for line in lines] == ["DATE DE DEBIT 15/02/2026"]


def test_input_normalizer_converts_pdf_words_to_tokens_and_text_lines() -> None:
    rows = SettlementInputNormalizer().normalize_pdf_words(
        [
            [
                {"text": "TOTAL", "x0": 10, "top": 40, "x1": 70, "bottom": 52},
                {"text": "10,25", "x0": 100, "top": 40, "x1": 150, "bottom": 52},
            ]
        ]
    )

    assert [(row.source_kind, row.text) for row in rows] == [
        ("native_word", "TOTAL"),
        ("native_word", "10,25"),
        ("native_text_line", "TOTAL 10,25"),
    ]


def test_generic_parser_reads_table_candidate_with_optional_reference() -> None:
    rows = [
        _row(0, "AVIS DE DEBIT DIFFERE CARTE"),
        _row(1, "DATE DE DEBIT | 15/02/2026", cells=["DATE DE DEBIT", "15/02/2026"], source_kind="table_html"),
        _row(2, "NOMBRE D OPERATIONS | 2", cells=["NOMBRE D OPERATIONS", "2"], source_kind="table_html"),
        _row(3, "LIBELLE | REFERENCE | MONTANT", cells=["LIBELLE", "REFERENCE", "MONTANT"], source_kind="table_html"),
        _row(4, "ALPHA SERVICES | INV-001 | 10,25", cells=["ALPHA SERVICES", "INV-001", "10,25"], source_kind="table_html"),
        _row(5, "BETA MARKET | | 20,75", cells=["BETA MARKET", "", "20,75"], source_kind="table_html"),
        _row(6, "TOTAL A DEBITER | 31,00", cells=["TOTAL A DEBITER", "31,00"], source_kind="table_html"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.date == date(2026, 2, 15)
    assert outcome.total == Decimal("31.00")
    assert outcome.printed_item_count == 2
    assert [(item.label, item.reference, item.amount) for item in outcome.items] == [
        ("ALPHA SERVICES", "INV-001", Decimal("10.25")),
        ("BETA MARKET", "", Decimal("20.75")),
    ]
    assert outcome.confidence >= 0.9


def test_generic_parser_reconstructs_inclined_geometry_from_amount_anchors() -> None:
    rows = [
        _token(0, "RELEVE LCR", x=60, base_y=20, width=180),
        _token(1, "DATE DE REGLEMENT 15/02/2026", x=60, base_y=45, width=300),
        _token(2, "2 EFFETS", x=60, base_y=70, width=140),
        _token(3, "LIBELLE", x=100, base_y=100),
        _token(4, "REFERENCE", x=400, base_y=100),
        _token(5, "MONTANT", x=700, base_y=100),
        _token(6, "ALPHA SERVICES", x=100, base_y=145, width=190),
        _token(7, "INV-001", x=400, base_y=145),
        _token(8, "10,25", x=700, base_y=145),
        _token(9, "BETA MARKET", x=100, base_y=190, width=180),
        _token(10, "20,75", x=700, base_y=190),
        _token(11, "TOTAL A PAYER", x=480, base_y=235, width=180),
        _token(12, "31,00", x=700, base_y=235),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.total == Decimal("31.00")
    assert [(item.label, item.reference, item.amount) for item in outcome.items] == [
        ("ALPHA SERVICES", "INV-001", Decimal("10.25")),
        ("BETA MARKET", "", Decimal("20.75")),
    ]


def test_generic_parser_reads_headerless_text_and_does_not_invent_references() -> None:
    rows = [
        _row(0, "RELEVE LCR"),
        _row(1, "DATE DE REGLEMENT : 15/02/2026"),
        _row(2, "2 EFFETS"),
        _row(3, "ALPHA SERVICES 10,25"),
        _row(4, "BETA MARKET 20,75"),
        _row(5, "TOTAL DU RELEVE 31,00"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert [item.reference for item in outcome.items] == ["", ""]
    assert [item.label for item in outcome.items] == ["ALPHA SERVICES", "BETA MARKET"]


def test_generic_parser_attaches_multiline_label_to_the_next_amount_line() -> None:
    rows = [
        _row(0, "AVIS DE DEBIT DIFFERE CARTE"),
        _row(1, "DATE DE DEBIT : 15/02/2026"),
        _row(2, "1 OPERATION"),
        _row(3, "ALPHA SERVICES"),
        _row(4, "CENTRE VILLE MONTANT 10,25"),
        _row(5, "TOTAL A DEBITER 10,25"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.items[0].label == "ALPHA SERVICES CENTRE VILLE"
    assert outcome.items[0].reference == ""


def test_generic_parser_uses_card_transaction_markers_and_textual_debit_date() -> None:
    rows = [
        _row(0, "RELEVE CARTE A DEBIT DIFFERE"),
        _row(1, "01/02 CARTE 02/02 ALPHA SERVICES 10,25"),
        _row(2, "PORTEUR 0001 CONTREVALEUR 10,25"),
        _row(3, "03/02 CARTE 04/02 BETA MARKET 20,75"),
        _row(4, "PORTEUR 0002 CONTREVALEUR 20,75"),
        _row(5, "TOTALDESMOUVEMENTS 31,00"),
        _row(6, "TOTALDESMOUVEMENTSAU 15 FEVRIER 2026 31,00"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.date == date(2026, 2, 15)
    assert outcome.total == Decimal("31.00")
    assert [(item.label, item.amount) for item in outcome.items] == [
        ("ALPHA SERVICES", Decimal("10.25")),
        ("BETA MARKET", Decimal("20.75")),
    ]


def test_generic_parser_prefers_explicit_eur_countervalue_for_card_item() -> None:
    rows = [
        _row(0, "RELEVE CARTE A DEBIT DIFFERE"),
        _row(1, "01/02 CARTE 02/02 ALPHA SERVICES 10,25"),
        _row(2, "PORTEUR 0001 CONTREVALEUR (EUR 12,30"),
        _row(3, "TOTALDESMOUVEMENTSAU 15 FEVRIER 2026 12,30"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.items[0].label == "ALPHA SERVICES"
    assert outcome.items[0].amount == Decimal("12.30")


def test_generic_parser_deduplicates_same_item_exposed_by_table_and_text() -> None:
    rows = [
        _row(0, "RELEVE LCR DATE DE REGLEMENT 15/02/2026"),
        _row(1, "1 EFFET"),
        _row(2, "LIBELLE | REFERENCE | MONTANT", cells=["LIBELLE", "REFERENCE", "MONTANT"], source_kind="table_html"),
        _row(3, "ALPHA SERVICES | INV-001 | 10,25", cells=["ALPHA SERVICES", "INV-001", "10,25"], source_kind="table_html"),
        _row(4, "TOTAL DU RELEVE | 10,25", cells=["TOTAL DU RELEVE", "10,25"], source_kind="table_html"),
        _row(5, "ALPHA SERVICES INV-001 10,25"),
        _row(6, "TOTAL DU RELEVE 10,25"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert len(outcome.items) == 1
    assert outcome.items[0].amount == Decimal("10.25")


def test_generic_parser_selects_the_balancing_documentary_total() -> None:
    rows = [
        _row(0, "RELEVE LCR"),
        _row(1, "DATE DE REGLEMENT 15/02/2026"),
        _row(2, "2 EFFETS"),
        _row(3, "ALPHA SERVICES 10,25"),
        _row(4, "TOTAL INTERMEDIAIRE 10,25"),
        _row(5, "BETA MARKET 20,75"),
        _row(6, "TOTAL A PAYER 31,00"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.total == Decimal("31.00")
    assert [item.amount for item in outcome.items] == [Decimal("10.25"), Decimal("20.75")]


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (["RELEVE LCR", "1 EFFET", "ALPHA 10,25", "TOTAL 10,25"], "date"),
        (["RELEVE LCR", "DATE DE REGLEMENT 15/02/2026", "1 EFFET", "ALPHA 10,25"], "total"),
        (
            ["RELEVE LCR", "DATE DE REGLEMENT 15/02/2026", "1 EFFET", "ALPHA 10,25", "TOTAL 11,25"],
            "sum",
        ),
        (
            ["RELEVE LCR", "DATE DE REGLEMENT 15/02/2026", "2 EFFETS", "ALPHA 10,25", "TOTAL 10,25"],
            "count",
        ),
        (
            ["RELEVE LCR", "DATE DE REGLEMENT 15/02/2026", "1 EFFET", "ALPHA -10,25", "TOTAL 10,25"],
            "positive",
        ),
    ],
)
def test_generic_parser_rejects_incomplete_or_incoherent_candidates(rows: list[str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        GenericSettlementParser().parse([_row(index, text) for index, text in enumerate(rows)])

def test_generic_settlement_parser_returns_empty_outcome_for_zero_total_and_zero_count() -> None:
    rows = [
        _row(0, "AVIS DE DEBIT DIFFERE CARTE"),
        _row(1, "DATE DE DEBIT 15/02/2026"),
        _row(2, "0 OPERATION"),
        _row(3, "TOTAL A DEBITER 0,00"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.items == []
    assert outcome.total == Decimal("0.00")
    assert outcome.printed_item_count == 0
    assert outcome.date == date(2026, 2, 15)


def test_generic_settlement_parser_returns_empty_outcome_for_zero_total_without_count() -> None:
    rows = [
        _row(0, "RELEVE DE LETTRES DE CHANGE"),
        _row(1, "DATE DE REGLEMENT 10/03/2026"),
        _row(2, "TOTAL A PAYER 0,00"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.items == []
    assert outcome.total == Decimal("0.00")


def test_generic_settlement_parser_returns_empty_outcome_for_zero_count_without_total() -> None:
    rows = [
        _row(0, "AVIS DE DEBIT DIFFERE CARTE"),
        _row(1, "DATE DE DEBIT 15/02/2026"),
        _row(2, "0 OPERATIONS"),
    ]

    outcome = GenericSettlementParser().parse(rows)

    assert outcome.items == []
    assert outcome.total == Decimal("0.00")
    assert outcome.printed_item_count == 0


def test_generic_settlement_parser_rejects_zero_total_when_positive_items_are_present() -> None:
    rows = [
        _row(0, "AVIS DE DEBIT DIFFERE CARTE"),
        _row(1, "DATE DE DEBIT 15/02/2026"),
        _row(2, "ALPHA SERVICES 10,25"),
        _row(3, "TOTAL A DEBITER 0,00"),
    ]

    with pytest.raises(ValueError):
        GenericSettlementParser().parse(rows)


def test_generic_settlement_parser_still_requires_total_without_empty_evidence() -> None:
    rows = [
        _row(0, "AVIS DE DEBIT DIFFERE CARTE"),
        _row(1, "DATE DE DEBIT 15/02/2026"),
    ]

    with pytest.raises(ValueError, match="total not found"):
        GenericSettlementParser().parse(rows)
