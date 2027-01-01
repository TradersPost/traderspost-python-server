"""Starts the server. It goes on until it is told to stop."""

import asyncio
import logging
import sys

from app.main import make
from app.postgres import Postgres
from app.settings import from_environment


async def main() -> None:
    settings = from_environment(demo="--demo" in sys.argv)
    store = await Postgres.open(settings.database) if settings.database else None
    try:
        relay = make(settings, store)
        # It has no access log: an address of a sign-in has a code in it.
        print(f"The server listens on http://{settings.host}:{settings.port}", flush=True)
        await relay.serve(settings.host, settings.port)
    finally:
        if store:
            await store.close()


logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
asyncio.run(main())
