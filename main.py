import asyncio
import logging
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from vigie.config import BASE_DIR, DATA_DIR, WOURI_GROUPE
from vigie.database import get_connection, init_db
from vigie.captures import executer_captures_et_api
from vigie.telechargeur import executer_telechargements
from vigie.ocr import evaluer_reference, executer_verifications
from vigie.cyber import lister_photos_gps, recuperer_et_analyser_journal
from vigie.asi import generer_miniatures_rapport, mesurer_stockage

LOG_FILE = DATA_DIR / "vigie.log"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("vigie")

def generer_rapports(durees: dict, erreurs: list[str], stats_cache: dict, eval_ia: dict, gps_list: list[dict], res_cyber: dict):
    aujourdhui = date.today().isoformat()
    with get_connection() as conn:
        nb_annonces = next(iter(conn.execute("SELECT count(*) FROM annonces WHERE date_collecte = ?", (aujourdhui,)).fetchone()))
        nb_images = next(iter(conn.execute("SELECT count(DISTINCT chemin_local) FROM photos WHERE chemin_local IS NOT NULL").fetchone()))
        nb_captures = next(iter(conn.execute("SELECT count(*) FROM captures WHERE date = ?", (aujourdhui,)).fetchone()))
        suspectes = conn.execute(
            """
            SELECT v.annonce, a.titre, a.partenaire, v.prix_saisi, v.prix_lu, v.ecart, v.statut, c.chemin
            FROM verifications v
            JOIN annonces a ON v.annonce = a.id AND v.date = a.date_collecte
            LEFT JOIN captures c ON v.annonce = c.annonce AND v.date = c.date
            WHERE v.date = ? AND v.statut != 'conforme'
            ORDER BY v.annonce
            """,
            (aujourdhui,),
        ).fetchall()
        commons = conn.execute("SELECT titre, auteur, licence, mention_credit FROM commons_images").fetchall()

    stockage = mesurer_stockage()
    rapport_md = DATA_DIR / f"rapport_{aujourdhui}.md"
    resultats_md = BASE_DIR / "resultats.md"

    lignes = [
        f"# Rapport Vigie Wouri Marketplace — {aujourdhui} (Groupe {WOURI_GROUPE})",
        "",
        "## 1. Synthèse de l'exécution (Mission 6)",
        f"- **Annonces collectées :** {nb_annonces}",
        f"- **Images téléchargées :** {nb_images}",
        f"- **Captures réalisées :** {nb_captures}",
        f"- **Annonces suspectes signalées :** {len(suspectes)}",
        f"- **Images Wikimedia Commons retenues :** {len(commons)}",
        "",
        "## 2. Annonces suspectes signalées",
        "| Annonce | Titre | Partenaire | Prix saisi | Prix lu OCR | Statut | Miniature |",
        "| :--- | :--- | :--- | :---: | :---: | :--- | :--- |",
    ]
    for s in suspectes:
        mini_rel = f"miniatures/{Path(s['chemin']).name}" if s["chemin"] else "-"
        lignes.append(f"| {s['annonce']} | {s['titre']} | {s['partenaire']} | {s['prix_saisi']} | {s['prix_lu']} | {s['statut']} | ![{s['annonce']}]({mini_rel}) |")

    lignes += [
        "",
        "## 3. Volet IA : Évaluation OCR & Matrice de confusion",
        "| Prétraitement | Corrects | Total | Taux de réussite (%) |",
        "| :--- | :---: | :---: | :---: |",
    ]
    for meth, info in eval_ia.get("taux_methodes", {}).items():
        lignes.append(f"| {meth} | {info['corrects']} | {info['total']} | {info['taux_pct']} % |")

    conf = eval_ia.get("confusion", {})
    lignes += [
        "",
        f"- **Méthode retenue :** `{eval_ia.get('meilleure_methode')}`",
        f"- **Matrice de confusion :** VP={conf.get('VP', 0)}, FP={conf.get('FP', 0)}, FN={conf.get('FN', 0)}, VN={conf.get('VN', 0)}",
        f"- **Précision :** {conf.get('precision', 0)} | **Rappel :** {conf.get('rappel', 0)}",
        "",
        "## 4. Volet Cybersécurité : Métadonnées GPS & Robot du 14 novembre",
        f"### 4.1 Photos contenant des coordonnées GPS ({len(gps_list)} fichiers / 14 annonces)",
        "| Annonce | Partenaire | Latitude | Longitude | Appareil |",
        "| :--- | :--- | :---: | :---: | :--- |",
    ]
    for g in gps_list:
        lignes.append(f"| {g['annonce']} | {g['partenaire']} | {g['latitude']} | {g['longitude']} | {g['appareil'] or 'Inconnu'} |")

    lignes += [
        "",
        "### 4.2 Analyse du journal d'accès du 14 novembre 2026",
        "| IP | User-Agent | Requêtes | Débit max/min | Part images (%) | URLs interdites |",
        "| :--- | :--- | :---: | :---: | :---: | :---: |",
    ]
    for rob in res_cyber.get("robots_detectes", []):
        lignes.append(f"| {rob['ip']} | {rob['user_agent']} | {rob['nb_requetes']} | {rob['debit_max_min']} | {rob['part_images_pct']} % | {rob['nb_interdites']} |")

    lignes += [
        "",
        "## 5. Images Wikimedia Commons retenues et crédits",
    ]
    for c in commons:
        lignes.append(f"- **{c['titre']}** : {c['mention_credit']}")

    lignes += [
        "",
        "## 6. Volet ASI : Performances, Stockage & Cache HTTP 304",
        "| Étape | Durée (s) |",
        "| :--- | :---: |",
    ]
    for etape, sec in durees.items():
        lignes.append(f"| {etape} | {sec} s |")

    lignes += [
        "",
        f"- **Réponses HTTP 304 (cache) :** {stats_cache.get('nb_304', 0)} ({stats_cache.get('octets_economises', 0)} octets économisés)",
        f"- **Volumétrie fichiers :** {stockage}",
        "",
        "## 7. Erreurs rencontrées lors de l'exécution",
    ]
    if erreurs:
        for err in erreurs:
            lignes.append(f"- {err}")
    else:
        lignes.append("- Aucune erreur signalée.")

    contenu_final = "\n".join(lignes)
    rapport_md.write_text(contenu_final, encoding="utf-8")
    resultats_md.write_text(contenu_final, encoding="utf-8")
    logger.info(f"Rapports générés : {rapport_md} et {resultats_md}")

async def main():
    init_db()
    durees = {}
    erreurs = []
    stats_cache = {"nb_304": 0, "octets_economises": 0}
    eval_ia = {}
    gps_list = []
    res_cyber = {}

    t0 = time.perf_counter()
    try:
        logger.info("=== Démarrage Mission 2 : Crawl Scrapy ===")
        env = dict(**os.environ, PYTHONPATH=".", SCRAPY_SETTINGS_MODULE="vigie.crawler.settings")
        subprocess.run([sys.executable, "-m", "scrapy", "crawl", "wouri"], check=True, env=env)
    except Exception as e:
        logger.error(f"Erreur Mission 2 : {e}")
        erreurs.append(f"Mission 2 (Scrapy) : {e}")
    durees["Mission 2 (Scrapy)"] = round(time.perf_counter() - t0, 2)

    t0 = time.perf_counter()
    try:
        logger.info("=== Démarrage Mission 3 : Captures Playwright & API ===")
        await executer_captures_et_api()
    except Exception as e:
        logger.error(f"Erreur Mission 3 : {e}")
        erreurs.append(f"Mission 3 (Playwright/API) : {e}")
    durees["Mission 3 (Playwright/API)"] = round(time.perf_counter() - t0, 2)

    t0 = time.perf_counter()
    try:
        logger.info("=== Démarrage Mission 4 : Téléchargements Async & Commons ===")
        stats_cache = await executer_telechargements()
    except Exception as e:
        logger.error(f"Erreur Mission 4 : {e}")
        erreurs.append(f"Mission 4 (Téléchargements) : {e}")
    durees["Mission 4 (Téléchargements)"] = round(time.perf_counter() - t0, 2)

    t0 = time.perf_counter()
    try:
        logger.info("=== Démarrage Mission 5 & IA : OCR & Vérifications ===")
        eval_ia = evaluer_reference()
        executer_verifications(eval_ia.get("meilleure_methode", "3_recadrage_binarisation"))
    except Exception as e:
        logger.error(f"Erreur Mission 5 : {e}")
        erreurs.append(f"Mission 5 (OCR/IA) : {e}")
    durees["Mission 5 (OCR/IA)"] = round(time.perf_counter() - t0, 2)

    t0 = time.perf_counter()
    try:
        logger.info("=== Démarrage Volets Cyber, ASI & Rapport ===")
        gps_list = lister_photos_gps()
        res_cyber = await recuperer_et_analyser_journal()
        generer_miniatures_rapport()
    except Exception as e:
        logger.error(f"Erreur Volets Cyber/ASI : {e}")
        erreurs.append(f"Volets Cyber/ASI : {e}")
    durees["Volets Cyber/ASI"] = round(time.perf_counter() - t0, 2)

    generer_rapports(durees, erreurs, stats_cache, eval_ia, gps_list, res_cyber)

if __name__ == "__main__":
    asyncio.run(main())
