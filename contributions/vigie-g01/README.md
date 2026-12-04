# Vigie Wouri Marketplace

La Vigie inspecte la place de marché du groupe depuis ses pages HTTP, enregistre les preuves en SQLite et produit un rapport local pour la modération et la DSI.

## Installation et exécution

Utiliser Python 3.12 ou ultérieur. Sous Windows, depuis la racine du projet :

```powershell
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r requirements.txt
& ./.venv/Scripts/python.exe -m playwright install chromium
Copy-Item .env.example .env
```

Installer le moteur Tesseract OCR 5 et ses données `eng`. Renseigner `TESSERACT_CMD` dans `.env` si l’exécutable est en dehors du `PATH`. Sur Linux, les commandes Python utilisent `.venv/bin/python`.

Dans le dossier du site fourni par l’enseignant, installer `aiohttp` et `pillow` dans l’environnement du site. Inscrire `WOURI_GROUPE=Gxx` dans `groupe.env`, avec le code du groupe, puis démarrer `python serveur.py`. Le port par défaut est 8000. Cette machine utilise 8010 pour G01 afin d’éviter le port 8000 déjà occupé.

Dans `.env` à la racine de la Vigie, indiquer le code, l’URL du site, les identifiants partenaire et le courriel de contact qui sera transmis dans le User-Agent. À la soutenance, régler aussi le secret fourni par l’enseignant dans l’environnement du **site** via `WOURI_SECRET`. Donner à la Vigie un nouveau dossier `VIGIE_SORTIE` pour repartir d’une base vide.

```powershell
& ./.venv/Scripts/python.exe -m vigie
& ./.venv/Scripts/python.exe -m pytest -q
```

La livraison est écrite dans `VIGIE_SORTIE`. Ouvrir `rapport.html` en conservant le dossier de sortie intact pour que les miniatures et captures restent accessibles. La base `vigie.sqlite` conserve les références et URL d’origine. Une deuxième exécution le même jour actualise les lignes métiers et conserve les journaux de chaque exécution. Les clés des observations utilisent le jour de collecte. Les échecs sont journalisés, puis les étapes suivantes sont tentées. La commande se termine avec un code différent de zéro en cas d’étape incomplète.

## Collecte et preuves

- `vigie.http` centralise les requêtes de Scrapy, de Chromium et des clients HTTP. Wouri suit `robots.txt` et `Crawl-delay`. Commons utilise la politique de son API et une limite globale de trois requêtes en vol. Les réponses 429 et 503 repoussent le départ des requêtes suivantes.
- `vigie.spider` suit la pagination et valide chaque fiche JSON-LD avec Pydantic. `vigie.rendu` capture le bloc de l’annonce à 1 180 × 900 avec DPR 1, laisse la galerie se charger au défilement et complète les URL par taille. L’accès aux statistiques et aux journaux utilise le formulaire normal de l’espace partenaire.
- `vigie.images` contrôle les téléchargements image, gère les ETag, calcule SHA-256 et le hachage perceptuel DCT et extrait l’EXIF. Pour Commons, la sélection par ville est plafonnée via `COMMONS_PAR_VILLE`. L’API suit les continuations lorsque la première page ne remplit pas ce quota. Le rapport conserve l’auteur, la licence, la page de description et le crédit.
- `vigie.ocr` choisit le prix du bandeau promotionnel rendu lorsqu’il est repéré, puis le prix de la fiche. Il compare trois traitements et utilise le meilleur résultat sur `reference.csv`. Pour les photos proches, la Vigie compare le hachage de la variante la plus large de chaque photo avec une distance de Hamming maximale de six bits. Les signalements sont destinés à une revue de modération.
- `vigie.incident` regroupe les requêtes par IP et User-Agent. Un groupe est signalé à partir de 20 requêtes, 12 dans une minute, 75 % de requêtes d’images et au moins un chemin interdit par `robots.txt`. La mesure maximum utilise des minutes d’horloge. Les seuils servent à analyser le journal du scénario pédagogique.

`reference.csv` associe le groupe et le jour à chaque prix transcrit à partir de la capture. `origine` précise où le prix est visible. Pour G01, les paires candidates ont été sélectionnées par comparaison des photos visibles sur les captures, puis confirmées visuellement. `photo_proche` porte cette décision et `annonce_proche` permet de retrouver la seconde image. Quand une décision manque, la matrice se limite aux écarts de prix et le rapport indique son périmètre. Les taux ne sont calculés que pour les captures présentes et les références du groupe et du jour courants.

## Exploitation

```powershell
& ./.venv/Scripts/python.exe -m vigie.exploitation sauvegarde
& ./.venv/Scripts/python.exe -m vigie.exploitation purge
& ./.venv/Scripts/python.exe -m vigie.exploitation purge --appliquer
& ./.venv/Scripts/python.exe -m vigie.exploitation nettoyer photo.jpg photo-republication.jpg
& ./.venv/Scripts/python.exe -m vigie.incident acces.log robots.txt
```

La purge prévoit les captures âgées de plus de 30 jours et les images associées exclusivement aux annonces retirées. La purge des images dépend d’un inventaire complet du jour. Le script de nettoyage recrée les pixels dans un nouveau fichier, après correction de l’orientation, et retire les informations de prise de vue.

Le journal applicatif tourne à 1 Mo et garde cinq archives. `deploy/vigie.cron` propose une exécution quotidienne à 6 h avec sauvegarde SQLite, purge après succès et alerte en cas d’échec. Adapter le chemin avant l’installation via `crontab -e`. Sous Windows, configurer un déclencheur quotidien dans le Planificateur de tâches et utiliser comme action `powershell.exe -NoProfile -File CHEMIN_ABSOLU\deploy\vigie-quotidienne.ps1`. Le site doit être accessible à l’heure du lancement. `VIGIE_ALERTE` indique le chemin de l’alerte locale.

Pour mesurer le cache, lancer de nouveau `python -m vigie` dans le même dossier de sortie. `python -m vigie --etapes images,commons` isole la mesure des téléchargements conditionnels. `python -m vigie --etapes rapport --reprendre N` actualise le rapport de l’exécution `N` du jour. `--limite N` réduit la collecte pour un essai. Utiliser un dossier de sortie séparé pour les essais.

## Rendu du groupe

Le dépôt contient le code, la configuration d’exemple et les tests hors ligne. Les données d’exécution, le site enseignant et `.env` sont exclus de Git. Le rapport, ses fichiers référencés et la base SQLite se remettent avec le dossier de sortie. Consigner les tâches et commits de chaque membre dans le journal de bord.

Documentation de l’API et du client HTTP. [MediaWiki Imageinfo](https://www.mediawiki.org/wiki/API%3AImageinfo) · [Politique de User-Agent Wikimedia](https://meta.wikimedia.org/wiki/User-Agent_policy) · [HTTPX2](https://pypi.org/project/httpx2/).
