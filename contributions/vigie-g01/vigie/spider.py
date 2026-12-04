import json
import re
from urllib.parse import urljoin

import scrapy
from pydantic import BaseModel, Field
from scrapy.crawler import AsyncCrawlerRunner
from scrapy.core.downloader.handlers.base import BaseDownloadHandler
from scrapy.http import HtmlResponse
from scrapy.settings import Settings

from . import crawl_settings
from .base import maintenant


class Annonce(BaseModel):
    annonce: str = Field(pattern=r'^A\d+$')
    titre: str = Field(min_length=1)
    isbn: str = Field(pattern=r'^(?:\d{13}|\d{9}[\dX])$')
    partenaire: str = Field(min_length=1)
    partenaire_url: str = Field(min_length=1)
    prix: int = Field(gt=0)
    etat: str = Field(min_length=1)
    description: str
    url: str


def variantes(src, srcset, url):
    photos = set()
    for candidate in (srcset or '').split(','):
        values = candidate.split()
        if len(values) == 2 and re.fullmatch(r'\d+w', values[1]):
            photos.add((urljoin(url, values[0]), int(values[1][:-1])))
    if src and not any(urljoin(url, src) == image for image, _ in photos):
        largeur = re.search(r'-(\d+)\.[^./]+$', src)
        photos.add((urljoin(url, src), int(largeur[1]) if largeur else 0))
    return sorted(photos)


def enregistrer_photos(base, annonce, photos):
    base.conn.executemany('INSERT OR IGNORE INTO photos VALUES (?,?,?,?)',
                          [(annonce, url, largeur, base.jour) for url, largeur in photos])


def controle_html(base, response):
    base.control(response.url, response.css('meta[name="wouri-controle"]::attr(content)').get(), 'html')


class Telechargement(BaseDownloadHandler):
    async def download_request(self, request):
        response = await self.crawler.spider.client.request(request.method, request.url, cache=True)
        return HtmlResponse(request.url, status=response.status_code, body=response.content,
                            encoding='utf-8', request=request)


class Pipeline:
    @classmethod
    def from_crawler(cls, crawler):
        obj = cls()
        obj.crawler = crawler
        return obj

    def process_item(self, item):
        base = self.crawler.spider.base
        if item['type'] == 'annonce':
            annonce = item['data'].annonce
            base.upsert('annonces', **item['data'].model_dump(), jour=base.jour, collecte=maintenant())
            enregistrer_photos(base, annonce, item['photos'])
            base.observe('annonce', annonce)
        else:
            base.upsert('partenaires', **item['data'], jour=base.jour)
        return item


class Marketplace(scrapy.Spider):
    name = 'marketplace'

    def __init__(self, client=None, base=None, limite=None, **kwargs):
        super().__init__(**kwargs)
        self.client, self.base, self.limite = client, base, limite
        self.planifies = 0
        self.total = None

    def requete(self, url, callback):
        return scrapy.Request(url, callback=callback, errback=self.failure)

    async def start(self):
        if self.client is None or self.base is None:
            raise RuntimeError('Lancer le projet avec python -m vigie.')
        yield self.requete(self.client.config.url + '/', self.parse)

    def controle(self, response):
        groupe = response.css('meta[name="wouri-controle"]::attr(data-groupe)').get()
        if groupe != self.client.config.groupe:
            raise ValueError(f'Groupe annoncé {groupe!r}, attendu {self.client.config.groupe}.')
        controle_html(self.base, response)

    def failure(self, failure):
        self.base.error(failure.request.url, failure.getErrorMessage())

    def parse(self, response):
        try:
            self.controle(response)
        except ValueError as exc:
            self.base.error(response.url, exc)
            return
        yield self.requete(response.urljoin('/partenaires/'), self.index_partenaires)
        yield self.requete(response.urljoin('/annonces/'), self.index)

    def index(self, response):
        self.controle(response)
        if self.total is None:
            total = response.css('.resultats::text').re_first(r'(\d+)\s+annonces')
            self.total = int(total) if total else None
        for url in response.css('li.carte h2 a::attr(href)').getall():
            if self.limite is not None and self.planifies >= self.limite:
                return
            self.planifies += 1
            yield self.requete(response.urljoin(url), self.fiche)
        next_page = response.css('a[rel="next"]::attr(href)').get()
        if next_page:
            yield self.requete(response.urljoin(next_page), self.index)

    def index_partenaires(self, response):
        self.controle(response)
        for url in response.css('ul.partenaires a::attr(href)').getall():
            yield self.requete(response.urljoin(url), self.partenaire)

    def fiche(self, response):
        try:
            self.controle(response)
            article = response.css('article.annonce')
            produit = json.loads(response.css('script[type="application/ld+json"]::text').get())
            offre = produit['offers']
            item = Annonce(annonce=produit['sku'], titre=produit['name'], isbn=produit['isbn'],
                           partenaire=offre['seller']['name'], prix=offre['price'], etat=offre['itemCondition'],
                           partenaire_url=response.urljoin(article.css('.vendeur a::attr(href)').get('')),
                           description=article.css('.description::text').get('').strip(), url=response.url)
            if offre['priceCurrency'] != 'XAF' or item.annonce != article.attrib.get('data-id'):
                raise ValueError('La devise ou la référence du JSON-LD ne concorde pas.')
            photos = [photo for img in article.css('img') for photo in
                      variantes(img.attrib.get('src'), img.attrib.get('srcset'), response.url)]
            yield {'type': 'annonce', 'data': item, 'photos': photos}
        except (ValueError, TypeError, KeyError) as exc:
            self.base.error(response.url, f'Annonce rejetée : {exc}')

    def partenaire(self, response):
        self.controle(response)
        section = response.css('section.partenaire')
        adresse = section.css('.adresse::text').get('')
        photos = [photo for img in section.css('img') for photo in
                  variantes(img.attrib.get('src'), img.attrib.get('srcset'), response.url)]
        yield {'type': 'partenaire', 'data': dict(url=response.url, partenaire=section.attrib['data-id'],
               nom=section.css('h1::text').get(), ville=adresse.rsplit(',', 1)[-1].strip(), adresse=adresse,
               photos=json.dumps(photos, ensure_ascii=False))}


async def collecter(client, base, limite=None):
    settings = Settings()
    settings.setmodule(crawl_settings)
    runner = AsyncCrawlerRunner(settings)
    crawler = runner.create_crawler(Marketplace)
    await runner.crawl(crawler, client=client, base=base, limite=limite)
    count = base.one('SELECT COUNT(*) AS n FROM observations WHERE execution=? AND categorie=?', (base.execution, 'annonce'))['n']
    if limite is None and crawler.spider.total is not None and count == crawler.spider.total:
        base.execute('BEGIN IMMEDIATE')
        try:
            for table in ('annonces', 'photos'):
                base.execute(f'''DELETE FROM {table} WHERE jour=? AND annonce NOT IN
                    (SELECT identifiant FROM observations WHERE execution=? AND categorie='annonce')''',
                    (base.jour, base.execution))
            base.upsert('inventaires', jour=base.jour, collecte_complete=1)
            base.execute('COMMIT')
        except Exception:
            base.execute('ROLLBACK')
            raise
    expected = min(limite, crawler.spider.total) if limite and crawler.spider.total else crawler.spider.total
    if not count or expected != count or (crawler.stats and crawler.stats.get_value('spider_exceptions/count')):
        raise RuntimeError(f'Inventaire incomplet ({count} annonces collectées, {expected} attendues).')
