from datetime import date
from decimal import Decimal

from compta_helper_mcp.acd import lignes_acd, serialiser
from compta_helper_mcp.ecritures import Ligne


def test_format_exact():
    p = [
        Ligne(date(2026, 12, 1), "512000", "VIR SEPA", Decimal("10"), Decimal("0")),
        Ligne(date(2026, 12, 1), "471000", "VIR SEPA", Decimal("0"), Decimal("10")),
    ]
    assert serialiser(lignes_acd([p, p], premiere_piece=7)) == (
        "01/12/2026\t7\t512000\tVIR SEPA\t\t10.00\t0.00\r\n"
        "01/12/2026\t7\t471000\tVIR SEPA\t\t0.00\t10.00\r\n"
        "01/12/2026\t8\t512000\tVIR SEPA\t\t10.00\t0.00\r\n"
        "01/12/2026\t8\t471000\tVIR SEPA\t\t0.00\t10.00\r\n"
    )


def test_premiere_piece_par_defaut_et_lot_vide():
    p = [Ligne(date(2026, 1, 2), "471000", "x", Decimal("1.5"), Decimal("0"))]
    assert lignes_acd([p])[0][:2] == ["02/01/2026", "1"]
    assert serialiser(lignes_acd([])) == ""


def test_libelle_caracteres_speciaux():
    ligne = Ligne(date(2026, 1, 2), "471000", 'A\tB\nC;"D"', Decimal("1"), Decimal("0"))
    [texte] = serialiser(lignes_acd([[ligne]])).split("\r\n")[:-1]
    colonnes = texte.split("\t")
    assert colonnes[3] == 'A B C;"D"' and len(colonnes) == 7


def test_pas_de_bom():
    assert not serialiser([["a"]]).encode("utf-8").startswith(b"\xef\xbb\xbf")
