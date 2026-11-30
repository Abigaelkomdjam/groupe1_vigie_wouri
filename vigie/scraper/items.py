"""Mission 2 : modeles Pydantic.

Chaque chose collectee par l'araignee passe par un de ces modeles avant
d'entrer en base. Ce qui ne passe pas est rejete et journalise.
"""
import re
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Les trois etats annonces par le site.
ETATS_CONNUS = {"neuf", "bon etat", "bon état", "use", "usé"}


class ModeleVigie(BaseModel):
    """Reglages communs : les espaces de bord sont retires, rien en trop."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Annonce(ModeleVigie):
    id: str = Field(pattern=r"^A\d{4}$")
    titre: str = Field(min_length=1, max_length=300)
    auteur: str | None = None
    isbn: str = Field(pattern=r"^\d{13}$")
    partenaire: str = Field(min_length=1)
    ville: str | None = None
    prix: float = Field(gt=0, lt=10_000_000)
    etat: str
    description: str | None = None
    date_publication: date | None = None
    url: str = Field(min_length=1)

    @field_validator("isbn", mode="before")
    @classmethod
    def normaliser_isbn(cls, valeur):
        """Un ISBN peut arriver avec des tirets ou des espaces."""
        if isinstance(valeur, str):
            return re.sub(r"[^0-9Xx]", "", valeur)
        return valeur

    @field_validator("etat")
    @classmethod
    def etat_connu(cls, valeur: str) -> str:
        if valeur.lower() not in ETATS_CONNUS:
            raise ValueError(f"etat inconnu : {valeur!r}")
        return valeur


class Partenaire(ModeleVigie):
    slug: str = Field(min_length=1)
    nom: str = Field(min_length=1)
    ville: str | None = None
    adresse: str | None = None
    description: str | None = None
    nb_annonces: int | None = Field(default=None, ge=0)
    depuis: date | None = None
    url: str = Field(min_length=1)


class Photo(ModeleVigie):
    """Une ligne par taille proposee : photos(annonce, url, largeur)."""
    annonce: str = Field(pattern=r"^A\d{4}$")
    url: str = Field(min_length=1)
    largeur: int | None = Field(default=None, gt=0, lt=10_000)


class PhotoPartenaire(ModeleVigie):
    partenaire: str = Field(min_length=1)
    url: str = Field(min_length=1)
    largeur: int | None = Field(default=None, gt=0, lt=10_000)
    legende: str | None = None


class Controle(ModeleVigie):
    """controles(chemin, jeton, jour, source).

    source dit ou le jeton a ete trouve : dans le HTML (mission 2), dans une
    reponse de l'API interne (mission 3), dans les metadonnees d'une image
    (mission 4) ou seulement dans le rendu visuel de la page (mission 5).
    """
    chemin: str = Field(min_length=1)
    jeton: str = Field(min_length=1)
    jour: date
    source: str = Field(pattern=r"^(html|api|image|rendu)$")


MODELES = {
    "annonce": Annonce,
    "partenaire": Partenaire,
    "photo": Photo,
    "photo_partenaire": PhotoPartenaire,
    "controle": Controle,
}
