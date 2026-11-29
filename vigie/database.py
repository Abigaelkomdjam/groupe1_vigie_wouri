import sqlite3
from vigie.config import DB_PATH

def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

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
            isbn TEXT,
            partenaire TEXT,
            prix REAL,
            etat TEXT,
            url TEXT,
            date_collecte TEXT NOT NULL,
            PRIMARY KEY (id, date_collecte)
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

if __name__ == "__main__":
    init_db()
    print(f"Base SQLite initialisée avec succès dans : {DB_PATH}")
