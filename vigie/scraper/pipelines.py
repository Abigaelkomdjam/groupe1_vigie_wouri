"""Mission 2 : pipelines.

Deux etages :
  1. ValidationPydantic   -> valide chaque item, journalise les rejets ;
  2. EnregistrementSQLite -> ecrit en base, avec la date de collecte.

Les ecritures sont idempotentes : relancer l'araignee le meme jour met les
lignes a jour au lieu d'en creer de nouvelles (exigence de la mission 6).

Les methodes ne prennent plus d'argument spider : depuis Scrapy 2.20 il est
deprecie, et l'araignee s'obtient par self.crawler.spider.
"""
import json
from collections import Counter
from datetime import datetime, timezone

from pydantic import ValidationError
from scrapy.exceptions import DropItem

from vigie.config import DATA_DIR
from vigie.database import get_connection, init_db
from vigie.scraper.items import MODELES


class PipelineVigie:
    def __init__(self, crawler):
        self.crawler = crawler

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    @property
    def spider(self):
        return self.crawler.spider


class ValidationPydantic(PipelineVigie):
    """Chaque annonce est validee par un modele Pydantic ; les rejets sont
    journalises dans data/rejets.jsonl et comptes dans les statistiques."""

    def open_spider(self):
        self.chemin = DATA_DIR / "rejets.jsonl"
        self.fichier = self.chemin.open("a", encoding="utf-8")
        self.rejets = 0

    def close_spider(self):
        self.fichier.close()
        if self.rejets:
            self.spider.logger.warning("%s item(s) rejete(s), detail dans %s",
                                       self.rejets, self.chemin)
        else:
            self.spider.logger.info("Aucun rejet.")

    def process_item(self, item):
        type_item = item.get("_type")
        modele = MODELES.get(type_item)
        if modele is None:
            raise DropItem(f"type d'item inconnu : {type_item!r}")

        brut = {cle: valeur for cle, valeur in item.items() if cle != "_type"}
        try:
            valide = modele.model_validate(brut)
        except ValidationError as erreur:
            self._journaliser(type_item, brut, erreur)
            raise DropItem(f"{type_item} rejete")

        # mode="json" : les dates deviennent des chaines, pretes pour SQLite.
        return {"_type": type_item, **valide.model_dump(mode="json")}

    def _journaliser(self, type_item, brut, erreur):
        self.rejets += 1
        details = [
            {"champ": ".".join(str(p) for p in faute["loc"]),
             "message": faute["msg"]}
            for faute in erreur.errors()
        ]
        ligne = {
            "date": datetime.now(timezone.utc).isoformat(),
            "type": type_item,
            "repere": brut.get("url") or brut.get("chemin"),
            "erreurs": details,
            "item": {cle: str(valeur) for cle, valeur in brut.items()},
        }
        self.fichier.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        self.fichier.flush()
        self.spider.logger.warning("Rejet %s (%s) : %s",
                                   type_item, ligne["repere"], details)
        self.crawler.stats.inc_value(f"vigie/rejets/{type_item}")


class EnregistrementSQLite(PipelineVigie):
    """Ecrit les items valides dans la base, avec la date de collecte."""

    def open_spider(self):
        init_db()
        self.conn = get_connection()
        self.compteurs = Counter()

    def close_spider(self):
        self.conn.commit()
        self.conn.close()
        self.spider.logger.info("Enregistre : %s", dict(self.compteurs))
        for nom, valeur in self.compteurs.items():
            self.crawler.stats.set_value(f"vigie/enregistres/{nom}", valeur)

    def process_item(self, item):
        type_item = item["_type"]
        donnees = {cle: valeur for cle, valeur in item.items() if cle != "_type"}
        getattr(self, f"_{type_item}")(donnees)

        self.compteurs[type_item] += 1
        # Commit a chaque item : la transaction reste courte, donc le journal
        # des requetes peut ecrire dans la base en meme temps.
        self.conn.commit()
        return item

    # -- une methode par table ----------------------------------------------

    def _annonce(self, donnees):
        self.conn.execute(
            "INSERT OR REPLACE INTO annonces"
            " (id, titre, auteur, isbn, partenaire, ville, prix, etat,"
            "  description, date_publication, url, date_collecte)"
            " VALUES (:id, :titre, :auteur, :isbn, :partenaire, :ville, :prix,"
            "  :etat, :description, :date_publication, :url, :date_collecte)",
            {**donnees, "date_collecte": self.spider.jour})

    def _partenaire(self, donnees):
        self.conn.execute(
            "INSERT OR REPLACE INTO partenaires"
            " (slug, nom, ville, adresse, description, nb_annonces, depuis,"
            "  url, date_collecte)"
            " VALUES (:slug, :nom, :ville, :adresse, :description,"
            "  :nb_annonces, :depuis, :url, :date_collecte)",
            {**donnees, "date_collecte": self.spider.jour})

    def _photo(self, donnees):
        self.conn.execute(
            "INSERT INTO photos (annonce, url, largeur)"
            " VALUES (:annonce, :url, :largeur)"
            " ON CONFLICT(annonce, url) DO UPDATE SET largeur = excluded.largeur",
            donnees)

    def _photo_partenaire(self, donnees):
        self.conn.execute(
            "INSERT INTO photos_partenaire (partenaire, url, largeur, legende)"
            " VALUES (:partenaire, :url, :largeur, :legende)"
            " ON CONFLICT(partenaire, url) DO UPDATE SET"
            "  largeur = excluded.largeur, legende = excluded.legende",
            donnees)

    def _controle(self, donnees):
        self.conn.execute(
            "INSERT OR IGNORE INTO controles (chemin, jeton, jour, source)"
            " VALUES (:chemin, :jeton, :jour, :source)",
            donnees)
