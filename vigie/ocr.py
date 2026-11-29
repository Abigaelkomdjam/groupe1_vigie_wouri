import csv
import re
from datetime import date
from pathlib import Path
import imagehash
import pytesseract
from PIL import Image, ImageOps
from vigie.config import BASE_DIR
from vigie.database import get_connection, init_db

REFERENCE_CSV = BASE_DIR / "reference.csv"

def _extraire_prix_texte(texte: str) -> float | None:
    # Exige obligatoirement "FCFA" après le nombre (élimine 2026, ISBN, etc.)
    candidats = re.findall(r"(\d[\d\s\u202f.,]{1,10})\s*FCFA", texte, flags=re.IGNORECASE)
    valeurs = []
    for c in candidats:
        chiffres = "".join(ch for ch in c if ch.isdigit())
        if chiffres:
            val = float(chiffres)
            if 100 <= val <= 500_000:
                valeurs.append(val)
    if not valeurs:
        return None
    # S'il y a un bandeau promo (ex: 8 000 FCFA) ET le prix normal (ex: 12 000 FCFA),
    # le bandeau promo est lu en premier (en haut à gauche de l'image) :
    return next(iter(valeurs))


def pretraiter_brut(img: Image.Image) -> Image.Image:
    return img.copy()

def pretraiter_agrandissement_gris(img: Image.Image) -> Image.Image:
    gris = ImageOps.grayscale(img)
    w, h = gris.size
    return gris.resize((w * 2, h * 2), Image.Resampling.BICUBIC)

def pretraiter_recadrage_binarisation(img: Image.Image) -> Image.Image:
    w, h = img.size
    # Recadre sur la zone haute contenant le bandeau promotionnel et la ligne "Prix : ... FCFA"
    zone = img.crop((0, 0, w, int(h * 0.45)))
    gris = ImageOps.grayscale(zone)
    gris = gris.resize((gris.width * 2, gris.height * 2), Image.Resampling.BICUBIC)
    return gris.point(lambda p: 255 if p > 140 else 0)

PRETRAITEMENTS = {
    "1_brut": pretraiter_brut,
    "2_agrandissement_gris": pretraiter_agrandissement_gris,
    "3_recadrage_binarisation": pretraiter_recadrage_binarisation,
}

def lire_prix_capture(chemin_capture: str | Path, methode: str = "3_recadrage_binarisation") -> float | None:
    fn = PRETRAITEMENTS.get(methode, pretraiter_recadrage_binarisation)
    with Image.open(chemin_capture) as img:
        img_prep = fn(img)
        texte = pytesseract.image_to_string(img_prep, config="--psm 6")
    return _extraire_prix_texte(texte)

def detecter_doublons_visuels(seuil_distance: int = 6) -> dict[str, list[str]]:
    """Retourne {annonce_id: [annonces_similaires]} d'après le phash des photos."""
    with get_connection() as conn:
        lignes = conn.execute(
            "SELECT DISTINCT annonce, phash FROM photos WHERE phash IS NOT NULL AND annonce LIKE 'A%'"
        ).fetchall()

    hashes = [(r["annonce"], imagehash.hex_to_hash(r["phash"])) for r in lignes]
    doublons: dict[str, set[str]] = {}
    for i in range(len(hashes)):
        ann_a, h_a = hashes[i]
        for j in range(i + 1, len(hashes)):
            ann_b, h_b = hashes[j]
            if ann_a != ann_b and (h_a - h_b) <= seuil_distance:
                doublons.setdefault(ann_a, set()).add(ann_b)
                doublons.setdefault(ann_b, set()).add(ann_a)
    return {k: sorted(v) for k, v in doublons.items()}

def generer_squelette_reference(nb: int = 35):
    """Crée reference.csv pré-rempli avec les IDs et prix saisis si le fichier n'existe pas encore."""
    if REFERENCE_CSV.exists():
        return
    init_db()
    with get_connection() as conn:
        lignes = conn.execute(
            "SELECT id, titre, prix, url FROM annonces ORDER BY id LIMIT ?", (nb,)
        ).fetchall()
    with open(REFERENCE_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["annonce", "titre", "prix_saisi", "prix_affiche_reel", "url"])
        for r in lignes:
            writer.writerow([r["id"], r["titre"], r["prix"], r["prix"], r["url"]])
    print(f"Fichier {REFERENCE_CSV} créé ({len(lignes)} annonces). Vérifiez/corrigez la colonne 'prix_affiche_reel' à la main !")

def evaluer_reference(methode_vigie: str | None = None) -> dict:
    """Évalue les 3 prétraitements et calcule la matrice de confusion sur reference.csv."""
    if not REFERENCE_CSV.exists():
        generer_squelette_reference(35)

    with open(REFERENCE_CSV, "r", encoding="utf-8") as f:
        echantillon = list(csv.DictReader(f))

    with get_connection() as conn:
        captures = {
            r["annonce"]: r["chemin"]
            for r in conn.execute("SELECT annonce, chemin FROM captures").fetchall()
        }

    taux_methodes = {}
    predictions_par_methode = {}

    for nom_methode in PRETRAITEMENTS:
        corrects = 0
        total = 0
        preds = {}
        for row in echantillon:
            ann = row["annonce"]
            chemin = captures.get(ann)
            if not chemin or not Path(chemin).exists():
                continue
            prix_reel = float(row["prix_affiche_reel"])
            prix_lu = lire_prix_capture(chemin, nom_methode)
            preds[ann] = prix_lu
            total += 1
            if prix_lu is not None and abs(prix_lu - prix_reel) < 1.0:
                corrects += 1
        taux = round((corrects / total * 100), 2) if total else 0.0
        taux_methodes[nom_methode] = {"corrects": corrects, "total": total, "taux_pct": taux}
        predictions_par_methode[nom_methode] = preds

    meilleure = methode_vigie or max(taux_methodes, key=lambda k: taux_methodes[k]["taux_pct"])

    # Matrice de confusion sur la détection d'écart de prix (suspecte = prix_affiche != prix_saisi)
    vp = fp = fn = vn = 0
    preds_retenues = predictions_par_methode[meilleure]
    for row in echantillon:
        ann = row["annonce"]
        if ann not in preds_retenues:
            continue
        prix_saisi = float(row["prix_saisi"])
        prix_reel = float(row["prix_affiche_reel"])
        prix_lu = preds_retenues[ann]

        est_suspecte_reel = abs(prix_reel - prix_saisi) >= 1.0
        est_suspecte_pred = (prix_lu is None) or (abs(prix_lu - prix_saisi) >= 1.0)

        if est_suspecte_reel and est_suspecte_pred:
            vp += 1
        elif not est_suspecte_reel and est_suspecte_pred:
            fp += 1
        elif est_suspecte_reel and not est_suspecte_pred:
            fn += 1
        else:
            vn += 1

    precision = round(vp / (vp + fp), 4) if (vp + fp) else 0.0
    rappel = round(vp / (vp + fn), 4) if (vp + fn) else 0.0

    return {
        "taux_methodes": taux_methodes,
        "meilleure_methode": meilleure,
        "confusion": {"VP": vp, "FP": fp, "FN": fn, "VN": vn, "precision": precision, "rappel": rappel},
    }

def executer_verifications(methode: str = "3_recadrage_binarisation"):
    init_db()
    aujourdhui = date.today().isoformat()
    doublons = detecter_doublons_visuels()

    with get_connection() as conn:
        lignes = conn.execute(
            """
            SELECT a.id, a.prix, c.chemin
            FROM annonces a
            JOIN captures c ON a.id = c.annonce AND a.date_collecte = c.date
            WHERE a.date_collecte = ?
            """,
            (aujourdhui,),
        ).fetchall()

        nb_suspectes = 0
        for r in lignes:
            ann = r["id"]
            prix_saisi = float(r["prix"])
            prix_lu = lire_prix_capture(r["chemin"], methode)
            ecart = (prix_lu - prix_saisi) if prix_lu is not None else None

            raisons = []
            if prix_lu is None or abs(prix_lu - prix_saisi) >= 1.0:
                raisons.append("ecart_prix")
            if ann in doublons:
                raisons.append(f"photo_identique({','.join(doublons[ann])})")

            statut = "suspecte: " + " + ".join(raisons) if raisons else "conforme"
            if raisons:
                nb_suspectes += 1

            conn.execute(
                """
                INSERT INTO verifications (annonce, prix_saisi, prix_lu, ecart, statut, date)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(annonce, date) DO UPDATE SET
                    prix_saisi=excluded.prix_saisi, prix_lu=excluded.prix_lu,
                    ecart=excluded.ecart, statut=excluded.statut
                """,
                (ann, prix_saisi, prix_lu, ecart, statut, aujourdhui),
            )

    print(f"Vérifications OCR terminées : {len(lignes)} annonces analysées, {nb_suspectes} suspectes signalées.")

if __name__ == "__main__":
    generer_squelette_reference(35)
    res = evaluer_reference()
    print("Benchmark prétraitements :", res["taux_methodes"])
    print("Matrice de confusion :", res["confusion"])
    executer_verifications(res["meilleure_methode"])
