import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit


SCHEMA = """
CREATE TABLE IF NOT EXISTS configuration(cle TEXT PRIMARY KEY, valeur TEXT);
CREATE TABLE IF NOT EXISTS executions(id INTEGER PRIMARY KEY, date TEXT, limite INTEGER);
CREATE TABLE IF NOT EXISTS etapes(execution INTEGER, nom TEXT, duree REAL, fichiers INTEGER,
 octets INTEGER, etat TEXT, PRIMARY KEY(execution, nom));
CREATE TABLE IF NOT EXISTS erreurs(id INTEGER PRIMARY KEY, execution INTEGER, etape TEXT,
 contexte TEXT, message TEXT, date TEXT);
CREATE TABLE IF NOT EXISTS requetes(id INTEGER PRIMARY KEY, execution INTEGER, source TEXT,
 url TEXT, statut INTEGER, octets INTEGER, duree_ms INTEGER, date TEXT, economies INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS requetes_run ON requetes(execution, statut);
CREATE TABLE IF NOT EXISTS annonces(annonce TEXT, jour TEXT, titre TEXT, isbn TEXT, partenaire TEXT,
 partenaire_url TEXT, prix INTEGER, etat TEXT, description TEXT, url TEXT, collecte TEXT,
 PRIMARY KEY(annonce, jour));
CREATE TABLE IF NOT EXISTS partenaires(url TEXT, jour TEXT, partenaire TEXT, nom TEXT, ville TEXT,
 adresse TEXT, photos TEXT, PRIMARY KEY(url, jour));
CREATE TABLE IF NOT EXISTS photos(annonce TEXT, url TEXT, largeur INTEGER, jour TEXT,
 PRIMARY KEY(annonce, url, largeur, jour));
CREATE TABLE IF NOT EXISTS controles(chemin TEXT, jeton TEXT, jour TEXT, source TEXT,
 PRIMARY KEY(chemin, jeton, jour, source));
CREATE TABLE IF NOT EXISTS captures(annonce TEXT, chemin TEXT, sha256 TEXT, date TEXT, url TEXT,
 navigateur TEXT, jour TEXT, zones TEXT, PRIMARY KEY(annonce, jour));
CREATE TABLE IF NOT EXISTS statistiques(annonce TEXT, jour TEXT, vues INTEGER, clics INTEGER,
 ajouts_panier INTEGER, ventes INTEGER, genere_le TEXT, PRIMARY KEY(annonce, jour));
CREATE TABLE IF NOT EXISTS images(url TEXT PRIMARY KEY, source TEXT, chemin TEXT, etag TEXT,
 octets INTEGER, sha256 TEXT, perceptuelle TEXT, appareil TEXT, prise_de_vue TEXT, latitude REAL,
 longitude REAL, largeur INTEGER, hauteur INTEGER, derniere_verification TEXT);
CREATE TABLE IF NOT EXISTS commons(ville TEXT, url TEXT, titre TEXT, auteur TEXT, licence TEXT,
 lien_licence TEXT, description TEXT, sha1 TEXT, credit TEXT, attribution_requise INTEGER,
 PRIMARY KEY(ville, url));
CREATE TABLE IF NOT EXISTS verifications(annonce TEXT, prix_saisi INTEGER, prix_lu INTEGER, ecart INTEGER,
 statut TEXT, jour TEXT, methode TEXT, PRIMARY KEY(annonce, jour));
CREATE TABLE IF NOT EXISTS ressemblances(a TEXT, b TEXT, distance INTEGER, url_a TEXT, url_b TEXT,
 jour TEXT, PRIMARY KEY(a,b,jour));
CREATE TABLE IF NOT EXISTS evaluations(execution INTEGER PRIMARY KEY, mesures TEXT);
CREATE TABLE IF NOT EXISTS incidents(execution INTEGER, ip TEXT, agent TEXT, requetes INTEGER,
 maximum_minute INTEGER, part_images REAL, interdits INTEGER, requetes_interdites INTEGER,
 PRIMARY KEY(execution, ip, agent));
CREATE TABLE IF NOT EXISTS inventaires(jour TEXT PRIMARY KEY, collecte_complete INTEGER);
CREATE TABLE IF NOT EXISTS observations(execution INTEGER, categorie TEXT, identifiant TEXT,
 PRIMARY KEY(execution, categorie, identifiant));
"""


def maintenant():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


class Base:
    def __init__(self, path: Path, groupe: str, limite=None, reprise=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        if 'requetes_interdites' not in {r['name'] for r in self.rows('PRAGMA table_info(incidents)')}:
            self.execute('ALTER TABLE incidents ADD COLUMN requetes_interdites INTEGER')
        old = self.one('SELECT valeur FROM configuration WHERE cle=?', ('groupe',))
        if old and old['valeur'] != groupe:
            self.conn.close()
            raise ValueError('Utiliser un nouveau dossier VIGIE_SORTIE pour le nouveau groupe.')
        self.execute('INSERT OR IGNORE INTO configuration VALUES (?,?)', ('groupe', groupe))
        self.date = maintenant()
        self.jour = self.date[:10]
        self.execution = reprise
        if reprise is not None:
            execution = self.one('SELECT date FROM executions WHERE id=?', (reprise,))
            if not execution or execution['date'][:10] != self.jour:
                self.conn.close()
                raise ValueError('Reprise possible uniquement pour une exécution de la journée courante.')
        else:
            self.execution = self.execute('INSERT INTO executions(date, limite) VALUES (?,?)', (self.date, limite)).lastrowid
        self.etape = 'initialisation'

    def execute(self, sql, params=()):
        return self.conn.execute(sql, params)

    def rows(self, sql, params=()):
        return self.execute(sql, params).fetchall()

    def one(self, sql, params=()):
        return self.execute(sql, params).fetchone()

    def upsert(self, table, **data):
        # Les noms de tables et de colonnes proviennent exclusivement du programme.
        names = ','.join(data)
        placeholders = ','.join('?' for _ in data)
        self.execute(f'INSERT OR REPLACE INTO {table}({names}) VALUES ({placeholders})', tuple(data.values()))

    def error(self, contexte, message):
        self.execute('INSERT INTO erreurs(execution,etape,contexte,message,date) VALUES (?,?,?,?,?)',
                     (self.execution, self.etape, str(contexte), str(message), maintenant()))

    def observe(self, categorie, identifiant):
        self.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?)', (self.execution, categorie, identifiant))

    def control(self, url, token, source):
        if token:
            parsed = urlsplit(url)
            key = parsed.path + (f'?{parsed.query}' if parsed.query else '')
            self.execute('INSERT OR IGNORE INTO controles VALUES (?,?,?,?)', (key, token, self.jour, source))
