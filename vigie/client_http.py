import asyncio
import time
from datetime import datetime, timezone
from urllib.parse import urlparse
import httpx2
from vigie.config import WOURI_URL, UA_WOURI, UA_COMMONS
from vigie.database import get_connection, init_db

class CollecteurResponsable:
    def __init__(self, base_url: str = WOURI_URL):
        init_db()
        self.base_url = base_url.rstrip("/")
        self.disallowed_paths: list[str] = []
        self.crawl_delay = 0.0
        self._robots_loaded = False
        self.semaphores = {
            "wouri": asyncio.Semaphore(5),
            "commons": asyncio.Semaphore(3),
        }

    def _log_requete(self, source: str, url: str, statut: int, octets: int, duree_ms: float):
        now = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO requetes (source, url, statut, octets, duree_ms, date) VALUES (?, ?, ?, ?, ?, ?)",
                (source, url, statut, octets, round(duree_ms, 2), now),
            )

    def _parser_robots(self, contenu: str):
        self.disallowed_paths = []
        agent_actif = False
        for brute in contenu.splitlines():
            sans_commentaire, _, _ = brute.partition("#")
            ligne = sans_commentaire.strip()
            if not ligne or ":" not in ligne:
                continue
            cle, _, valeur = ligne.partition(":")
            cle_low = cle.strip().lower()
            val = valeur.strip()
            if cle_low == "user-agent":
                agent_actif = (val == "*" or val.lower() in UA_WOURI.lower())
            elif agent_actif:
                if cle_low == "disallow" and val:
                    self.disallowed_paths.append(val)
                elif cle_low == "crawl-delay":
                    try:
                        self.crawl_delay = float(val)
                    except ValueError:
                        pass

    async def charger_robots(self, client: httpx2.AsyncClient):
        if self._robots_loaded:
            return
        robots_url = f"{self.base_url}/robots.txt"
        t0 = time.perf_counter()
        resp = await client.get(robots_url, headers={"User-Agent": UA_WOURI})
        duree = (time.perf_counter() - t0) * 1000
        contenu = resp.content.decode("utf-8", errors="ignore")
        self._log_requete("wouri", robots_url, resp.status_code, len(resp.content), duree)

        if resp.status_code == 200:
            self._parser_robots(contenu)
        self._robots_loaded = True


    def est_autorise_wouri(self, url: str) -> bool:
        path = urlparse(url).path or "/"
        return not any(path.startswith(interdit) for interdit in self.disallowed_paths)

    async def get(self, client: httpx2.AsyncClient, url: str, source: str = "wouri",
                  headers: dict | None = None, params: dict | None = None, max_retries: int = 3) -> httpx2.Response:
        if source == "wouri":
            await self.charger_robots(client)
            if not self.est_autorise_wouri(url):
                raise PermissionError(f"URL interdite par robots.txt : {url}")

        req_headers = {"User-Agent": UA_WOURI if source == "wouri" else UA_COMMONS}
        if headers:
            req_headers.update(headers)

        async with self.semaphores[source]:
            for tentative in range(max_retries):
                if source == "wouri" and self.crawl_delay > 0:
                    await asyncio.sleep(self.crawl_delay)

                t0 = time.perf_counter()
                resp = await client.get(url, headers=req_headers, params=params)
                duree = (time.perf_counter() - t0) * 1000
                self._log_requete(source, str(resp.url), resp.status_code, len(resp.content), duree)

                if resp.status_code in (429, 503):
                    retry_after = resp.headers.get("Retry-After")
                    attente = float(retry_after) if retry_after and retry_after.isdigit() else 5.0 * (tentative + 1)
                    await asyncio.sleep(max(5.0, attente))
                    continue

                return resp

        return resp
