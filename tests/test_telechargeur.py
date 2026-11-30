"""Tests du téléchargeur d'images (mission 4), avec un faux site (MockTransport).

Les images sont fabriquées par le test avec Pillow, EXIF et GPS compris.
"""
import hashlib
import io

import httpx2
import pytest
from PIL import Image

from vigie import config
from vigie.database import get_connection, init_db
from vigie.telechargeur import choisir_une_taille, degres, telecharger

BASE = "http://127.0.0.1:8000"


def jpeg_avec_exif(gps=True) -> bytes:
    image = Image.new("RGB", (80, 60), "teal")
    exif = image.getexif()
    exif[270] = "controle=abcd1234abcd1234"
    exif[271], exif[272], exif[306] = "TECNO", "CAMON 30", "2026:10:30 18:14:00"
    if gps:  # Douala : 4°03'N, 9°42'E
        exif.get_ifd(0x8825).update({1: "N", 2: (4.0, 3.0, 0.0), 3: "E", 4: (9.0, 42.0, 0.0)})
    tampon = io.BytesIO()
    image.save(tampon, "JPEG", exif=exif)
    return tampon.getvalue()


IMAGE = jpeg_avec_exif()


@pytest.fixture(autouse=True)
def base_de_test(tmp_path, monkeypatch):
    monkeypatch.setattr("vigie.database.DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "IMAGES_DIR", tmp_path / "images")
    init_db()


def ajouter_photos(*photos):
    with get_connection() as conn:
        for annonce, chemin, largeur in photos:
            conn.execute("INSERT INTO photos (annonce, url, largeur) VALUES (?, ?, ?)",
                         (annonce, BASE + chemin, largeur))


def faux_site(reponses, demandes):
    """reponses : chemin -> fonction(request) ; ETag "v1" géré pour les images."""
    def repondre(request):
        demandes.append((request.url.path, request.headers.get("If-None-Match")))
        if request.url.path == "/robots.txt":
            return httpx2.Response(200, text="User-agent: *\nDisallow: /images/originaux/\n")
        return reponses[request.url.path](request)
    return httpx2.MockTransport(repondre)


def image_ok(request):
    if request.headers.get("If-None-Match") == '"v1"':
        return httpx2.Response(304)
    return httpx2.Response(200, content=IMAGE, headers={
        "Content-Type": "image/jpeg", "ETag": '"v1"', "Content-Length": str(len(IMAGE))})


def ligne_photo(url):
    with get_connection() as conn:
        return dict(conn.execute("SELECT * FROM photos WHERE url=?", (BASE + url,)).fetchone())


# -- Fonctions simples ---------------------------------------------------------------------

def test_une_seule_taille_par_photo():
    photos = [{"annonce": "A1", "url": f"/p1-{l}.jpg", "largeur": l} for l in (400, 800, 1200)]
    photos += [{"annonce": "A1", "url": "/p2-1200.jpg", "largeur": 1200}]
    choisies = choisir_une_taille(photos, cible=800)
    assert sorted(p["url"] for p in choisies) == ["/p1-800.jpg", "/p2-1200.jpg"]


def test_conversion_gps():
    assert degres((4.0, 3.0, 0.0), "N") == 4.05
    assert degres((9.0, 42.0, 0.0), "W") == -9.7


# -- Téléchargement ----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_telechargement_empreintes_exif_et_jeton():
    ajouter_photos(("A0001", "/images/a/p1-400.jpg", 400), ("A0001", "/images/a/p1-800.jpg", 800))
    demandes = []
    bilan = await telecharger(base=BASE, transport=faux_site(
        {"/images/a/p1-800.jpg": image_ok}, demandes))

    assert bilan["telechargee"] == 1
    assert ("/images/a/p1-400.jpg", None) not in demandes     # une seule taille
    ligne = ligne_photo("/images/a/p1-800.jpg")
    assert ligne["sha256"] == hashlib.sha256(IMAGE).hexdigest()
    assert len(ligne["phash"]) == 16
    assert ligne["exif_appareil"] == "TECNO CAMON 30"
    assert (ligne["exif_lat"], ligne["exif_lon"]) == (4.05, 9.7)
    assert ligne["etag"] == '"v1"' and ligne["octets"] == len(IMAGE)
    assert (config.IMAGES_DIR / "A0001" / "p1-800.jpg").read_bytes() == IMAGE
    with get_connection() as conn:
        assert tuple(conn.execute("SELECT jeton, source FROM controles").fetchone()) == \
            ("abcd1234abcd1234", "image")


@pytest.mark.asyncio
async def test_second_passage_if_none_match_304():
    ajouter_photos(("A0001", "/images/a/p1-800.jpg", 800))
    site = {"/images/a/p1-800.jpg": image_ok}
    await telecharger(base=BASE, transport=faux_site(site, []))
    demandes = []
    bilan = await telecharger(base=BASE, transport=faux_site(site, demandes))

    assert bilan == {"telechargee": 0, "inchangee": 1, "refusee": 0, "erreur": 0}
    assert ("/images/a/p1-800.jpg", '"v1"') in demandes


@pytest.mark.asyncio
@pytest.mark.parametrize("reponse", [
    httpx2.Response(200, text="<html>erreur</html>", headers={"Content-Type": "text/html"}),
    httpx2.Response(200, content=b"x", headers={"Content-Type": "image/jpeg",
                                                "Content-Length": str(10**9)}),
    httpx2.Response(200, content=b"pas une image", headers={"Content-Type": "image/jpeg"}),
])
async def test_ce_qui_n_est_pas_une_image_est_refuse(reponse):
    ajouter_photos(("A0001", "/images/a/p1-800.jpg", 800))
    bilan = await telecharger(base=BASE, transport=faux_site(
        {"/images/a/p1-800.jpg": lambda r: reponse}, []))

    assert bilan["refusee"] == 1
    assert ligne_photo("/images/a/p1-800.jpg")["sha256"] is None
    # Aucun fichier, même partiel (.part) : seul le dossier vide peut rester.
    assert not [f for f in config.IMAGES_DIR.rglob("*") if f.is_file()]


@pytest.mark.asyncio
async def test_reprise_apres_erreur_temporaire():
    ajouter_photos(("A0001", "/images/a/p1-800.jpg", 800))
    essais = []

    def instable(request):
        essais.append(1)
        if len(essais) == 1:
            raise httpx2.ReadError("connexion coupée")
        return image_ok(request)

    collecteur_rapide = {"max_tentatives": 1}  # pas de nouvel essai dans la mission 1
    import vigie.telechargeur as module
    origine = module.CollecteurResponsable
    module.CollecteurResponsable = lambda base: origine(base, **collecteur_rapide)
    try:
        bilan = await telecharger(base=BASE, transport=faux_site(
            {"/images/a/p1-800.jpg": instable}, []))
    finally:
        module.CollecteurResponsable = origine

    assert bilan["telechargee"] == 1 and bilan["erreur"] == 0
    assert len(essais) == 2   # échec, puis reprise réussie
