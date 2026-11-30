"""Mission 4 (partie 1) : téléchargement asynchrone des photos des annonces.

asyncio + httpx2, en passant par le module de la mission 1 (robots.txt,
Crawl-delay, Retry-After, table requetes). Pour chaque photo :

  1. If-None-Match avec l'ETag déjà connu : 304 => image inchangée, rien à refaire ;
  2. type (Content-Type) et taille (Content-Length) vérifiés AVANT de lire le corps ;
  3. fichier écrit par blocs (jamais entièrement en mémoire), SHA-256 calculé au fil des blocs ;
  4. Pillow vérifie que c'est bien une image, sinon elle est refusée ;
  5. empreinte perceptuelle (pHash) et EXIF : appareil, date, GPS, et jeton de contrôle
     (champ ImageDescription "controle=...") ;
  6. les photos en erreur temporaire sont reprises à la fin.

Les métadonnées sont les mêmes dans les 3 tailles d'une photo (vérifié) : on n'en
télécharge qu'une, la plus proche de TAILLE_CIBLE, ce qui divise le temps par 3.

Lancement : python -m vigie.telechargeur [--limite N]
"""
import argparse
import asyncio
import hashlib
import logging
import re
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx2
import imagehash
from PIL import Image

from vigie import config
from vigie.client_http import CollecteurResponsable
from vigie.database import get_connection, init_db

journal = logging.getLogger(__name__)

TAILLE_CIBLE = 800                  # largeur téléchargée pour chaque photo
TAILLE_MAX = 15 * 1024 * 1024       # au-delà, on refuse (octets)
TYPES_ACCEPTES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MOTIF_TAILLE = re.compile(r"^(?P<base>.+)-(?P<largeur>\d+)(?P<ext>\.\w+)$")

# Numéros des champs EXIF utilisés
EXIF_DESCRIPTION, EXIF_MARQUE, EXIF_MODELE, EXIF_DATE = 270, 271, 272, 306
IFD_EXIF, IFD_GPS, EXIF_DATE_ORIGINE = 0x8769, 0x8825, 36867


class ImageRefusee(Exception):
    """Ce n'est pas une image acceptable (type, taille ou contenu)."""


# -- Choix des photos -----------------------------------------------------------------------

def choisir_une_taille(photos: list[dict], cible: int = TAILLE_CIBLE) -> list[dict]:
    """Une seule taille par photo : la plus grande ne dépassant pas `cible`.

    "/images/a/p1-400.jpg", "-800.jpg", "-1200.jpg" sont la même photo.
    """
    groupes: dict[tuple, list[dict]] = {}
    for photo in photos:
        motif = MOTIF_TAILLE.match(photo["url"])
        cle = (photo["annonce"], motif.group("base") if motif else photo["url"])
        groupes.setdefault(cle, []).append(photo)
    choisies = []
    for tailles in groupes.values():
        sous_cible = [p for p in tailles if (p["largeur"] or 0) <= cible]
        choisies.append(max(sous_cible, key=lambda p: p["largeur"] or 0) if sous_cible
                        else min(tailles, key=lambda p: p["largeur"] or 0))
    return choisies


def photos_a_telecharger(limite: int | None = None) -> list[dict]:
    with closing(get_connection()) as conn:
        lignes = [dict(l) for l in conn.execute(
            "SELECT annonce, url, largeur, etag, chemin_local FROM photos ORDER BY annonce, url")]
    choisies = choisir_une_taille(lignes)
    return choisies[:limite] if limite else choisies


# -- Analyse d'une image ------------------------------------------------------------------------

def degres(valeurs, reference) -> float | None:
    """GPS EXIF (degrés, minutes, secondes) -> degrés décimaux, négatif au sud/à l'ouest."""
    try:
        d, m, s = (float(v) for v in valeurs)
    except (TypeError, ValueError):
        return None
    resultat = d + m / 60 + s / 3600
    return round(-resultat if reference in ("S", "W") else resultat, 6)


def lire_exif(chemin: Path) -> dict:
    with Image.open(chemin) as image:
        exif = image.getexif()
        gps = exif.get_ifd(IFD_GPS)
        description = str(exif.get(EXIF_DESCRIPTION) or "")
        appareil = " ".join(str(exif.get(n)).strip() for n in (EXIF_MARQUE, EXIF_MODELE)
                            if exif.get(n)) or None
        jeton = re.search(r"controle=(\S+)", description)
        return {
            "exif_appareil": appareil,
            "exif_date": exif.get_ifd(IFD_EXIF).get(EXIF_DATE_ORIGINE) or exif.get(EXIF_DATE),
            "exif_lat": degres(gps.get(2), gps.get(1)) if gps else None,
            "exif_lon": degres(gps.get(4), gps.get(3)) if gps else None,
            "jeton": jeton.group(1) if jeton else None,
        }


def analyser(chemin: Path) -> dict:
    """pHash + EXIF. Appelée dans un thread pour ne pas bloquer les téléchargements."""
    with Image.open(chemin) as image:
        phash = str(imagehash.phash(image))
    return {"phash": phash, **lire_exif(chemin)}


def verifier_image(chemin: Path) -> None:
    try:
        with Image.open(chemin) as image:
            image.verify()
    except Exception as erreur:
        raise ImageRefusee(f"contenu illisible comme image : {erreur}") from erreur


# -- Téléchargement d'une photo ------------------------------------------------------------------

def chemin_local(photo: dict) -> Path:
    nom = Path(urlparse(photo["url"]).path).name
    return config.IMAGES_DIR / photo["annonce"] / nom


def chemin_pour_la_base(destination: Path) -> str:
    """Chemin relatif au dépôt ("data/images/...") si possible, sinon absolu."""
    if destination.is_relative_to(config.BASE_DIR):
        return destination.relative_to(config.BASE_DIR).as_posix()
    return str(destination)


async def ecrire_image(reponse, destination: Path) -> dict:
    """Enregistre la réponse (status 200) comme image, avec toutes les vérifications.

    Partagée par les photos du site et les miniatures de Commons.
    Renvoie {sha256, octets, type_mime, etag}. Lève ImageRefusee sinon.
    """
    # Vérifications AVANT de lire le corps.
    type_mime = reponse.headers.get("Content-Type", "").split(";")[0].strip().lower()
    if type_mime not in TYPES_ACCEPTES:
        raise ImageRefusee(f"type refusé : {type_mime or 'absent'}")
    annoncee = int(reponse.headers.get("Content-Length") or 0)
    if annoncee > TAILLE_MAX:
        raise ImageRefusee(f"taille annoncée trop grande : {annoncee} octets")

    # Écriture par blocs dans un fichier temporaire, SHA-256 au fil de l'eau.
    destination.parent.mkdir(parents=True, exist_ok=True)
    provisoire = destination.with_name(destination.name + ".part")
    empreinte, recus = hashlib.sha256(), 0
    try:
        with open(provisoire, "wb") as fichier:
            async for bloc in reponse.aiter_bytes(65536):
                recus += len(bloc)
                if recus > TAILLE_MAX:
                    raise ImageRefusee("taille réelle trop grande")
                empreinte.update(bloc)
                fichier.write(bloc)
        if annoncee and recus != annoncee:
            raise ImageRefusee(f"fichier incomplet : {recus}/{annoncee} octets")
        verifier_image(provisoire)
    except BaseException:
        provisoire.unlink(missing_ok=True)
        raise
    provisoire.replace(destination)   # le fichier n'apparaît que s'il est complet
    return {"sha256": empreinte.hexdigest(), "octets": recus, "type_mime": type_mime,
            "etag": reponse.headers.get("ETag")}


async def telecharger_photo(client, collecteur, photo: dict) -> dict:
    """Renvoie {"etat": "telechargee" | "inchangee" | "refusee", ...}."""
    destination = chemin_local(photo)
    entetes = {}
    if photo.get("etag") and destination.exists():
        entetes["If-None-Match"] = photo["etag"]

    async with collecteur.flux(client, photo["url"], headers=entetes) as reponse:
        if reponse.status_code == 304:
            return {"etat": "inchangee"}
        if reponse.status_code != 200:
            raise httpx2.HTTPStatusError(f"statut {reponse.status_code}",
                                         request=reponse.request, response=reponse)
        fichier = await ecrire_image(reponse, destination)

    analyse = await asyncio.to_thread(analyser, destination)
    return {"etat": "telechargee", "chemin_local": chemin_pour_la_base(destination),
            **fichier, **analyse}


def enregistrer_resultat(photo: dict, resultat: dict, jour: str) -> None:
    if resultat["etat"] != "telechargee":
        return
    with closing(get_connection()) as conn, conn:
        conn.execute(
            "UPDATE photos SET chemin_local=?, etag=?, sha256=?, phash=?, exif_appareil=?,"
            " exif_date=?, exif_lat=?, exif_lon=?, octets=?, type_mime=?, telechargee_le=?"
            " WHERE annonce=? AND url=?",
            (resultat["chemin_local"], resultat["etag"], resultat["sha256"], resultat["phash"],
             resultat["exif_appareil"], resultat["exif_date"], resultat["exif_lat"],
             resultat["exif_lon"], resultat["octets"], resultat["type_mime"],
             datetime.now(timezone.utc).isoformat(timespec="seconds"),
             photo["annonce"], photo["url"]))
        if resultat["jeton"]:
            conn.execute("INSERT OR IGNORE INTO controles (chemin, jeton, jour, source)"
                         " VALUES (?, ?, ?, 'image')",
                         (urlparse(photo["url"]).path, resultat["jeton"], jour))


# -- Toutes les photos -------------------------------------------------------------------------------

async def telecharger(limite: int | None = None, base: str | None = None,
                      transport=None, reprises: int = 1) -> dict:
    """Télécharge les photos ; reprend une fois celles en erreur temporaire."""
    init_db()
    jour = date.today().isoformat()
    photos = photos_a_telecharger(limite)
    bilan = {"telechargee": 0, "inchangee": 0, "refusee": 0, "erreur": 0}
    collecteur = CollecteurResponsable(base)

    async with httpx2.AsyncClient(timeout=60, transport=transport) as client:

        async def traiter(photo):
            try:
                resultat = await telecharger_photo(client, collecteur, photo)
            except ImageRefusee as erreur:
                journal.warning("Refusée %s : %s", photo["url"], erreur)
                bilan["refusee"] += 1
                return None
            except (httpx2.HTTPError, OSError) as erreur:   # temporaire : à reprendre
                journal.warning("Erreur %s : %s", photo["url"], erreur)
                return photo
            enregistrer_resultat(photo, resultat, jour)
            bilan[resultat["etat"]] += 1
            return None

        # Le module de la mission 1 limite déjà la concurrence et le débit.
        a_reprendre = [p for p in await asyncio.gather(*(traiter(p) for p in photos)) if p]
        for _ in range(reprises):
            if not a_reprendre:
                break
            journal.info("Reprise de %d photo(s) en erreur", len(a_reprendre))
            a_reprendre = [p for p in await asyncio.gather(*(traiter(p) for p in a_reprendre)) if p]
        bilan["erreur"] = len(a_reprendre)
    return bilan


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    parametres = argparse.ArgumentParser(description="Téléchargement des photos des annonces")
    parametres.add_argument("--limite", type=int, help="nombre maximal de photos")
    print(asyncio.run(telecharger(limite=parametres.parse_args().limite)))
