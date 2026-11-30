"""Tests de l'enchaînement (mission 6) avec des étapes factices."""
import pytest

from vigie.database import get_connection, init_db
from vigie.pipeline import ETAPES, executer


@pytest.fixture(autouse=True)
def base_de_test(tmp_path, monkeypatch):
    monkeypatch.setattr("vigie.database.DB_PATH", tmp_path / "test.db")
    init_db()


def lignes(requete, *parametres):
    with get_connection() as conn:
        return [dict(l) for l in conn.execute(requete, parametres)]


def test_une_etape_en_echec_n_arrete_pas_les_suivantes():
    lancees = []

    def reussit(nom):
        def etape(_execution):
            lancees.append(nom)
            return {"ok": True}
        return etape

    def echoue(_execution):
        lancees.append("b")
        raise ConnectionError("site injoignable")

    execution = executer(etapes=[("a", "A", reussit("a")), ("b", "B", echoue),
                                 ("c", "C", reussit("c"))])

    assert lancees == ["a", "b", "c"]          # c a tourné malgré l'échec de b
    etapes = lignes("SELECT nom, statut, erreur, duree_s FROM etapes WHERE execution=?", execution)
    assert [(e["nom"], e["statut"]) for e in etapes] == \
        [("a", "reussie"), ("b", "echec"), ("c", "reussie")]
    assert etapes[1]["erreur"] == "ConnectionError : site injoignable"
    assert all(e["duree_s"] >= 0 for e in etapes)
    assert lignes("SELECT statut FROM executions WHERE id=?", execution)[0]["statut"] == "partielle"


def test_execution_complete_reussie():
    execution = executer(etapes=[("a", "A", lambda _: {"n": 1})])
    assert lignes("SELECT statut, fin FROM executions WHERE id=?", execution)[0]["statut"] == "reussie"


def test_choix_des_etapes():
    lancees = []
    etapes = [(nom, nom, lambda _e, nom=nom: lancees.append(nom)) for nom in ("x", "y", "z")]
    executer(etapes=etapes, sans=["y"])
    executer(etapes=etapes, seulement=["z"])
    assert lancees == ["x", "z", "z"]


def test_ordre_des_etapes_de_la_vigie():
    """Collecte d'abord, rapport en dernier : chaque étape utilise les précédentes."""
    noms = [nom for nom, _, _ in ETAPES]
    assert noms == ["collecte", "espace", "captures", "telechargements", "commons",
                    "verifications", "rapport"]
