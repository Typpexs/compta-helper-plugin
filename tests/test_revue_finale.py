"""Corrections issues de la relecture finale de la branche."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from compta_helper_mcp import lot as module_lot
from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.detection import type_auto
from compta_helper_mcp.ecritures import Ligne
from compta_helper_mcp.lot import Atelier, Lot
from compta_helper_mcp.natif import ResultatFichier
from compta_helper_mcp.repli import (
    EffetLu,
    LcrLue,
    OperationLue,
    ReleveLu,
    RemiseLue,
    montant,
    pieces_lcr,
    pieces_releve,
)

PDF = Path("scan.pdf")


@pytest.fixture
def copies(monkeypatch):
    vus: list[str] = []
    monkeypatch.setattr(module_lot, "copier", vus.append)
    return vus


def _pdf(chemin: Path) -> Path:
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    pdf.save(chemin)
    return chemin


def _remise(total):
    return LcrLue(remises=[RemiseLue(date_reglement="01/12/2026", total=total,
                                     effets=[EffetLu(tireur="A", montant="100,00")])])


def test_lcr_lue_un_centime_d_ecart_est_exclue():
    assert pieces_lcr(_remise("100,01"), Comptes(), PDF, False).statut == "exclu"


def test_lcr_lue_forcee_reste_equilibree():
    r = pieces_lcr(_remise("100,01"), Comptes(), PDF, True)
    piece = r.pieces[0]
    assert r.statut == "force" and sum(l.debit for l in piece) == sum(l.credit for l in piece)


def test_plus_de_deux_decimales_refuse():
    for texte in ("12,345", "0,005", "1.234"):
        with pytest.raises(ValueError, match="décimales"):
            montant(texte)
    assert montant("1.234,50") == Decimal("1234.50")


def test_solde_debiteur_accepte():
    lu = ReleveLu(operations=[OperationLue(date="01/12/2026", libelle="CB", debit="10")],
                  solde_debut="-5,00", solde_fin="-15,00")
    assert pieces_releve(lu, Comptes(), PDF, False).statut == "ok"


def test_auto_ne_prend_pas_un_releve_pour_une_lcr():
    releve = "credit mutuel releve de compte ancien solde prlv carte debit differe remise cheque tireur"
    assert type_auto(releve) == "releve"
    assert type_auto("ccf releve carte debit differe total a debiter") == "lcr"
    assert type_auto("lcl releve de lettres de change nom du tireur ancien solde") == "lcr"


def test_traiter_refuse_si_un_lot_est_ouvert(tmp_path):
    a = _pdf(tmp_path / "a.pdf")
    b = _pdf(tmp_path / "b.pdf")
    atelier = Atelier()
    atelier.traiter([a], "auto", Comptes())
    with pytest.raises(ValueError, match="lot est déjà ouvert"):
        atelier.traiter([b], "auto", Comptes())
    r = atelier.traiter([b], "auto", Comptes(), lot_ouvert="ajouter")
    assert [f["fichier"] for f in r["fichiers"]] == ["a.pdf", "b.pdf"]
    r = atelier.traiter([b], "auto", Comptes(), lot_ouvert="remplacer")
    assert [f["fichier"] for f in r["fichiers"]] == ["b.pdf"] and r["lot_precedent_remplace"]


def test_un_meme_pdf_n_est_pris_qu_une_fois(tmp_path):
    a = _pdf(tmp_path / "a.pdf")
    r = Atelier().traiter([tmp_path, a, Path(str(a).upper())], "auto", Comptes())
    assert [f["fichier"] for f in r["fichiers"]] == ["a.pdf"]


def test_lot_vide_pour_un_pdf_glisse(copies, tmp_path):
    atelier = Atelier()
    r = atelier.traiter([], "releve", Comptes(banque="512100"))
    assert r["fichiers"] == []
    lu = ReleveLu(operations=[OperationLue(date="01/12/2026", libelle="CB", debit="10")],
                  total_debit="10", total_credit="0")
    atelier.ajouter(pieces_releve(lu, atelier.lot.comptes, Path("glisse.pdf"), False))
    assert atelier.finaliser(tmp_path, False)["lignes"] == 2 and "512100" in copies[0]


def _res(chemin, statut, *pieces):
    return ResultatFichier(chemin=chemin, type_document="releve", banque=None, source="parser",
                           statut=statut, pieces=list(pieces))


def test_nom_ambigu_refuse(tmp_path):
    atelier = Atelier()
    atelier.lot = Lot(Comptes(), [_res(tmp_path / "x" / "releve.pdf", "ok"),
                                  _res(tmp_path / "y" / "releve.pdf", "a_lire")])
    with pytest.raises(ValueError, match="plusieurs"):
        atelier.ajouter(_res(Path("releve.pdf"), "ok"))


def test_rien_a_copier(copies, tmp_path):
    atelier = Atelier()
    m = Decimal(1)
    piece = [Ligne(date(2026, 12, 1), "512000", "x", m, Decimal(0)),
             Ligne(date(2026, 12, 1), "471000", "x", Decimal(0), m)]
    atelier.lot = Lot(Comptes(), [_res(tmp_path / "e.pdf", "exclu", piece)])
    r = atelier.finaliser(tmp_path, False)
    assert r["presse_papier"] == "rien à copier" and copies == [] and r["fichier_acd"] is None


def test_dedoublonnage_lineaire(tmp_path, monkeypatch):
    for i in range(40):
        (tmp_path / f"f{i:02}.pdf").write_bytes(b"pas un pdf")
    appels = {"n": 0}
    vrai_resolve = Path.resolve

    def compte(self, *args, **kwargs):
        appels["n"] += 1
        return vrai_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", compte)
    r = Atelier().traiter([tmp_path], "lcr", Comptes())
    assert len(r["fichiers"]) == 40 and appels["n"] <= 100
