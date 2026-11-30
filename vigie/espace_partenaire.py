"""Mission 3, seconde partie : espace partenaire et API interne.

Deux etapes, volontairement separees :

  1. la connexion se fait au navigateur, comme un partenaire : le formulaire
     porte un jeton CSRF qui change a chaque visite, et le serveur repond par
     un cookie de session ;
  2. la requete de l'API qui alimente le tableau de bord est ensuite rejouee
     directement avec un client HTTP, en reprenant ce cookie. C'est bien plus
     rapide qu'un navigateur, et cela montre ce que fait reellement la page.

L'API refuse les requetes sans cookie (302 vers la connexion) et sans l'en-tete
X-Requested-With que pose le fetch de la page (400).

Usage :
    python -m vigie.espace_partenaire
"""
import asyncio
import json
import logging
from datetime import date

import httpx2
from playwright.async_api import async_playwright

from vigie.client_http import CollecteurResponsable
from vigie.config import (UA_WOURI, WOURI_LOGIN, WOURI_PASSWORD, WOURI_URL)
from vigie.database import get_connection, init_db

URL_CONNEXION = f"{WOURI_URL}/espace/connexion"
URL_TABLEAU = f"{WOURI_URL}/espace/"
URL_API = f"{WOURI_URL}/espace/api/statistiques"

# En-tete que pose le fetch de /static/espace.js. Sans lui, l'API repond 400.
ENTETE_FETCH = {"X-Requested-With": "fetch"}

journal = logging.getLogger("vigie.espace")


async def ouvrir_session() -> dict:
    """Se connecte au navigateur et renvoie les cookies obtenus."""
    if not WOURI_LOGIN or not WOURI_PASSWORD:
        raise RuntimeError(
            "WOURI_LOGIN et WOURI_PASSWORD doivent etre renseignes dans .env")

    async with async_playwright() as pilote:
        navigateur = await pilote.chromium.launch()
        contexte = await navigateur.new_context(user_agent=UA_WOURI,
                                                locale="fr-FR")
        page = await contexte.new_page()
        await page.goto(URL_CONNEXION, wait_until="domcontentloaded")

        # Le jeton CSRF cache est repris tel quel par la soumission du
        # formulaire : rien a extraire a la main.
        await page.fill("#identifiant", WOURI_LOGIN)
        await page.fill("#mot_de_passe", WOURI_PASSWORD)
        await page.click("#form-connexion button[type=submit]")
        await page.wait_for_url(f"{URL_TABLEAU}*", timeout=10_000)

        cookies = await contexte.cookies()
        await navigateur.close()

    session = {biscuit["name"]: biscuit["value"] for biscuit in cookies}
    if "session_vigie" not in session:
        raise RuntimeError("connexion refusee : pas de cookie de session")
    journal.info("Connecte a l'espace partenaire en tant que %s", WOURI_LOGIN)
    return session


async def rejouer_api(session: dict, transport=None) -> dict:
    """Rejoue la requete de l'API interne avec un client HTTP.

    transport n'est utilise que par les tests, pour rejouer une reponse
    enregistree sans que le site tourne.
    """
    collecteur = CollecteurResponsable()
    async with httpx2.AsyncClient(cookies=session, timeout=30,
                                  transport=transport) as client:
        reponse = await collecteur.get(client, URL_API, headers=ENTETE_FETCH)
    reponse.raise_for_status()
    return reponse.json()


def enregistrer(statistiques: dict, jour: str) -> None:
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO stats_partenaire (date, donnees_json)"
                " VALUES (?, ?)",
                (jour, json.dumps(statistiques, ensure_ascii=False)))

            # L'API porte elle aussi un jeton de controle.
            jeton = statistiques.get("controle")
            if jeton:
                conn.execute(
                    "INSERT OR IGNORE INTO controles (chemin, jeton, jour, source)"
                    " VALUES (?, ?, ?, ?)",
                    ("/espace/api/statistiques", jeton, jour, "api"))
    finally:
        conn.close()


def resumer(statistiques: dict) -> dict:
    lignes = statistiques.get("annonces", [])
    return {
        "groupe": statistiques.get("groupe"),
        "genere_le": statistiques.get("genere_le"),
        "annonces": len(lignes),
        "vues": sum(ligne.get("vues", 0) for ligne in lignes),
        "clics": sum(ligne.get("clics", 0) for ligne in lignes),
        "paniers": sum(ligne.get("ajouts_panier", 0) for ligne in lignes),
        "ventes": sum(ligne.get("ventes", 0) for ligne in lignes),
    }


async def collecter() -> dict:
    init_db()
    jour = date.today().isoformat()
    session = await ouvrir_session()
    statistiques = await rejouer_api(session)
    enregistrer(statistiques, jour)

    resume = resumer(statistiques)
    journal.info("Statistiques du %s : %s", jour, resume)
    return resume


def principal():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(collecter())


if __name__ == "__main__":
    principal()
