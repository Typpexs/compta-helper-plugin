from datetime import date
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.repli import (
    EffetLu,
    LcrLue,
    OperationLue,
    ReleveLu,
    RemiseLue,
    date_lue,
    montant,
    pages_en_images,
    pieces_lcr,
    pieces_releve,
)

PDF = Path("scan.pdf")


def test_montants_claude():
    assert montant("1 234,56") == Decimal("1234.56")
    assert montant("1234.56") == Decimal("1234.56")
    assert montant("1 234,56 €") == Decimal("1234.56")
    assert montant("1.234,56") == Decimal("1234.56")
    with pytest.raises(ValueError):
        montant("-12,00")
    with pytest.raises(ValueError):
        montant("1.234,56,7")
    with pytest.raises(ValueError):
        montant("douze")


def test_debit_et_credit_sur_la_meme_operation_refuse():
    lu = ReleveLu(operations=[OperationLue(date="01/12/2026", libelle="x", debit="10", credit="5")])
    with pytest.raises(ValueError, match="opération 1"):
        pieces_releve(lu, Comptes(), PDF, False)


def test_dates_lues():
    assert date_lue("01/12/2026") == date(2026, 12, 1)
    assert date_lue("01/12/26") == date(2026, 12, 1)
    assert date_lue("2026-12-01") == date(2026, 12, 1)
    with pytest.raises(ValueError):
        date_lue("31/02/2026")


def _releve(**totaux):
    return ReleveLu(
        operations=[
            OperationLue(date="01/12/2026", libelle="CB", debit="10,00"),
            OperationLue(date="02/12/2026", libelle="VIR", credit="25,00"),
        ],
        **totaux,
    )


def test_releve_lu_controle_ok():
    r = pieces_releve(_releve(total_debit="10,00", total_credit="25,00"), Comptes(), PDF, False)
    assert (r.statut, r.source, r.type_document) == ("ok", "claude", "releve")
    assert [(l.compte, l.debit, l.credit) for l in r.pieces[0]] == [
        ("512000", 0, Decimal("10.00")), ("471000", Decimal("10.00"), 0)]
    assert [(l.compte, l.debit, l.credit) for l in r.pieces[1]] == [
        ("512000", Decimal("25.00"), 0), ("471000", 0, Decimal("25.00"))]
    assert r.pieces[0][0].libelle == "CB" and "contrôlés" in r.controle


def test_releve_lu_controle_par_les_soldes():
    r = pieces_releve(_releve(solde_debut="100", solde_fin="115"), Comptes(), PDF, False)
    assert r.statut == "ok"


def test_releve_lu_ecart_exclu_puis_force():
    r = pieces_releve(_releve(total_debit="11,00", total_credit="25,00"), Comptes(), PDF, False)
    assert r.statut == "exclu" and "écart" in r.controle and len(r.pieces) == 2
    assert pieces_releve(_releve(total_debit="11", total_credit="25"), Comptes(), PDF, True).statut == "force"


def test_releve_lu_sans_totaux_exclu():
    r = pieces_releve(_releve(), Comptes(), PDF, False)
    assert r.statut == "exclu" and "aucun total" in r.controle


def test_lcr_lue():
    lu = LcrLue(remises=[RemiseLue(date_reglement="01/12/2026", total="15,00", effets=[
        EffetLu(tireur="PHARMA A", reference="F1", montant="10,00"),
        EffetLu(tireur="PHARMA B", montant="5,00")])])
    r = pieces_lcr(lu, Comptes(), PDF, False)
    assert (r.statut, r.type_document) == ("ok", "lcr") and len(r.pieces) == 1
    assert [(l.compte, l.libelle, l.debit, l.credit) for l in r.pieces[0]] == [
        ("471000", "LCR PHARMA A F1", Decimal("10.00"), 0),
        ("471000", "LCR PHARMA B", Decimal("5.00"), 0),
        ("472000", "LCR TOTAL 01/12/2026", 0, Decimal("15.00")),
    ]


def test_lcr_lue_ecart_et_total_absent():
    effets = [EffetLu(tireur="A", montant="10")]
    ecart = LcrLue(remises=[RemiseLue(date_reglement="01/12/2026", total="10,02", effets=effets)])
    assert pieces_lcr(ecart, Comptes(), PDF, False).statut == "exclu"
    tolere = LcrLue(remises=[RemiseLue(date_reglement="01/12/2026", total="10,01", effets=effets)])
    assert pieces_lcr(tolere, Comptes(), PDF, False).statut == "exclu"
    sans = LcrLue(remises=[RemiseLue(date_reglement="01/12/2026", total=None, effets=effets)])
    assert pieces_lcr(sans, Comptes(), PDF, False).statut == "exclu"
    force = pieces_lcr(sans, Comptes(), PDF, True)
    assert force.statut == "force" and force.pieces[0][-1].credit == Decimal(10)


def test_pages_en_images(tmp_path):
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    pdf.new_page(595, 842)
    chemin = tmp_path / "scan é.pdf"
    pdf.save(chemin)
    images = pages_en_images(chemin, None)
    assert len(images) == 2 and all(i.startswith(b"\x89PNG") for i in images)
    assert len(pages_en_images(chemin, [2])) == 1
    with pytest.raises(ValueError, match="page"):
        pages_en_images(chemin, [3])
