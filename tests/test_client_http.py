import time
import pytest
import httpx2
from vigie.client_http import CollecteurResponsable
from vigie.database import init_db

@pytest.fixture(autouse=True)
def setup_db(tmp_path, monkeypatch):
    test_db = tmp_path / "test_vigie.db"
    monkeypatch.setattr("vigie.config.DB_PATH", test_db)
    monkeypatch.setattr("vigie.database.DB_PATH", test_db)
    init_db()

@pytest.mark.asyncio
async def test_robots_txt_bloque_url_interdite():
    requetes_effectuees = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requetes_effectuees.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx2.Response(200, text="User-agent: *\nDisallow: /admin/\n")
        return httpx2.Response(200, text="OK")

    transport = httpx2.MockTransport(handler)
    collecteur = CollecteurResponsable(base_url="http://127.0.0.1:8000")

    async with httpx2.AsyncClient(transport=transport) as client:
        with pytest.raises(PermissionError):
            await collecteur.get(client, "http://127.0.0:8000/admin/secret")

    assert len(requetes_effectuees) == 1
    assert requetes_effectuees.pop().endswith("/robots.txt")

@pytest.mark.asyncio
async def test_429_respecte_retry_after():
    tentatives = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal tentatives
        if request.url.path == "/robots.txt":
            return httpx2.Response(200, text="User-agent: *\nAllow: /\n")
        tentatives += 1
        if tentatives == 1:
            return httpx2.Response(429, headers={"Retry-After": "5"})
        return httpx2.Response(200, text="Succes apres pause")

    transport = httpx2.MockTransport(handler)
    collecteur = CollecteurResponsable(base_url="http://127.0.0.1:8000")

    async with httpx2.AsyncClient(transport=transport) as client:
        t0 = time.perf_counter()
        resp = await collecteur.get(client, "http://127.0.0:8000/annonces")
        duree = time.perf_counter() - t0

    assert resp.status_code == 200
    assert tentatives == 2
    assert duree >= 5.0

