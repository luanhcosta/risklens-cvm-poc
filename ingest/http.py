"""Cliente HTTP com retry, backoff e download atômico."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import requests

USER_AGENT = "risklens-poc-ingest/1.0 (dados publicos)"
RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpError(RuntimeError):
    pass


class Http:
    def __init__(
        self,
        *,
        retries: int = 5,
        backoff: float = 2.0,
        timeout: float = 60.0,
        min_interval: float = 0.2,
        session: requests.Session | None = None,
    ) -> None:
        self.retries = retries
        self.backoff = backoff
        self.timeout = timeout
        self.min_interval = min_interval
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._last = 0.0

    def _pace(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Repete em erro de rede e 429/5xx. Devolve 404 e demais 4xx sem exceção."""
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            self._pace()
            try:
                response = self.session.request(
                    method, url, timeout=self.timeout, allow_redirects=True, **kwargs
                )
            except requests.RequestException as error:
                last_error = error
            else:
                if response.status_code not in RETRY_STATUS:
                    return response
                last_error = HttpError(f"HTTP {response.status_code} em {url}")
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    time.sleep(min(int(retry_after), 120))
                response.close()
            if attempt < self.retries:
                time.sleep(self.backoff * (2**attempt))
        raise HttpError(f"Falha após {self.retries + 1} tentativas: {url} ({last_error})")

    def get_text(self, url: str) -> tuple[int, str]:
        response = self.request("GET", url)
        return response.status_code, response.text

    def head(self, url: str) -> requests.Response:
        return self.request("HEAD", url)

    def download(self, url: str, part: Path) -> dict[str, object]:
        """Baixa para `part` (sempre do zero) e devolve metadados + SHA-256.

        Um .part antigo é descartado: retomar com `--continue-at` poderia
        concatenar bytes de versões diferentes se o arquivo mudou na origem.
        """
        part.parent.mkdir(parents=True, exist_ok=True)
        part.unlink(missing_ok=True)
        response = self.request("GET", url, stream=True)
        if response.status_code != 200:
            response.close()
            raise HttpError(f"HTTP {response.status_code} em {url}")
        digest = hashlib.sha256()
        size = 0
        with response, part.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                handle.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        expected = response.headers.get("Content-Length")
        encoded = response.headers.get("Content-Encoding")
        if expected and not encoded and int(expected) != size:
            part.unlink(missing_ok=True)
            raise HttpError(f"Download incompleto de {url}: {size} de {expected} bytes")
        return {
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
            "size": size,
            "sha256": digest.hexdigest(),
        }
