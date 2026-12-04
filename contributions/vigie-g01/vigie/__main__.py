import argparse
import asyncio
import logging
import os
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import perf_counter

from .base import Base, maintenant
from .config import Config
from .http import Client

ETAPES = ('collecte', 'espace', 'rendu', 'images', 'commons', 'ocr', 'incident', 'rapport')


@contextmanager
def verrou(dossier):
    dossier.mkdir(parents=True, exist_ok=True)
    with (dossier / '.vigie.lock').open('a+b') as fichier:
        fichier.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(fichier.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fichier, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def inventaire_fichiers(racine):
    fichiers = {}
    for nom in ('rapport.html', 'resultats.md'):
        path = racine / nom
        if path.is_file():
            stat = path.stat()
            fichiers[path] = (stat.st_size, stat.st_mtime_ns)
    for nom in ('captures', 'images', 'miniatures'):
        for path in (racine / nom).rglob('*'):
            if path.is_file():
                stat = path.stat()
                fichiers[path] = (stat.st_size, stat.st_mtime_ns)
    return fichiers


async def etape(nom, client, base, config, args):
    if nom == 'collecte':
        from .spider import collecter
        await collecter(client, base, args.limite)
    elif nom == 'espace':
        from .rendu import espace_partenaire
        await espace_partenaire(client, base, config)
    elif nom == 'rendu':
        from .rendu import rendu
        await rendu(client, base, config, uniquement_manquantes=args.reutiliser_captures)
    elif nom in {'images', 'commons'}:
        from .images import lot_images
        await lot_images(client, base, config, communes=nom == 'commons')
    elif nom == 'ocr':
        from .ocr import verifier
        from .visuel import modeles_visuels
        try:
            modeles = await modeles_visuels()
        except Exception as exc:
            base.error('jetons visuels', exc)
            modeles = None
        verifier(base, config, args.reference, modeles)
    elif nom == 'incident':
        from .incident import incident
        await incident(client, base, config)
    elif nom == 'rapport':
        from .rapport import rapport
        rapport(base, config)


async def executer(config, args, base):
    log = logging.getLogger('vigie')
    log.info('Groupe %s, exécution %s.', config.groupe, base.execution)
    a_echoue = False
    async with Client(config, base) as client:
        for nom in args.etapes:
            base.etape = nom
            debut = perf_counter()
            avant = inventaire_fichiers(config.sortie)
            initial = base.one('SELECT COUNT(*) AS n FROM erreurs WHERE execution=? AND etape=?', (base.execution, nom))['n']
            log.info('Début %s', nom)
            etat = 'ok'
            try:
                await etape(nom, client, base, config, args)
            except Exception as exc:
                base.error(nom, exc)
                log.error('%s : %s', nom, exc)
                etat = 'échec'
            final = base.one('SELECT COUNT(*) AS n FROM erreurs WHERE execution=? AND etape=?', (base.execution, nom))['n']
            if etat == 'ok' and final > initial:
                etat = 'partiel'
            modifications = [valeur[0] for fichier, valeur in inventaire_fichiers(config.sortie).items()
                             if avant.get(fichier) != valeur]
            duree = perf_counter() - debut
            actualisation = nom == 'rapport' and args.reprendre and base.one(
                "SELECT 1 FROM etapes WHERE execution=? AND nom='rapport' AND etat='ok'", (base.execution,))
            if not actualisation:
                base.upsert('etapes', execution=base.execution, nom=nom, duree=duree, fichiers=len(modifications),
                            octets=sum(modifications), etat=etat)
            if nom == 'rapport' and etat == 'ok':
                from .rapport import rapport
                try:
                    rapport(base, config)
                except Exception as exc:
                    base.error(nom, exc)
                    log.error('Mise à jour des mesures du rapport : %s', exc)
                    etat = 'échec'
            log.info('Fin %s · %s · %.1f s', nom, etat, duree)
            a_echoue |= etat != 'ok'
    return int(a_echoue)


def main():
    parser = argparse.ArgumentParser(description='Collecte, contrôle et rapport Wouri Marketplace.')
    parser.add_argument('--etapes', type=lambda valeur: valeur.split(','), default=ETAPES, metavar='COLLECTE,RENDU,…')
    parser.add_argument('--limite', type=int, help='Limiter la collecte pour un essai local.')
    parser.add_argument('--reprendre', type=int, help='Compléter une exécution du jour depuis la même base.')
    parser.add_argument('--reference', type=Path, default=Path('reference.csv'))
    parser.add_argument('--reutiliser-captures', action='store_true', help='Mesurer la revalidation des images avec les captures du jour existantes.')
    args = parser.parse_args()
    if not args.etapes or set(args.etapes) - set(ETAPES) or (args.limite is not None and args.limite < 1):
        parser.error('Étape inconnue ou limite invalide.')
    try:
        config = Config.load()
        with verrou(config.sortie):
            fichier = RotatingFileHandler(config.sortie / 'vigie.log', maxBytes=1_000_000, backupCount=5, encoding='utf-8')
            logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s', handlers=[fichier, logging.StreamHandler()])
            logging.getLogger('httpx2').setLevel(logging.WARNING)
            base = Base(config.sortie / 'vigie.sqlite', config.groupe, args.limite, args.reprendre)
            try:
                code = asyncio.run(executer(config, args, base))
                if code and (alerte := os.getenv('VIGIE_ALERTE')):
                    path = Path(alerte)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open('a', encoding='utf-8') as journal:
                        journal.write(f'{maintenant()} {config.groupe} exécution {base.execution} : consulter {config.sortie / "vigie.log"}\n')
                return code
            finally:
                base.conn.close()
    except (ValueError, OSError) as exc:
        parser.exit(2, f'Vigie : {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
