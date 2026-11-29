import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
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
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "etudiant@keyce.fr")

# User-Agents exigés par l'énoncé (Mission 1)
UA_WOURI = f"VigieWouri/1.0 (+{WOURI_GROUPE}; {CONTACT_EMAIL})"
UA_COMMONS = f"VigieWouriBot/1.0 (https://keyce-informatique.fr; {CONTACT_EMAIL}) httpx2"


import pytesseract
if os.name == "nt":
    tesseract_win = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    if os.path.exists(tesseract_win):
        pytesseract.pytesseract.tesseract_cmd = tesseract_win

