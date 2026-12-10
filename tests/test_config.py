from pathlib import Path

from compta_helper_mcp.comptes import Comptes
from compta_helper_mcp.config import comptes_par_defaut, dossier_sortie


def test_placeholder_non_remplace_donne_le_defaut(monkeypatch):
    monkeypatch.setenv("COMPTA_COMPTE_BANQUE", "${user_config.compte_banque}")
    monkeypatch.setenv("COMPTA_COMPTE_ATTENTE", "  ")
    monkeypatch.delenv("COMPTA_COMPTE_PIVOT", raising=False)
    assert comptes_par_defaut() == Comptes()


def test_valeurs_configurees(monkeypatch):
    monkeypatch.setenv("COMPTA_COMPTE_BANQUE", "512100")
    monkeypatch.setenv("COMPTA_COMPTE_PIVOT", "472100")
    assert comptes_par_defaut() == Comptes(banque="512100", pivot="472100")


def test_dossier_sortie(monkeypatch, tmp_path):
    monkeypatch.setenv("COMPTA_DOSSIER_SORTIE", "${user_config.dossier_sortie}")
    assert dossier_sortie() is None
    monkeypatch.setenv("COMPTA_DOSSIER_SORTIE", str(tmp_path))
    assert dossier_sortie() == Path(tmp_path)
