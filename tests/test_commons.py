"""Tests de la partie Commons (mission 4), avec un faux Commons (MockTransport).

Aucune requête ne part vers Wikimedia : l'API et les miniatures sont simulées.
"""
import io

import httpx2
import pytest
from PIL import Image

import vigie.commons as commons
from vigie import config
from vigie.commons import licence_autorisee, mention_credit, recuperer_commons
from vigie.database import get_connection, init_db


def jpeg(largeur=800, hauteur=600) -> bytes:
    tampon = io.BytesIO()
    Image.new("RGB", (largeur, hauteur), "olive").save(tampon, "JPEG")
    return tampon.getvalue()


def fichier(titre, code, nom, largeur=800, auteur='<a href="/wiki/User:Jean">Jean Dupont</a>'):
    """Une entrée de l'API Commons, au format formatversion=2."""
    nom_fichier = titre.removeprefix("File:").replace(" ", "_")
    return {"title": titre, "imageinfo": [{
        "url": f"https://upload.wikimedia.org/orig/{nom_fichier}",
        "thumburl": f"https://upload.wikimedia.org/thumb/{largeur}px-{nom_fichier}",
        "thumbwidth": largeur, "thumbheight": 600, "sha1": "a" * 40, "mime": "image/jpeg",
        "descriptionurl": f"https://commons.wikimedia.org/wiki/{titre.replace(' ', '_')}",
        "extmetadata": {"License": {"value": code}, "LicenseShortName": {"value": nom},
                        "Artist": {"value": auteur},
                        "AttributionRequired": {"value": "true"},
                        "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"}}}]}


# Douala : deux pages de résultats (continuation), licences variées.
PAGE_1 = {"continue": {"gcmcontinue": "file|SUITE", "continue": "gcmcontinue||"},
          "query": {"pages": [
              fichier("File:Marché Central Douala.jpg", "cc-by-sa-4.0", "CC BY-SA 4.0"),
              fichier("File:Pont du Wouri.jpg", "cc-by-nc-sa-2.0", "CC BY-NC-SA 2.0"),  # refusée
          ]}}
PAGE_2 = {"query": {"pages": [
    fichier("File:Port de Douala.jpg", "pd", "Public domain"),
    fichier("File:Akwa.jpg", "cc-by-nd-4.0", "CC BY-ND 4.0"),                  # refusée
    fichier("File:Trop grande.jpg", "cc0", "CC0", largeur=2000),                # > 800 px
]}}
def autre_ville(categorie):
    """Yaoundé et Bafoussam : une seule page, un fichier CC BY chacune."""
    ville = categorie.removeprefix("Category:")
    return {"query": {"pages": [fichier(f"File:Vue de {ville}.jpg", "cc-by-4.0", "CC BY 4.0")]}}


@pytest.fixture(autouse=True)
def base_de_test(tmp_path, monkeypatch):
    monkeypatch.setattr("vigie.database.DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(commons, "DOSSIER", tmp_path / "commons")
    init_db()


def faux_commons(demandes):
    def repondre(request):
        demandes.append(request)
        if request.url.host == "upload.wikimedia.org":
            return httpx2.Response(200, content=jpeg(), headers={"Content-Type": "image/jpeg"})
        parametres = dict(request.url.params)
        if parametres["gcmtitle"] == "Category:Douala":
            return httpx2.Response(200, json=PAGE_2 if "gcmcontinue" in parametres else PAGE_1)
        return httpx2.Response(200, json=autre_ville(parametres["gcmtitle"]))
    return httpx2.MockTransport(repondre)


def lignes():
    with get_connection() as conn:
        return {l["titre"]: dict(l) for l in conn.execute("SELECT * FROM commons_images")}


# -- Licences et crédit --------------------------------------------------------------------

@pytest.mark.parametrize("code, nom, attendu", [
    ("cc-by-sa-4.0", "CC BY-SA 4.0", "CC BY-SA 4.0"),
    ("cc-by-4.0", "CC BY 4.0", "CC BY 4.0"),
    ("cc0", "CC0", "CC0"),
    ("pd", "Public domain", "Public domain"),
    ("cc-by-nc-sa-2.0", "CC BY-NC-SA 2.0", None),
    ("cc-by-nd-4.0", "CC BY-ND 4.0", None),
    ("gfdl", "GFDL", None),
    (None, None, None),
])
def test_licences(code, nom, attendu):
    assert licence_autorisee(code, nom) == attendu


def test_mention_de_credit():
    texte = mention_credit("File:Marché Central Douala.jpg", "Jean Dupont", "CC BY-SA 4.0",
                           "https://commons.wikimedia.org/wiki/File:X.jpg")
    assert texte == ("« Marché Central Douala » — Jean Dupont, CC BY-SA 4.0, "
                     "via Wikimedia Commons (https://commons.wikimedia.org/wiki/File:X.jpg)")


# -- Parcours complet ----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_continuation_licences_et_miniatures():
    demandes = []
    bilan = await recuperer_commons(par_ville=10, transport=faux_commons(demandes))

    retenues = lignes()
    # Douala : 2 retenues sur 5 (NC, ND et > 800 px écartées) + 1 par autre ville.
    assert set(retenues) == {"File:Marché Central Douala.jpg", "File:Port de Douala.jpg",
                             "File:Vue de Yaoundé.jpg", "File:Vue de Bafoussam.jpg"}
    assert bilan["retenues"] == 4
    assert retenues["File:Vue de Yaoundé.jpg"]["ville"] == "Yaoundé"
    # La 2e page de Douala a bien été demandée avec le paramètre de continuation.
    api = [dict(r.url.params) for r in demandes if r.url.host == "commons.wikimedia.org"]
    assert any(p.get("gcmcontinue") == "file|SUITE" for p in api)
    assert all(p["iiurlwidth"] == "800" for p in api)

    marche = retenues["File:Marché Central Douala.jpg"]
    assert marche["auteur"] == "Jean Dupont"          # HTML retiré
    assert marche["licence"] == "CC BY-SA 4.0" and marche["attribution_requise"] == 1
    assert marche["mention_credit"].startswith("« Marché Central Douala » — Jean Dupont")
    assert marche["largeur"] <= 800 and len(marche["sha256"]) == 64
    assert (commons.DOSSIER / "Douala").is_dir()       # miniature écrite sur le disque
    assert len(list((commons.DOSSIER / "Douala").glob("*.jpg"))) == 2


@pytest.mark.asyncio
async def test_user_agent_conforme_a_wikimedia():
    demandes = []
    await recuperer_commons(par_ville=1, transport=faux_commons(demandes))
    agents = {r.headers["User-Agent"] for r in demandes}
    assert agents == {config.UA_COMMONS}
    assert config.CONTACT_EMAIL in config.UA_COMMONS


@pytest.mark.asyncio
async def test_seconde_execution_sans_doublon():
    await recuperer_commons(par_ville=10, transport=faux_commons([]))
    await recuperer_commons(par_ville=10, transport=faux_commons([]))
    with get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM commons_images").fetchone()[0] == 4
