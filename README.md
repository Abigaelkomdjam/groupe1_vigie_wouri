# Vigie Wouri Marketplace — Missions 4 et 6

Plateforme qui collecte chaque jour les annonces du site Wouri Marketplace et leurs
images, capture les pages, lit les prix affichés et produit un rapport pour la
modération et la DSI.

## Installation

```bash
python -m venv .venv
source .venv/Scripts/activate        # Windows (Git Bash) ; Linux : source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env                 # puis remplir le code du groupe et une adresse de contact réelle
```

Le site doit tourner (`python serveur.py` dans le dossier du site, sur http://127.0.0.1:8000).

## Mission 4 : téléchargement asynchrone des images

**Photos des annonces** — `vigie/telechargeur.py` (asyncio + httpx2, via le module de la mission 1) :

- `If-None-Match` avec l'ETag connu : une image inchangée répond `304` et n'est pas retéléchargée ;
- type (`Content-Type`) et taille (`Content-Length`) vérifiés avant de lire le corps ;
- écriture par blocs dans un fichier `.part`, renommé seulement une fois complet et vérifié ;
- SHA-256 calculé au fil des blocs, empreinte perceptuelle (pHash) ;
- EXIF : appareil, date, position GPS, et jeton de contrôle (champ `ImageDescription`) ;
- reprise des photos en erreur temporaire ;
- une seule taille par photo (les métadonnées sont identiques dans les trois tailles).

```bash
python -m vigie.telechargeur            # toutes les photos (fichiers dans data/images/<annonce>/)
python -m vigie.telechargeur --limite 5
```

**Wikimedia Commons** — `vigie/commons.py` :

- API Action sur `Category:Douala`, `Category:Yaoundé`, `Category:Bafoussam`, avec gestion de la continuation ;
- miniatures de 800 px de large au plus ;
- licences autorisées uniquement : domaine public, CC0, CC BY, CC BY-SA (NC et ND refusées) ;
- mention de crédit générée (auteur, licence, lien vers la page de description) ;
- User-Agent conforme à la politique Wikimedia, 3 requêtes simultanées au plus, `Retry-After`, `maxlag`.

```bash
python -m vigie.commons --par-ville 5   # miniatures dans data/commons/<ville>/, table commons_images
```

## Mission 6 : mise en production

Une seule commande enchaîne toutes les étapes :

```bash
python main.py                          # ou : python -m vigie
python main.py --sans commons           # sans Internet
python main.py --seulement rapport      # régénérer seulement le rapport
```

| Étape | Rôle |
|---|---|
| `collecte` | annonces et partenaires (Scrapy, processus séparé) |
| `espace` | espace partenaire et API interne |
| `captures` | captures d'écran (Playwright) |
| `telechargements` | photos des annonces |
| `commons` | images de Wikimedia Commons |
| `verifications` | lecture des captures (OCR, photos en double, jetons) |
| `rapport` | rapport HTML de l'exécution |

- Chaque étape est chronométrée et enregistrée dans les tables `executions` et `etapes`.
- Une étape en échec est journalisée (`data/journaux/vigie.log` et table `etapes`) et n'empêche pas les suivantes.
- Une seconde exécution le même jour ne crée pas de doublons (`INSERT OR REPLACE`, `INSERT OR IGNORE`, ETag).

**Rapport** — `vigie/rapport.py` : `data/rapports/<date-heure>/rapport.html` avec ses miniatures,
copie du dernier rapport dans `rapport/`. Il présente le nombre d'annonces, d'images et de
captures, les annonces signalées avec leur capture, les photos contenant une position GPS,
les images de Commons avec leur mention de crédit, et les erreurs de l'exécution.

## Tests

```bash
python -m pytest -q
```

Les tests tournent sans le site : faux réseau (`MockTransport`), images fabriquées par les
tests, base SQLite temporaire.

## Résultats

Les mesures et tableaux demandés sont dans `resultats.md`.
