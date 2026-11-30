import re
from collections import Counter, defaultdict
from pathlib import Path
import httpx2
from PIL import Image
from playwright.async_api import async_playwright
from vigie.config import WOURI_URL, WOURI_LOGIN, WOURI_PASSWORD, UA_WOURI, DATA_DIR
from vigie.database import get_connection, init_db
from vigie.client_http import CollecteurResponsable

LOG_PATTERN = re.compile(
    r'^(?P<ip>\S+) \S+ \S+ \[(?P<date>[^\]]+)\] "(?P<methode>\S+) (?P<chemin>\S+) [^"]+" (?P<statut>\d+) (?P<octets>\d+) "(?P<referer>[^"]*)" "(?P<ua>[^"]*)"'
)
INTERDITS_ROBOTS = ("/recherche", "/images/originaux/")

def lister_photos_gps() -> list[dict]:
    init_db()
    with get_connection() as conn:
        lignes = conn.execute(
            """
            SELECT DISTINCT p.annonce, a.partenaire, p.exif_lat AS latitude, p.exif_lon AS longitude, p.exif_appareil AS appareil, p.chemin_local
            FROM photos p
            LEFT JOIN annonces a ON p.annonce = a.id
            WHERE p.exif_lat IS NOT NULL AND p.exif_lon IS NOT NULL
            ORDER BY p.annonce
            """
        ).fetchall()
    return [dict(r) for r in lignes]

def nettoyer_exif_image(source: str | Path, destination: str | Path) -> Path:
    """Supprime toutes les mÃ©tadonnÃ©es EXIF/IPTC/XMP d'une image en rÃ©Ã©crivant uniquement ses pixels."""
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as img:
        img_sans_exif = Image.new(img.mode, img.size)
        img_sans_exif.putdata(list(img.getdata()))
        img_sans_exif.save(dest, format=img.format or "JPEG", quality=92)
    return dest

def analyser_journal_14_novembre(contenu_log: str) -> dict:
    """Analyse le journal du 14 novembre, calcule les mÃ©triques par IP et dÃ©tecte le robot agressif."""
    par_ip: dict[str, dict] = defaultdict(lambda: {
        "user_agents": set(),
        "requetes": 0,
        "par_minute": Counter(),
        "images": 0,
        "interdites": 0,
        "a_charge_assets": False,
    })

    for ligne in contenu_log.splitlines():
        m = LOG_PATTERN.match(ligne.strip())
        if not m:
            continue
        ip = m.group("ip")
        # Ex: 14/Nov/2026:03:19:14 +0100 -> minute = 14/Nov/2026:03:19
        minute = m.group("date")[:17]
        chemin = m.group("chemin")
        ua = m.group("ua")

        info = par_ip[ip]
        info["user_agents"].add(ua)
        info["requetes"] += 1
        info["par_minute"][minute] += 1

        if chemin.startswith("/images/"):
            info["images"] += 1
        if any(chemin.startswith(interdit) for interdit in INTERDITS_ROBOTS):
            info["interdites"] += 1
        if chemin.startswith("/static/"):
            info["a_charge_assets"] = True

    # Script de dÃ©tection : un visiteur humain charge des ressources statiques (CSS/JS),
    # a un dÃ©bit modÃ©rÃ© (< 30 req/min) et ne demande pas d'URLs interdites par robots.txt.
    robots_detectes = []
    humains = []

    for ip, info in par_ip.items():
        debit_max = max(info["par_minute"].values()) if info["par_minute"] else 0
        part_images = round((info["images"] / info["requetes"]) * 100, 2) if info["requetes"] else 0.0
        resume = {
            "ip": ip,
            "user_agent": " | ".join(sorted(info["user_agents"])),
            "nb_requetes": info["requetes"],
            "debit_max_min": debit_max,
            "part_images_pct": part_images,
            "nb_interdites": info["interdites"],
        }
        # CritÃ¨res de dÃ©tection du robot aspirateur (aucun faux positif sur humain ou crawler poli)
        est_robot_aspirateur = (
            debit_max >= 150
            or info["interdites"] > 0
            or (part_images > 80.0 and info["requetes"] > 100 and not info["a_charge_assets"])
        )
        if est_robot_aspirateur:
            robots_detectes.append(resume)
        else:
            humains.append(resume)

    return {
        "robots_detectes": robots_detectes,
        "humains_preserves": len(humains),
        "total_ips": len(par_ip),
    }

async def recuperer_et_analyser_journal() -> dict:
    """Se connecte Ã  l'espace partenaire et tÃ©lÃ©charge le journal du 14 novembre via le module Mission 1."""
    cache_log = DATA_DIR / "journal_14_nov.log"
    if not cache_log.exists():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(user_agent=UA_WOURI)
            page = await context.new_page()
            await page.goto(f"{WOURI_URL}/espace/connexion", wait_until="networkidle")
            await page.fill("#identifiant", WOURI_LOGIN)
            await page.fill("#mot_de_passe", WOURI_PASSWORD)
            await page.click('#form-connexion button[type="submit"]')
            await page.wait_for_load_state("networkidle")

            await page.goto(f"{WOURI_URL}/espace/journaux/", wait_until="networkidle")
            lien_14 = await page.locator('a[href*="14"]').first.get_attribute("href")
            cookies_dict = {c["name"]: c["value"] for c in await context.cookies()}
            await browser.close()

            collecteur = CollecteurResponsable()
        url_log = f"{WOURI_URL}/espace/journaux/acces-2026-11-14.log"
        async with httpx2.AsyncClient(cookies=cookies_dict) as client:
            resp = await collecteur.get(client, url_log, source="wouri")
            if resp.status_code == 200:
                cache_log.write_text(resp.text, encoding="utf-8")


    contenu = cache_log.read_text(encoding="utf-8") if cache_log.exists() else ""
    return analyser_journal_14_novembre(contenu)

if __name__ == "__main__":
    import asyncio
    gps_list = lister_photos_gps()
    print(f"Photos avec GPS ({len(gps_list)}) :", gps_list[:3])
    res_log = asyncio.run(recuperer_et_analyser_journal())
    print("Analyse journal 14 nov :", res_log)

