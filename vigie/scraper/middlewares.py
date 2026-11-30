"""Mission 2 : middlewares qui branchent Scrapy sur le module de la mission 1.

Scrapy a son propre telechargeur. Pour que l'araignee respecte exactement les
memes regles que le reste de la Vigie, les trois obligations de la mission 1
sont reimplantees ici a partir du meme code :

  - robots.txt : la decision vient de vigie.robots.RobotsTxt, charge par
    l'araignee avec le collecteur de la mission 1 avant la premiere requete ;
  - Retry-After : la duree d'attente vient de vigie.client_http ;
  - journalisation : chaque requete finit dans la table requetes.

Les methodes ne prennent plus d'argument spider : depuis Scrapy 2.20 il est
deprecie, et l'araignee s'obtient par self.crawler.spider.
"""
import asyncio
import time

from scrapy.exceptions import IgnoreRequest

from vigie.client_http import STATUTS_A_REESSAYER, attente_apres_blocage
from vigie.database import enregistrer_requete


class UrlInterditeScrapy(IgnoreRequest):
    """Equivalent Scrapy de vigie.client_http.UrlInterdite."""


class MiddlewareVigie:
    """Base commune : garde le crawler pour atteindre l'araignee et les stats."""

    def __init__(self, crawler):
        self.crawler = crawler

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler)

    @property
    def spider(self):
        return self.crawler.spider


class PolitesseVigie(MiddlewareVigie):
    """Point 2 : refuse les adresses interdites par robots.txt.

    La requete n'est jamais envoyee : l'exception est levee dans
    process_request, donc avant que Scrapy ne contacte le site.
    """

    def process_request(self, request):
        robots = getattr(self.spider, "robots", None)
        if robots is None:
            return None
        if not robots.autorise(request.url):
            self.crawler.stats.inc_value("vigie/urls_interdites")
            raise UrlInterditeScrapy(
                f"URL interdite par robots.txt : {request.url}")
        return None


class RespectRetryAfter(MiddlewareVigie):
    """Point 4 : attend le delai demande avant de reessayer apres 429 ou 503."""

    def __init__(self, crawler):
        super().__init__(crawler)
        self.max_tentatives = crawler.settings.getint("RETRY_TIMES", 3)

    async def process_response(self, request, response):
        if response.status not in STATUTS_A_REESSAYER:
            return response

        tentatives = request.meta.get("tentatives_blocage", 0) + 1
        if tentatives > self.max_tentatives:
            self.spider.logger.warning(
                "Abandon apres %s reponses %s sur %s",
                tentatives, response.status, request.url)
            return response

        entete = response.headers.get("Retry-After")
        attente = attente_apres_blocage(
            entete.decode() if entete else None)
        self.spider.logger.info("Reponse %s sur %s : pause de %.1f s",
                                response.status, request.url, attente)
        self.crawler.stats.inc_value("vigie/pauses_429_503")
        await asyncio.sleep(attente)

        nouvelle = request.copy()
        nouvelle.meta["tentatives_blocage"] = tentatives
        nouvelle.dont_filter = True
        return nouvelle


class JournalRequetes(MiddlewareVigie):
    """Point 6 : enregistre chaque requete dans la table requetes."""

    def process_request(self, request):
        request.meta["_debut"] = time.perf_counter()
        return None

    def _enregistrer(self, url, statut, octets, debut):
        duree_ms = (time.perf_counter() - debut) * 1000 if debut else 0.0
        enregistrer_requete("wouri", url, statut, octets, duree_ms)

    def process_response(self, request, response):
        self._enregistrer(response.url, response.status, len(response.body),
                          request.meta.get("_debut"))
        return response

    def process_exception(self, request, exception):
        # Une URL refusee par robots.txt n'est jamais partie : rien a journaliser.
        if isinstance(exception, IgnoreRequest):
            return None
        self._enregistrer(request.url, 0, 0, request.meta.get("_debut"))
        return None
