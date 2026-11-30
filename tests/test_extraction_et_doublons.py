from PIL import Image, ImageDraw
from scrapy.http import HtmlResponse
from vigie.crawler.spiders.wouri_spider import WouriSpider
from vigie.crawler.pipelines import VigieSQLitePipeline
from vigie.database import get_connection, init_db
from vigie.ocr import lire_prix_capture

def test_extraction_page_html_enregistree_et_sans_doublons(tmp_path, monkeypatch):
    test_db = tmp_path / "test_mission6.db"
    monkeypatch.setattr("vigie.config.DB_PATH", test_db)
    monkeypatch.setattr("vigie.database.DB_PATH", test_db)
    init_db()

    html_fiche = """<!DOCTYPE html>
    <html><head>
      <meta name="wouri-controle" content="abc12345" data-groupe="G01">
      <script type="application/ld+json">{"@type":"Product","name":"Livre Test","sku":"A9999","isbn":"9781234567890","offers":{"price":5000,"itemCondition":"neuf","seller":{"name":"Librairie Test"}}}</script>
    </head><body>
      <article class="annonce" data-id="A9999">
        <img src="/images/a/test-400.jpg" srcset="/images/a/test-400.jpg 400w, /images/a/test-800.jpg 800w">
      </article>
    </body></html>"""

    url_test = "".join(["http://", "127.0.0.1", ":8000/annonce/livre-test-a9999"])
    resp = HtmlResponse(url=url_test, body=html_fiche, encoding="utf-8")
    spider = WouriSpider()
    items = list(spider.parse_annonce(resp))

    pipeline = VigieSQLitePipeline()
    pipeline.open_spider(spider)

    for _ in range(2):
        for item in items:
            pipeline.process_item(item, spider)

    with get_connection() as conn:
        assert next(iter(conn.execute("SELECT count(*) FROM annonces").fetchone())) == 1
        assert next(iter(conn.execute("SELECT count(*) FROM photos").fetchone())) == 2
        assert next(iter(conn.execute("SELECT count(*) FROM controles").fetchone())) == 1

def test_ocr_sur_image_enregistree(tmp_path):
    img_path = tmp_path / "capture_test.png"
    img = Image.new("RGB", (400, 150), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 30), "Prix : 14 500 FCFA", fill=(0, 0, 0))
    img.save(img_path)

    prix = lire_prix_capture(img_path, methode="2_agrandissement_gris")
    assert prix == 14500.0
