"""Tests automatises de la mission 1.

Ils tournent sans le site : les reponses sont simulees avec MockTransport.
Les deux tests exiges par l'enonce sont :
  - une adresse interdite par robots.txt n'est jamais demandee ;
  - une reponse 429 retarde la requete suivante du delai indique.
"""
import time

import httpx2
import pytest

from vigie.client_http import (
    DELAI_MINIMAL_APRES_429,
    LIMITES_SIMULTANEES,
    CollecteurResponsable,
    UrlInterdite,
)
from vigie.config import UA_COMMONS, UA_WOURI
from vigie.database import get_connection, init_db

BASE = "http://127.0.0.1:8000"

ROBOTS = (
    "User-agent: *\n"
    "Disallow: /recherche\n"
    "Disallow: /images/originaux/\n"
    "Crawl-delay: 1\n"
    "\n"
    "User-agent: GPTBot\n"
    "User-agent: CCBot\n"
    "Disallow: /\n"
)


@pytest.fixture(autouse=True)
def base_de_test(tmp_path, monkeypatch):
    """Chaque test ecrit dans sa propre base SQLite."""
    base = tmp_path / "test_vigie.db"
    monkeypatch.setattr("vigie.config.DB_PATH", base)
    monkeypatch.setattr("vigie.database.DB_PATH", base)
    init_db()
    return base


def transport(handler):
    return httpx2.MockTransport(handler)


def reponse_robots(request):
    return httpx2.Response(200, text=ROBOTS)


# -- Point 2 : robots.txt ----------------------------------------------------

@pytest.mark.asyncio
async def test_adresse_interdite_jamais_demandee():
    """Seul /robots.txt part sur le reseau : /recherche n'est jamais demande."""
    demandees = []

    def handler(request):
        demandees.append(request.url.path)
        if request.url.path == "/robots.txt":
            return reponse_robots(request)
        return httpx2.Response(200, text="ne devrait jamais arriver")

    collecteur = CollecteurResponsable(base_url=BASE)
    async with httpx2.AsyncClient(transport=transport(handler)) as client:
        with pytest.raises(UrlInterdite):
            await collecteur.get(client, f"{BASE}/recherche?q=wouri")
        with pytest.raises(UrlInterdite):
            await collecteur.get(client, f"{BASE}/images/originaux/p1.jpg")

    assert demandees == ["/robots.txt"]


@pytest.mark.asyncio
async def test_robots_lu_avant_la_premiere_requete():
    """La toute premiere requete du collecteur est /robots.txt."""
    demandees = []

    def handler(request):
        demandees.append(request.url.path)
        if request.url.path == "/robots.txt":
            return reponse_robots(request)
        return httpx2.Response(200, text="page")

    collecteur = CollecteurResponsable(base_url=BASE)
    async with httpx2.AsyncClient(transport=transport(handler)) as client:
        await collecteur.get(client, f"{BASE}/annonces/")
        await collecteur.get(client, f"{BASE}/annonces/?page=2")

    assert demandees[0] == "/robots.txt"
    assert demandees.count("/robots.txt") == 1  # lu une seule fois


@pytest.mark.asyncio
async def test_crawl_delay_espace_les_requetes():
    """Crawl-delay: 1 impose au moins une seconde entre deux requetes."""
    def handler(request):
        if request.url.path == "/robots.txt":
            return reponse_robots(request)
        return httpx2.Response(200, text="page")

    collecteur = CollecteurResponsable(base_url=BASE)
    async with httpx2.AsyncClient(transport=transport(handler)) as client:
        await collecteur.charger_robots(client)
        assert collecteur.robots.crawl_delay == 1.0
        debut = time.perf_counter()
        await collecteur.get(client, f"{BASE}/annonces/")
        await collecteur.get(client, f"{BASE}/annonces/?page=2")
        duree = time.perf_counter() - debut

    assert duree >= 1.0


# -- Point 4 : Retry-After ---------------------------------------------------

@pytest.mark.asyncio
async def test_429_retarde_la_requete_suivante_du_delai_indique():
    """Retry-After: 1 => la requete suivante part au moins 1 seconde apres."""
    tentatives = 0
    horodatages = []

    def handler(request):
        nonlocal tentatives
        if request.url.path == "/robots.txt":
            return httpx2.Response(200, text="User-agent: *\nAllow: /\n")
        tentatives += 1
        horodatages.append(time.perf_counter())
        if tentatives == 1:
            return httpx2.Response(429, headers={"Retry-After": "1"})
        return httpx2.Response(200, text="succes apres la pause")

    collecteur = CollecteurResponsable(base_url=BASE)
    async with httpx2.AsyncClient(transport=transport(handler)) as client:
        reponse = await collecteur.get(client, f"{BASE}/annonces/")

    assert reponse.status_code == 200
    assert tentatives == 2
    assert horodatages[1] - horodatages[0] >= 1.0


def test_sans_retry_after_on_attend_au_moins_cinq_secondes():
    """En l'absence de l'en-tete, l'attente est d'au moins cinq secondes."""
    collecteur = CollecteurResponsable(base_url=BASE)
    sans_entete = httpx2.Response(503)
    avec_entete = httpx2.Response(429, headers={"Retry-After": "12"})

    assert collecteur.duree_attente(sans_entete) == DELAI_MINIMAL_APRES_429
    assert DELAI_MINIMAL_APRES_429 >= 5.0
    assert collecteur.duree_attente(avec_entete) == 12.0


# -- Points 1, 3 et 6 --------------------------------------------------------

@pytest.mark.asyncio
async def test_user_agents_envoyes():
    """Un User-Agent par source, conforme a l'enonce."""
    agents = {}

    def handler(request):
        if request.url.path == "/robots.txt":
            return reponse_robots(request)
        agents[request.url.host] = request.headers.get("User-Agent")
        return httpx2.Response(200, text="{}")

    collecteur = CollecteurResponsable(base_url=BASE)
    async with httpx2.AsyncClient(transport=transport(handler)) as client:
        await collecteur.get(client, f"{BASE}/annonces/")
        await collecteur.get(client, "https://commons.wikimedia.org/w/api.php",
                             source="commons")

    assert agents["127.0.0.1"] == UA_WOURI
    assert agents["127.0.0.1"].startswith("VigieWouri/1.0 (+")
    assert agents["commons.wikimedia.org"] == UA_COMMONS


def test_commons_limite_a_trois_requetes_simultanees():
    assert LIMITES_SIMULTANEES["commons"] <= 3


@pytest.mark.asyncio
async def test_chaque_requete_est_enregistree():
    """Table requetes : source, url, statut, octets, duree_ms, date."""
    def handler(request):
        if request.url.path == "/robots.txt":
            return reponse_robots(request)
        return httpx2.Response(200, text="bonjour")

    collecteur = CollecteurResponsable(base_url=BASE)
    async with httpx2.AsyncClient(transport=transport(handler)) as client:
        await collecteur.get(client, f"{BASE}/annonces/")

    with get_connection() as conn:
        lignes = conn.execute(
            "SELECT source, url, statut, octets, duree_ms, date FROM requetes"
            " ORDER BY id").fetchall()

    assert [ligne["url"].endswith("/robots.txt") for ligne in lignes][0] is True
    derniere = lignes[-1]
    assert derniere["source"] == "wouri"
    assert derniere["statut"] == 200
    assert derniere["octets"] == len("bonjour")
    assert derniere["duree_ms"] >= 0
    assert derniere["date"]
