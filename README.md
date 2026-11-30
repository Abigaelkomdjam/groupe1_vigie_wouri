# Vigie Wouri Marketplace — Groupe 1 (G01)

Système automatisé de surveillance, contrôle qualité visuel, audit de sécurité et exploitation pour **Wouri Marketplace**.

## 1. Architecture et choix techniques
- **`vigie/config.py`** : Chargement du fichier `.env`, configuration des `User-Agent` réglementaires et détection automatique de Tesseract.
- **`vigie/database.py`** : Schéma SQLite relationnel (`requetes`, `annonces`, `photos`, `controles`, `captures`, `stats_partenaire`, `commons_images`, `verifications`).
- **`vigie/client_http.py` (Mission 1)** : Client HTTP responsable (`httpx2`) appliquant `robots.txt`, `Crawl-delay`, limitation de concurrence par sémaphore (`5` sur Wouri, `3` sur Wikimedia Commons), gestion des erreurs `429`/`503` avec `Retry-After` et journalisation en base.
- **`vigie/crawler/` (Mission 2)** : Spider Scrapy (`wouri`) extrayant les fiches produits via JSON-LD, les galeries `srcset`, les pages partenaires et les jetons `<meta name="wouri-controle">`, avec validation **Pydantic**.
- **`vigie/captures.py` (Mission 3)** : Navigation headless Chromium (**Playwright**) à résolution fixe (`1280x900`, `device_scale_factor=1`), déclenchement du lazy-loading (`IntersectionObserver`), capture d'écran de `article.annonce`, lecture OCR du `<canvas>` de contrôle et interrogation de `/espace/api/statistiques` via `httpx2`.
- **`vigie/telechargeur.py` (Mission 4)** : Téléchargement asynchrone par blocs (streaming) avec cache HTTP (`ETag` / `If-None-Match`), calcul des empreintes **SHA-256** et perceptuelles (**pHash**), extraction EXIF et collecte des images libres de droits sur **Wikimedia Commons** (avec génération des mentions de crédit).
- **`vigie/ocr.py` (Mission 5 & Volet IA)** : Lecture Tesseract OCR avec benchmark de 3 prétraitements sur `reference.csv`, matrice de confusion et détection des doublons visuels (`pHash`).
- **`vigie/cyber.py` (Volet Cybersécurité)** : Audit des fuites GPS EXIF, nettoyage complet des métadonnées avant republication et détection du robot aspirateur dans le journal d'accès du 14 novembre 2026.
- **`vigie/asi.py` & `main.py` (Mission 6 & Volet ASI)** : Orchestration complète en une commande, génération de miniatures, purge (`> 30 jours`), métriques de cache `304` et génération des rapports (`resultats.md` et `data/rapport_<date>.md`).

## 2. Installation et exécution
```bash
python -m venv .venv
source .venv/bin/activate  # ou .venv\Scripts\Activate.ps1 sous Windows
pip install -r requirements.txt
playwright install chromium
cp .env.example .env       # Renseigner WOURI_GROUPE, WOURI_LOGIN, WOURI_PASSWORD
python main.py
```

## 3. Tests automatisés hors-ligne
```bash
pytest
```

## 4. Exploitation en production (Volet ASI)

### Planification quotidienne (`cron` Linux)
Exécution tous les jours à 02h15 avec sauvegarde SQLite et alerte en cas d'échec :
```cron
15 2 * * * cd /opt/vigie_wouri && /opt/vigie_wouri/.venv/bin/python main.py && sqlite3 data/vigie.db ".backup '/var/backups/vigie/vigie_$(date +\%F).db'" || echo "Echec Vigie Wouri $(date)" | mail -s "[ALERTE] Vigie Wouri" admin@domaine.com
```

### Rotation des journaux (`/etc/logrotate.d/vigie-wouri`)
```text
/opt/vigie_wouri/data/vigie.log {
    daily
    rotate 14
    compress
    missingok
    notifempty
    copytruncate
}
```

### Restauration de la base de données
```bash
cp /var/backups/vigie/vigie_2026-11-29.db /opt/vigie_wouri/data/vigie.db
```
