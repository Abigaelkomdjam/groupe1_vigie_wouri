import asyncio
import io
import sqlite3
from dataclasses import replace
from datetime import date
from pathlib import Path
from time import monotonic

import httpx2
import pytest
from PIL import Image, PngImagePlugin
from protego import Protego

from vigie.base import Base
from vigie.config import Config
from vigie.exploitation import fichier_local, liste_purge, sauvegarder
from vigie.http import Client, Interdit, delai_reprise
from vigie.images import attribution, nettoyer_image, telecharger, trouver_commons
from vigie.incident import analyser_log
from vigie.ocr import extraire_prix
from vigie.spider import collecter

ROBOTS = 'User-agent: *\nDisallow: /interdit/\n'
META = '<meta name="wouri-controle" content="1234abcf" data-groupe="G01">'


@pytest.fixture
def espace(tmp_path):
    config = Config('G01', 'http://wouri.test', 'G01', 'local', 'test@example.invalid', tmp_path)
    base = Base(tmp_path / 'vigie.sqlite', config.groupe)
    yield config, base
    base.conn.close()


def test_robots_ne_contacte_jamais_un_chemin_interdit(espace):
    config, base = espace
    urls = []

    def envoyer(req):
        urls.append(req.url.path)
        return httpx2.Response(200, text=ROBOTS)

    async def scenario():
        async with Client(config, base, transport=httpx2.MockTransport(envoyer)) as client:
            with pytest.raises(Interdit):
                await client.request('GET', config.url + '/interdit/photo.jpg')

    asyncio.run(scenario())
    assert urls == ['/robots.txt']
    assert base.one('SELECT COUNT(*) FROM requetes')[0] == 1


def test_retry_after_et_crawl_delay_retardent_les_requetes(espace):
    config, base = espace
    requetes = []
    echecs = 0

    def envoyer(req):
        nonlocal echecs
        requetes.append((req.url.path, monotonic()))
        if req.url.path == '/robots.txt':
            return httpx2.Response(200, text=ROBOTS + 'Crawl-delay: 0.05\n')
        if req.url.path == '/limitee' and not echecs:
            echecs += 1
            return httpx2.Response(429, headers={'Retry-After': '1'})
        return httpx2.Response(200)

    async def scenario():
        async with Client(config, base, transport=httpx2.MockTransport(envoyer)) as client:
            await client.request('GET', config.url + '/limitee')
            await client.request('GET', config.url + '/suivante')

    asyncio.run(scenario())
    assert [x[0] for x in requetes] == ['/robots.txt', '/limitee', '/limitee', '/suivante']
    assert requetes[2][1] - requetes[1][1] >= 0.99
    assert requetes[3][1] - requetes[2][1] >= 0.049
    assert delai_reprise(None) >= 5


def test_scrapy_valide_les_fiches_et_reste_idempotent(espace):
    config, base = espace
    annonce = (Path(__file__).parent / 'fixtures' / 'annonce.html').read_text(encoding='utf-8')
    urls = []
    routes = {
        '/robots.txt': ROBOTS,
        '/': META,
        '/partenaires/': META + '<ul class="partenaires"><li><a href="/partenaire/temoin">Témoin</a></li></ul>',
        '/partenaire/temoin': META + '<section class="partenaire" data-id="P01"><h1>Librairie témoin</h1><p class="adresse">Centre, Douala</p></section>',
        '/annonces/': META + '<p class="resultats">2 annonces</p><a rel="next" href="/annonces/?page=2">Suite</a>'
                       '<li class="carte"><h2><a href="/annonce/une">Une</a></h2></li>',
        '/annonces/?page=2': META + '<li class="carte"><h2><a href="/annonce/deux">Deux</a></h2></li>',
        '/annonce/une': annonce,
        '/annonce/deux': annonce.replace('A0001', 'A0002'),
    }

    def envoyer(req):
        cle = req.url.path + ('?' + req.url.query.decode() if req.url.query else '')
        urls.append(cle)
        return httpx2.Response(200, text=routes[cle])

    async def scenario():
        for nombre in range(2):
            courant = base if nombre == 0 else Base(config.sortie / 'vigie.sqlite', config.groupe)
            async with Client(config, courant, transport=httpx2.MockTransport(envoyer)) as client:
                await collecter(client, courant)
            if nombre:
                courant.conn.close()

    asyncio.run(scenario())
    assert urls.count('/annonces/?page=2') == 2
    assert base.one('SELECT COUNT(*) FROM annonces')[0] == 2
    assert base.one('SELECT COUNT(*) FROM photos')[0] == 6
    assert base.one('SELECT COUNT(*) FROM partenaires')[0] == 1


def test_image_streaming_et_etag(espace):
    config, base = espace
    data = io.BytesIO()
    exif = Image.Exif()
    exif[271], exif[272] = 'Wouri', 'G01 Test'
    exif[270] = 'wouri-controle: 1234567890abcdef'
    exif[34853] = {1: 'N', 2: (4.0, 15.0, 0.0), 3: 'W', 4: (9.0, 30.0, 0.0)}
    Image.new('RGB', (50, 50), 'teal').save(data, 'JPEG', exif=exif)
    jpeg = data.getvalue()
    url = config.url + '/images/a/t-400.jpg'

    def envoyer(req):
        if req.url.path == '/robots.txt':
            return httpx2.Response(200, text=ROBOTS)
        if req.headers.get('If-None-Match') == '"version"':
            return httpx2.Response(304)
        return httpx2.Response(200, headers={'Content-Type': 'image/jpeg', 'ETag': '"version"'}, content=jpeg)

    async def scenario():
        async with Client(config, base, transport=httpx2.MockTransport(envoyer)) as client:
            await telecharger(client, base, config, url)
            await telecharger(client, base, config, url)

    asyncio.run(scenario())
    img = base.one('SELECT * FROM images')
    assert img['appareil'] == 'Wouri G01 Test'
    assert (img['latitude'], img['longitude']) == (4.25, -9.5)
    assert len(img['sha256']) == 64 and len(img['perceptuelle']) == 16
    assert (config.sortie / img['chemin']).read_bytes() == jpeg
    assert base.one("SELECT jeton FROM controles WHERE source='image'")[0] == '1234567890abcdef'
    assert base.one('SELECT economies FROM requetes WHERE statut=304')[0] == len(jpeg)


def test_retirer_exif_et_commentaire(tmp_path):
    src, dest = tmp_path / 'source.png', tmp_path / 'republication.png'
    exif = Image.Exif()
    exif[271] = 'identifiant à retirer'
    texte = PngImagePlugin.PngInfo()
    texte.add_text('Comment', 'donnée de test')
    Image.new('RGB', (12, 11), 'blue').save(src, exif=exif, pnginfo=texte)
    nettoyer_image(src, dest)
    with Image.open(dest) as image:
        assert not image.getexif()
        assert 'Comment' not in image.info
        assert image.size == (12, 11)


def test_credits_et_prix_ocr():
    info = {'descriptionurl': 'https://commons.wikimedia.org/wiki/File:T.jpg', 'sha1': 'abc',
            'extmetadata': {'LicenseShortName': {'value': 'CC BY-SA 4.0'}, 'Artist': {'value': '<b>Camille</b>'}}}
    credit = attribution(info)
    assert credit['attribution_requise'] and 'Camille · CC BY-SA 4.0' in credit['credit']
    info['extmetadata']['LicenseShortName']['value'] = 'CC BY-NC 4.0'
    assert attribution(info) is None
    assert extraire_prix('Relevé\n17 500 FCFA') == 17500
    assert extraire_prix('9781234567890') is None


def test_commons_suit_les_continuations_et_filtre_les_licences(espace):
    config, base = espace
    config = replace(config, contact='qa@example.edu', commons_par_ville=1)
    visites = []

    def envoyer(req):
        params = req.url.params
        ville = params['gcmtitle'].removeprefix('Category:')
        suite = params.get('gcmcontinue')
        visites.append((ville, suite))
        assert req.headers['User-Agent'].endswith('(contact: qa@example.edu)')
        assert params['iiurlwidth'] == '800'
        licence = 'CC BY-SA 4.0' if suite else 'CC BY-NC 2.0'
        info = dict(width=1800, thumburl='https://upload.wikimedia.org/image.jpg', thumbmime='image/jpeg',
                    descriptionurl='https://commons.wikimedia.org/wiki/File:image.jpg', sha1='a0b1c2',
                    extmetadata={'LicenseShortName': {'value': licence}, 'Artist': {'value': 'Jean'}})
        payload = {'query': {'pages': [{'title': f'File:{ville}.jpg', 'imageinfo': [info]}]}}
        if not suite:
            payload['continue'] = {'continue': 'gcmcontinue||', 'gcmcontinue': 'page-2'}
        return httpx2.Response(200, json=payload)

    async def scenario():
        async with Client(config, base, transport=httpx2.MockTransport(envoyer)) as client:
            return await trouver_commons(client, base, config)

    resultats = asyncio.run(scenario())
    assert set(resultats) == {'Douala', 'Yaoundé', 'Bafoussam'}
    for ville, fichiers in resultats.items():
        assert (ville, 'page-2') in visites
        assert len(fichiers) == 1 and fichiers[0]['licence'] == 'CC BY-SA 4.0'


def test_incident_exclut_les_visiteurs_humains():
    def ligne(ip, agent, seconde, chemin):
        return f'{ip} - - [14/Nov/2026:11:10:{seconde:02} +0100] "GET {chemin} HTTP/1.1" 200 100 "-" "{agent}"'
    robot = [ligne('192.0.2.3', 'Archiviste/1', n, f'/interdit/{n}.jpg') for n in range(25)]
    humain = [ligne('192.0.2.5', 'Navigateur', n, f'/images/{n}.jpg') for n in range(30)]
    resultats, ignores = analyser_log('\n'.join(robot + humain), Protego.parse(ROBOTS), 'http://wouri.test')
    assert ignores == 0 and len(resultats) == 1
    activite = resultats[0]
    assert (activite.ip, activite.maximum_minute, activite.part_images, activite.interdits) == ('192.0.2.3', 25, 1, 25)


def test_purge_et_sauvegarde(espace):
    config, base = espace
    base.upsert('captures', annonce='A0001', jour='2026-10-29', chemin='captures/ancien.png')
    base.upsert('inventaires', jour='2026-11-30', collecte_complete=1)
    base.upsert('images', url='https://wouri.test/a', source='wouri', chemin='images/a.jpg')
    captures, images = liste_purge(base.conn, date(2026, 11, 30))
    assert len(captures) == len(images) == 1
    with pytest.raises(ValueError):
        fichier_local(config.sortie, 'images/../../hors.jpg', 'images')
    copie = sauvegarder(config.sortie)
    with sqlite3.connect(copie) as conn:
        assert conn.execute('SELECT COUNT(*) FROM captures').fetchone()[0] == 1
