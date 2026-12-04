import asyncio
import hashlib
import json
from urllib.parse import urljoin

from playwright.async_api import async_playwright
from scrapy.http import HtmlResponse

from .base import maintenant
from .spider import controle_html, enregistrer_photos, variantes


async def rendu(client, base, config, *, uniquement_manquantes=False):
    annonces = base.rows('SELECT annonce,url FROM annonces WHERE jour=? ORDER BY annonce', (base.jour,))
    if not annonces:
        raise RuntimeError('Aucune annonce du jour à rendre.')
    destination = config.sortie / 'captures' / base.jour
    destination.mkdir(parents=True, exist_ok=True)

    async def intercepter(route):
        url = route.request.url
        try:
            if route.request.method != 'GET':
                await route.abort()
                return
            reponse = await client.request('GET', url, cache=True)
            headers = {key: reponse.headers[key] for key in ('content-type', 'location') if key in reponse.headers}
            if reponse.is_success and headers.get('content-type', '').startswith('application/json'):
                data = reponse.json()
                if isinstance(data, dict):
                    base.control(url, data.get('controle'), 'api')
            await route.fulfill(status=reponse.status_code, headers=headers, body=reponse.content)
        except Exception as exc:
            base.error(url, exc)
            await route.abort()

    async def traiter(page, annonce):
        identifiant, url = annonce['annonce'], annonce['url']
        fichier = destination / f'{identifiant}.png'
        deja = base.one('SELECT chemin FROM captures WHERE annonce=? AND jour=?', (identifiant, base.jour))
        if uniquement_manquantes and deja and fichier.is_file():
            return
        response = await page.goto(url, wait_until='domcontentloaded', timeout=60000)
        if response is None or not response.ok:
            raise ValueError(f'Navigation impossible ({response.status if response else "sans réponse"}).')
        article = page.locator('article.annonce')
        if await article.get_attribute('data-id') != identifiant:
            raise ValueError('Référence inattendue sur la page rendue.')
        if await page.locator('meta[name="wouri-controle"]').get_attribute('data-groupe') != config.groupe:
            raise ValueError('Groupe inattendu sur la page rendue.')
        galerie = article.locator('.galerie-suite')
        if await galerie.count():
            await galerie.scroll_into_view_if_needed()
            await galerie.locator('img').first.wait_for(timeout=45000)
        await page.wait_for_function('''() => [...document.querySelectorAll('article.annonce img')]
            .every(i => i.complete && i.naturalWidth > 0)''', timeout=45000)
        await page.evaluate('document.fonts.ready')
        sources = await article.locator('img').evaluate_all('items => items.map(i => [i.getAttribute("src"), i.getAttribute("srcset")])')
        enregistrer_photos(base, identifiant, [photo for src, srcset in sources for photo in variantes(src, srcset, url)])
        zones = await article.evaluate('''article => {
            const origine = article.getBoundingClientRect();
            const sels = {prix: '.infos .prix', photo: '.photo-principale',
                bandeau: 'canvas.bandeau', controle: 'canvas.controle-visuel'};
            return Object.fromEntries(Object.entries(sels).flatMap(([nom, sel]) => {
                const element = article.querySelector(sel);
                if (!element) return [];
                const r = element.getBoundingClientRect();
                return [[nom, [Math.floor(r.left - origine.left), Math.floor(r.top - origine.top),
                    Math.ceil(r.right - origine.left), Math.ceil(r.bottom - origine.top)]]];
            }));
        }''')
        contenu = await article.screenshot(animations='disabled', scale='css', timeout=45000)
        provisoire = fichier.with_suffix('.tmp')
        provisoire.write_bytes(contenu)
        provisoire.replace(fichier)
        base.upsert('captures', annonce=identifiant, chemin=fichier.relative_to(config.sortie).as_posix(),
                    sha256=hashlib.sha256(contenu).hexdigest(), date=maintenant(), url=url,
                    navigateur=f'Chromium {browser.version}', jour=base.jour, zones=json.dumps(zones))
        base.observe('capture', identifiant)

    async def travail(context, queue):
        page = await context.new_page()
        while not queue.empty():
            annonce = queue.get_nowait()
            try:
                await traiter(page, annonce)
            except Exception as exc:
                base.error(annonce['url'], exc)
        await page.close()

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        context = await browser.new_context(viewport={'width': 1180, 'height': 900}, device_scale_factor=1,
                                            locale='fr-FR', user_agent=client.agents['wouri'], service_workers='block')
        await context.route('**/*', intercepter)
        queue = asyncio.Queue()
        for annonce in annonces:
            queue.put_nowait(annonce)
        await asyncio.gather(*(travail(context, queue) for _ in range(3)))
        await context.close()
        await browser.close()


async def espace_partenaire(client, base, config):
    if not config.mot_de_passe:
        raise ValueError('Renseigner WOURI_MOT_DE_PASSE dans .env.')

    async def page(url):
        response = await client.request('GET', url)
        response.raise_for_status()
        html = HtmlResponse(url, body=response.content, encoding='utf-8')
        if html.css('meta[name="wouri-controle"]::attr(data-groupe)').get() != config.groupe:
            raise ValueError('Le groupe indiqué par l’espace partenaire est différent.')
        controle_html(base, html)
        return html

    login_url = config.url + '/espace/connexion'
    login = await page(login_url)
    csrf = login.css('input[name="csrf"]::attr(value)').get()
    if not csrf:
        raise ValueError('Jeton du formulaire de connexion absent.')
    response = await client.request('POST', login_url, data={
        'csrf': csrf, 'identifiant': config.identifiant, 'mot_de_passe': config.mot_de_passe})
    if response.status_code not in (302, 303):
        raise RuntimeError(f'Connexion partenaire refusée ({response.status_code}).')
    tableau = await page(urljoin(login_url, response.headers['location']))
    if not tableau.css('#tableau'):
        raise RuntimeError('Tableau de bord absent après connexion.')
    url = config.url + '/espace/api/statistiques'
    response = await client.request('GET', url, headers={'X-Requested-With': 'fetch'})
    response.raise_for_status()
    data = response.json()
    if data['groupe'] != config.groupe:
        raise ValueError('Le groupe indiqué par les statistiques est différent.')
    base.control(url, data.get('controle'), 'api')
    for item in data['annonces']:
        base.upsert('statistiques', annonce=item['annonce'], jour=base.jour, vues=item['vues'], clics=item['clics'],
                    ajouts_panier=item['ajouts_panier'], ventes=item['ventes'], genere_le=data['genere_le'])
    return tableau
