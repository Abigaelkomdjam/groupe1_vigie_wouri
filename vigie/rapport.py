"""Mission 6 : rapport HTML de chaque exécution, avec ses miniatures.

Contenu exigé par l'énoncé :
  - nombre d'annonces, d'images et de captures traitées ;
  - annonces signalées (écart de prix, photo en double) avec leur capture ;
  - photos contenant une position GPS ;
  - images de Commons retenues avec leur mention de crédit ;
  - erreurs de l'exécution.

Le rapport est écrit dans data/rapports/<date-heure>/ (rapport.html + miniatures/),
et le dernier est copié dans rapport/ à la racine du dépôt pour être livré.

Lancement seul : python -m vigie.rapport
"""
import html
import shutil
from contextlib import closing
from datetime import datetime
from pathlib import Path

from PIL import Image

from vigie import config
from vigie.database import get_connection, init_db

TAILLE_MINIATURE = (300, 300)


def e(valeur) -> str:
    """Échappe une valeur pour l'insérer dans le HTML."""
    return html.escape("" if valeur is None else str(valeur))


def fcfa(valeur) -> str:
    """19500.0 -> "19 500 FCFA" ; -2000 -> "-2 000 FCFA" ; None -> "illisible"."""
    if valeur is None:
        return "illisible"
    return f"{int(valeur):,} FCFA".replace(",", " ")


def chemin_absolu(chemin: str | None) -> Path | None:
    if not chemin:
        return None
    p = Path(chemin)
    return p if p.is_absolute() else config.BASE_DIR / p


def miniature(source: str | None, dossier: Path, nom: str) -> str | None:
    """Crée une miniature JPEG de 300 px au plus ; renvoie son chemin relatif au rapport."""
    image_source = chemin_absolu(source)
    if image_source is None or not image_source.exists():
        return None
    (dossier / "miniatures").mkdir(parents=True, exist_ok=True)
    cible = dossier / "miniatures" / f"{nom}.jpg"
    with Image.open(image_source) as image:
        image = image.convert("RGB")
        image.thumbnail(TAILLE_MINIATURE)
        image.save(cible, "JPEG", quality=80)
    return f"miniatures/{cible.name}"


# -- Lecture de la base ---------------------------------------------------------------------------

def donnees(execution: int | None) -> dict:
    with closing(get_connection()) as conn:
        q = lambda requete, *p: [dict(l) for l in conn.execute(requete, p)]
        un = lambda requete, *p: conn.execute(requete, p).fetchone()[0]

        jour = un("SELECT MAX(date_collecte) FROM annonces")
        jour_verif = un("SELECT MAX(date) FROM verifications") or jour
        if execution is None:
            execution = un("SELECT MAX(id) FROM executions")
        return {
            "execution": execution,
            "jour": jour,
            "chiffres": {
                "Annonces collectées": un("SELECT COUNT(*) FROM annonces WHERE date_collecte=?", jour),
                "Partenaires": un("SELECT COUNT(*) FROM partenaires WHERE date_collecte=?", jour),
                "Adresses de photos relevées": un("SELECT COUNT(*) FROM photos"),
                "Images téléchargées": un("SELECT COUNT(*) FROM photos WHERE sha256 IS NOT NULL"),
                "Captures d'écran": un("SELECT COUNT(*) FROM captures WHERE date=?", jour_verif),
                "Images de Commons retenues": un("SELECT COUNT(*) FROM commons_images"),
                "Jetons de contrôle": un("SELECT COUNT(*) FROM controles WHERE jour=?", jour),
                "Requêtes envoyées": un("SELECT COUNT(*) FROM requetes WHERE date LIKE ?", f"{jour}%"),
            },
            "ecarts": q("SELECT v.annonce, v.prix_saisi, v.prix_lu, v.ecart, v.statut, c.chemin, a.titre"
                        " FROM verifications v LEFT JOIN captures c ON c.annonce=v.annonce AND c.date=v.date"
                        " LEFT JOIN annonces a ON a.id=v.annonce AND a.date_collecte=v.date"
                        " WHERE v.date=? AND v.statut!='conforme' ORDER BY v.statut, v.annonce",
                        jour_verif),
            "doublons": q("SELECT s.annonce, s.autre_annonce, s.distance, c1.chemin AS capture,"
                          " c2.chemin AS autre_capture FROM photos_similaires s"
                          " LEFT JOIN captures c1 ON c1.annonce=s.annonce AND c1.date=s.date"
                          " LEFT JOIN captures c2 ON c2.annonce=s.autre_annonce AND c2.date=s.date"
                          " WHERE s.date=? ORDER BY s.distance, s.annonce", jour_verif),
            "gps": q("SELECT p.annonce, a.partenaire, p.exif_lat, p.exif_lon, p.exif_appareil, p.url"
                     " FROM photos p LEFT JOIN annonces a ON a.id=p.annonce AND a.date_collecte=?"
                     " WHERE p.exif_lat IS NOT NULL ORDER BY p.annonce", jour),
            "commons": q("SELECT titre, ville, licence, mention_credit, chemin_local, url_description"
                         " FROM commons_images ORDER BY ville, titre"),
            "etapes": q("SELECT nom, statut, duree_s, erreur FROM etapes WHERE execution=? ORDER BY id",
                        execution),
            "rejets": q("SELECT type, url, raison FROM rejets WHERE date LIKE ? ORDER BY id", f"{jour}%"),
            "requetes_en_erreur": q("SELECT url, statut FROM requetes WHERE date LIKE ?"
                                    " AND (statut IS NULL OR statut >= 400) ORDER BY id DESC LIMIT 50",
                                    f"{jour}%"),
        }


# -- Mise en page ------------------------------------------------------------------------------------

STYLE = """
body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 1100px; color: #1b2a4a; }
h1 { border-bottom: 3px solid #1b2a4a; padding-bottom: .3rem; }
h2 { margin-top: 2.2rem; color: #c2410c; }
table { border-collapse: collapse; width: 100%; margin: .5rem 0; }
th, td { border: 1px solid #d0d7e2; padding: .35rem .6rem; text-align: left; vertical-align: top; }
th { background: #f1f4f9; }
.chiffres { display: grid; grid-template-columns: repeat(4, 1fr); gap: .8rem; }
.chiffre { background: #f1f4f9; border-radius: 8px; padding: .8rem; }
.chiffre b { display: block; font-size: 1.6rem; }
.echec { color: #b91c1c; font-weight: bold; } .reussie { color: #15803d; }
img { max-width: 300px; border: 1px solid #d0d7e2; }
.vide { color: #6b7280; font-style: italic; }
"""


def tableau(entetes: list[str], lignes: list[list[str]], vide: str) -> str:
    if not lignes:
        return f'<p class="vide">{e(vide)}</p>'
    tete = "".join(f"<th>{e(t)}</th>" for t in entetes)
    corps = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in ligne) + "</tr>" for ligne in lignes)
    return f"<table><tr>{tete}</tr>{corps}</table>"


def image_html(chemin: str | None) -> str:
    return f'<img src="{e(chemin)}" alt="">' if chemin else '<span class="vide">pas de capture</span>'


def construire_html(d: dict, dossier: Path) -> str:
    titre = f"exécution n°{e(d['execution'])}" if d["execution"] else "rapport hors exécution"
    morceaux = [f"<h1>Vigie Wouri — {titre}</h1>",
                f"<p>Collecte du {e(d['jour'])}, rapport généré le "
                f"{datetime.now():%d/%m/%Y à %H:%M}.</p>",
                '<div class="chiffres">' + "".join(
                    f'<div class="chiffre"><b>{e(v)}</b>{e(k)}</div>' for k, v in d["chiffres"].items())
                + "</div>"]

    morceaux.append("<h2>Étapes de l'exécution</h2>")
    morceaux.append(tableau(["Étape", "Statut", "Durée", "Erreur"], [
        [e(x["nom"]), f'<span class="{e(x["statut"])}">{e(x["statut"])}</span>',
         f'{x["duree_s"]:.1f} s', e(x["erreur"])] for x in d["etapes"]], "Aucune étape enregistrée."))

    morceaux.append("<h2>Annonces signalées : prix affiché différent du prix saisi</h2>")
    morceaux.append(tableau(["Annonce", "Prix saisi", "Prix lu sur la capture", "Écart", "Statut", "Capture"], [
        [f'{e(x["annonce"])}<br><small>{e(x["titre"])}</small>', e(fcfa(x["prix_saisi"])),
         e(fcfa(x["prix_lu"])), e(fcfa(x["ecart"]) if x["ecart"] is not None else "—"), e(x["statut"]),
         image_html(miniature(x["chemin"], dossier, x["annonce"]))] for x in d["ecarts"]],
        "Aucun écart de prix."))

    morceaux.append("<h2>Annonces signalées : photo presque identique à une autre annonce</h2>")
    morceaux.append(tableau(["Annonce", "Capture", "Même photo que", "Capture", "Distance pHash"], [
        [e(x["annonce"]), image_html(miniature(x["capture"], dossier, x["annonce"])),
         e(x["autre_annonce"]), image_html(miniature(x["autre_capture"], dossier, x["autre_annonce"])),
         e(x["distance"])] for x in d["doublons"]], "Aucune photo en double."))

    morceaux.append("<h2>Photos contenant une position GPS</h2>")
    morceaux.append(tableau(["Annonce", "Partenaire", "Latitude", "Longitude", "Appareil"], [
        [e(x["annonce"]), e(x["partenaire"]), e(x["exif_lat"]), e(x["exif_lon"]), e(x["exif_appareil"])]
        for x in d["gps"]], "Aucune photo avec position GPS."))

    morceaux.append("<h2>Images de Wikimedia Commons retenues</h2>")
    morceaux.append(tableau(["Ville", "Image", "Licence", "Mention de crédit"], [
        [e(x["ville"]), image_html(miniature(x["chemin_local"], dossier, f"commons_{i}")),
         e(x["licence"]), e(x["mention_credit"])] for i, x in enumerate(d["commons"])],
        "Aucune image de Commons."))

    morceaux.append("<h2>Erreurs de l'exécution</h2>")
    erreurs = [[e("Étape"), e(x["nom"]), e(x["erreur"])] for x in d["etapes"] if x["statut"] == "echec"]
    erreurs += [[e("Rejet Pydantic"), e(x["url"]), e(x["raison"])] for x in d["rejets"]]
    erreurs += [[e("Requête"), e(x["url"]), e(x["statut"] or "pas de réponse")]
                for x in d["requetes_en_erreur"]]
    morceaux.append(tableau(["Type", "Où", "Détail"], erreurs, "Aucune erreur."))

    return ("<!doctype html><html lang=\"fr\"><head><meta charset=\"utf-8\">"
            f"<title>Vigie Wouri — exécution {e(d['execution'])}</title><style>{STYLE}</style>"
            "</head><body>" + "".join(morceaux) + "</body></html>")


def generer(execution: int | None = None, racine: Path | None = None,
            copie: Path | None = None) -> Path:
    """Écrit le rapport ; renvoie le chemin de rapport.html."""
    init_db()
    racine = racine or config.DATA_DIR / "rapports"
    dossier = racine / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = dossier / "rapport.html"
    fichier.write_text(construire_html(donnees(execution), dossier), encoding="utf-8")

    # Le dernier rapport, avec ses miniatures, est copié dans rapport/ pour être livré.
    copie = copie or config.BASE_DIR / "rapport"
    shutil.rmtree(copie, ignore_errors=True)
    shutil.copytree(dossier, copie)
    return fichier


if __name__ == "__main__":
    print(generer())
