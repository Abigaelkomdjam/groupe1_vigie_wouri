"""Mission 6 : la Vigie en une seule commande.

Enchaîne toutes les étapes. Chacune est chronométrée et enregistrée dans la
table etapes ; une étape en échec est journalisée (fichier data/journaux/vigie.log
et table etapes) et n'empêche pas les suivantes de tourner.

Lancement :
  python -m vigie                       toutes les étapes
  python -m vigie --sans commons        toutes sauf Commons (pas d'Internet, par exemple)
  python -m vigie --seulement rapport   une seule étape
"""
import asyncio
import json
import logging
import subprocess
import sys
import time
import traceback
from contextlib import closing
from datetime import datetime, timezone

from vigie import config
from vigie.database import get_connection, init_db

journal = logging.getLogger("vigie")

DOSSIER_JOURNAUX = config.DATA_DIR / "journaux"


def maintenant() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# -- Les étapes ---------------------------------------------------------------------------------
# Chaque fonction renvoie un petit dictionnaire de résultats (affiché dans le rapport)
# ou lève une exception en cas d'échec.

def etape_collecte(_execution):
    """Mission 2. Scrapy tourne dans un processus à part : son moteur (le
    « reactor » Twisted) ne peut pas être démarré deux fois dans un programme."""
    resultat = subprocess.run([sys.executable, "-m", "scrapy", "crawl", "marketplace"],
                              cwd=config.BASE_DIR, capture_output=True, text=True)
    if resultat.returncode != 0:
        raise RuntimeError(f"Scrapy a échoué (code {resultat.returncode}) : "
                           f"{resultat.stderr.strip()[-500:]}")
    with closing(get_connection()) as conn:
        jour = conn.execute("SELECT MAX(date_collecte) FROM annonces").fetchone()[0]
        return {"annonces": conn.execute("SELECT COUNT(*) FROM annonces WHERE date_collecte=?",
                                         (jour,)).fetchone()[0],
                "rejets": conn.execute("SELECT COUNT(*) FROM rejets WHERE date LIKE ?",
                                       (f"{jour}%",)).fetchone()[0]}


def etape_espace(_execution):
    from vigie.espace_partenaire import collecter
    return {"statistiques_annonces": asyncio.run(collecter())}


def etape_captures(_execution):
    from vigie.captures import capturer
    reussies, echecs = asyncio.run(capturer())
    if reussies == 0 and echecs:
        raise RuntimeError(f"aucune capture réussie ({echecs} en échec)")
    return {"captures": reussies, "echecs": echecs}


def etape_telechargements(_execution):
    from vigie.telechargeur import telecharger
    return asyncio.run(telecharger())


def etape_commons(_execution):
    from vigie.commons import recuperer_commons
    return asyncio.run(recuperer_commons(par_ville=10))


def etape_verifications(_execution):
    from vigie.verifications import verifier
    return verifier()


def etape_rapport(execution):
    from vigie.rapport import generer
    chemin = generer(execution)
    with closing(get_connection()) as conn, conn:
        conn.execute("UPDATE executions SET rapport=? WHERE id=?", (str(chemin), execution))
    return {"rapport": str(chemin)}


ETAPES = [
    ("collecte", "Collecte des annonces et partenaires (Scrapy)", etape_collecte),
    ("espace", "Espace partenaire et API interne", etape_espace),
    ("captures", "Captures d'écran (Playwright)", etape_captures),
    ("telechargements", "Téléchargement des photos", etape_telechargements),
    ("commons", "Images de Wikimedia Commons", etape_commons),
    ("verifications", "Lecture des captures (OCR, doublons, jetons)", etape_verifications),
    ("rapport", "Rapport de l'exécution", etape_rapport),
]


# -- L'enchaînement -----------------------------------------------------------------------------

def executer(etapes=None, sans=(), seulement=()) -> int:
    """Lance les étapes ; renvoie le numéro de l'exécution."""
    init_db()
    etapes = [e for e in (etapes or ETAPES)
              if e[0] not in sans and (not seulement or e[0] in seulement)]
    with closing(get_connection()) as conn, conn:
        execution = conn.execute("INSERT INTO executions (debut, statut) VALUES (?, 'en_cours')",
                                 (maintenant(),)).lastrowid
    journal.info("Exécution n°%d : %d étapes", execution, len(etapes))

    echecs = 0
    for nom, libelle, fonction in etapes:
        debut, chrono = maintenant(), time.perf_counter()
        journal.info("Étape « %s » : début", libelle)
        try:
            details, statut, erreur = fonction(execution), "reussie", None
        except Exception as exception:   # l'étape échoue, la Vigie continue
            details, statut = None, "echec"
            erreur = f"{type(exception).__name__} : {exception}"
            journal.error("Étape « %s » en échec : %s\n%s", libelle, erreur,
                          traceback.format_exc())
            echecs += 1
        duree = time.perf_counter() - chrono
        journal.info("Étape « %s » : %s en %.1f s", libelle, statut, duree)
        with closing(get_connection()) as conn, conn:
            conn.execute(
                "INSERT INTO etapes (execution, nom, debut, fin, duree_s, statut, erreur, details)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (execution, nom, debut, maintenant(), round(duree, 2), statut, erreur,
                 json.dumps(details, ensure_ascii=False, default=str) if details else None))

    with closing(get_connection()) as conn, conn:
        conn.execute("UPDATE executions SET fin=?, statut=? WHERE id=?",
                     (maintenant(), "reussie" if not echecs else "partielle", execution))
    journal.info("Exécution n°%d terminée : %d étape(s) en échec", execution, echecs)
    return execution


def configurer_journal() -> None:
    """Journal dans la console et dans data/journaux/vigie.log."""
    DOSSIER_JOURNAUX.mkdir(parents=True, exist_ok=True)
    format_ = logging.Formatter("%(asctime)s %(levelname)s %(name)s : %(message)s")
    racine = logging.getLogger()
    racine.setLevel(logging.INFO)
    for gestionnaire in (logging.StreamHandler(),
                         logging.FileHandler(DOSSIER_JOURNAUX / "vigie.log", encoding="utf-8")):
        gestionnaire.setFormatter(format_)
        racine.addHandler(gestionnaire)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
