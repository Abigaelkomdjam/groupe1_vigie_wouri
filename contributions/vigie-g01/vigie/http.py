import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import monotonic
from urllib.parse import urlsplit

import httpx2
from protego import Protego

from .base import maintenant


class Interdit(ValueError):
    pass


def delai_reprise(value):
    if value is not None:
        try:
            return max(0, int(value))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError):
                pass
    return 5


class Cadence:
    def __init__(self, concurrence):
        self.slots = asyncio.Semaphore(concurrence)
        self.lock = asyncio.Lock()
        self.prochain = 0.0
        self.intervalle = 0.0

    async def attendre(self):
        async with self.lock:
            while (reste := self.prochain - monotonic()) > 0:
                await asyncio.sleep(reste)
            self.prochain = monotonic() + self.intervalle

    def reporter(self, secondes):
        self.prochain = max(self.prochain, monotonic() + secondes)


class Client:
    def __init__(self, config, base, transport=None):
        self.config = config
        self.base = base
        self.origin = urlsplit(config.url)
        self.agents = {
            'wouri': f'VigieWouri/1.0 (+{config.groupe}; {config.contact})',
            'commons': f'VigieWouri/1.0 (contact: {config.contact})',
        }
        self.cadences = {'wouri': Cadence(1), 'commons': Cadence(3)}
        # Un faible espacement facilite la prise en compte des réponses de surcharge.
        self.cadences['commons'].intervalle = .2
        self.robot = None
        self.robot_lock = asyncio.Lock()
        self.http = httpx2.AsyncClient(timeout=45, follow_redirects=False, transport=transport, trust_env=False)
        self.cache = OrderedDict()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        await self.http.aclose()

    def source(self, url):
        parsed = urlsplit(url)
        if parsed.username or parsed.password:
            raise Interdit('URL avec identifiants interdite.')
        if (parsed.scheme, parsed.netloc) == (self.origin.scheme, self.origin.netloc):
            return 'wouri'
        if parsed.scheme == 'https' and parsed.netloc in {'commons.wikimedia.org', 'upload.wikimedia.org'}:
            if not self.config.public_contact:
                raise Interdit('Renseigner un contact réel avant de contacter Wikimedia Commons.')
            return 'commons'
        raise Interdit(f'Source hors périmètre : {parsed.netloc}')

    async def robots(self):
        async with self.robot_lock:
            if self.robot is None:
                url = self.config.url + '/robots.txt'
                response = await self._request('wouri', 'GET', url)
                response.raise_for_status()
                self.robot = Protego.parse(response.text)
                self.cadences['wouri'].intervalle = self.robot.crawl_delay(self.agents['wouri']) or 0
                self.cadences['wouri'].reporter(self.cadences['wouri'].intervalle)
            return self.robot

    async def autoriser(self, url):
        source = self.source(url)
        if source == 'wouri' and urlsplit(url).path != '/robots.txt':
            robot = await self.robots()
            if not robot.can_fetch(url, self.agents['wouri']):
                raise Interdit(f'Interdit par robots.txt : {urlsplit(url).path}')
        return source

    async def request(self, method, url, *, cache=False, consume=None, octets_connus=0, **kwargs):
        source = await self.autoriser(url)
        if cache and url in self.cache:
            self.cache.move_to_end(url)
            return self.cache[url]
        response = await self._request(source, method, url, consume, octets_connus, **kwargs)
        if cache and response.is_success and len(response.content) <= 1024 * 1024:
            self.cache[url] = response
            if len(self.cache) > 256:
                self.cache.popitem(last=False)
        return response

    async def _request(self, source, method, url, consume=None, octets_connus=0, headers=None, **kwargs):
        cadence = self.cadences[source]
        headers = {**(headers or {}), 'User-Agent': self.agents[source]}
        for tentative in range(3):
            async with cadence.slots:
                await cadence.attendre()
                start = monotonic()
                stamp = maintenant()
                response = None
                try:
                    async with self.http.stream(method, url, headers=headers, **kwargs) as response:
                        if response.status_code in (429, 503):
                            cadence.reporter(delai_reprise(response.headers.get('Retry-After')))
                            await response.aread()
                            if tentative < 2 and method == 'GET':
                                continue
                            return response
                        if consume and response.status_code in (200, 304):
                            return await consume(response)
                        await response.aread()
                        return response
                except httpx2.TransportError:
                    if tentative == 2 or method != 'GET':
                        raise
                    cadence.reporter(2 ** tentative)
                finally:
                    status = response.status_code if response is not None else 0
                    size = response.num_bytes_downloaded if response is not None else 0
                    final_url = str(response.request.url) if response is not None else url
                    self.base.execute('''INSERT INTO requetes(execution,source,url,statut,octets,duree_ms,date,economies)
                        VALUES (?,?,?,?,?,?,?,?)''', (self.base.execution, source, final_url, status, size,
                        round((monotonic() - start) * 1000), stamp, octets_connus if status == 304 else 0))
