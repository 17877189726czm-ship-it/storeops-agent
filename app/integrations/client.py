from datetime import datetime
import time

import httpx

from ..config import settings


class SourceClient:
    def __init__(self, source, transport=None):
        self.source = source
        self.http = httpx.Client(base_url=settings.pos_url if source == "pos" else settings.inventory_url,
                                 headers={"X-API-Key": settings.sync_api_key}, timeout=15,
                                 trust_env=False, transport=transport)
        self.snapshot = None

    def get(self, path, **params):
        for attempt in range(4):
            try:
                response = self.http.get(path, params=params)
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                if attempt == 3 or exc.response.status_code not in (408,429,500,502,503,504):
                    raise
            except httpx.TransportError:
                if attempt == 3:
                    raise
            time.sleep(2**attempt)

    def pages(self, resource, **params):
        page, seen = 1, 0
        while True:
            if self.snapshot:
                params["snapshot"] = self.snapshot.isoformat()
            body = self.get("/api/v1/"+resource, page=page, size=200, **params)
            snapshot = datetime.fromisoformat(body["snapshot"])
            if self.snapshot and snapshot != self.snapshot:
                raise ValueError("分页快照变化")
            self.snapshot = snapshot
            rows = body["data"]
            seen += len(rows)
            if body["code"] != 200 or not isinstance(rows,list) or seen > body["total"] or (
                body["more"] and not rows) or body["more"] != (seen < body["total"]):
                raise ValueError("上游分页不完整")
            yield rows
            if not body["more"]:
                break
            page += 1
