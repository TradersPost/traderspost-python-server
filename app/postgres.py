"""Keeps the sign-ins in PostgreSQL. To keep them somewhere else, write the five functions of ``Store`` for it and give
that in ``__main__.py``.

Values and claims are in one table. What it gets is encrypted already. The times are those of the database, which all
processes share."""

from datetime import datetime
from typing import Any, Self

import asyncpg

CONNECTIONS = 10
SECONDS = 10  # for one query


class Postgres:
    def __init__(self, pool: "asyncpg.Pool[asyncpg.Record]") -> None:
        self._database = pool

    @classmethod
    async def open(cls, address: str) -> Self:
        """Connects, and makes the table. The address is such as ``postgres://user:password@host:5432/name``."""
        # It has no prepared statements, so that it works behind PgBouncer too.
        pool = await asyncpg.create_pool(
            address, min_size=0, max_size=CONNECTIONS, command_timeout=SECONDS, statement_cache_size=0
        )
        async with pool.acquire() as connection, connection.transaction():
            # For processes that start at the same time.
            await connection.execute("SELECT pg_advisory_xact_lock(hashtext('traderspost_server'))")
            await connection.execute("""
                CREATE TABLE IF NOT EXISTS traderspost_server
                    (key text PRIMARY KEY, value bytea, holder text, ends timestamptz NOT NULL)""")
            await connection.execute("CREATE INDEX IF NOT EXISTS traderspost_server_ends ON traderspost_server (ends)")

        return cls(pool)

    async def close(self) -> None:
        await self._database.close()

    async def get(self, key: str, /) -> bytes | None:
        value: bytes | None = await self._database.fetchval(
            "SELECT value FROM traderspost_server WHERE key = $1 AND ends > now()", key
        )

        return value

    async def put(self, key: str, value: bytes, ends: datetime, /) -> None:
        await self._database.execute("DELETE FROM traderspost_server WHERE ends < now() - interval '1 minute'")
        await self._database.execute(
            """
            INSERT INTO traderspost_server (key, value, ends) VALUES ($1, $2, $3)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, ends = EXCLUDED.ends""",
            key,
            value,
            ends,
        )

    async def delete(self, key: str, /) -> bool:
        return await self._says_yes("DELETE FROM traderspost_server WHERE key = $1 RETURNING ends > now()", key)

    async def keys(self, prefix: str, /) -> list[str]:
        rows = await self._database.fetch(
            "SELECT key FROM traderspost_server WHERE starts_with(key, $1) AND ends > now()", prefix
        )

        return [row["key"] for row in rows]

    async def claim(self, key: str, holder: str, seconds: float, /) -> bool:
        """It is one statement, so that two processes cannot both get the key."""
        return await self._says_yes(
            """
            INSERT INTO traderspost_server AS held (key, holder, ends)
            VALUES ('claim ' || $1::text, $2, now() + make_interval(secs => $3))
            ON CONFLICT (key) DO UPDATE SET holder = EXCLUDED.holder, ends = EXCLUDED.ends
            WHERE held.holder = EXCLUDED.holder OR held.ends <= now()
            RETURNING true""",
            key,
            holder,
            seconds,
        )

    async def _says_yes(self, query: str, *values: Any) -> bool:
        return await self._database.fetchval(query, *values) is True
