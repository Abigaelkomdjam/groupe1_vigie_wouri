import html
import json
from pathlib import Path
from urllib.parse import quote, urlsplit

from PIL import Image, ImageOps


def e(value):
    return html.escape(str(value if value is not None else '—'))


def lien(local):
    return quote(local, safe='/')


def externe(url):
    return e(url) if urlsplit(url).scheme in {'http', 'https'} else '#'


def mini(sortie, chemin):
    origine = sortie / chemin
    cible = sortie / 'miniatures' / Path(chemin).with_suffix('.jpg')
    if not origine.is_file():
        return None
    if not cible.exists() or cible.stat().st_mtime_ns < origine.stat().st_mtime_ns:
        cible.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(origine) as image:
            copie = ImageOps.exif_transpose(image).convert('RGB')
            copie.thumbnail((320, 215))
            provisoire = cible.with_suffix('.part')
            copie.save(provisoire, 'JPEG', quality=83, optimize=True)
            provisoire.replace(cible)
    return cible.relative_to(sortie).as_posix()


def table(headers, rows):
    head = ''.join(f'<th scope="col">{e(label)}</th>' for label in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{value}</td>' for value in row) + '</tr>' for row in rows)
    return f'<div class="table"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>' if body else '<p>Aucune donnée.</p>'


def mesure_cache(base, execution):
    return base.one('SELECT COUNT(*) n, COALESCE(SUM(economies),0) octets FROM requetes WHERE statut=304 AND execution=?', (execution,))


def ecrire(path, contenu):
    provisoire = path.with_suffix(path.suffix + '.part')
    provisoire.write_text(contenu, encoding='utf-8')
    provisoire.replace(path)


def pourcentage(valeur):
    return 'non calculable' if valeur is None else f'{valeur:.1%}'.replace('.', ',')


def nombre(valeur):
    return f'{valeur:,}'.replace(',', ' ')


def mesures(base):
    resultat = base.one('SELECT mesures FROM evaluations WHERE execution=?', (base.execution,))
    return json.loads(resultat['mesures']) if resultat else None


def ecrire_resultats(base, config, evaluation, chronos, incidents, totaux):
    inventaire = list(config.sortie.glob('vigie.sqlite')) + [p for nom in ('captures', 'images', 'miniatures')
                    for p in (config.sortie / nom).rglob('*') if p.is_file()]
    mer = [f'# Résultats de la Vigie · {config.groupe}', '', f'Exécution {base.execution} du {base.jour}.', '',
           f'Inventaire du jour · {totaux[0]} annonces, {totaux[1]} images, {totaux[2]} captures.', '',
           f'Fichiers présents (base, captures, images et miniatures) · {len(inventaire)} fichiers, '
           f'{nombre(sum(p.stat().st_size for p in inventaire))} octets.', '',
           '## Durée et fichiers écrits par étape', '', '| Étape | Durée (s) | Fichiers écrits | Octets écrits | État |', '|---|---:|---:|---:|---|']
    mer += [f'| {r["nom"]} | {r["duree"]:.2f} | {r["fichiers"]} | {r["octets"]} | {r["etat"]} |' for r in chronos]
    mer += ['', 'Les écritures comptent les captures, les images, les miniatures et les fichiers du rapport. Le total d’inventaire comprend aussi la base.', '',
            '## Revalidation conditionnelle', '', '| Exécution | Date | Réponses 304 | Octets non retransmis |', '|---:|---|---:|---:|']
    for row in base.rows('SELECT id,date FROM executions WHERE id IN (SELECT DISTINCT execution FROM etapes) ORDER BY id'):
        cache = mesure_cache(base, row['id'])
        mer.append(f'| {row["id"]} | {row["date"][:19]} | {cache["n"]} | {cache["octets"]} |')
    mer += ['', 'Les octets économisés correspondent à la taille de la copie locale réutilisée pour chaque réponse 304.', '', '## Évaluation OCR', '']
    if evaluation and evaluation['n']:
        mer += [f'Échantillon de {evaluation["n"]} captures. Méthode appliquée par la Vigie · **{evaluation["methode"]}**.', '',
                '| Prétraitement | Prix corrects | Taux |', '|---|---:|---:|']
        for methode, n in evaluation['precisions_prix'].items():
            mer.append(f'| {methode} | {n}/{evaluation["n"]} | {pourcentage(n / evaluation["n"])} |')
        c = evaluation['matrice']
        mer += ['', f'Matrice de confusion ({evaluation["perimetre"]})', '',
                '| Vérité terrain | Prédite suspecte | Prédite conforme |', '|---|---:|---:|',
                f'| Suspecte | {c["vp"]} | {c["fn"]} |', f'| Conforme | {c["fp"]} | {c["vn"]} |', '',
                f'Indéterminées hors matrice · {c["indetermines"]}.', '',
                f'Précision · {pourcentage(evaluation["precision"])}. Rappel · {pourcentage(evaluation["rappel"])}.']
    else:
        mer.append('La Vigie attend les relevés visuels de `reference.csv` pour mesurer les taux.')
    mer += ['', '## Journal du 14 novembre 2026', '',
            '| IP | User-Agent | Requêtes | Maximum dans une minute | Part d’images | Adresses interdites | Requêtes interdites |', '|---|---|---:|---:|---:|---:|---:|']
    for r in incidents:
        agent = r['agent'].replace('|', '\\|').replace('`', '')
        mer.append(f'| {r["ip"]} | `{agent}` | {r["requetes"]} | {r["maximum_minute"]} | {pourcentage(r["part_images"])} | {r["interdits"]} | {r["requetes_interdites"]} |')
    if not incidents:
        mer.append('| — | Analyse indisponible | — | — | — | — | — |')
    mer += ['', '## Contrôles et signalements', '', '| Indicateur | Total |', '|---|---:|']
    for label, requete in (
        ('Prix différents', 'SELECT COUNT(*) FROM verifications WHERE jour=? AND ecart<>0'),
        ('Paires de photos proches', 'SELECT COUNT(*) FROM ressemblances WHERE jour=?'),
        ('Photos avec GPS (variantes)', '''SELECT COUNT(DISTINCT i.url) FROM images i JOIN photos p ON p.url=i.url
                                          WHERE p.jour=? AND i.latitude IS NOT NULL AND i.longitude IS NOT NULL'''),
        ('Jetons HTML', "SELECT COUNT(*) FROM controles WHERE jour=? AND source='html'"),
        ('Jetons visuels', "SELECT COUNT(*) FROM controles WHERE jour=? AND source='visuel'"),
        ('Jetons d’image', "SELECT COUNT(*) FROM controles WHERE jour=? AND source='image'"),
    ):
        mer.append(f'| {label} | {base.one(requete, (base.jour,))[0]} |')
    credits = base.rows('SELECT ville,credit FROM commons ORDER BY ville,titre')
    mer += [f'| Images de Commons avec crédit | {len(credits)} |', '']
    if credits:
        mer += ['## Crédits Wikimedia Commons', '']
        mer += [f'- {row["ville"]} · {row["credit"]}' for row in credits]
    ecrire(config.sortie / 'resultats.md', '\n'.join(mer).rstrip() + '\n')


def rapport(base, config):
    jour, execution = base.jour, base.execution
    annonces = base.one('SELECT COUNT(*) FROM annonces WHERE jour=?', (jour,))[0]
    images = base.one('''SELECT COUNT(*) FROM images WHERE url IN (SELECT url FROM photos WHERE jour=?
                       UNION SELECT url FROM commons)''', (jour,))[0]
    captures = base.one('SELECT COUNT(*) FROM captures WHERE jour=?', (jour,))[0]
    suspects = base.rows('''SELECT a.annonce,a.titre,a.partenaire,c.chemin,v.prix_saisi,v.prix_lu,v.ecart
                       FROM verifications v JOIN annonces a ON a.annonce=v.annonce AND a.jour=v.jour
                       LEFT JOIN captures c ON a.annonce=c.annonce AND a.jour=c.jour
                       WHERE v.jour=? AND v.statut='suspecte' ORDER BY v.ecart IS NULL, ABS(v.ecart) DESC,a.annonce''', (jour,))
    match = {}
    for row in base.rows('SELECT a,b,distance FROM ressemblances WHERE jour=?', (jour,)):
        for cle, autre in ((row['a'], row['b']), (row['b'], row['a'])):
            match.setdefault(cle, []).append(f'{autre} ({row["distance"]}/63 bits)')
    cartes = []
    for row in suspects:
        miniature = mini(config.sortie, row['chemin']) if row['chemin'] else None
        photo = f'<a href="{lien(row["chemin"])}"><img src="{lien(miniature)}" alt="Capture de {e(row["annonce"])}" loading="lazy"></a>' if miniature else ''
        prix = f'<p>Prix saisi {e(row["prix_saisi"])} FCFA · Lu {e(row["prix_lu"])} FCFA</p>'
        proche = f'<p>Photos proches de {e(", ".join(match[row["annonce"]]))}</p>' if row['annonce'] in match else ''
        cartes.append(f'<article>{photo}<div><h3>{e(row["annonce"])} · {e(row["titre"])}</h3><p>{e(row["partenaire"])}</p>{prix}{proche}</div></article>')
    gps = base.rows('''SELECT a.annonce,a.partenaire,i.latitude,i.longitude,i.appareil,p.largeur,i.chemin
                       FROM photos p JOIN images i ON i.url=p.url JOIN annonces a ON a.annonce=p.annonce AND a.jour=p.jour
                       WHERE p.jour=? AND i.latitude IS NOT NULL AND i.longitude IS NOT NULL
                       ORDER BY a.annonce,p.largeur DESC''', (jour,))
    liste_gps = table(('Annonce','Partenaire','Latitude','Longitude','Appareil','Fichier'),
                     [(e(r['annonce']),e(r['partenaire']),f'{r["latitude"]:.6f}',f'{r["longitude"]:.6f}',e(r['appareil']),
                       f'<a href="{lien(r["chemin"])}">{e(r["largeur"])} px</a>') for r in gps])
    credits = []
    for row in base.rows('SELECT c.*,i.chemin FROM commons c JOIN images i ON c.url=i.url ORDER BY ville,titre'):
        miniature = mini(config.sortie, row['chemin'])
        photo = f'<img src="{lien(miniature)}" alt="{e(row["ville"])}" loading="lazy">' if miniature else ''
        licence = f'<a href="{externe(row["lien_licence"])}">{e(row["licence"])}</a>' if row['lien_licence'] else e(row['licence'])
        credits.append(f'<article>{photo}<div><h3>{e(row["ville"])}</h3><p>{e(row["auteur"])} · {licence}</p>'
                       f'<p><a href="{externe(row["description"])}">{e(row["titre"])}</a></p><p>{e(row["credit"])}</p></div></article>')
    incidents = base.rows('SELECT * FROM incidents WHERE execution=? ORDER BY requetes DESC', (execution,))
    tab_incident = table(('IP','User-Agent','Requêtes','Max. / minute','Images','Adresses interdites','Requêtes interdites'),
                 [(e(r['ip']),e(r['agent']),e(r['requetes']),e(r['maximum_minute']),pourcentage(r['part_images']),
                   e(r['interdits']),e(r['requetes_interdites'])) for r in incidents])
    chronos = base.rows("SELECT * FROM etapes WHERE execution=? ORDER BY (nom<>'collecte'),rowid", (execution,))
    tab_temps = table(('Étape','Durée','Fichiers','Octets','État'),
                      [(e(r['nom']), f'{r["duree"]:.2f} s', e(r['fichiers']), e(nombre(r['octets'])), e(r['etat'])) for r in chronos])
    erreurs = base.rows('SELECT etape,contexte,message FROM erreurs WHERE execution=? ORDER BY id', (execution,))
    tab_erreurs = table(('Étape','Contexte','Message'), [(e(r['etape']), e(r['contexte']), e(r['message'])) for r in erreurs])
    execution_cache = base.one("SELECT MAX(execution) FROM etapes WHERE nom='images'")[0] or execution
    cache = mesure_cache(base, execution_cache)
    evaluation = mesures(base)
    ecrire_resultats(base, config, evaluation, chronos, incidents, (annonces, images, captures))
    stats = ''.join(f'<div><strong>{nombre(n)}</strong><span>{titre}</span></div>' for n,titre in
                    ((annonces,'Annonces'),(images,'Images'),(captures,'Captures'),(len(suspects),'Annonces signalées')))
    style = '''*{box-sizing:border-box}body{margin:0;background:#f6f5f0;color:#1e2e2b;font:16px/1.55 system-ui,sans-serif}
    header{background:#153b32;color:#fff;padding:42px 5vw}h1{margin:0;font-size:clamp(2rem,5vw,3.2rem)}
    main{max-width:1220px;margin:auto;padding:30px 24px 60px}nav{display:flex;flex-wrap:wrap;gap:10px 18px}
    header a{color:#def2ad}a{color:#155747}h2{margin-top:38px}h3{margin:.3rem 0}p{margin:.3rem 0 .65rem}
    .stats,.cartes{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px}.stats>div,article{background:white;border:1px solid #d9e0d8;border-radius:12px;overflow:hidden}
    .stats>div,article>div{padding:14px 16px}.stats strong{display:block;font-size:30px}.stats span{display:block}
    article img{width:100%;height:145px;object-fit:contain;background:#eef1ed}article p{overflow-wrap:anywhere}
    .table{overflow:auto;border:1px solid #d9e0d8;border-radius:10px}table{width:100%;border-collapse:collapse;background:white}
    th,td{padding:9px 13px;text-align:left;border-bottom:1px solid #ebefea;vertical-align:top}th{background:#e6eee5}
    td{overflow-wrap:anywhere}section{scroll-margin-top:20px}'''
    production = f'''<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Vigie Wouri · {e(config.groupe)}</title><style>{style}</style><body><header><p>{e(jour)} · Exécution {execution} · {e(config.groupe)}</p>
    <h1>Vigie Wouri Marketplace</h1><nav><a href="#moderation">Modération</a><a href="#gps">Positions GPS</a>
    <a href="#commons">Wikimedia Commons</a><a href="#incident">Incident</a><a href="#exploitation">Exploitation</a></nav></header>
    <main><div class="stats">{stats}</div><section id="moderation"><h2>Annonces signalées</h2>
    <div class="cartes">{''.join(cartes) or '<p>Aucun signalement enregistré.</p>'}</div></section>
    <section id="gps"><h2>Photos avec position GPS</h2>{liste_gps}</section><section id="commons"><h2>Photos de ville et crédits</h2>
    <div class="cartes">{''.join(credits) or '<p>Aucune image Commons collectée.</p>'}</div></section>
    <section id="incident"><h2>Journal du 14 novembre 2026</h2>{tab_incident}</section>
    <section id="exploitation"><h2>Exploitation</h2><p>Exécution {execution_cache} · {cache['n']} réponses 304 · {nombre(cache['octets'])} octets non retransmis.</p>
    <p><a href="resultats.md">Consulter les mesures détaillées</a></p>{tab_temps}<h3>Erreurs de cette exécution</h3>{tab_erreurs}</section>
    </main></body></html>'''
    ecrire(config.sortie / 'rapport.html', production)
