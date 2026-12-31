import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from traderspost import ApiError, TradersPostError

from app.gate import Gate, Refused


def make(*, api: str, address: str, client_addresses: list[str], http: httpx.AsyncClient) -> Starlette:
    gate = Gate(
        api=api,
        address=address,
        name="traderspost-python-server",
        client_addresses=client_addresses,
        http=http,
    )

    async def hello(request: Request) -> Response:
        """A call of your own, made with the SDK for the person who is signed in. Your server starts here."""
        async with await gate.traderspost(request) as traderspost:
            account = await traderspost.account.get()

        return JSONResponse({"hello": account.name})

    async def refused(_: Request, error: Exception) -> Response:
        assert isinstance(error, Refused)

        return error.answer

    async def failed(_: Request, error: Exception) -> Response:
        """TradersPost refused a call of your own, or did not answer."""
        status = error.status if isinstance(error, ApiError) and error.status >= 400 else 502

        return Refused(status, "traderspost_failed", "TradersPost did not do this.").answer

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        yield
        await http.aclose()

    return Starlette(
        routes=[Route("/hello", hello), *gate.routes],
        # Any page may ask, as only the client has a token. There are no cookies.
        middleware=[
            Middleware(
                CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"], expose_headers=["*"]
            )
        ],
        exception_handlers={Refused: refused, TradersPostError: failed},
        lifespan=lifespan,
    )


# Where a sign-in may go back to: the client of this app, in a browser on this computer and on a phone. The last is the `scheme` in its app.json.
CLIENT_ADDRESSES = [
    "http://localhost/",
    "http://127.0.0.1/",
    "com.example.traderspostpythonserver://signed-in",
]


def from_environment() -> Starlette:
    # With --demo it talks to the pretend TradersPost server that `npm run demo` of the client starts.
    api = "http://127.0.0.1:8898" if "--demo" in sys.argv else "https://api.traderspost.io"

    return make(
        api=os.environ.get("TRADERSPOST_BASE_URL") or api,
        address=os.environ.get("ADDRESS") or f"http://127.0.0.1:{port()}",
        client_addresses=(os.environ.get("CLIENT_ADDRESSES") or " ".join(CLIENT_ADDRESSES)).split(),
        http=httpx.AsyncClient(timeout=30),  # it sends a call once and never again by itself
    )


def port() -> int:
    return int(os.environ.get("PORT") or 8000)
