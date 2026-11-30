"""Tests du rapport HTML (mission 6), sur une petite base remplie par le test."""
import pytest
from PIL import Image

from vigie.database import get_connection, init_db
from vigie.rapport import fcfa, generer

JOUR = "2026-11-30"


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr("vigie.database.DB_PATH", tmp_path / "test.db")
    init_db()
    capture = tmp_path / "A0028.png"
    Image.new("RGB", (1000, 460), "orange").save(capture)
    commons = tmp_path / "douala.jpg"
    Image.new("RGB", (800, 600), "olive").save(commons)
    with get_connection() as conn:
        conn.execute("INSERT INTO annonces (id, titre, prix, partenaire, date_collecte)"
                     " VALUES ('A0028', 'Le fleuve du quartier', 19500, 'Librairie du Plateau', ?)", (JOUR,))
        conn.execute("INSERT INTO captures (annonce, chemin, date) VALUES ('A0028', ?, ?)",
                     (str(capture), JOUR))
        conn.execute("INSERT INTO verifications VALUES ('A0028', 19500, 17500, -2000, 'ecart_prix', ?)", (JOUR,))
        conn.execute("INSERT INTO photos (annonce, url, sha256, exif_lat, exif_lon, exif_appareil)"
                     " VALUES ('A0028', '/images/a/p1-800.jpg', 'ab', 4.05, 9.7, 'TECNO CAMON 30')")
        conn.execute("INSERT INTO photos_similaires VALUES ('A0028', '/p1', 'A0090', '/p2', 0, ?)", (JOUR,))
        conn.execute("INSERT INTO commons_images (titre, ville, url_miniature, chemin_local, licence,"
                     " mention_credit) VALUES ('File:Douala.jpg', 'Douala', 'x', ?, 'CC BY-SA 4.0',"
                     " '« Douala » — Jean Dupont, CC BY-SA 4.0, via Wikimedia Commons')", (str(commons),))
        execution = conn.execute("INSERT INTO executions (debut, statut) VALUES ('t', 'partielle')").lastrowid
        conn.execute("INSERT INTO etapes (execution, nom, debut, fin, duree_s, statut, erreur)"
                     " VALUES (?, 'commons', 't', 't', 1.5, 'echec', 'ConnectError : pas d''Internet')",
                     (execution,))
    return tmp_path, execution


def test_contenu_exige_par_l_enonce(base):
    dossier, execution = base
    fichier = generer(execution, racine=dossier / "rapports", copie=dossier / "rapport")
    html = fichier.read_text(encoding="utf-8")

    assert f"exécution n°{execution}" in html
    assert "Annonces collectées" in html and "Captures d&#x27;écran" in html      # chiffres
    assert "A0028" in html and "17 500 FCFA" in html                         # écart de prix
    assert "A0090" in html                                                         # photo en double
    assert "4.05" in html and "TECNO CAMON 30" in html                             # GPS
    assert "Jean Dupont, CC BY-SA 4.0" in html                                     # crédit Commons
    assert "ConnectError : pas d&#x27;Internet" in html                            # erreurs


def test_miniatures_et_copie_livrable(base):
    dossier, execution = base
    fichier = generer(execution, racine=dossier / "rapports", copie=dossier / "rapport")

    miniatures = list((fichier.parent / "miniatures").glob("*.jpg"))
    assert miniatures and all(max(Image.open(m).size) <= 300 for m in miniatures)
    assert (dossier / "rapport" / "rapport.html").exists()      # copie du dernier rapport


def test_texte_echappe(base):
    """Une donnée du site ne peut pas injecter de HTML dans le rapport."""
    dossier, execution = base
    with get_connection() as conn:
        conn.execute("UPDATE annonces SET titre='<script>alert(1)</script>'")
    html = generer(execution, racine=dossier / "r", copie=dossier / "c").read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html


def test_format_des_prix():
    assert fcfa(19500.0) == "19 500 FCFA"
    assert fcfa(-2000) == "-2 000 FCFA"
    assert fcfa(None) == "illisible"
