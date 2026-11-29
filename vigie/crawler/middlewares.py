import time
from datetime import datetime, timezone
from vigie.database import get_connection, init_db

class LogRequetesMiddleware:
    def __init__(self):
        init_db()

    def process_request(self, request):
        request.meta["_start_time"] = time.perf_counter()
        return None

    def process_response(self, request, response):
        t0 = request.meta.get("_start_time")
        duree_ms = round((time.perf_counter() - t0) * 1000, 2) if t0 else 0.0
        now = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO requetes (source, url, statut, octets, duree_ms, date) VALUES (?, ?, ?, ?, ?, ?)",
                ("wouri", response.url, response.status, len(response.body), duree_ms, now),
            )
        return response
