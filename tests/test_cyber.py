from PIL import Image
from vigie.cyber import nettoyer_exif_image, analyser_journal_14_novembre

def test_nettoyer_exif_supprime_toutes_metadonnees(tmp_path):
    img_avec_exif = tmp_path / "avec_exif.jpg"
    img_propre = tmp_path / "sans_exif.jpg"

    img = Image.new("RGB", (100, 100), color=(255, 200, 0))
    exif = img.getexif()
    exif.__setitem__(271, "Canon EOS Test")
    exif.__setitem__(306, "2026:11:14 10:00:00")
    img.save(img_avec_exif, format="JPEG", exif=exif.tobytes())

    assert len(Image.open(img_avec_exif).getexif()) > 0

    nettoyer_exif_image(img_avec_exif, img_propre)
    assert len(Image.open(img_propre).getexif()) == 0

def test_detection_robot_sans_faux_positif_humain():
    log_test = """102.244.168.213 - - [14/Nov/2026:07:05:00 +0100] "GET /annonce/test-a0001 HTTP/1.1" 200 1100 "-" "Mozilla/5.0 (Linux; Android 13)"
102.244.168.213 - - [14/Nov/2026:07:05:00 +0100] "GET /static/style.css HTTP/1.1" 200 500 "-" "Mozilla/5.0 (Linux; Android 13)"
185.220.101.42 - - [14/Nov/2026:08:10:01 +0100] "GET /images/originaux/secret.jpg HTTP/1.1" 403 120 "-" "FastImageBot/1.0"
185.220.101.42 - - [14/Nov/2026:08:10:02 +0100] "GET /images/a/p1.jpg HTTP/1.1" 200 50000 "-" "FastImageBot/1.0"
"""
    res = analyser_journal_14_novembre(log_test)
    ips_detectees = [r["ip"] for r in res["robots_detectes"]]
    assert "185.220.101.42" in ips_detectees
    assert "102.244.168.213" not in ips_detectees
