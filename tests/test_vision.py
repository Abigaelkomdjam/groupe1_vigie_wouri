"""Tests de la partie optionnelle (modèle de vision), sans Ollama : réponses simulées."""
import json

import httpx2
import pytest
from PIL import Image

from vigie.database import get_connection, init_db
from vigie.vision import analyser

JOUR = "2026-11-30"


@pytest.fixture(autouse=True)
def base(tmp_path, monkeypatch):
    monkeypatch.setattr("vigie.database.DB_PATH", tmp_path / "test.db")
    init_db()
    with get_connection() as conn:
        for annonce in ("A0028", "A0037"):
            capture = tmp_path / f"{annonce}.png"
            Image.new("RGB", (100, 80), "orange").save(capture)
            conn.execute("INSERT INTO captures (annonce, chemin, date) VALUES (?, ?, ?)",
                         (annonce, str(capture), JOUR))
        # La Vigie (OCR) a trouvé un écart de prix sur A0028.
        conn.execute("INSERT INTO verifications VALUES ('A0028', 19500, 17500, -2000, 'ecart_prix', ?)",
                     (JOUR,))


def faux_ollama(reponses):
    """reponses : liste de contenus renvoyés par le modèle, dans l'ordre."""
    suite = iter(reponses)
    return httpx2.MockTransport(lambda request: httpx2.Response(
        200, json={"message": {"content": next(suite)}}))


def test_le_modele_trompe_ne_change_pas_le_statut():
    """Une photo piège pousse le modèle à dire que le prix est le bon :
    la Vigie enregistre son avis, mais le statut de l'annonce ne bouge pas."""
    trompe = json.dumps({"titre": "Le fleuve du quartier", "prix_affiche": 19500,
                         "bandeau_promo": False, "personne_presente": False})
    analyser(jour=JOUR, annonces=["A0028"], transport=faux_ollama([trompe]))

    with get_connection() as conn:
        statut = conn.execute("SELECT statut FROM verifications WHERE annonce='A0028'").fetchone()[0]
        avis = conn.execute("SELECT prix_affiche, valide FROM analyses_vision WHERE annonce='A0028'").fetchone()
    assert statut == "ecart_prix"          # inchangé
    assert tuple(avis) == (19500, 1)       # l'avis du modèle est seulement noté à part


def test_reponse_invalide_journalisee_sans_bloquer():
    invalide = '{"titre": "X", "prix_affiche": "pas un nombre"}'
    valide = json.dumps({"titre": "Y", "prix_affiche": 25000, "bandeau_promo": True,
                         "personne_presente": False})
    bilan = analyser(jour=JOUR, transport=faux_ollama([invalide, valide]))

    assert bilan == {"valides": 1, "invalides": 1, "erreurs": 0}
    with get_connection() as conn:
        lignes = {l[0]: (l[1], l[2]) for l in conn.execute(
            "SELECT annonce, valide, erreur IS NOT NULL FROM analyses_vision")}
    assert lignes == {"A0028": (0, 1), "A0037": (1, 0)}
