"""Reglages Scrapy de la Vigie (mission 2).

Les valeurs reprennent les regles de la mission 1 : meme User-Agent, meme
plafond de requetes simultanees, meme politique de reessai.
"""
from vigie.client_http import LIMITES_SIMULTANEES
from vigie.config import UA_WOURI

BOT_NAME = "vigie"
SPIDER_MODULES = ["vigie.scraper.spiders"]
NEWSPIDER_MODULE = "vigie.scraper.spiders"

# Point 1 de la mission 1.
USER_AGENT = UA_WOURI

# Point 2 : robots.txt est applique par le middleware PolitesseVigie, a partir
# du parseur de la mission 1. ROBOTSTXT_OBEY reste donc a False : sinon Scrapy
# telechargerait le fichier une seconde fois et la regle existerait en deux
# exemplaires dans le projet.
ROBOTSTXT_OBEY = False

# Point 3 : meme plafond que le collecteur de la mission 1.
CONCURRENT_REQUESTS = LIMITES_SIMULTANEES["wouri"]
CONCURRENT_REQUESTS_PER_DOMAIN = LIMITES_SIMULTANEES["wouri"]

# Point 2 : valeur de repli, remplacee au demarrage par le Crawl-delay lu
# dans robots.txt (voir AraigneeMarketplace.start).
DOWNLOAD_DELAY = 1.0
DOWNLOAD_DELAY_JITTER = 0  # delai constant : le Crawl-delay est une consigne

# Point 4 : 429 et 503 sont traites par RespectRetryAfter, qui attend le delai
# demande. Les autres erreurs restent au middleware de reessai de Scrapy.
RETRY_ENABLED = True
RETRY_TIMES = 3
RETRY_HTTP_CODES = [500, 502, 504, 408]

DOWNLOADER_MIDDLEWARES = {
    "vigie.scraper.middlewares.PolitesseVigie": 100,
    "vigie.scraper.middlewares.RespectRetryAfter": 550,
    "vigie.scraper.middlewares.JournalRequetes": 900,
}

ITEM_PIPELINES = {
    "vigie.scraper.pipelines.ValidationPydantic": 100,
    "vigie.scraper.pipelines.EnregistrementSQLite": 300,
}

TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"
FEED_EXPORT_ENCODING = "utf-8"
LOG_LEVEL = "INFO"
