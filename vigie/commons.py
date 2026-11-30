"""Mission 4 (partie 2) : images libres de Wikimedia Commons pour les villes.

Les photos de ville des pages partenaires sont « d'origine inconnue » : on les
remplace par des images de Commons, sous licence libre, avec leur mention de
crédit.

Pour chaque ville (catégorie Commons) :
  1. API Action : generator=categorymembers (fichiers de la catégorie)
     + prop=imageinfo (adresse, miniature de 800 px, SHA-1, licence, auteur) ;
  2. continuation : tant que la réponse contient "continue", on renvoie ces
     paramètres pour obtenir la page de résultats suivante ;
  3. on ne garde que les licences autorisées (domaine public, CC0, CC BY, CC BY-SA) ;
  4. la miniature (800 px de large au plus) est téléchargée avec les mêmes
     vérifications que les photos du site ;
  5. la mention de crédit est générée et enregistrée dans commons_images.

Toutes les requêtes passent par le module de la mission 1 (source "commons") :
User-Agent avec contact réel, 3 requêtes simultanées au plus, Retry-After.

Lancement : python -m vigie.commons [--par-ville N]
"""
import argparse
import asyncio
import html
import logging
import re
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx2

from vigie import config
from vigie.client_http import CollecteurResponsable
from vigie.database import get_connection, init_db
from vigie.telechargeur import ImageRefusee, chemin_pour_la_base, ecrire_image

journal = logging.getLogger(__name__)

API = "https://commons.wikimedia.org/w/api.php"
CATEGORIES = {"Douala": "Category:Douala", "Yaoundé": "Category:Yaoundé",
              "Bafoussam": "Category:Bafoussam"}
LARGEUR_MAX = 800
PAR_PAGE = 20          # fichiers demandés par page de résultats
DOSSIER = config.DATA_DIR / "commons"


# -- Licences -----------------------------------------------------------------------------------

def licence_autorisee(code: str | None, nom: str | None) -> str | None:
    """Renvoie le nom de la licence si elle est autorisée, sinon None.

    Autorisées : domaine public, CC0, CC BY, CC BY-SA (toutes versions).
    Refusées : tout le reste, en particulier NC (pas d'usage commercial)
    et ND (pas de modification).
    """
    texte = f"{code or ''} {nom or ''}".lower()
    normalise = re.sub(r"[\s_]+", "-", (code or nom or "").lower().strip())
    if re.search(r"-(nc|nd)\b", normalise) or " nc" in texte or " nd" in texte:
        return None
    if normalise.startswith("pd") or "public domain" in texte or "domaine public" in texte:
        return nom or "Domaine public"
    if normalise.startswith("cc0"):
        return nom or "CC0"
    if re.match(r"^cc-by-sa(-[\d.]+)?\b", normalise):
        return nom or "CC BY-SA"
    if re.match(r"^cc-by(-[\d.]+)?$", normalise) or re.match(r"^cc-by-[\d.]+", normalise):
        return nom or "CC BY"
    return None


def texte_brut(valeur: str | None) -> str | None:
    """Les métadonnées de Commons contiennent du HTML : on garde le texte."""
    if not valeur:
        return None
    sans_balises = re.sub(r"<[^>]+>", " ", valeur)
    return " ".join(html.unescape(sans_balises).split()) or None


def mention_credit(titre: str, auteur: str | None, licence: str, url_description: str) -> str:
    """Ex. « Marché Central, Douala » — Jean Dupont, CC BY-SA 4.0, via Wikimedia Commons (lien)."""
    nom = Path(titre.removeprefix("File:")).stem.replace("_", " ")
    return (f"« {nom} » — {auteur or 'auteur inconnu'}, {licence}, "
            f"via Wikimedia Commons ({url_description})")


# -- Lecture de l'API --------------------------------------------------------------------------

def parametres_requete(categorie: str) -> dict:
    return {
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "categorymembers", "gcmtitle": categorie,
        "gcmtype": "file", "gcmlimit": str(PAR_PAGE),
        "prop": "imageinfo", "iiprop": "url|sha1|size|mime|extmetadata",
        "iiurlwidth": str(LARGEUR_MAX),
        "maxlag": "5",   # recommandé par Wikimedia : on se retire si les serveurs sont chargés
    }


def lire_fichier(page: dict, ville: str) -> dict | None:
    """Une entrée de l'API -> dictionnaire prêt à enregistrer, ou None si refusée."""
    infos = (page.get("imageinfo") or [{}])[0]
    meta = infos.get("extmetadata") or {}
    valeur = lambda cle: (meta.get(cle) or {}).get("value")

    licence = licence_autorisee(valeur("License"), valeur("LicenseShortName"))
    miniature = infos.get("thumburl") or infos.get("url")
    largeur = infos.get("thumbwidth") or infos.get("width")
    if not licence or not miniature or not largeur or largeur > LARGEUR_MAX:
        return None
    if not str(infos.get("mime", "image/")).startswith("image/"):
        return None

    auteur = texte_brut(valeur("Artist"))
    description = infos.get("descriptionurl") or ""
    return {
        "titre": page["title"], "ville": ville, "url_miniature": miniature,
        "largeur": largeur, "hauteur": infos.get("thumbheight") or infos.get("height"),
        "sha1_original": infos.get("sha1"), "auteur": auteur, "licence": licence,
        "licence_url": valeur("LicenseUrl"), "url_description": description,
        "attribution_requise": 1 if str(valeur("AttributionRequired")).lower() == "true" else 0,
        "mention_credit": mention_credit(page["title"], auteur, licence, description),
    }


async def fichiers_de_la_ville(client, collecteur, ville: str, categorie: str,
                               maximum: int) -> list[dict]:
    """Parcourt la catégorie page par page (continuation) jusqu'à `maximum` images retenues."""
    retenus, vus = [], 0
    parametres = parametres_requete(categorie)
    while True:
        reponse = await collecteur.get(client, API, source="commons", params=parametres)
        reponse.raise_for_status()
        donnees = reponse.json()
        for page in (donnees.get("query") or {}).get("pages", []):
            vus += 1
            fichier = lire_fichier(page, ville)
            if fichier:
                retenus.append(fichier)
            if len(retenus) >= maximum:
                return retenus
        # Continuation : l'API indique comment demander la suite.
        suite = donnees.get("continue")
        if not suite:
            break
        parametres = {**parametres, **suite}
    journal.info("%s : %d fichiers examinés, %d retenus", ville, vus, len(retenus))
    return retenus


# -- Téléchargement et enregistrement -----------------------------------------------------------

def nom_de_fichier(fichier: dict) -> Path:
    nom = unquote(Path(urlparse(fichier["url_miniature"]).path).name)
    return DOSSIER / fichier["ville"] / re.sub(r"[^\w.\-]+", "_", nom)


def enregistrer(fichier: dict) -> None:
    colonnes = ["titre", "ville", "url_miniature", "chemin_local", "sha256", "largeur",
                "hauteur", "sha1_original", "auteur", "licence", "licence_url",
                "url_description", "attribution_requise", "mention_credit", "date"]
    with closing(get_connection()) as conn, conn:
        # OR REPLACE : une seconde exécution met la ligne à jour, sans doublon.
        conn.execute(f"INSERT OR REPLACE INTO commons_images ({', '.join(colonnes)})"
                     f" VALUES ({', '.join('?' * len(colonnes))})",
                     [fichier.get(c) for c in colonnes])


async def recuperer_commons(par_ville: int = 10, transport=None) -> dict:
    init_db()
    collecteur = CollecteurResponsable()
    bilan = {"retenues": 0, "refusees": 0, "erreurs": 0}
    async with httpx2.AsyncClient(timeout=60, transport=transport,
                                  follow_redirects=True) as client:
        # Les trois villes en parallèle : le module limite Commons à 3 requêtes.
        listes = await asyncio.gather(*(
            fichiers_de_la_ville(client, collecteur, ville, categorie, par_ville)
            for ville, categorie in CATEGORIES.items()))

        async def telecharger(fichier):
            destination = nom_de_fichier(fichier)
            try:
                async with collecteur.flux(client, fichier["url_miniature"],
                                           source="commons") as reponse:
                    reponse.raise_for_status()
                    infos = await ecrire_image(reponse, destination)
            except ImageRefusee as erreur:
                journal.warning("Miniature refusée %s : %s", fichier["titre"], erreur)
                bilan["refusees"] += 1
                return
            except httpx2.HTTPError as erreur:
                journal.warning("Miniature non téléchargée %s : %s", fichier["titre"], erreur)
                bilan["erreurs"] += 1
                return
            enregistrer({**fichier, "chemin_local": chemin_pour_la_base(destination),
                         "sha256": infos["sha256"], "date": date.today().isoformat()})
            bilan["retenues"] += 1

        await asyncio.gather(*(telecharger(f) for liste in listes for f in liste))
    return bilan


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    options = argparse.ArgumentParser(description="Images libres de Wikimedia Commons")
    options.add_argument("--par-ville", type=int, default=10,
                         help="nombre d'images à retenir par ville (10 par défaut)")
    print(asyncio.run(recuperer_commons(par_ville=options.parse_args().par_ville)))
