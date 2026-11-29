import logging
from datetime import date
from pydantic import ValidationError
from vigie.database import get_connection, init_db
from vigie.crawler.models import AnnonceModel

logger = logging.getLogger(__name__)

class VigieSQLitePipeline:
    def open_spider(self, spider):
        init_db()
        self.aujourdhui = date.today().isoformat()

    def process_item(self, item, spider):
        type_item = item.get("type")

        with get_connection() as conn:
            if type_item == "controle":
                conn.execute(
                    "INSERT OR IGNORE INTO controles (chemin, jeton, jour, source) VALUES (?, ?, ?, ?)",
                    (item["chemin"], item["jeton"], self.aujourdhui, "html"),
                )

            elif type_item == "photo":
                conn.execute(
                    "INSERT OR IGNORE INTO photos (annonce, url, largeur) VALUES (?, ?, ?)",
                    (item["annonce"], item["url"], item.get("largeur")),
                )

            elif type_item == "annonce":
                try:
                    valide = AnnonceModel(**item["data"])
                    conn.execute(
                        """
                        INSERT INTO annonces (id, titre, isbn, partenaire, prix, etat, url, date_collecte)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id, date_collecte) DO UPDATE SET
                            titre=excluded.titre,
                            isbn=excluded.isbn,
                            partenaire=excluded.partenaire,
                            prix=excluded.prix,
                            etat=excluded.etat,
                            url=excluded.url
                        """,
                        (
                            valide.id,
                            valide.titre,
                            valide.isbn,
                            valide.partenaire,
                            valide.prix,
                            valide.etat,
                            valide.url,
                            self.aujourdhui,
                        ),
                    )
                except ValidationError as e:
                    logger.warning(f"Annonce rejetée ({item.get('data')}) : {e}")

        return item
