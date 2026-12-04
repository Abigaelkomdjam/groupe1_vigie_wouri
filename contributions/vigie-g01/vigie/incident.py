import argparse
import json
import re
import tempfile
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from protego import Protego
from scrapy.http import HtmlResponse

from .rendu import espace_partenaire
from .spider import controle_html

COMBINED = re.compile(r'^(?P<ip>\S+) \S+ \S+ \[(?P<date>[^\]]+)\] "\S+ (?P<url>\S+) [^"]+" \d{3} \S+(?: "[^"]*")? "(?P<agent>[^"]*)"')
IMAGE = re.compile(r'\.(?:jpeg|jpg|png|gif|webp|svg|avif)(?:$|[?#])', re.I)


@dataclass(frozen=True)
class Activite:
    ip: str
    agent: str
    requetes: int
    maximum_minute: int
    part_images: float
    interdits: int
    requetes_interdites: int


def ligne_acces(ligne):
    if (trouve := COMBINED.match(ligne)):
        return trouve.groupdict()
    if ligne.startswith('{'):
        data = json.loads(ligne)
        return dict(ip=data.get('ip') or data.get('remote_addr'),
                    agent=data.get('agent') or data.get('user_agent') or data.get('ua'),
                    date=data.get('date') or data.get('timestamp') or data.get('ts') or data.get('time'),
                    url=data.get('url') or data.get('path') or data.get('chemin'))
    return None


def analyser_log(contenu, robot, origine):
    groupes = defaultdict(list)
    ignor = 0
    for ligne in contenu.splitlines():
        if not ligne.strip() or ligne.startswith('#'):
            continue
        try:
            data = ligne_acces(ligne.strip())
        except (TypeError, ValueError):
            data = None
        if not data or not all(data.get(cle) for cle in ('ip', 'date', 'url', 'agent')):
            ignor += 1
            continue
        groupes[data['ip'], data['agent']].append(data)
    if not groupes:
        raise ValueError('Aucune ligne d’accès au format attendu.')
    resultats = []
    for (ip, agent), lignes in groupes.items():
        minutes = Counter(re.sub(r':\d\d(?:[.,]\d+)?(?:\s.*|Z|[+-]\d\d:?\d\d)?$', '', ligne['date']) for ligne in lignes)
        heures = max(minutes.values())
        images = sum(urlsplit(ligne['url']).path.startswith('/images/') or bool(IMAGE.search(ligne['url'])) for ligne in lignes)
        interdits = [ligne['url'] for ligne in lignes if not robot.can_fetch(urljoin(origine, ligne['url']), agent)]
        if len(lignes) >= 20 and heures >= 12 and images / len(lignes) >= .75 and interdits:
            resultats.append(Activite(ip, agent, len(lignes), heures, images / len(lignes), len(set(interdits)), len(interdits)))
    return sorted(resultats, key=lambda item: (-item.requetes, item.ip)), ignor


async def incident(client, base, config):
    if not any(cookie.name for cookie in client.http.cookies.jar):
        await espace_partenaire(client, base, config)
    url = config.url + '/espace/journaux/'
    index = await client.request('GET', url)
    index.raise_for_status()
    html = HtmlResponse(url, body=index.content, encoding='utf-8')
    controle_html(base, html)
    archive = None
    for lien in html.css('main a'):
        titre = ' '.join(lien.xpath('.//text()').getall())
        href = lien.attrib.get('href', '')
        if re.search(r'14\s+novembre|2026[-_]?11[-_]?14|14[/_-]11[/_-]2026', titre + ' ' + href, re.I):
            archive = urljoin(url, href)
            break
    if not archive:
        raise ValueError('Le journal du 14 novembre est absent des liens de l’espace partenaire.')
    journal = await client.request('GET', archive)
    journal.raise_for_status()
    robots = await client.robots()
    contenu = journal.text
    if journal.headers.get('content-type', '').startswith('text/html'):
        html = HtmlResponse(archive, body=journal.content, encoding='utf-8')
        controle_html(base, html)
        contenu = '\n'.join(html.css('pre::text').getall())
    try:
        resultats, ignor = analyser_log(contenu, robots, config.url)
    except ValueError as exc:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', prefix='vigie-journal-', suffix='.log', delete=False) as fichier:
            fichier.write(contenu or journal.text)
        raise ValueError(f'{exc} Réponse conservée pour diagnostic dans {fichier.name}.') from exc
    if ignor:
        base.error(archive, f'{ignor} lignes du journal non reconnues.')
    if len(resultats) != 1:
        base.error(archive, f'{len(resultats)} robots détectés. Vérifier le journal et les seuils.')
    for activite in resultats:
        base.upsert('incidents', execution=base.execution, **asdict(activite))


def main():
    parser = argparse.ArgumentParser(description='Détecter les comportements de collecte intensive dans un journal HTTP.')
    parser.add_argument('journal', type=Path)
    parser.add_argument('robots', type=Path)
    args = parser.parse_args()
    resultats, ignorees = analyser_log(args.journal.read_text(encoding='utf-8'),
        Protego.parse(args.robots.read_text(encoding='utf-8')), 'http://localhost')
    print(json.dumps({'robots': [asdict(r) for r in resultats], 'lignes_ignorees': ignorees}, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
