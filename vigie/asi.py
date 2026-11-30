from datetime import datetime, timedelta
from pathlib import Path
from PIL import Image
from vigie.config import CAPTURES_DIR, IMAGES_DIR, MINIATURES_DIR, DATA_DIR
from vigie.database import get_connection, init_db

def generer_miniatures_rapport(largeur_max: int = 260) -> dict[str, str]:
    miniatures = {}
    for fichier in CAPTURES_DIR.glob("*.png"):
        if fichier.name.startswith("_tmp"):
            continue
        dest = MINIATURES_DIR / fichier.name
        if not dest.exists():
            with Image.open(fichier) as img:
                ratio = largeur_max / float(img.width)
                nouvelle_h = max(1, int(img.height * ratio))
                mini = img.resize((largeur_max, nouvelle_h), Image.Resampling.LANCZOS)
                mini.save(dest, format="PNG", optimize=True)
        miniatures[fichier.stem] = str(dest)
    return miniatures

def purger_anciens_fichiers(jours_retention: int = 30) -> dict:
    init_db()
    limite = datetime.now() - timedelta(days=jours_retention)
    captures_supprimees = 0
    images_supprimees = 0

    for fichier in CAPTURES_DIR.glob("*.png"):
        mtime = datetime.fromtimestamp(fichier.stat().st_mtime)
        if mtime < limite:
            fichier.unlink()
            captures_supprimees += 1

    with get_connection() as conn:
        annonces_actives = {r["id"] for r in conn.execute("SELECT DISTINCT id FROM annonces").fetchall()}
        photos_orphelines = conn.execute(
            "SELECT id, annonce, chemin_local FROM photos WHERE annonce LIKE 'A%' AND chemin_local IS NOT NULL"
        ).fetchall()

        for p in photos_orphelines:
            if annonces_actives and p["annonce"] not in annonces_actives:
                chemin = Path(p["chemin_local"])
                if chemin.exists():
                    chemin.unlink()
                    images_supprimees += 1
                conn.execute("DELETE FROM photos WHERE id = ?", (p["id"],))

    return {"captures_supprimees": captures_supprimees, "images_supprimees": images_supprimees}

def mesurer_stockage() -> dict:
    stats = {}
    for nom, dossier in [("captures", CAPTURES_DIR), ("images", IMAGES_DIR), ("miniatures", MINIATURES_DIR), ("base_et_logs", DATA_DIR)]:
        fichiers = [f for f in dossier.rglob("*") if f.is_file() and (dossier != DATA_DIR or f.parent == DATA_DIR)]
        taille = sum(f.stat().st_size for f in fichiers)
        stats[nom] = {"nb_fichiers": len(fichiers), "taille_ko": round(taille / 1024, 2)}
    return stats

if __name__ == "__main__":
    minis = generer_miniatures_rapport()
    purge = purger_anciens_fichiers(30)
    stockage = mesurer_stockage()
    print(f"Miniatures générées : {len(minis)}")
    print("Purge :", purge)
    print("Stockage :", stockage)
