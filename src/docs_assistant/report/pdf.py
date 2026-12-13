"""Port of "Gotenberg: HTML to PDF" (Chromium HTML conversion route)."""
from __future__ import annotations

import httpx

PDF_MIME = "application/pdf"


class GotenbergRenderer:
    def __init__(self, base_url: str, timeout: float = 120.0, client: httpx.Client | None = None) -> None:
        self.url = base_url.rstrip("/") + "/forms/chromium/convert/html"
        self.timeout = timeout
        self.client = client

    def __call__(self, html: str) -> bytes:
        files = {"files": ("index.html", html.encode("utf-8"), "text/html")}
        data = {"preferCssPageSize": "true", "printBackground": "true"}
        if self.client is not None:
            resp = self.client.post(self.url, files=files, data=data, timeout=self.timeout)
        else:
            with httpx.Client(timeout=self.timeout) as c:
                resp = c.post(self.url, files=files, data=data)
        resp.raise_for_status()
        return resp.content
