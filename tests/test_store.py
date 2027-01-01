"""The store in memory and, with TEST_DATABASE_URL, the one in PostgreSQL. Add yours: all must do the same."""

import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from traderspost_relay import MemoryStore, Store

from app.postgres import Postgres


def test_the_one_in_memory() -> None:
    async def check() -> None:
        await _keeps_what_it_should(MemoryStore())
        await _claims(MemoryStore())

    asyncio.run(check())


@pytest.mark.skipif("TEST_DATABASE_URL" not in os.environ, reason="TEST_DATABASE_URL is not set.")
def test_the_one_in_postgres() -> None:
    async def check() -> None:
        # Processes that start at the same time.
        stores = await asyncio.gather(*(Postgres.open(os.environ["TEST_DATABASE_URL"]) for _ in range(5)))
        await _keeps_what_it_should(stores[0])
        await _claims(stores[0])
        await asyncio.gather(*(one.close() for one in stores))

    asyncio.run(check())


async def _keeps_what_it_should(store: Store) -> None:
    key, now = f"test/{os.urandom(8).hex()}/", datetime.now(UTC)
    later = now + timedelta(hours=1)
    assert await store.get(key + "a") is None
    value = os.urandom(2000) + b"\0'\\"
    await store.put(key + "a", b"one", later)
    await store.put(key + "a", value, later)
    await store.put(key + "old", b"gone", now - timedelta(seconds=1))
    assert await store.get(key + "a") == value
    assert await store.get(key + "old") is None
    assert await store.keys(key) == [key + "a"]
    assert not await store.delete(key + "old")
    # Of many at the same time one takes it, and one gets the claim.
    assert sum(await asyncio.gather(*(store.delete(key + "a") for _ in range(20)))) == 1
    assert sum(await asyncio.gather(*(store.claim(key + "a", f"holder {i}", 3600) for i in range(20)))) == 1
    assert await store.get(key + "a") is None  # a claim is not a value


async def _claims(store: Store) -> None:
    """A claim can be longer, given back and run out."""
    key = f"test/{os.urandom(8).hex()}"
    for holder, seconds, gets in (
        ("one", 3600, True),
        ("two", 3600, False),
        ("two", 0, False),
        ("one", 3600, True),
        ("one", 0, True),
        ("two", 0.3, True),
        ("one", 3600, False),
    ):
        assert await store.claim(key, holder, seconds) is gets, (holder, seconds)
    await asyncio.sleep(0.4)
    assert await store.claim(key, "one", 3600)
