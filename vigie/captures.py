"""Mission 3 : rendu dynamique et captures d'ecran.

Ouvre chaque fiche d'annonce avec Playwright, comme le ferait un acheteur :
la galerie se charge au defilement, le bandeau promotionnel et le jeton visuel
sont dessines par JavaScript dans des canvas. Rien de tout cela n'existe dans
le HTML collecte en mission 2.

La fenetre et le facteur d'echelle sont fixes pour que la capture d'aujourd'hui
soit comparable a celle de demain : meme largeur, meme hauteur, meme densite de
pixels, meme langue, meme fuseau, et les animations sont coupees.

Usage :
    python -m vigie.captures            # toutes les annonces de la derniere collecte
    python -m vigie.captures --limite 5 # les cinq premieres, pour un essai
"""
import argparse
import asyncio
import hashlib
import logging
import time
from datetime import date
from urllib.parse import urljoin

import httpx2
from playwright.async_api import async_playwright

from vigie.client_http import CollecteurResponsable
from vigie.config import BASE_DIR, CAPTURES_DIR, UA_WOURI
from vigie.database import enregistrer_requete, get_connection, init_db
from vigie.images_html import tailles_proposees

# Fenetre fixe : des captures comparables d'un jour a l'autre.
LARGEUR_FENETRE = 1280
HAUTEUR_FENETRE = 900
FACTEUR_ECHELLE = 1
LANGUE = "fr-FR"
FUSEAU = "Africa/Douala"

DELAI_RENDU_MS = 15_000
DELAI_GALERIE_MS = 10_000

journal = logging.getLogger("vigie.captures")


# -- Lecture de ce qu'il y a a capturer ---------------------------------------

def annonces_a_capturer(limite=None) -> list[tuple[str, str]]:
    """(id, url) des annonces de la collecte la plus recente."""
    conn = get_connection()
    try:
        dernier = conn.execute(
            "SELECT MAX(date_collecte) FROM annonces").fetchone()[0]
        if dernier is None:
            return []
        requete = ("SELECT id, url FROM annonces WHERE date_collecte = ?"
                   " ORDER BY id")
        parametres = [dernier]
        if limite:
            requete += " LIMIT ?"
            parametres.append(limite)
        return [(ligne["id"], ligne["url"])
                for ligne in conn.execute(requete, parametres)]
    finally:
        conn.close()


# -- Ecriture -----------------------------------------------------------------

def enregistrer_capture(annonce, chemin, sha256, jour, url, navigateur):
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO captures"
                " (annonce, chemin, sha256, date, url, navigateur)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (annonce, chemin, sha256, jour, url, navigateur))
    finally:
        conn.close()


def completer_photos(annonce: str, images: list[dict], base_url: str) -> int:
    """Ajoute a la table photos les tailles decouvertes au rendu.

    Le DOM donne des adresses relatives ("/images/a/x-400.jpg") la ou Scrapy a
    enregistre des adresses absolues. Sans urljoin, chaque photo entrerait une
    seconde fois en base sous une autre forme.
    """
    lignes = []
    for image in images:
        for url, largeur in tailles_proposees(image.get("srcset"),
                                              image.get("src")).items():
            lignes.append((annonce, urljoin(base_url, url), largeur))
    if not lignes:
        return 0

    conn = get_connection()
    try:
        with conn:
            avant = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
            conn.executemany(
                "INSERT INTO photos (annonce, url, largeur)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(annonce, url) DO UPDATE SET"
                "  largeur = COALESCE(excluded.largeur, photos.largeur)",
                lignes)
            apres = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
        return apres - avant
    finally:
        conn.close()


# -- Navigateur ----------------------------------------------------------------

def _journaliser_reponses(page) -> list:
    """Point 6 de la mission 1 : les requetes du navigateur comptent aussi.

    Le gestionnaire est volontairement synchrone et n'ecrit rien : il se
    contente de retenir ce qu'il voit. Un gestionnaire asynchrone obligerait
    Playwright a attendre un aller-retour par reponse, et une ecriture SQLite
    au milieu d'une navigation finit par bloquer la capture.

    Les lignes retenues sont ecrites en base une fois la page refermee.
    """
    vues = []

    def sur_reponse(reponse):
        try:
            entetes = reponse.headers
            octets = entetes.get("content-length", "")
            minutage = reponse.request.timing
            duree = max(0.0, (minutage.get("responseEnd") or 0.0)
                        - (minutage.get("requestStart") or 0.0))
            vues.append((reponse.url, reponse.status,
                         int(octets) if octets.isdigit() else 0, duree))
        except Exception:  # une reponse annulee ne doit pas arreter la capture
            journal.debug("reponse non journalisee : %s", reponse.url)

    page.on("response", sur_reponse)
    return vues


async def _charger_la_galerie(page) -> None:
    """Fait defiler jusqu'a la galerie et attend ses photos.

    La galerie est posee par un IntersectionObserver : tant qu'elle n'entre
    pas dans la fenetre, le site ne la demande pas.
    """
    galerie = page.locator(".galerie-suite")
    if await galerie.count() == 0:
        return  # cette annonce n'a qu'une photo

    attendu = int(await galerie.get_attribute("data-nb") or 0)
    await galerie.scroll_into_view_if_needed()
    if attendu <= 0:
        return
    try:
        await page.wait_for_function(
            "n => document.querySelectorAll('.galerie-suite img').length >= n",
            arg=attendu, timeout=DELAI_GALERIE_MS)
    except Exception:
        journal.warning("galerie incomplete sur %s", page.url)


async def _attendre_la_fin_du_rendu(page) -> None:
    """Toutes les images decodees, les polices pretes, le reseau au repos."""
    await page.wait_for_function(
        "() => Array.from(document.images)"
        ".every(i => i.complete && i.naturalWidth > 0)",
        timeout=DELAI_RENDU_MS)
    await page.evaluate("document.fonts.ready")
    try:
        await page.wait_for_load_state("networkidle", timeout=DELAI_RENDU_MS)
    except Exception:
        journal.debug("reseau encore actif sur %s", page.url)


async def capturer_une(contexte, annonce: str, url: str, jour: str,
                       navigateur: str) -> dict:
    page = await contexte.new_page()
    reponses_vues = _journaliser_reponses(page)
    try:
        await page.goto(url, wait_until="domcontentloaded")
        await _charger_la_galerie(page)
        await _attendre_la_fin_du_rendu(page)

        images = await page.eval_on_selector_all(
            "article.annonce img",
            "els => els.map(e => ({src: e.getAttribute('src'),"
            " srcset: e.getAttribute('srcset')}))")

        octets = await page.locator("article.annonce").screenshot()
    finally:
        await page.close()

    # Journalisation apres coup : la navigation n'est plus en jeu.
    for url, statut, taille, duree in reponses_vues:
        enregistrer_requete("wouri", url, statut, taille, duree)

    dossier = CAPTURES_DIR / jour
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = dossier / f"{annonce}.png"
    fichier.write_bytes(octets)

    empreinte = hashlib.sha256(octets).hexdigest()
    # as_posix : le chemin reste lisible sous Windows comme sous Linux.
    enregistrer_capture(annonce, fichier.relative_to(BASE_DIR).as_posix(),
                        empreinte, jour, url, navigateur)
    nouvelles = completer_photos(annonce, images, url)

    return {"annonce": annonce, "octets": len(octets), "sha256": empreinte,
            "images": len(images), "nouvelles_photos": nouvelles}


# -- Boucle --------------------------------------------------------------------

async def capturer(limite=None) -> dict:
    init_db()
    jour = date.today().isoformat()
    acapturer = annonces_a_capturer(limite)
    if not acapturer:
        journal.error("Aucune annonce en base : lancer d'abord la mission 2.")
        return {"captures": 0}

    # Mission 1 : robots.txt avant la premiere requete, meme au navigateur.
    collecteur = CollecteurResponsable()
    async with httpx2.AsyncClient(timeout=30) as client:
        robots = await collecteur.charger_robots(client)
    journal.info("robots.txt : Crawl-delay = %s s", robots.crawl_delay)

    resume = {"captures": 0, "refusees": 0, "echecs": 0, "nouvelles_photos": 0}

    async with async_playwright() as pilote:
        navigateur = await pilote.chromium.launch()
        nom_navigateur = f"chromium {navigateur.version}"
        contexte = await navigateur.new_context(
            viewport={"width": LARGEUR_FENETRE, "height": HAUTEUR_FENETRE},
            device_scale_factor=FACTEUR_ECHELLE,
            user_agent=UA_WOURI,          # mission 1 : meme carte de visite
            locale=LANGUE,
            timezone_id=FUSEAU,
            color_scheme="light",
            reduced_motion="reduce",      # pas d'animation : rendu stable
        )

        dernier_appel = 0.0
        for numero, (annonce, url) in enumerate(acapturer, start=1):
            if not robots.autorise(url):
                journal.warning("refusee par robots.txt : %s", url)
                resume["refusees"] += 1
                continue

            reste = robots.crawl_delay - (time.monotonic() - dernier_appel)
            if reste > 0:
                await asyncio.sleep(reste)
            dernier_appel = time.monotonic()

            try:
                details = await capturer_une(contexte, annonce, url, jour,
                                             nom_navigateur)
            except Exception as erreur:
                journal.error("echec sur %s : %s", annonce, erreur)
                resume["echecs"] += 1
                continue

            resume["captures"] += 1
            resume["nouvelles_photos"] += details["nouvelles_photos"]
            journal.info("%3d/%d  %s  %6d o  %s images  +%s photo(s)",
                         numero, len(acapturer), annonce, details["octets"],
                         details["images"], details["nouvelles_photos"])

        await contexte.close()
        await navigateur.close()

    journal.info("Termine : %s", resume)
    return resume


def principal():
    analyseur = argparse.ArgumentParser(description="Captures d'ecran (mission 3)")
    analyseur.add_argument("--limite", type=int, default=None,
                           help="ne capturer que les N premieres annonces")
    arguments = analyseur.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(capturer(limite=arguments.limite))


if __name__ == "__main__":
    principal()
