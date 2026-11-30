"""Tests automatises de la mission 2.

Ils tournent sans le site : les pages sont lues dans tests/fixtures, qui
contient de vraies pages enregistrees du site Wouri Marketplace.
"""
from pathlib import Path

import pytest
from scrapy.http import HtmlResponse, Request
from scrapy.settings import Settings

from vigie.database import get_connection, init_db
from vigie.robots import RobotsTxt
from vigie.scraper.items import Annonce, Controle
from vigie.scraper.middlewares import PolitesseVigie, UrlInterditeScrapy
from vigie.scraper.pipelines import EnregistrementSQLite, ValidationPydantic
from vigie.scraper.spiders.marketplace import AraigneeMarketplace

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "http://127.0.0.1:8000"


def page(nom: str, url: str) -> HtmlResponse:
    """Construit une reponse Scrapy a partir d'une page enregistree."""
    corps = (FIXTURES / nom).read_bytes()
    return HtmlResponse(url=url, body=corps, encoding="utf-8",
                        request=Request(url=url))


@pytest.fixture
def araignee():
    insecte = AraigneeMarketplace()
    insecte.jour = "2026-11-29"
    return insecte


@pytest.fixture(autouse=True)
def base_de_test(tmp_path, monkeypatch):
    base = tmp_path / "test_vigie.db"
    monkeypatch.setattr("vigie.config.DB_PATH", base)
    monkeypatch.setattr("vigie.database.DB_PATH", base)
    init_db()
    return base


# -- Extraction d'une fiche --------------------------------------------------

def test_fiche_annonce_extraite(araignee):
    reponse = page("annonce_a0001.html", f"{BASE}/annonce/les-saisons-d-ebolowa-a0001")
    items = list(araignee.parse_annonce(reponse))
    annonces = [i for i in items if i["_type"] == "annonce"]

    assert len(annonces) == 1
    annonce = annonces[0]
    assert annonce["id"] == "A0001"
    assert annonce["titre"] == "Les saisons d'Ebolowa"
    assert annonce["auteur"] == "Francis Simo"
    assert annonce["isbn"] == "9782668573812"
    assert annonce["partenaire"] == "Librairie du Plateau"
    assert annonce["ville"] == "Douala"
    assert annonce["prix"] == 2000
    assert annonce["etat"] == "usé"
    assert annonce["date_publication"] == "2026-09-02"


def test_toutes_les_tailles_de_photo_relevees(araignee):
    """L'enonce demande toutes les tailles proposees, pas seulement le src."""
    reponse = page("annonce_a0001.html", f"{BASE}/annonce/les-saisons-d-ebolowa-a0001")
    photos = [i for i in araignee.parse_annonce(reponse) if i["_type"] == "photo"]

    assert sorted(p["largeur"] for p in photos) == [400, 800, 1200]
    assert all(p["annonce"] == "A0001" for p in photos)
    assert all(p["url"].startswith(f"{BASE}/images/") for p in photos)


def test_annonce_avec_bandeau_promotionnel(araignee):
    """Le prix du bandeau n'est pas dans le HTML : on garde le prix saisi."""
    reponse = page("annonce_a0004_bandeau.html", f"{BASE}/annonce/le-silence-du-wouri-a0004")
    annonce = next(i for i in araignee.parse_annonce(reponse) if i["_type"] == "annonce")

    assert annonce["id"] == "A0004"
    assert annonce["prix"] == 21500
    assert reponse.css("canvas.bandeau"), "la page de reference doit avoir un bandeau"


# -- Pagination --------------------------------------------------------------

def test_liste_suit_fiches_et_page_suivante(araignee):
    reponse = page("annonces_page1.html", f"{BASE}/annonces/")
    sortie = list(araignee.parse_liste(reponse))
    requetes = [e for e in sortie if isinstance(e, Request)]
    fiches = [r for r in requetes if "/annonce/" in r.url]
    suivante = [r for r in requetes if "page=2" in r.url]

    assert len(fiches) == 12
    assert len(suivante) == 1


# -- Page partenaire ---------------------------------------------------------

def test_page_partenaire(araignee):
    reponse = page("partenaire.html", f"{BASE}/partenaire/librairie-du-plateau")
    sortie = list(araignee.parse_partenaire(reponse))
    partenaire = next(i for i in sortie if i["_type"] == "partenaire")
    photos = [i for i in sortie if i["_type"] == "photo_partenaire"]

    assert partenaire["slug"] == "librairie-du-plateau"
    assert partenaire["nom"] == "Librairie du Plateau"
    assert partenaire["ville"] == "Douala"
    assert partenaire["nb_annonces"] == "17"
    assert len(photos) == 6                      # 2 photos x 3 tailles
    assert {p["largeur"] for p in photos} == {400, 800, 1200}
    assert all("origine inconnue" in p["legende"] for p in photos)


# -- Jetons de controle ------------------------------------------------------

def test_jeton_de_controle_releve(araignee):
    reponse = page("annonce_a0001.html", f"{BASE}/annonce/les-saisons-d-ebolowa-a0001")
    jeton = next(araignee.jeton(reponse))

    assert jeton["chemin"] == "/annonce/les-saisons-d-ebolowa-a0001"
    assert jeton["source"] == "html"
    assert jeton["jour"] == "2026-11-29"
    assert len(jeton["jeton"]) == 16


def test_chemin_garde_la_pagination(araignee):
    """Sans la requete, les 13 pages de la liste auraient le meme chemin."""
    assert araignee.chemin_de(f"{BASE}/annonces/") == "/annonces/"
    assert araignee.chemin_de(f"{BASE}/annonces/?page=7") == "/annonces/?page=7"


# -- Validation Pydantic -----------------------------------------------------

def test_annonce_valide_acceptee():
    annonce = Annonce(id="A0001", titre="Un livre", isbn="978-2-668-57381-2",
                      partenaire="Librairie du Plateau", prix=2000,
                      etat="neuf", url=f"{BASE}/annonce/x-a0001")
    assert annonce.isbn == "9782668573812"   # les tirets sont retires


@pytest.mark.parametrize("champ, valeur", [
    ("id", "XXXX"),          # reference mal formee
    ("isbn", "12345"),       # ISBN trop court
    ("prix", -5),            # prix negatif
    ("etat", "abime"),       # etat inconnu du site
    ("titre", ""),           # titre vide
])
def test_annonce_invalide_rejetee(champ, valeur):
    from pydantic import ValidationError
    bonne = dict(id="A0001", titre="Un livre", isbn="9782668573812",
                 partenaire="Librairie du Plateau", prix=2000,
                 etat="neuf", url=f"{BASE}/annonce/x-a0001")
    with pytest.raises(ValidationError):
        Annonce(**{**bonne, champ: valeur})


def test_controle_refuse_une_source_inconnue():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Controle(chemin="/x", jeton="abc", jour="2026-11-29", source="inventee")


# -- Pipelines ---------------------------------------------------------------

class FausseStats:
    def __init__(self):
        self.valeurs = {}

    def inc_value(self, cle, count=1, start=0, spider=None):
        self.valeurs[cle] = self.valeurs.get(cle, start) + count

    def set_value(self, cle, valeur, spider=None):
        self.valeurs[cle] = valeur


class FauxCrawler:
    def __init__(self, spider):
        self.spider = spider
        self.stats = FausseStats()
        self.settings = Settings()


def test_rejet_journalise_dans_un_fichier(araignee, tmp_path, monkeypatch):
    monkeypatch.setattr("vigie.scraper.pipelines.DATA_DIR", tmp_path)
    crawler = FauxCrawler(araignee)
    pipeline = ValidationPydantic(crawler)
    pipeline.open_spider()

    from scrapy.exceptions import DropItem
    mauvaise = {"_type": "annonce", "id": "A0001", "titre": "Un livre",
                "isbn": "pas-un-isbn", "partenaire": "Librairie",
                "prix": 2000, "etat": "neuf", "url": f"{BASE}/a"}
    with pytest.raises(DropItem):
        pipeline.process_item(mauvaise)
    pipeline.close_spider()

    journal = (tmp_path / "rejets.jsonl").read_text(encoding="utf-8")
    assert "isbn" in journal
    assert pipeline.rejets == 1
    assert crawler.stats.valeurs["vigie/rejets/annonce"] == 1


def test_enregistrement_est_idempotent(araignee):
    """Deux passages le meme jour ne creent pas de doublons (mission 6)."""
    crawler = FauxCrawler(araignee)
    pipeline = EnregistrementSQLite(crawler)
    pipeline.open_spider()

    annonce = {"_type": "annonce", "id": "A0001", "titre": "Un livre",
               "auteur": None, "isbn": "9782668573812",
               "partenaire": "Librairie", "ville": "Douala", "prix": 2000.0,
               "etat": "neuf", "description": None, "date_publication": None,
               "url": f"{BASE}/a"}
    photo = {"_type": "photo", "annonce": "A0001",
             "url": f"{BASE}/images/a/x-400.jpg", "largeur": 400}
    controle = {"_type": "controle", "chemin": "/a", "jeton": "abc",
                "jour": araignee.jour, "source": "html"}

    for _ in range(2):
        for item in (annonce, photo, controle):
            pipeline.process_item(dict(item))
    pipeline.close_spider()

    conn = get_connection()
    assert conn.execute("SELECT COUNT(*) FROM annonces").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM controles").fetchone()[0] == 1
    conn.close()


# -- robots.txt dans Scrapy --------------------------------------------------

def test_middleware_refuse_une_url_interdite(araignee):
    araignee.robots = RobotsTxt.depuis_reponse(
        "VigieWouri", 200, (FIXTURES / "robots.txt").read_text(encoding="utf-8"))
    middleware = PolitesseVigie(FauxCrawler(araignee))

    with pytest.raises(UrlInterditeScrapy):
        middleware.process_request(Request(f"{BASE}/recherche?q=wouri"))
    with pytest.raises(UrlInterditeScrapy):
        middleware.process_request(Request(f"{BASE}/images/originaux/p1.jpg"))

    assert middleware.process_request(Request(f"{BASE}/annonces/")) is None
    assert araignee.robots.crawl_delay == 1.0
