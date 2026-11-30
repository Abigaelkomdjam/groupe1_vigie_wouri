from datetime import datetime, timezone
import sqlite3
from vigie.config import DB_PATH

# Colonnes ajoutees apres coup : une base deja creee est mise a jour sans
# etre effacee (mission 6 : une seconde execution ne doit rien casser).
COLONNES_AJOUTEES = {
    "annonces": {
        "auteur": "TEXT",
        "ville": "TEXT",
        "description": "TEXT",
        "date_publication": "TEXT",
    },
}

def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    # WAL : les lectures ne bloquent plus les ecritures. Indispensable des la
    # mission 2, ou les pipelines Scrapy et le journal des requetes ecrivent
    # dans la meme base en meme temps.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def enregistrer_requete(source: str, url: str, statut: int, octets: int,
                        duree_ms: float) -> None:
    """Point 6 de la mission 1 : une ligne par requete HTTP.

    Partagee par le collecteur de la mission 1 et par le middleware Scrapy de
    la mission 2, pour que la table requetes soit remplie de la meme facon
    quel que soit le composant qui telecharge.
    """
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO requetes (source, url, statut, octets, duree_ms, date)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (source, url, statut, octets, round(duree_ms, 2),
                 datetime.now(timezone.utc).isoformat()),
            )
    finally:
        conn.close()

def migrer(conn: sqlite3.Connection) -> None:
    """Ajoute les colonnes manquantes aux tables deja presentes."""
    for table, colonnes in COLONNES_AJOUTEES.items():
        existantes = {
            ligne["name"]
            for ligne in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for nom, type_sql in colonnes.items():
            if nom not in existantes:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {nom} {type_sql}")

def init_db():
    with get_connection() as conn:
        conn.executescript("""
        -- Mission 1
        CREATE TABLE IF NOT EXISTS requetes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            url TEXT NOT NULL,
            statut INTEGER,
            octets INTEGER,
            duree_ms REAL,
            date TEXT NOT NULL
        );

        -- Mission 2
        CREATE TABLE IF NOT EXISTS annonces (
            id TEXT NOT NULL,
            titre TEXT,
            auteur TEXT,
            isbn TEXT,
            partenaire TEXT,
            ville TEXT,
            prix REAL,
            etat TEXT,
            description TEXT,
            date_publication TEXT,
            url TEXT,
            date_collecte TEXT NOT NULL,
            PRIMARY KEY (id, date_collecte)
        );

        -- Mission 2 : pages partenaires
        CREATE TABLE IF NOT EXISTS partenaires (
            slug TEXT NOT NULL,
            nom TEXT,
            ville TEXT,
            adresse TEXT,
            description TEXT,
            nb_annonces INTEGER,
            depuis TEXT,
            url TEXT,
            date_collecte TEXT NOT NULL,
            PRIMARY KEY (slug, date_collecte)
        );

        -- Photos de ville et de boutique des pages partenaires.
        -- Separees de la table photos, qui reste celle des annonces (enonce).
        CREATE TABLE IF NOT EXISTS photos_partenaire (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            partenaire TEXT NOT NULL,
            url TEXT NOT NULL,
            largeur INTEGER,
            legende TEXT,
            chemin_local TEXT,
            etag TEXT,
            sha256 TEXT,
            phash TEXT,
            exif_appareil TEXT,
            exif_date TEXT,
            exif_lat REAL,
            exif_lon REAL,
            UNIQUE(partenaire, url)
        );

        CREATE TABLE IF NOT EXISTS photos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            annonce TEXT NOT NULL,
            url TEXT NOT NULL,
            largeur INTEGER,
            chemin_local TEXT,
            etag TEXT,
            sha256 TEXT,
            phash TEXT,
            exif_appareil TEXT,
            exif_date TEXT,
            exif_lat REAL,
            exif_lon REAL,
            UNIQUE(annonce, url)
        );

        CREATE TABLE IF NOT EXISTS controles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chemin TEXT NOT NULL,
            jeton TEXT NOT NULL,
            jour TEXT NOT NULL,
            source TEXT NOT NULL,
            UNIQUE(chemin, jeton, jour, source)
        );

        -- Mission 3
        CREATE TABLE IF NOT EXISTS captures (
            annonce TEXT NOT NULL,
            chemin TEXT NOT NULL,
            sha256 TEXT,
            date TEXT NOT NULL,
            url TEXT,
            navigateur TEXT,
            PRIMARY KEY (annonce, date)
        );

        CREATE TABLE IF NOT EXISTS stats_partenaire (
            date TEXT PRIMARY KEY,
            donnees_json TEXT NOT NULL
        );

        -- Mission 4 (Wikimedia Commons)
        CREATE TABLE IF NOT EXISTS commons_images (
            titre TEXT PRIMARY KEY,
            url_miniature TEXT NOT NULL,
            chemin_local TEXT,
            sha256 TEXT,
            auteur TEXT,
            licence TEXT,
            url_description TEXT,
            mention_credit TEXT
        );

        -- Mission 5
        CREATE TABLE IF NOT EXISTS verifications (
            annonce TEXT NOT NULL,
            prix_saisi REAL,
            prix_lu REAL,
            ecart REAL,
            statut TEXT NOT NULL,
            date TEXT NOT NULL,
            PRIMARY KEY (annonce, date)
        );
        """)
        migrer(conn)

if __name__ == "__main__":
    init_db()
    print(f"Base SQLite initialisée avec succès dans : {DB_PATH}")
