import asyncio
import hashlib
import json
import re
from datetime import date
from urllib.parse import urljoin, urlparse
import httpx2
import pytesseract
from PIL import Image
from playwright.async_api import async_playwright
from vigie.config import WOURI_URL, WOURI_LOGIN, WOURI_PASSWORD, CAPTURES_DIR, UA_WOURI
from vigie.database import get_connection, init_db
from vigie.client_http import CollecteurResponsable

NAVIGATEUR = "chromium"

def _sha256_fichier(chemin) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(65536), b""):
            h.update(bloc)
    return h.hexdigest()

def _extraire_urls_images(html_imgs: list[dict], base_url: str) -> list[tuple[str, int | None]]:
    resultats = []
    for item in html_imgs:
        srcset = item.get("srcset", "")
        if srcset:
            for entree in srcset.split(","):
                rel_url, _, desc = entree.strip().partition(" ")
                if rel_url:
                    url_abs = urljoin(base_url, rel_url)
                    desc_clean = desc.strip()
                    largeur = int(desc_clean[:-1]) if desc_clean.endswith("w") and desc_clean[:-1].isdigit() else None
                    resultats.append((url_abs, largeur))
        elif item.get("src"):
            url_abs = urljoin(base_url, item["src"])
            m = re.search(r"-(\d+)\.\w+$", url_abs)
            largeur = int(m.group(1)) if m else None
            resultats.append((url_abs, largeur))
    return resultats

async def executer_captures_et_api():
    init_db()
    aujourdhui = date.today().isoformat()

    with get_connection() as conn:
        annonces = conn.execute(
            "SELECT id, url FROM annonces WHERE date_collecte = ? ORDER BY id",
            (aujourdhui,),
        ).fetchall()

    if not annonces:
        print("Aucune annonce trouvée pour aujourd'hui. Lance d'abord la Mission 2 (Scrapy).")
        return

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 900},
            device_scale_factor=1,
            user_agent=UA_WOURI,
        )
        page = await context.new_page()

        # 1. Captures des annonces et chargement complet des galeries
        for row in annonces:
            annonce_id = row["id"]
            url = row["url"]
            await page.goto(url, wait_until="networkidle")

            # Défiler jusqu'à la galerie pour déclencher l'IntersectionObserver
            suite = page.locator(".galerie-suite")
            if await suite.count() > 0:
                await suite.scroll_into_view_if_needed()
                await page.wait_for_timeout(300)
                await page.wait_for_load_state("networkidle")

            # Attendre que toutes les balises <img> soient complètement chargées
            await page.evaluate("""async () => {
                const imgs = Array.from(document.querySelectorAll('img'));
                await Promise.all(imgs.map(img => img.complete ? Promise.resolve() : new Promise(res => {
                    img.onload = res; img.onerror = res;
                })));
            }""")

            # Relever toutes les images présentes dans le DOM (y compris celles chargées en JS)
            imgs_dom = await page.evaluate("""() =>
                Array.from(document.querySelectorAll('article.annonce img')).map(img => ({
                    src: img.getAttribute('src') || '',
                    srcset: img.getAttribute('srcset') || ''
                }))
            """)
            photos_trouvees = _extraire_urls_images(imgs_dom, url)

            # Capture du bloc article.annonce
            chemin_capture = CAPTURES_DIR / f"{annonce_id}_{aujourdhui}.png"
            bloc = page.locator("article.annonce")
            await bloc.screenshot(path=str(chemin_capture))
            sha = _sha256_fichier(chemin_capture)

            # Lecture OCR du canvas controle-visuel s'il est présent
            jeton_visuel = None
            ctrl = page.locator("canvas.controle-visuel")
            if await ctrl.count() > 0:
                tmp_ctrl = CAPTURES_DIR / f"_tmp_ctrl_{annonce_id}.png"
                await ctrl.screenshot(path=str(tmp_ctrl))
                try:
                    txt = pytesseract.image_to_string(Image.open(tmp_ctrl), config="--psm 7").strip()
                    if txt:
                        jeton_visuel = txt
                except Exception:
                    pass
                finally:
                    if tmp_ctrl.exists():
                        tmp_ctrl.unlink()

            with get_connection() as conn:
                for p_url, p_largeur in photos_trouvees:
                    conn.execute(
                        "INSERT OR IGNORE INTO photos (annonce, url, largeur) VALUES (?, ?, ?)",
                        (annonce_id, p_url, p_largeur),
                    )
                conn.execute(
                    """
                    INSERT INTO captures (annonce, chemin, sha256, date, url, navigateur)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(annonce, date) DO UPDATE SET
                        chemin=excluded.chemin, sha256=excluded.sha256, url=excluded.url, navigateur=excluded.navigateur
                    """,
                    (annonce_id, str(chemin_capture), sha, aujourdhui, url, NAVIGATEUR),
                )
                if jeton_visuel:
                    chemin_rel = urlparse(url).path
                    conn.execute(
                        "INSERT OR IGNORE INTO controles (chemin, jeton, jour, source) VALUES (?, ?, ?, ?)",
                        (chemin_rel, jeton_visuel, aujourdhui, "visuel"),
                    )

    # 2. Connexion à l'espace partenaire pour récupérer le cookie de session
        await page.goto(f"{WOURI_URL}/espace/connexion", wait_until="networkidle")
        await page.fill("#identifiant", WOURI_LOGIN)
        await page.fill("#mot_de_passe", WOURI_PASSWORD)
        await page.click('#form-connexion button[type="submit"]')
        await page.wait_for_load_state("networkidle")

        cookies_pw = await context.cookies()
        cookies_dict = {c["name"]: c["value"] for c in cookies_pw}
        await browser.close()


    # 3. Rejouer directement la requête API interne avec notre client HTTP responsable (Mission 1)
    collecteur = CollecteurResponsable()
    async with httpx2.AsyncClient(cookies=cookies_dict) as client:
        resp = await collecteur.get(
            client,
            f"{WOURI_URL}/espace/api/statistiques",
            source="wouri",
            headers={"X-Requested-With": "fetch"},
        )
        if resp.status_code == 200:
            stats_json = json.dumps(resp.json(), ensure_ascii=False)
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO stats_partenaire (date, donnees_json) VALUES (?, ?)
                    ON CONFLICT(date) DO UPDATE SET donnees_json=excluded.donnees_json
                    """,
                    (aujourdhui, stats_json),
                )
            print("Statistiques partenaire enregistrées avec succès !")
        else:
            print(f"Échec récupération API partenaire : statut {resp.status_code}")

if __name__ == "__main__":
    asyncio.run(executer_captures_et_api())
