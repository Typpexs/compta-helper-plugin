from datetime import date
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from compta_helper_mcp import lot as module_lot
from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.ecritures import Ligne
from compta_helper_mcp.lot import Atelier, Lot, lister_pdf
from compta_helper_mcp.natif import ResultatFichier


@pytest.fixture
def copies(monkeypatch):
    vus: list[str] = []
    monkeypatch.setattr(module_lot, "copier", vus.append)
    return vus


def _pdf_vide(chemin: Path) -> Path:
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    pdf.save(chemin)
    return chemin


def _piece(montant: str, compte: str = "471000") -> list[Ligne]:
    m = Decimal(montant)
    return [Ligne(date(2026, 12, 1), "512000", "x", m, Decimal(0)),
            Ligne(date(2026, 12, 1), compte, "x", Decimal(0), m)]


def _resultat(chemin: Path, statut: str, *pieces) -> ResultatFichier:
    return ResultatFichier(chemin=chemin, type_document="releve", banque="bnp", source="parser",
                           statut=statut, pieces=list(pieces), controle="totaux contrôlés")


def test_lister_pdf(tmp_path):
    (tmp_path / "b.pdf").write_bytes(b"x")
    (tmp_path / "a.PDF").write_bytes(b"x")
    (tmp_path / "Thumbs.db").write_bytes(b"x")
    (tmp_path / "export.xlsx").write_bytes(b"x")
    (tmp_path / "sous").mkdir()
    (tmp_path / "sous" / "c.pdf").write_bytes(b"x")
    assert [p.name for p in lister_pdf(tmp_path)] == ["a.PDF", "b.pdf"]
    assert lister_pdf(tmp_path / "b.pdf") == [tmp_path / "b.pdf"]
    with pytest.raises(ValueError, match="introuvable"):
        lister_pdf(tmp_path / "absent")
    with pytest.raises(ValueError, match="PDF"):
        lister_pdf(tmp_path / "export.xlsx")


def test_traiter_dossier_heterogene(tmp_path, copies):
    _pdf_vide(tmp_path / "a.PDF")
    (tmp_path / "b.txt").write_text("x")
    (tmp_path / "sous").mkdir()
    _pdf_vide(tmp_path / "sous" / "c.pdf")
    (tmp_path / "d.pdf").write_bytes(b"pas un pdf")
    r = Atelier().traiter([tmp_path], "auto", Comptes())
    assert [f["fichier"] for f in r["fichiers"]] == ["a.PDF", "d.pdf"]
    assert all(f["statut"] == "a_lire" for f in r["fichiers"])
    assert r["a_lire"] == [str(tmp_path / "a.PDF"), str(tmp_path / "d.pdf")]
    assert copies == []


def test_traiter_dossier_accents(tmp_path):
    d = tmp_path / "Comptabilité" / "LCR"
    d.mkdir(parents=True)
    _pdf_vide(d / "LCR_Crédit_Agricole_01.pdf")
    r = Atelier().traiter([d], "lcr", Comptes())
    assert r["fichiers"][0]["fichier"] == "LCR_Crédit_Agricole_01.pdf"


def test_finaliser_numerote_sur_le_lot(tmp_path, copies):
    atelier = Atelier()
    atelier.lot = Lot(Comptes(), [
        _resultat(tmp_path / "r1.pdf", "ok", _piece("10"), _piece("20")),
        _resultat(tmp_path / "x.pdf", "exclu", _piece("99")),
        _resultat(tmp_path / "r2.pdf", "force", _piece("5")),
        _resultat(tmp_path / "v.pdf", "vide"),
    ])
    r = atelier.finaliser(tmp_path, False)
    texte = (tmp_path / Path(r["fichier_acd"]).name).read_bytes().decode("utf-8")
    assert copies == [texte]
    assert [l.split("\t")[1] for l in texte.splitlines()] == ["1", "1", "2", "2", "3", "3"]
    assert "99.00" not in texte
    assert (r["lignes"], r["total_debit"], r["total_credit"]) == (6, "35.00", "35.00")
    assert r["exclus"] == ["x.pdf"] and r["forces"] == ["r2.pdf"]
    assert Path(r["fichier_acd"]).name.startswith("ecritures_acd_")
    assert not (tmp_path / Path(r["fichier_acd"]).name).read_bytes().startswith(b"\xef\xbb\xbf")


def test_finaliser_refuse_si_en_attente(tmp_path, copies):
    atelier = Atelier()
    atelier.lot = Lot(Comptes(), [_resultat(tmp_path / "s.pdf", "a_lire"),
                                  _resultat(tmp_path / "r.pdf", "ok", _piece("1"))])
    with pytest.raises(ValueError, match="s.pdf"):
        atelier.finaliser(tmp_path, False)
    r = atelier.finaliser(tmp_path, True)
    assert r["exclus"] == ["s.pdf"] and len(copies) == 1


def test_ajouter_remplace_un_fichier_du_lot(tmp_path, copies):
    atelier = Atelier()
    atelier.lot = Lot(Comptes(), [_resultat(tmp_path / "s.pdf", "a_lire")])
    r = atelier.ajouter(_resultat(tmp_path / "s.pdf", "ok", _piece("1")))
    assert r["a_lire"] == [] and r["fichiers"][0]["statut"] == "ok"
    # un PDF glissé dans le chat, inconnu du lot, s'y ajoute
    atelier.ajouter(_resultat(Path("glisse.pdf"), "ok", _piece("2")))
    assert [f["fichier"] for f in atelier.lot.resume()["fichiers"]] == ["s.pdf", "glisse.pdf"]


def test_dossier_de_sortie_par_defaut(tmp_path, copies, monkeypatch):
    atelier = Atelier()
    atelier.lot = Lot(Comptes(), [_resultat(tmp_path / "r.pdf", "ok", _piece("1"))])
    (tmp_path / "r.pdf").write_bytes(b"x")
    assert Path(atelier.finaliser(None, False)["fichier_acd"]).parent == tmp_path
    monkeypatch.setattr(module_lot.Path, "home", lambda: tmp_path / "maison")
    atelier.lot = Lot(Comptes(), [_resultat(Path("glisse.pdf"), "ok", _piece("1"))])
    sortie = Path(atelier.finaliser(None, False)["fichier_acd"]).parent
    assert sortie == tmp_path / "maison" / "Downloads"


def test_ordre_appels(tmp_path, copies):
    atelier = Atelier()
    with pytest.raises(ValueError, match="aucun lot"):
        atelier.finaliser(None, False)
    with pytest.raises(ValueError, match="aucun lot finalisé"):
        atelier.recopier(None)
    with pytest.raises(ValueError, match="aucun lot"):
        atelier.ajouter(_resultat(tmp_path / "s.pdf", "ok"))
    atelier.lot = Lot(Comptes(), [_resultat(tmp_path / "r.pdf", "ok", _piece("1"))])
    r = atelier.finaliser(tmp_path, False)
    with pytest.raises(ValueError, match="aucun lot ouvert"):
        atelier.finaliser(tmp_path, False)
    assert atelier.recopier(None)["lignes"] == 2 and copies[-1] == copies[0]
    copies.clear()
    assert Atelier().recopier(Path(r["fichier_acd"]))["lignes"] == 2 and len(copies) == 1
    atelier.lot = Lot(Comptes(), [])
    _pdf_vide(tmp_path / "n.pdf")
    r = atelier.traiter([tmp_path / "n.pdf"], "auto", Comptes(), lot_ouvert="remplacer")
    assert r["lot_precedent_remplace"] is True
