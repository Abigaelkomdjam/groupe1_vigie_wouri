"""Mission 1 : module de collecte responsable.

Unique porte d'entree HTTP de la Vigie. Tous les composants (Scrapy,
Playwright, telechargeur d'images) passent par ce module pour acceder aux
deux sources : le site Wouri Marketplace et l'API de Wikimedia Commons.

Les six points de l'enonce :
  1. User-Agent VigieWouri/1.0 (+CODE_GROUPE; courriel) vers Wouri,
     User-Agent conforme a la politique Wikimedia vers Commons ;
  2. robots.txt lu avant la premiere requete, adresses interdites refusees,
     Crawl-delay applique ;
  3. nombre de requetes simultanees borne par source (3 au plus pour Commons) ;
  4. Retry-After respecte, et au moins 5 secondes d'attente en son absence
     apres une reponse 429 ou 503 ;
  5. identifiants lus dans un fichier .env absent du depot Git (vigie.config) ;
  6. chaque requete enregistree dans la table requetes.
"""
import asyncio
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx2

from vigie.config import NOM_AGENT, UA_COMMONS, UA_WOURI, WOURI_URL
from vigie.database import enregistrer_requete, init_db
from vigie.robots import RobotsTxt

# Point 4 : attente minimale quand le serveur ne donne pas de Retry-After.
DELAI_MINIMAL_APRES_429 = 5.0

# Point 3 : plafond de requetes simultanees, par source.
LIMITES_SIMULTANEES = {"wouri": 4, "commons": 3}

STATUTS_A_REESSAYER = (429, 503)


def delai_retry_after(valeur):
    """Convertit l'en-tete Retry-After (secondes ou date HTTP) en secondes.

    Renvoie None si l'en-tete est absent ou illisible.
    """
    if not valeur:
        return None
    valeur = valeur.strip()
    if valeur.isdigit():
        return float(valeur)
    try:
        date = parsedate_to_datetime(valeur)
    except (TypeError, ValueError):
        return None
    if date is None:
        return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())


def attente_apres_blocage(retry_after) -> float:
    """Point 4 : Retry-After s'il est present, sinon au moins cinq secondes.

    Partage avec le projet Scrapy de la mission 2, qui applique la meme regle.
    """
    delai = delai_retry_after(retry_after)
    return delai if delai is not None else DELAI_MINIMAL_APRES_429


class UrlInterdite(PermissionError):
    """Levee quand robots.txt interdit l'adresse demandee."""


class CollecteurResponsable:
    def __init__(self, base_url: str = WOURI_URL, max_tentatives: int = 3):
        init_db()
        self.base_url = base_url.rstrip("/")
        self.max_tentatives = max_tentatives

        # Point 2 : robots.txt, charge une seule fois.
        self.robots: RobotsTxt | None = None
        self._verrou_robots = asyncio.Lock()

        # Point 3 : un semaphore par source.
        self.semaphores = {
            source: asyncio.Semaphore(limite)
            for source, limite in LIMITES_SIMULTANEES.items()
        }

        # Point 2 : espacement des requetes impose par Crawl-delay.
        self._verrou_delai = asyncio.Lock()
        self._dernier_appel = 0.0

    # -- Point 6 : journalisation en base -----------------------------------

    def _log_requete(self, source: str, url: str, statut: int, octets: int,
                     duree_ms: float) -> None:
        enregistrer_requete(source, url, statut, octets, duree_ms)

    # -- Point 2 : robots.txt -----------------------------------------------

    async def charger_robots(self, client: httpx2.AsyncClient) -> RobotsTxt:
        """Lit /robots.txt avant toute autre requete vers le site Wouri."""
        async with self._verrou_robots:
            if self.robots is not None:
                return self.robots
            url = f"{self.base_url}/robots.txt"
            reponse = await self._executer(client, url, "wouri",
                                           {"User-Agent": UA_WOURI}, None)
            contenu = reponse.content.decode("utf-8", errors="ignore")
            self.robots = RobotsTxt.depuis_reponse(
                NOM_AGENT, reponse.status_code, contenu)
            return self.robots

    def est_autorise(self, url: str) -> bool:
        """Vrai si robots.txt autorise cette adresse du site Wouri."""
        if self.robots is None:
            raise RuntimeError("robots.txt n'a pas encore ete lu")
        return self.robots.autorise(url)

    async def _respecter_crawl_delay(self) -> None:
        """Espace les requetes vers Wouri du delai annonce dans robots.txt."""
        delai = self.robots.crawl_delay if self.robots else 0.0
        if delai <= 0:
            return
        async with self._verrou_delai:
            reste = delai - (time.monotonic() - self._dernier_appel)
            if reste > 0:
                await asyncio.sleep(reste)
            self._dernier_appel = time.monotonic()

    # -- Point 4 : Retry-After ----------------------------------------------

    def duree_attente(self, reponse: httpx2.Response) -> float:
        """Retry-After s'il est present, sinon au moins cinq secondes."""
        return attente_apres_blocage(reponse.headers.get("Retry-After"))

    # -- Requete -------------------------------------------------------------

    async def _executer(self, client: httpx2.AsyncClient, url: str, source: str,
                        headers: dict, params):
        """Envoie la requete, journalise, et reessaie apres 429 ou 503."""
        for tentative in range(1, self.max_tentatives + 1):
            if source == "wouri":
                await self._respecter_crawl_delay()

            debut = time.perf_counter()
            try:
                reponse = await client.get(url, headers=headers, params=params)
            except httpx2.HTTPError:
                duree = (time.perf_counter() - debut) * 1000
                self._log_requete(source, url, 0, 0, duree)
                if tentative == self.max_tentatives:
                    raise
                await asyncio.sleep(DELAI_MINIMAL_APRES_429)
                continue

            duree = (time.perf_counter() - debut) * 1000
            self._log_requete(source, str(reponse.url), reponse.status_code,
                              len(reponse.content), duree)

            if reponse.status_code in STATUTS_A_REESSAYER and tentative < self.max_tentatives:
                await asyncio.sleep(self.duree_attente(reponse))
                continue

            return reponse

        return reponse

    async def get(self, client: httpx2.AsyncClient, url: str, source: str = "wouri",
                  headers=None, params=None) -> httpx2.Response:
        """Seul point d'acces aux deux sources.

        source == "wouri"   : robots.txt applique, User-Agent du groupe.
        source == "commons" : pas de robots.txt (le /w/ de Wikimedia n'est
            interdit qu'aux robots d'indexation ; l'usage de l'API par un
            programme releve de la politique d'API), 3 requetes au plus.
        """
        if source not in self.semaphores:
            raise ValueError(f"source inconnue : {source}")

        if source == "wouri":
            await self.charger_robots(client)
            if not self.est_autorise(url):
                raise UrlInterdite(f"URL interdite par robots.txt : {url}")

        entetes = {"User-Agent": UA_WOURI if source == "wouri" else UA_COMMONS}
        if headers:
            entetes.update(headers)

        async with self.semaphores[source]:
            return await self._executer(client, url, source, entetes, params)
