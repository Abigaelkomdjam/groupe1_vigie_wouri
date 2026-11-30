"""Configuration commune de la Vigie.

Point 5 de la mission 1 : les identifiants sont lus dans un fichier .env,
absent du depot Git (voir .gitignore). Le depot ne contient que .env.example.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# override=False : une variable deja presente dans l'environnement gagne.
load_dotenv(BASE_DIR / ".env", override=False)

DATA_DIR = BASE_DIR / "data"
IMAGES_DIR = DATA_DIR / "images"
CAPTURES_DIR = DATA_DIR / "captures"
MINIATURES_DIR = DATA_DIR / "miniatures"
DB_PATH = DATA_DIR / "vigie.db"

for dossier in (DATA_DIR, IMAGES_DIR, CAPTURES_DIR, MINIATURES_DIR):
    dossier.mkdir(parents=True, exist_ok=True)

WOURI_GROUPE = os.getenv("WOURI_GROUPE", "G00")
WOURI_URL = os.getenv("WOURI_URL", "http://127.0.0.1:8000").rstrip("/")
WOURI_LOGIN = os.getenv("WOURI_LOGIN", "")
WOURI_PASSWORD = os.getenv("WOURI_PASSWORD", "")
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "")

# --- Point 1 : les deux User-Agents -----------------------------------------

# Nom du produit, utilise pour choisir le groupe de regles dans robots.txt.
NOM_AGENT = "VigieWouri"

# Vers le site Wouri : format impose par l'enonce.
UA_WOURI = f"{NOM_AGENT}/1.0 (+{WOURI_GROUPE}; {CONTACT_EMAIL})"

# Vers Wikimedia Commons : la politique de Wikimedia exige le nom de l'outil
# et un moyen de contact. Une requete sans User-Agent conforme est bloquee.
UA_COMMONS = f"{NOM_AGENT}Bot/1.0 ({CONTACT_EMAIL}) httpx2"

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
