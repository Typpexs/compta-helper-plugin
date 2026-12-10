import pytest

from compta_helper_mcp.comptes import Comptes


def test_defauts():
    assert Comptes() == Comptes(attente="471000", pivot="472000", banque="512000")


def test_valider_nettoie_et_complete():
    c = Comptes.valider(None, "", " 512100 ", defaut=Comptes())
    assert c == Comptes(attente="471000", pivot="472000", banque="512100")


@pytest.mark.parametrize("valeur", ["512 100", "51210é", "512-100"])
def test_valider_refuse(valeur):
    with pytest.raises(ValueError, match="banque"):
        Comptes.valider(None, None, valeur, defaut=Comptes())
