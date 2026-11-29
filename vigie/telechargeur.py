import asyncio
import hashlib
import re
import time
from pathlib import Path
from urllib.parse import urlparse
import httpx2
import imagehash
from PIL import Image, ExifTags
from vigie.config import IMAGES_DIR, UA_WOURI, UA_COMMONS
from vigie.database import get_connection, init_db
from vigie.client_http import CollecteurResponsable

COMMONS_API = "".join(["https://", "commons.", "wikimedia.org", "/w/api.php"])
CATEGORIES_VILLES = ["Category:Douala", "Category:YaoundÃ©", "Category:Bafoussam"]
LICENCES_AUTORISEES = ("public domain", "cc0", "cc by", "cc-by")


def _dms_vers_degres(dms, ref: str) -> float | None:
    try:
        d, m, s = tuple(dms)
        deg = float(d) + float(m) / 60.0 + float(s) / 3600.0
        if ref in ("S", "W"):
            deg = -deg
        return round(deg, 6)
    except Exception:
        return None


def _extraire_exif(img: Image.Image) -> dict:
    infos = {"appareil": None, "date": None, "lat": None, "lon": None}
    try:
        exif_raw = img.getexif()
        if not exif_raw:
            return infos
        tags = {ExifTags.TAGS.get(k, k): v for k, v in exif_raw.items()}
        make = str(tags.get("Make", "")).strip()
        model = str(tags.get("Model", "")).strip()
        appareil = f"{make} {model}".strip()
        infos["appareil"] = appareil or None
        infos["date"] = str(tags.get("DateTimeOriginal") or tags.get("DateTime") or "").strip() or None

        gps_ifd = exif_raw.get_ifd(0x8825)
        if gps_ifd:
            gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_ifd.items()}
            if "GPSLatitude" in gps and "GPSLatitudeRef" in gps:
                infos["lat"] = _dms_vers_degres(gps["GPSLatitude"], gps["GPSLatitudeRef"])
            if "GPSLongitude" in gps and "GPSLongitudeRef" in gps:
                infos["lon"] = _dms_vers_degres(gps["GPSLongitude"], gps["GPSLongitudeRef"])
    except Exception:
        pass
    return infos


def _analyser_image_locale(chemin: Path) -> tuple[str, str, dict]:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(65536), b""):
            h.update(bloc)
    sha = h.hexdigest()

    with Image.open(chemin) as img:
        phash = str(imagehash.phash(img))
        exif = _extraire_exif(img)
    return sha, phash, exif


async def telecharger_fichier_stream(
    client: httpx2.AsyncClient,
    collecteur: CollecteurResponsable,
    url: str,
    destination: Path,
    source: str = "wouri",
    etag_actuel: str | None = None,
) -> tuple[str, str | None, int]:
    """
    TÃ©lÃ©charge un fichier par blocs avec gestion ETag et reprise sur erreur.
    Retourne (statut_op, nouvel_etag, octets_telecharges).
    """
    if source == "wouri":
        await collecteur.charger_robots(client)
        if not collecteur.est_autorise_wouri(url):
            return "ignore", None, 0

    headers = {"User-Agent": UA_WOURI if source == "wouri" else UA_COMMONS}
    if etag_actuel and destination.exists():
        headers["If-None-Match"] = etag_actuel

    async with collecteur.semaphores[source]:
        for tentative in range(3):
            if source == "wouri" and collecteur.crawl_delay > 0:
                await asyncio.sleep(collecteur.crawl_delay)

            t0 = time.perf_counter()
            try:
                async with client.stream("GET", url, headers=headers, follow_redirects=True) as resp:
                    duree = (time.perf_counter() - t0) * 1000

                    if resp.status_code == 304:
                        collecteur._log_requete(source, url, 304, 0, duree)
                        return "304", etag_actuel, 0

                    if resp.status_code in (429, 503):
                        collecteur._log_requete(source, url, resp.status_code, 0, duree)
                        ra = resp.headers.get("Retry-After")
                        attente = float(ra) if ra and ra.isdigit() else 5.0 * (tentative + 1)
                        await asyncio.sleep(max(5.0, attente))
                        continue

                    if resp.status_code != 200:
                        collecteur._log_requete(source, url, resp.status_code, 0, duree)
                        return "erreur", None, 0

                    ctype = resp.headers.get("Content-Type", "").lower()
                    clen = int(resp.headers.get("Content-Length", "0") or "0")
                    if not ctype.startswith("image/") or clen > 20 * 1024 * 1024:
                        collecteur._log_requete(source, url, resp.status_code, 0, duree)
                        return "ignore", None, 0

                    destination.parent.mkdir(parents=True, exist_ok=True)
                    octets = 0
                    with open(destination, "wb") as f:
                        async for chunk in resp.aiter_bytes(chunk_size=16384):
                            f.write(chunk)
                            octets += len(chunk)

                    collecteur._log_requete(source, url, 200, octets, duree)
                    return "ok", resp.headers.get("ETag"), octets
            except Exception:
                await asyncio.sleep(2.0 * (tentative + 1))

    return "erreur", None, 0


async def telecharger_photos_wouri(client: httpx2.AsyncClient, collecteur: CollecteurResponsable) -> dict:
    with get_connection() as conn:
        lignes = conn.execute(
            "SELECT id, annonce, url, largeur, chemin_local, etag FROM photos ORDER BY annonce, largeur DESC"
        ).fetchall()

    urls_vues = set()
    taches = []
    for row in lignes:
        url = row["url"]
        if url in urls_vues:
            continue
        urls_vues.add(url)
        nom_fichier = Path(urlparse(url).path).name
        dest = IMAGES_DIR / "wouri" / nom_fichier
        taches.append((row, dest))

    print(f"TÃ©lÃ©chargement de {len(taches)} photos Wouri uniques...")
    nb_ok, nb_304, octets_eco = 0, 0, 0

    for idx, (row, dest) in enumerate(taches, start=1):
        statut, nouvel_etag, _ = await telecharger_fichier_stream(
            client, collecteur, row["url"], dest, source="wouri", etag_actuel=row["etag"]
        )
        if statut == "304":
            nb_304 += 1
            if dest.exists():
                octets_eco += dest.stat().st_size
        elif statut == "ok":
            nb_ok += 1
            sha, phash, exif = _analyser_image_locale(dest)
            with get_connection() as conn:
                conn.execute(
                    """
                    UPDATE photos SET
                        chemin_local = ?, etag = ?, sha256 = ?, phash = ?,
                        exif_appareil = ?, exif_date = ?, exif_lat = ?, exif_lon = ?
                    WHERE url = ?
                    """,
                    (
                        str(dest), nouvel_etag, sha, phash,
                        exif["appareil"], exif["date"], exif["lat"], exif["lon"],
                        row["url"],
                    ),
                )
        if idx % 50 == 0:
            print(f"  Progression Wouri : {idx}/{len(taches)}...")

    print(f"Photos Wouri : {nb_ok} tÃ©lÃ©chargÃ©es, {nb_304} inchangÃ©es (304), {octets_eco} octets Ã©conomisÃ©s.")
    return {"nb_304": nb_304, "octets_economises": octets_eco}


def _licence_est_autorisee(licence: str) -> bool:
    lic = licence.lower()
    return any(autorisee in lic for autorisee in LICENCES_AUTORISEES)


def _nettoyer_html(texte: str) -> str:
    return re.sub(r"<[^>]+>", "", texte or "").strip()


async def collecter_wikimedia_commons(
    client: httpx2.AsyncClient, collecteur: CollecteurResponsable, max_par_ville: int = 10
):
    print("Collecte des images Wikimedia Commons (Douala, YaoundÃ©, Bafoussam)...")
    total_retenues = 0

    for categorie in CATEGORIES_VILLES:
        gcmcontinue = None
        retenues_ville = 0

        while retenues_ville < max_par_ville:
            params = {
                "action": "query",
                "format": "json",
                "generator": "categorymembers",
                "gcmtitle": categorie,
                "gcmtype": "file",
                "gcmlimit": "20",
                "prop": "imageinfo",
                "iiprop": "url|sha1|extmetadata",
                "iiurlwidth": "800",
            }
            if gcmcontinue:
                params["gcmcontinue"] = gcmcontinue

            resp = await collecteur.get(client, COMMONS_API, source="commons", params=params)
            if resp.status_code != 200:
                break

            data = resp.json()
            pages = data.get("query", {}).get("pages", {})
            for page_info in pages.values():
                if retenues_ville >= max_par_ville:
                    break
                titre = page_info.get("title", "")
                ii_list = page_info.get("imageinfo", [])
                if not ii_list:
                    continue
                ii = next(iter(ii_list))
                meta = ii.get("extmetadata", {})
                licence = _nettoyer_html(meta.get("LicenseShortName", {}).get("value", ""))
                if not licence or not _licence_est_autorisee(licence):
                    continue

                auteur = _nettoyer_html(meta.get("Artist", {}).get("value", "")) or "Auteur non prÃ©cisÃ©"
                url_desc = ii.get("descriptionurl", "")
                url_miniature = ii.get("thumburl") or ii.get("url")
                if not url_miniature:
                    continue

                nom_propre = re.sub(r"[^a-zA-Z0-9._-]", "_", titre.replace("File:", ""))
                dest = IMAGES_DIR / "commons" / nom_propre
                statut, _, _ = await telecharger_fichier_stream(
                    client, collecteur, url_miniature, dest, source="commons"
                )
                if statut in ("ok", "304") and dest.exists():
                    sha, _, _ = _analyser_image_locale(dest)
                    mention = f"Photo : {auteur} â€” Licence : {licence} â€” Source : Wikimedia Commons ({url_desc})"
                    with get_connection() as conn:
                        conn.execute(
                            """
                            INSERT INTO commons_images (titre, url_miniature, chemin_local, sha256, auteur, licence, url_description, mention_credit)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(titre) DO UPDATE SET
                                chemin_local=excluded.chemin_local, sha256=excluded.sha256, mention_credit=excluded.mention_credit
                            """,
                            (titre, url_miniature, str(dest), sha, auteur, licence, url_desc, mention),
                        )
                    retenues_ville += 1
                    total_retenues += 1

            gcmcontinue = data.get("continue", {}).get("gcmcontinue")
            if not gcmcontinue:
                break

    print(f"Wikimedia Commons : {total_retenues} images libres de droits retenues et crÃ©ditÃ©es.")


async def executer_telechargements() -> dict:
    init_db()
    collecteur = CollecteurResponsable()
    async with httpx2.AsyncClient(timeout=30.0) as client:
        stats_cache = await telecharger_photos_wouri(client, collecteur)
        await collecter_wikimedia_commons(client, collecteur, max_par_ville=10)
    return stats_cache


if __name__ == "__main__":
    asyncio.run(executer_telechargements())



