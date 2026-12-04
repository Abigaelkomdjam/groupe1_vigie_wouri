import csv
import itertools
import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytesseract
from PIL import Image, ImageOps

from .visuel import lire_visuel

METHODES = ('recadrage', 'agrandissement', 'binarisation')
DEVISE = r'(?:F\s*C\s*F\s*A|XAF|CFA)'
MONTANT = r'(?<!\d)(\d{1,3}(?:[\s.,\u202f\u00a0]+\d{3})+|\d{1,7})\s*'
PRIX_DEV = re.compile(MONTANT + DEVISE, re.I)
PRIX_SEUL = re.compile(r'^\s*' + MONTANT + r'\s*$')


def initialiser():
    os.environ.setdefault('OMP_THREAD_LIMIT', '1')
    commande = os.getenv('TESSERACT_CMD') or shutil.which('tesseract')
    if not commande:
        default = Path('C:/Program Files/Tesseract-OCR/tesseract.exe')
        if default.is_file():
            commande = str(default)
    if not commande:
        raise ValueError('Installer le moteur Tesseract ou renseigner TESSERACT_CMD.')
    pytesseract.pytesseract.tesseract_cmd = commande
    pytesseract.get_tesseract_version()


def transformer(image, methode):
    if methode == 'recadrage':
        return image.convert('RGB')
    agrandie = image.resize((image.width * 2, image.height * 2), Image.Resampling.LANCZOS)
    if methode == 'agrandissement':
        return agrandie.convert('RGB')
    gris = ImageOps.autocontrast(ImageOps.grayscale(agrandie), cutoff=1)
    return gris.point(lambda pixel: 255 if pixel >= 165 else 0)


def lecture(image, methode, segmentation):
    return pytesseract.image_to_string(transformer(image, methode), lang='eng',
                                      config=f'--psm {segmentation}', timeout=20)


def extraire_prix(texte, sans_devise=False):
    for ligne in texte.splitlines():
        ligne = re.sub(r'(?<=\d)[Oo](?=\d|\s|$)', '0', ligne)
        correspondance = PRIX_DEV.search(ligne)
        if correspondance:
            return int(re.sub(r'\D', '', correspondance[1]))
    if sans_devise:
        for ligne in reversed(texte.splitlines()):
            correspondance = PRIX_SEUL.fullmatch(ligne)
            if correspondance:
                return int(re.sub(r'\D', '', correspondance[1]))
    return None


def jaune(pixel):
    rouge, vert, bleu = pixel
    return rouge > 212 and vert > 145 and bleu < 155 and rouge > vert - 8 and vert > bleu + 45


def haut_bandeau(photo, a, b):
    for y in range(12, 49):
        ligne = photo.crop((a, y, b, y + 1))
        if sum(map(jaune, ligne.get_flattened_data())) >= (b - a) * .55:
            return y
    return None


def prix_capture(image, zones, methode):
    if 'bandeau' in zones:
        gauche, haut, droite, bas = zones['bandeau']
        filtre = image.crop((gauche + 15, haut + 51, min(droite, gauche + 237), min(bas, haut + 98)))
        return extraire_prix(lecture(filtre.convert('RGB').rotate(-3, fillcolor='white'), methode, 7), sans_devise=True)
    if 'photo' in zones:
        gauche, haut, droite, bas = zones['photo']
        photo = image.crop((gauche, haut, min(droite, gauche + 250), min(bas, haut + 114))).convert('RGB')
        couleur = photo.crop((34, 28, 191, 86))
        if sum(map(jaune, couleur.get_flattened_data())) > 0.45 * couleur.width * couleur.height:
            bord_gauche = haut_bandeau(photo, 36, 57)
            bord_droit = haut_bandeau(photo, 172, 194)
            pente = bord_droit - bord_gauche if bord_gauche is not None and bord_droit is not None else 0
            angle = 5 if pente >= 7 else -5 if pente <= -7 else 0
            prix = photo.crop((28, 50, 208, 101)).rotate(angle, fillcolor='white')
            affiche = extraire_prix(lecture(prix, methode, 7))
            if affiche is not None:
                return affiche
            texte = lecture(photo, methode, 11)
            affiche = extraire_prix(texte)
            if affiche is not None or 'PROMO' in texte.upper():
                return affiche
    if 'prix' in zones:
        return extraire_prix(lecture(image.crop(zones['prix']), methode, 7))
    return None


def jeton_visuel(image, zones, modeles=None):
    if 'controle' not in zones:
        return None
    if modeles and (code := lire_visuel(image, zones['controle'], modeles)):
        return code
    gauche, haut, droite, bas = zones['controle']
    controle = image.crop((gauche, haut, min(droite, gauche + 315), bas))
    for methode in ('agrandissement', 'binarisation', 'recadrage'):
        texte = lecture(controle, methode, 7)
        token = re.search(r'(?<![A-F0-9])[A-F0-9]{8}(?![A-F0-9])', texte)
        if token:
            return token[0]
    gauche_token = gauche + 177
    extrait = image.crop((gauche_token, haut + 3, min(droite, gauche_token + 93), bas - 3))
    texte = pytesseract.image_to_string(transformer(extrait, 'agrandissement'), lang='eng',
                                       config='--psm 7 -c tessedit_char_whitelist=0123456789ABCDEF', timeout=20)
    token = ''.join(texte.split())
    if re.fullmatch(r'[A-F0-9]{8}', token):
        return token
    return None


def correspondances(base):
    groupes = {}
    for item in base.rows('''SELECT p.annonce,p.url,i.perceptuelle FROM photos p JOIN images i ON p.url=i.url
                            WHERE p.jour=? ORDER BY p.largeur DESC NULLS LAST''', (base.jour,)):
        cle = re.sub(r'-\d+(?=\.[^./]+$)', '', item['url'])
        groupes.setdefault((item['annonce'], cle), (item['url'], int(item['perceptuelle'], 16)))
    minimums = {}
    for ((a, _), (url_a, h_a)), ((b, _), (url_b, h_b)) in itertools.combinations(groupes.items(), 2):
        if a == b:
            continue
        if a > b:
            a, b, url_a, url_b = b, a, url_b, url_a
        distance = (h_a ^ h_b).bit_count()
        precedent = minimums.get((a, b))
        if distance <= 6 and (precedent is None or distance < precedent[0]):
            minimums[a, b] = (distance, url_a, url_b)
    base.execute('DELETE FROM ressemblances WHERE jour=?', (base.jour,))
    for (a, b), (distance, url_a, url_b) in minimums.items():
        base.upsert('ressemblances', a=a, b=b, distance=distance, url_a=url_a, url_b=url_b, jour=base.jour)
    return {annonce for paire in minimums for annonce in paire}


def references(path, groupe, jour):
    if not path.is_file():
        return {}
    valeurs = {}
    with path.open(encoding='utf-8-sig', newline='') as fichier:
        for item in csv.DictReader(fichier):
            if item['groupe'].upper() != groupe or item['jour'] != jour:
                continue
            cle = item['annonce']
            if cle in valeurs:
                raise ValueError(f'Annonce de référence en double : {cle}.')
            doublon = {'oui': True, 'non': False, '': None}[item.get('photo_proche', '').strip().lower()]
            valeurs[cle] = (int(item['prix_affiche']), doublon)
    return valeurs


def ouvrir_capture(capture, config):
    return Image.open(config.sortie / capture['chemin']), json.loads(capture['zones'])


def echantillon(pool, captures, verite, config):
    def calcul(capture):
        with (photo := ouvrir_capture(capture, config))[0] as image:
            return capture['annonce'], {methode: prix_capture(image, photo[1], methode) for methode in METHODES}
    return dict(pool.map(calcul, (capture for capture in captures if capture['annonce'] in verite)))


def verifier(base, config, fichier_reference, modeles=None):
    initialiser()
    captures = base.rows('''SELECT c.*,a.prix FROM captures c JOIN annonces a ON a.annonce=c.annonce AND a.jour=c.jour
                              WHERE c.jour=? ORDER BY c.annonce''', (base.jour,))
    if not captures:
        raise ValueError('Aucune capture à lire.')
    verite = references(fichier_reference, config.groupe, base.jour)
    doubles = correspondances(base)

    with ThreadPoolExecutor(max_workers=4) as pool:
        tests = echantillon(pool, captures, verite, config)
        taux = {methode: sum(tests[a][methode] == verite[a][0] for a in tests) for methode in METHODES}
        methode = max(METHODES, key=taux.get) if tests else 'agrandissement'

        def traiter(capture):
            annonce = capture['annonce']
            try:
                image, zones = ouvrir_capture(capture, config)
                with image:
                    prix = tests[annonce][methode] if annonce in tests else prix_capture(image, zones, methode)
                    return capture, prix, jeton_visuel(image, zones, modeles), None
            except Exception as exc:
                return capture, None, None, exc

        confusion = {cle: 0 for cle in ('vp', 'vn', 'fp', 'fn', 'indetermines')}
        confusion_complete = all(verite[a][1] is not None for a in tests)
        for capture, prix, jeton, erreur in pool.map(traiter, captures):
            annonce, saisi = capture['annonce'], capture['prix']
            if erreur:
                base.error(annonce, erreur)
            if jeton:
                base.control(capture['url'], jeton, 'visuel')
            if prix is None:
                base.error(annonce, 'Prix non lu sur la capture.')
            ecart = prix - saisi if prix is not None else None
            statut = 'suspecte' if ecart or annonce in doubles else ('indeterminee' if prix is None else 'conforme')
            base.upsert('verifications', annonce=annonce, prix_saisi=saisi, prix_lu=prix, ecart=ecart,
                        statut=statut, jour=base.jour, methode=methode)
            if annonce in tests:
                affiche, doublon = verite[annonce]
                attendu = affiche != saisi or (confusion_complete and doublon)
                predit = bool(ecart) or (confusion_complete and annonce in doubles)
                if prix is None and not predit:
                    confusion['indetermines'] += 1
                elif attendu:
                    confusion['vp' if predit else 'fn'] += 1
                else:
                    confusion['fp' if predit else 'vn'] += 1
    n = len(tests)
    mesures = dict(n=n, precisions_prix=taux, methode=methode, matrice=confusion,
                   perimetre='prix et photos' if confusion_complete and n else 'écarts de prix')
    vp, fp, fn = (confusion[k] for k in ('vp', 'fp', 'fn'))
    mesures['precision'] = vp / (vp + fp) if vp + fp else None
    mesures['rappel'] = vp / (vp + fn) if vp + fn else None
    base.upsert('evaluations', execution=base.execution, mesures=json.dumps(mesures, ensure_ascii=False))
