"""Manifest SQLite: o que foi baixado, de onde, quando e com qual versão da origem."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  partition TEXT,
  url TEXT,
  listing_sig TEXT,
  etag TEXT,
  last_modified TEXT,
  size INTEGER,
  sha256 TEXT,
  fetched_at TEXT,
  status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_FIELDS = (
    "source", "partition", "url", "listing_sig", "etag",
    "last_modified", "size", "sha256", "fetched_at", "status",
)


class Manifest:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "Manifest":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get(self, rel_path: str) -> dict | None:
        row = self._db.execute("SELECT * FROM files WHERE path = ?", (rel_path,)).fetchone()
        return dict(row) if row else None

    def record(self, rel_path: str, **values: object) -> None:
        unknown = set(values) - set(_FIELDS)
        if unknown:
            raise ValueError(f"Campos desconhecidos no manifest: {sorted(unknown)}")
        values.setdefault("fetched_at", datetime.now(timezone.utc).isoformat())
        values.setdefault("status", "ok")
        columns = ["path", *values]
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(f"{col}=excluded.{col}" for col in values)
        with self._db:
            self._db.execute(
                f"INSERT INTO files ({', '.join(columns)}) VALUES ({placeholders}) "
                f"ON CONFLICT(path) DO UPDATE SET {updates}",
                [rel_path, *values.values()],
            )

    def meta_get(self, key: str, default: str | None = None) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def meta_set(self, key: str, value: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
