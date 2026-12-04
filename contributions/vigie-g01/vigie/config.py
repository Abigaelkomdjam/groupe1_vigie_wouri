import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    groupe: str
    url: str
    identifiant: str
    mot_de_passe: str
    contact: str
    sortie: Path
    commons_par_ville: int = 4

    @classmethod
    def load(cls):
        load_dotenv()
        groupe = os.getenv('WOURI_GROUPE', '').strip().upper()
        url = os.getenv('WOURI_URL', 'http://127.0.0.1:8000').rstrip('/')
        contact = os.getenv('VIGIE_CONTACT', '').strip()
        if not re.fullmatch(r'G\d{2,}', groupe):
            raise ValueError('Renseigner WOURI_GROUPE dans .env.')
        if not re.fullmatch(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', contact):
            raise ValueError('Renseigner VIGIE_CONTACT dans .env.')
        parsed = urlsplit(url)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username:
            raise ValueError('WOURI_URL doit être une origine HTTP(S).')
        return cls(groupe, url, os.getenv('WOURI_IDENTIFIANT') or groupe,
                   os.getenv('WOURI_MOT_DE_PASSE', ''), contact,
                   Path(os.getenv('VIGIE_SORTIE', 'livraison')).resolve(),
                   int(os.getenv('COMMONS_PAR_VILLE', '4')))

    @property
    def public_contact(self):
        domain = self.contact.rsplit('@', 1)[1].lower()
        return domain not in {'example.com', 'example.org', 'example.net'} and not domain.endswith(('.invalid', '.test', '.example', '.localhost'))
