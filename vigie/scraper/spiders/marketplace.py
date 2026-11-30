"""Mission 2 : araignee de la place de marche.

Parcours :
    /annonces/  -> pagination -> fiche de chaque annonce
    /partenaires/ -> page de chaque libraire

Chaque page visitee livre aussi son jeton de controle.
"""
import json
import re
from datetime import date
from urllib.parse import urlparse

import httpx2
import scrapy

from vigie.client_http import CollecteurResponsable
from vigie.config import WOURI_URL


class AraigneeMarketplace(scrapy.Spider):
    name = "marketplace"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.jour = date.today().isoformat()
        self.robots = None

    # -- Mission 1 : robots.txt avant la premiere requete --------------------

    async def start(self):
        """Lit robots.txt avec le collecteur de la mission 1, puis demarre.

        Le Crawl-delay annonce par le site devient le delai de Scrapy, et les
        regles servent au middleware PolitesseVigie.
        """
        collecteur = CollecteurResponsable()
        async with httpx2.AsyncClient(timeout=30) as client:
            self.robots = await collecteur.charger_robots(client)

        self.download_delay = self.robots.crawl_delay
        self.logger.info(
            "robots.txt lu : %s regle(s), Crawl-delay = %s s",
            len(self.robots.regles), self.robots.crawl_delay)

        yield scrapy.Request(f"{WOURI_URL}/annonces/",
                             callback=self.parse_liste)
        yield scrapy.Request(f"{WOURI_URL}/partenaires/",
                             callback=self.parse_index_partenaires)

    # -- Place de marche -----------------------------------------------------

    def parse_liste(self, reponse):
        """Une page de la place de marche : fiches + page suivante."""
        yield from self.jeton(reponse)

        for lien in reponse.css("li.carte h2 a::attr(href)").getall():
            yield reponse.follow(lien, callback=self.parse_annonce)

        suivant = reponse.css("nav.pagination a[rel='next']::attr(href)").get()
        if suivant:
            yield reponse.follow(suivant, callback=self.parse_liste)

    def parse_annonce(self, reponse):
        """Fiche d'une annonce : donnees + toutes les tailles de ses photos."""
        yield from self.jeton(reponse)

        article = reponse.css("article.annonce")
        identifiant = article.attrib.get("data-id")
        donnees = self.json_ld(reponse)
        offre = donnees.get("offers") or {}
        vendeur = offre.get("seller") or {}

        yield {
            "_type": "annonce",
            "id": identifiant or donnees.get("sku"),
            "titre": donnees.get("name") or article.css("h1::text").get(),
            "auteur": article.css("p.auteur::text").get(),
            "isbn": donnees.get("isbn") or self.detail(reponse, "ISBN"),
            "partenaire": vendeur.get("name"),
            "ville": self.ville_du_vendeur(reponse),
            "prix": offre.get("price"),
            "etat": offre.get("itemCondition"),
            "description": article.css("p.description::text").get(),
            "date_publication": self.detail(reponse, "Publiée le"),
            "url": reponse.url,
        }

        # Toutes les tailles proposees pour la photo principale.
        # La galerie, chargee en JavaScript, releve de la mission 3.
        for url, largeur in self.tailles(article.css("img.photo-principale")).items():
            yield {
                "_type": "photo",
                "annonce": identifiant,
                "url": reponse.urljoin(url),
                "largeur": largeur,
            }

    # -- Partenaires ---------------------------------------------------------

    def parse_index_partenaires(self, reponse):
        yield from self.jeton(reponse)
        for lien in reponse.css("ul.partenaires a::attr(href)").getall():
            yield reponse.follow(lien, callback=self.parse_partenaire)

    def parse_partenaire(self, reponse):
        yield from self.jeton(reponse)

        section = reponse.css("section.partenaire")
        slug = urlparse(reponse.url).path.rstrip("/").rsplit("/", 1)[-1]
        adresse = section.css("p.adresse::text").get()

        yield {
            "_type": "partenaire",
            "slug": slug,
            "nom": section.css("h1::text").get(),
            "ville": adresse.split(",")[-1].strip() if adresse else None,
            "adresse": adresse,
            "description": section.xpath("./p[not(@class)]/text()").get(),
            "nb_annonces": section.css("p.nb-annonces::text").re_first(r"\d+"),
            "depuis": section.css("p.depuis::text").re_first(r"\d{4}-\d{2}-\d{2}"),
            "url": reponse.url,
        }

        for figure in section.css("figure"):
            legende = figure.css("figcaption::text").get()
            for url, largeur in self.tailles(figure.css("img")).items():
                yield {
                    "_type": "photo_partenaire",
                    "partenaire": slug,
                    "url": reponse.urljoin(url),
                    "largeur": largeur,
                    "legende": legende,
                }

    # -- Jetons de controle --------------------------------------------------

    def jeton(self, reponse):
        """Le jeton present dans le HTML de chaque page."""
        valeur = reponse.css('meta[name="wouri-controle"]::attr(content)').get()
        if valeur:
            yield {
                "_type": "controle",
                "chemin": self.chemin_de(reponse.url),
                "jeton": valeur,
                "jour": self.jour,
                "source": "html",
            }

    @staticmethod
    def chemin_de(url: str) -> str:
        """Chemin de la page, requete comprise.

        Les pages de la liste partagent le meme chemin et ne different que par
        ?page=N : sans la requete, leurs jetons seraient tous attribues a
        /annonces/.
        """
        morceaux = urlparse(url)
        return f"{morceaux.path}?{morceaux.query}" if morceaux.query else morceaux.path

    # -- Outils --------------------------------------------------------------

    def json_ld(self, reponse) -> dict:
        """Bloc JSON-LD de la fiche : la source la plus sure pour le prix."""
        brut = reponse.css('script[type="application/ld+json"]::text').get()
        if not brut:
            return {}
        try:
            donnees = json.loads(brut)
        except json.JSONDecodeError:
            self.logger.warning("JSON-LD illisible sur %s", reponse.url)
            return {}
        return donnees if isinstance(donnees, dict) else {}

    @staticmethod
    def detail(reponse, intitule: str):
        """Valeur d'une ligne du tableau des details (ISBN, Publiee le...)."""
        return reponse.xpath(
            "//table[@class='details']//tr[normalize-space(th)=$i]/td/text()",
            i=intitule).get()

    @staticmethod
    def ville_du_vendeur(reponse):
        texte = " ".join(reponse.css("p.vendeur::text").getall())
        trouve = re.search(r"\(([^)]+)\)", texte)
        return trouve.group(1).strip() if trouve else None

    @staticmethod
    def tailles(selecteur) -> dict:
        """Toutes les tailles proposees pour une image : {url: largeur}.

        Lit l'attribut srcset ("... 400w, ... 800w") et ajoute le src si la
        liste ne le contient pas deja.
        """
        resultat = {}
        if not selecteur:
            return resultat

        for morceau in selecteur.attrib.get("srcset", "").split(","):
            parties = morceau.split()
            if not parties:
                continue
            largeur = None
            if len(parties) > 1 and parties[1].endswith("w"):
                try:
                    largeur = int(parties[1][:-1])
                except ValueError:
                    largeur = None
            resultat[parties[0]] = largeur

        src = selecteur.attrib.get("src")
        if src and src not in resultat:
            resultat[src] = None
        return resultat
