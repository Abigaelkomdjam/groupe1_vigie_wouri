import asyncio
import hashlib
import math
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from PIL import ExifTags, Image, ImageOps
from scrapy import Selector

from .base import maintenant
from .http import delai_reprise

TAILLE_MAX = 15 * 1024 * 1024
FORMATS = {'JPEG': ('image/jpeg', '.jpg'), 'PNG': ('image/png', '.png'),
           'WEBP': ('image/webp', '.webp'), 'GIF': ('image/gif', '.gif')}


@lru_cache
def cosinus():
    return [[math.cos(math.pi * (2 * n + 1) * u / 64) for n in range(32)] for u in range(8)]


def perceptuelle(image):
    gris = ImageOps.grayscale(image).resize((32, 32), Image.Resampling.LANCZOS)
    pixels = list(gris.get_flattened_data())
    poids = cosinus()
    lignes = [[sum(pixels[y * 32 + x] * poids[u][x] for x in range(32)) for u in range(8)] for y in range(32)]
    valeurs = [sum(lignes[y][u] * poids[v][y] for y in range(32)) for v in range(8) for u in range(8)]
    milieu = sorted(valeurs[1:])[31]
    return f'{sum(1 << i for i, x in enumerate(valeurs[1:]) if x > milieu):016x}'


def texte_exif(value):
    if isinstance(value, bytes):
        value = value.removeprefix(b'ASCII\x00\x00\x00').decode('utf-8', errors='replace')
    return str(value).strip('\x00 ') if value is not None else ''


def coordonnee(parts, ref):
    if parts is None or ref is None or len(parts) != 3:
        return None
    degres = sum(float(value) / div for value, div in zip(parts, (1, 60, 3600)))
    return -degres if texte_exif(ref).upper() in {'S', 'W'} else degres


def inspecter(path, mime):
    with Image.open(path) as image:
        if image.format not in FORMATS or FORMATS[image.format][0] != mime:
            raise ValueError(f'Format réel incompatible avec {mime}.')
        extension = FORMATS[image.format][1]
        if image.width * image.height > 25_000_000:
            raise ValueError('Image trop grande en pixels.')
        image.verify()
    with Image.open(path) as image:
        exif = image.getexif()
        standard = exif.get_ifd(ExifTags.IFD.Exif)
        gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
        modele = ' '.join(filter(None, [texte_exif(exif.get(271)), texte_exif(exif.get(272))]))
        date = texte_exif(standard.get(36867) or exif.get(36867) or exif.get(306))
        textes = [texte_exif(value) for value in [*exif.values(), *standard.values(),
                  *(value for key, value in image.info.items() if key in ('comment', 'Description', 'wouri-controle'))]
                  if isinstance(value, (str, bytes))]
        jetons = {match.group() for value in textes for match in re.finditer(r'(?<![\da-f])[\da-f]{16}(?![\da-f])', value, re.I)}
        return extension, jetons, dict(perceptuelle=perceptuelle(ImageOps.exif_transpose(image)),
                    appareil=modele, prise_de_vue=date, latitude=coordonnee(gps.get(2), gps.get(1)),
                    longitude=coordonnee(gps.get(4), gps.get(3)), largeur=image.width, hauteur=image.height)


async def telecharger(client, base, config, url):
    ancien = base.one('SELECT * FROM images WHERE url=?', (url,))
    existe = ancien is not None and (config.sortie / ancien['chemin']).is_file()
    headers = {'Accept-Encoding': 'identity'}
    if existe and ancien['etag']:
        headers['If-None-Match'] = ancien['etag']
    source = client.source(url)
    dossier = config.sortie / 'images' / source
    dossier.mkdir(parents=True, exist_ok=True)
    cle = hashlib.sha256(url.encode()).hexdigest()[:24]
    provisoire = dossier / f'{cle}.part'

    async def ecrire(response):
        if response.status_code == 304:
            if not existe:
                raise ValueError('Réponse 304 sans copie locale.')
            base.execute('UPDATE images SET derniere_verification=? WHERE url=?', (maintenant(), url))
            return
        mime = response.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
        if mime not in {valeur[0] for valeur in FORMATS.values()}:
            raise ValueError(f'Type image refusé : {mime!r}.')
        longueur = response.headers.get('Content-Length')
        if longueur is not None and not 0 < int(longueur) <= TAILLE_MAX:
            raise ValueError(f'Taille annoncée refusée : {longueur}.')
        taille, hash_image = 0, hashlib.sha256()
        try:
            with provisoire.open('wb') as fichier:
                async for bloc in response.aiter_bytes(64 * 1024):
                    taille += len(bloc)
                    if taille > TAILLE_MAX:
                        raise ValueError('Taille maximale dépassée pendant le téléchargement.')
                    hash_image.update(bloc)
                    fichier.write(bloc)
            if longueur is not None and taille != int(longueur):
                raise ValueError('Taille réelle différente de la taille annoncée.')
            extension, jetons, metadonnees = await asyncio.to_thread(inspecter, provisoire, mime)
            if source == 'commons' and metadonnees['largeur'] > 800:
                raise ValueError('La miniature Wikimedia dépasse 800 pixels.')
            chemin = dossier / f'{cle}{extension}'
            provisoire.replace(chemin)
            if existe and config.sortie / ancien['chemin'] != chemin:
                (config.sortie / ancien['chemin']).unlink(missing_ok=True)
            base.upsert('images', url=url, source=source, chemin=chemin.relative_to(config.sortie).as_posix(),
                        etag=response.headers.get('ETag'), octets=taille, sha256=hash_image.hexdigest(),
                        derniere_verification=maintenant(), **metadonnees)
            if source == 'wouri':
                for jeton in jetons:
                    base.control(url, jeton.lower(), 'image')
        finally:
            provisoire.unlink(missing_ok=True)

    result = await client.request('GET', url, headers=headers, consume=ecrire,
                                  octets_connus=ancien['octets'] if existe else 0)
    if result is not None:
        result.raise_for_status()
        raise ValueError(f'Réponse inattendue pour une image : {result.status_code}.')
    base.observe('image', url)


def texte(html):
    return ' '.join(' '.join(Selector(text=html or '<span/>').xpath('//text()').getall()).split())


def attribution(info):
    metadata = info.get('extmetadata', {})
    def valeur(cle):
        return metadata.get(cle, {}).get('value', '')
    licence = texte(valeur('LicenseShortName'))
    if not re.fullmatch(r'(?:Public domain|CC0(?: 1\.0)?|CC BY(?:-SA)? \d\.\d(?: [\w-]+)?)', licence, re.I):
        return None
    auteur = texte(valeur('Artist'))
    requis = valeur('AttributionRequired').strip().lower() == 'true' or licence.upper().startswith(('CC BY ', 'CC BY-SA '))
    if not auteur and requis:
        return None
    auteur = auteur or 'Auteur non renseigné'
    credit = f'{auteur} · {licence} · {info["descriptionurl"]}'
    supplement = texte(valeur('Attribution') or valeur('Credit'))
    if supplement and supplement.lower() not in {'own work', 'travail personnel', auteur.lower()}:
        credit += f' · {supplement}'
    return dict(auteur=auteur, licence=licence, lien_licence=valeur('LicenseUrl'),
                description=info['descriptionurl'], sha1=info.get('sha1'), credit=credit, attribution_requise=int(requis))


async def requete_commons(client, api, params):
    for essai in range(3):
        response = await client.request('GET', api, params=params)
        response.raise_for_status()
        donnees = response.json()
        erreur = donnees.get('error')
        if not erreur:
            return donnees
        if erreur.get('code') != 'maxlag' or essai == 2:
            raise ValueError(f'Wikimedia : {erreur.get("info", erreur)}')
        client.cadences['commons'].reporter(delai_reprise(response.headers.get('Retry-After')))


async def trouver_commons(client, base, config):
    api = 'https://commons.wikimedia.org/w/api.php'
    villes = {'Douala': 'Douala', 'Yaoundé': 'Yaoundé', 'Bafoussam': 'Bafoussam'}
    if config.commons_par_ville < 1:
        raise ValueError('COMMONS_PAR_VILLE doit être supérieur à zéro.')
    collectes = {}
    for ville, categorie in villes.items():
        candidats = []
        continuation = {}
        while True:
            params = dict(action='query', format='json', formatversion=2, maxlag=5,
                          generator='categorymembers', gcmtitle=f'Category:{categorie}', gcmtype='file', gcmlimit=12,
                          prop='imageinfo', iiprop='url|size|sha1|mime|thumbmime|extmetadata',
                          iiextmetadatafilter='LicenseShortName|LicenseUrl|AttributionRequired|Artist|Attribution|Credit',
                          iiurlwidth=800, **continuation)
            donnees = await requete_commons(client, api, params)
            for page in donnees.get('query', {}).get('pages', []):
                for info in page.get('imageinfo', []):
                    small_original = info.get('width', 801) <= 800
                    url = info.get('url' if small_original else 'thumburl')
                    mime = info.get('mime' if small_original else 'thumbmime', info.get('mime'))
                    if not url or urlsplit(url).netloc != 'upload.wikimedia.org' or mime not in {v[0] for v in FORMATS.values()}:
                        continue
                    credit = attribution(info)
                    if credit and not any(ancien['url'] == url for ancien in candidats):
                        candidats.append(dict(ville=ville, url=url, titre=page['title'], **credit))
            continuation = donnees.get('continue')
            if len(candidats) >= config.commons_par_ville or not continuation:
                break
        collectes[ville] = candidats[:config.commons_par_ville]
        if not candidats:
            base.error(ville, 'Aucun fichier admissible dans la catégorie Commons.')
    return collectes


async def lot_images(client, base, config, *, communes=False):
    if communes:
        candidats = [item for liste in (await trouver_commons(client, base, config)).values() for item in liste]
        elements = {item['url']: None for item in candidats}
    else:
        elements = dict.fromkeys(row['url'] for row in base.rows('''SELECT DISTINCT p.url FROM photos p JOIN annonces a
            ON a.annonce=p.annonce AND a.jour=p.jour WHERE p.jour=? ORDER BY p.url''', (base.jour,)))
    if not elements:
        raise RuntimeError('Aucune image à traiter.')
    attente = iter(elements)

    async def travail():
        for url in attente:
            try:
                await telecharger(client, base, config, url)
            except Exception as exc:
                base.error(url, exc)

    await asyncio.gather(*(travail() for _ in range(3 if communes else 4)))
    if communes:
        for credit in candidats:
            if base.one('SELECT 1 FROM images WHERE url=?', (credit['url'],)):
                base.upsert('commons', **credit)


def nettoyer_image(source: Path, destination: Path):
    if source.resolve() == destination.resolve():
        raise ValueError('Choisir un fichier de sortie distinct.')
    with Image.open(source) as image:
        # Une nouvelle image ne reprend ni les commentaires, ni EXIF/XMP, ni le profil d’origine.
        copie = ImageOps.exif_transpose(image).convert('RGBA' if destination.suffix.lower() == '.png' else 'RGB')
        vierge = Image.new(copie.mode, copie.size)
        vierge.paste(copie)
        vierge.save(destination)
