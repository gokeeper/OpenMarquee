import hashlib
import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time
from typing import Literal

from .base import ArtworkResult

CacheKind = Literal["assets", "misses", "frames"]
KINDS = ("assets", "misses", "frames")
log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS openmarquee_entries (
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    contents BLOB NOT NULL,
    metadata TEXT NOT NULL,
    digest BLOB NOT NULL,
    created REAL NOT NULL,
    accessed REAL NOT NULL,
    PRIMARY KEY (kind, key)
)
"""


def cache_key(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode("ascii")).hexdigest()


class ArtworkCache:
    def __init__(self, directory: Path, max_bytes: int, max_age: float, miss_ttl: float) -> None:
        self.path = directory / "artwork-v1.sqlite3"
        self.max_bytes = max_bytes
        self.max_age = max_age
        self.miss_ttl = miss_ttl

    def _connect(self) -> sqlite3.Connection:
        if self.path.is_symlink() or (self.path.exists() and not self.path.is_file()):
            raise OSError("cache database must be a regular file")
        return sqlite3.connect(self.path, timeout=1.0)

    def _get(self, kind: CacheKind, key: str) -> tuple[bytes, str] | None:
        try:
            if not self.path.is_file():
                return None
            cutoff = time() - (self.miss_ttl if kind == "misses" else self.max_age)
            with closing(self._connect()) as db:
                row = db.execute(
                    """
                    SELECT contents, metadata, digest FROM openmarquee_entries
                    WHERE kind = ? AND key = ? AND created > ?
                    """,
                    (kind, key, cutoff),
                ).fetchone()
                if row is None:
                    return None
                data, metadata, digest = row
                if (
                    not isinstance(data, bytes)
                    or not isinstance(metadata, str)
                    or _digest(data, metadata) != digest
                ):
                    return None
                try:
                    with db:
                        db.execute(
                            "UPDATE openmarquee_entries SET accessed = ? "
                            "WHERE kind = ? AND key = ?",
                            (time(), kind, key),
                        )
                except sqlite3.Error:
                    # A readable cache still serves offline artwork on a read-only mount.
                    pass
                return data, metadata
        except (OSError, sqlite3.Error) as error:
            log.warning("cache_unavailable", extra={"details": {"error": type(error).__name__}})
            return None

    def _put(self, kind: CacheKind, key: str, data: bytes = b"", metadata: str = "") -> None:
        if len(data) + len(metadata.encode("utf-8")) > self.max_bytes:
            return
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            now = time()
            with closing(self._connect()) as db, db:
                db.execute(_SCHEMA)
                db.execute(
                    "INSERT OR REPLACE INTO openmarquee_entries VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (kind, key, data, metadata, _digest(data, metadata), now, now),
                )
                if kind == "assets":
                    db.execute(
                        "DELETE FROM openmarquee_entries WHERE kind = 'misses' AND key = ?", (key,)
                    )
                db.execute(
                    """
                    DELETE FROM openmarquee_entries
                    WHERE created <= CASE kind WHEN 'misses' THEN ? ELSE ? END
                    """,
                    (now - self.miss_ttl, now - self.max_age),
                )
                # Count a small per-row cost so empty negative entries also consume budget.
                db.execute(
                    """
                    DELETE FROM openmarquee_entries WHERE rowid IN (
                        SELECT rowid FROM (
                            SELECT rowid, SUM(length(contents) + length(CAST(metadata AS BLOB))
                                + 128) OVER (ORDER BY accessed DESC, rowid DESC) AS used
                            FROM openmarquee_entries
                        ) WHERE used > ?
                    )
                    """,
                    (self.max_bytes,),
                )
        except (OSError, sqlite3.Error) as error:
            log.warning("cache_unavailable", extra={"details": {"error": type(error).__name__}})

    def asset(self, key: str) -> ArtworkResult | None:
        if (entry := self._get("assets", key)) is None:
            return None
        data, metadata = entry
        try:
            return ArtworkResult(data=data, **json.loads(metadata))
        except (TypeError, ValueError):
            return None

    def store_asset(self, key: str, asset: ArtworkResult) -> None:
        metadata = json.dumps(
            {
                "media_type": asset.media_type,
                "provider": asset.provider,
                "asset_id": asset.asset_id,
                "provenance": asset.provenance,
                "region": asset.region,
                "attribution": asset.attribution,
            }
        )
        self._put("assets", key, asset.data, metadata)

    def missed(self, key: str) -> bool:
        return self._get("misses", key) is not None

    def store_miss(self, key: str) -> None:
        self._put("misses", key)

    def frame(self, key: str) -> bytes | None:
        return entry[0] if (entry := self._get("frames", key)) is not None else None

    def store_frame(self, key: str, data: bytes) -> None:
        self._put("frames", key, data)

    def stats(self) -> dict[str, dict[str, int]]:
        totals = {kind: {"entries": 0, "payload_bytes": 0} for kind in KINDS}
        if not self.path.exists():
            return totals
        with closing(self._connect()) as db:
            now = time()
            rows = db.execute(
                """
                SELECT kind, count(*), sum(length(contents) + length(CAST(metadata AS BLOB)))
                FROM openmarquee_entries
                WHERE created > CASE kind WHEN 'misses' THEN ? ELSE ? END
                GROUP BY kind
                """,
                (now - self.miss_ttl, now - self.max_age),
            )
            for kind, entries, size in rows:
                if kind in totals:
                    totals[kind] = {"entries": entries, "payload_bytes": size}
        return totals

    def clear(self, scope: str) -> int:
        if scope not in (*KINDS, "all"):
            raise ValueError("invalid cache scope")
        if not self.path.exists():
            return 0
        with closing(self._connect()) as db, db:
            result = db.execute(
                "DELETE FROM openmarquee_entries WHERE ? = 'all' OR kind = ?", (scope, scope)
            )
            return result.rowcount


def _digest(data: bytes, metadata: str) -> bytes:
    digest = hashlib.sha256(data)
    digest.update(metadata.encode("utf-8"))
    return digest.digest()
