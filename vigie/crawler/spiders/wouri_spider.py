import json
import re
from urllib.parse import urlparse
import scrapy
from vigie.config import WOURI_URL

class WouriSpider(scrapy.Spider):
    name = "wouri"
    start_urls = [f"{WOURI_URL}/annonces/", f"{WOURI_URL}/partenaires/"]

    def _extraire_controle(self, response):
        jeton = response.css('meta[name="wouri-controle"]::attr(content)').get()
        if jeton:
            chemin = urlparse(response.url).path or "/"
            if response.url.startswith(f"{WOURI_URL}/annonces/?"):
                chemin = f"{chemin}?{urlparse(response.url).query}"
            yield {"type": "controle", "chemin": chemin, "jeton": jeton}

    def _extraire_photos_srcset(self, response, cible_id: str):
        for img in response.css("img"):
            srcset = img.attrib.get("srcset", "")
            if srcset:
                for entree in srcset.split(","):
                    rel_url, _, desc = entree.strip().partition(" ")
                    if rel_url:
                        url_abs = response.urljoin(rel_url)
                        desc_clean = desc.strip()
                        largeur = int(desc_clean[:-1]) if desc_clean.endswith("w") and desc_clean[:-1].isdigit() else None
                        yield {"type": "photo", "annonce": cible_id, "url": url_abs, "largeur": largeur}
            elif img.attrib.get("src"):
                url_abs = response.urljoin(img.attrib["src"])
                m = re.search(r"-(\d+)\.\w+$", url_abs)
                largeur = int(m.group(1)) if m else None
                yield {"type": "photo", "annonce": cible_id, "url": url_abs, "largeur": largeur}


    def parse(self, response):
        yield from self._extraire_controle(response)

        if "/partenaires" in response.url:
            for lien in response.css("ul.partenaires a::attr(href)").getall():
                yield response.follow(lien, callback=self.parse_partenaire)
            return

        # Parcours de la liste des annonces
        for lien in response.css("ul.annonces li.carte h2 a::attr(href)").getall():
            yield response.follow(lien, callback=self.parse_annonce)

        # Pagination
        page_suivante = response.css('nav.pagination a[rel="next"]::attr(href)').get()
        if page_suivante:
            yield response.follow(page_suivante, callback=self.parse)

    def parse_annonce(self, response):
        yield from self._extraire_controle(response)

        ld_raw = response.css('script[type="application/ld+json"]::text').get()
        if ld_raw:
            ld = json.loads(ld_raw)
            offre = ld.get("offers", {})
            annonce_id = ld.get("sku") or response.css("article.annonce::attr(data-id)").get()
            yield {
                "type": "annonce",
                "data": {
                    "id": annonce_id,
                    "titre": ld.get("name"),
                    "isbn": ld.get("isbn"),
                    "partenaire": offre.get("seller", {}).get("name"),
                    "prix": offre.get("price"),
                    "etat": offre.get("itemCondition"),
                    "url": response.url,
                },
            }
            yield from self._extraire_photos_srcset(response, annonce_id)

        lien_partenaire = response.css("p.vendeur a::attr(href)").get()
        if lien_partenaire:
            yield response.follow(lien_partenaire, callback=self.parse_partenaire)

    def parse_partenaire(self, response):
        yield from self._extraire_controle(response)
        partenaire_id = response.css("section.partenaire::attr(data-id)").get() or "PARTENAIRE"
        yield from self._extraire_photos_srcset(response, partenaire_id)
