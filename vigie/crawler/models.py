from pydantic import BaseModel, Field

class AnnonceModel(BaseModel):
    id: str = Field(min_length=1)
    titre: str = Field(min_length=1)
    isbn: str | None = None
    partenaire: str = Field(min_length=1)
    prix: float = Field(gt=0)
    etat: str = Field(min_length=1)
    url: str = Field(min_length=1)
