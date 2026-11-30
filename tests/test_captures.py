"""Tests automatises de la mission 3.

Ils tournent sans le site : la page est lue dans tests/fixtures et la reponse
de l'API interne est rejouee par un transport simule.
"""
import json
from pathlib import Path

import httpx2
import pytest

from vigie import captures, espace_partenaire
from vigie.database import get_connection, init_db
from vigie.images_html import tailles_proposees

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "http://127.0.0.1:8000"
JOUR = "2026-11-29"


@pytest.fixture(autouse=True)
def base_de_test(tmp_path, monkeypatch):
    base = tmp_path / "test_vigie.db"
    monkeypatch.setattr("vigie.config.DB_PATH", base)
    monkeypatch.setattr("vigie.database.DB_PATH", base)
    init_db()
    return base


# -- Lecture du srcset --------------------------------------------------------

def test_srcset_donne_toutes_les_tailles():
    tailles = tailles_proposees(
        "/i/a-400.jpg 400w, /i/a-800.jpg 800w, /i/a-1200.jpg 1200w",
        "/i/a-800.jpg")
    assert tailles == {"/i/a-400.jpg": 400, "/i/a-800.jpg": 800,
                       "/i/a-1200.jpg": 1200}


def test_srcset_absent_garde_le_src():
    assert tailles_proposees(None, "/i/a.jpg") == {"/i/a.jpg": None}
    assert tailles_proposees("", None) == {}


# -- Fenetre fixe -------------------------------------------------------------

def test_fenetre_et_echelle_sont_fixes():
    """L'enonce exige des captures comparables d'un jour a l'autre."""
    assert captures.LARGEUR_FENETRE == 1280
    assert captures.HAUTEUR_FENETRE == 900
    assert captures.FACTEUR_ECHELLE == 1
    assert captures.LANGUE == "fr-FR"


# -- Completion de la table photos --------------------------------------------

def _annonce_en_base(identifiant="A0001"):
    conn = get_connection()
    with conn:
        conn.execute(
            "INSERT INTO annonces (id, titre, url, date_collecte)"
            " VALUES (?, ?, ?, ?)",
            (identifiant, "Un livre", f"{BASE}/annonce/x-{identifiant.lower()}",
             JOUR))
        conn.execute(
            "INSERT INTO photos (annonce, url, largeur) VALUES (?, ?, ?)",
            (identifiant, f"{BASE}/images/a/principale-400.jpg", 400))
    conn.close()


def test_photos_de_la_galerie_ajoutees_en_absolu():
    """Le DOM donne des adresses relatives : sans urljoin, tout doublonnerait."""
    _annonce_en_base()
    images = [
        # la photo principale, deja connue de la mission 2
        {"src": "/images/a/principale-400.jpg", "srcset": None},
        # une photo de galerie, decouverte au rendu
        {"src": "/images/a/galerie-800.jpg",
         "srcset": "/images/a/galerie-400.jpg 400w, /images/a/galerie-800.jpg 800w"},
    ]
    nouvelles = captures.completer_photos("A0001", images,
                                          f"{BASE}/annonce/x-a0001")

    conn = get_connection()
    urls = [ligne[0] for ligne in
            conn.execute("SELECT url FROM photos ORDER BY url")]
    conn.close()

    assert nouvelles == 2                       # seules les deux de la galerie
    assert all(url.startswith(BASE) for url in urls)
    assert len(urls) == 3


def test_completer_photos_est_idempotent():
    _annonce_en_base()
    images = [{"src": "/images/a/galerie-800.jpg",
               "srcset": "/images/a/galerie-400.jpg 400w"}]

    premier = captures.completer_photos("A0001", images, f"{BASE}/a")
    second = captures.completer_photos("A0001", images, f"{BASE}/a")

    assert premier == 2
    assert second == 0


# -- Table captures -----------------------------------------------------------

def test_capture_enregistree_une_seule_fois_par_jour():
    for empreinte in ("aaa", "bbb"):
        captures.enregistrer_capture("A0001", "data/captures/x/A0001.png",
                                     empreinte, JOUR, f"{BASE}/a",
                                     "chromium 159")

    conn = get_connection()
    lignes = conn.execute("SELECT * FROM captures").fetchall()
    conn.close()

    assert len(lignes) == 1
    assert lignes[0]["sha256"] == "bbb"       # la derniere capture du jour
    assert lignes[0]["navigateur"].startswith("chromium")


def test_annonces_a_capturer_prend_la_derniere_collecte():
    conn = get_connection()
    with conn:
        conn.execute("INSERT INTO annonces (id, url, date_collecte)"
                     " VALUES ('A0001', 'u1', '2026-11-28')")
        conn.execute("INSERT INTO annonces (id, url, date_collecte)"
                     " VALUES ('A0002', 'u2', '2026-11-29')")
        conn.execute("INSERT INTO annonces (id, url, date_collecte)"
                     " VALUES ('A0003', 'u3', '2026-11-29')")
    conn.close()

    assert captures.annonces_a_capturer() == [("A0002", "u2"), ("A0003", "u3")]
    assert captures.annonces_a_capturer(limite=1) == [("A0002", "u2")]


# -- Espace partenaire --------------------------------------------------------

STATISTIQUES = {
    "groupe": "G01",
    "genere_le": "2026-11-29T22:57:35",
    "controle": "8a2de3baeaa0346f",
    "annonces": [
        {"annonce": "A0001", "vues": 10, "clics": 2, "ajouts_panier": 1, "ventes": 0},
        {"annonce": "A0002", "vues": 5, "clics": 1, "ajouts_panier": 0, "ventes": 1},
    ],
}


@pytest.mark.asyncio
async def test_api_rejouee_avec_le_cookie_et_l_entete():
    """L'API refuse une requete sans cookie (302) et sans l'en-tete (400)."""
    vues = {}

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx2.Response(200, text="User-agent: *\nAllow: /\n")
        vues["entete"] = request.headers.get("X-Requested-With")
        vues["cookie"] = request.headers.get("Cookie")
        return httpx2.Response(200, json=STATISTIQUES)

    donnees = await espace_partenaire.rejouer_api(
        {"session_vigie": "abc123"}, transport=httpx2.MockTransport(handler))

    assert vues["entete"] == "fetch"
    assert "session_vigie=abc123" in vues["cookie"]
    assert donnees["groupe"] == "G01"


def test_resume_des_statistiques():
    resume = espace_partenaire.resumer(STATISTIQUES)
    assert resume["annonces"] == 2
    assert resume["vues"] == 15
    assert resume["ventes"] == 1


def test_statistiques_enregistrees_avec_le_jeton_de_l_api():
    espace_partenaire.enregistrer(STATISTIQUES, JOUR)
    espace_partenaire.enregistrer(STATISTIQUES, JOUR)   # deuxieme passage

    conn = get_connection()
    stats = conn.execute("SELECT * FROM stats_partenaire").fetchall()
    jetons = conn.execute(
        "SELECT chemin, jeton, source FROM controles").fetchall()
    conn.close()

    assert len(stats) == 1
    assert json.loads(stats[0]["donnees_json"])["groupe"] == "G01"
    assert len(jetons) == 1
    assert jetons[0]["source"] == "api"
    assert jetons[0]["jeton"] == "8a2de3baeaa0346f"


# -- Rendu reel, a partir d'une page enregistree -------------------------------

@pytest.mark.asyncio
async def test_capture_du_bloc_annonce_depuis_une_page_enregistree():
    """Playwright capture bien article.annonce, sans que le site tourne."""
    playwright = pytest.importorskip("playwright.async_api")
    html = (FIXTURES / "annonce_a0004_bandeau.html").read_text(encoding="utf-8")

    async with playwright.async_playwright() as pilote:
        navigateur = await pilote.chromium.launch()
        contexte = await navigateur.new_context(
            viewport={"width": captures.LARGEUR_FENETRE,
                      "height": captures.HAUTEUR_FENETRE},
            device_scale_factor=captures.FACTEUR_ECHELLE)
        page = await contexte.new_page()
        await page.set_content(html)
        octets = await page.locator("article.annonce").screenshot()
        await navigateur.close()

    assert octets[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(octets) > 1000
