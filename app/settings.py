"""What the environment says."""

import os
from dataclasses import dataclass, field

# Where a sign-in may go back to: the client of this app, in a browser on this computer and on a phone. The last is the
# `scheme` in its app.json.
CLIENT_ADDRESSES = [
    "http://localhost/",
    "http://127.0.0.1/",
    "com.example.traderspostpythonserver://signed-in",
]


@dataclass(frozen=True, kw_only=True)
class Settings:
    host: str
    port: int
    api: str
    address: str
    client_addresses: list[str]
    # Without a database sign-ins are in memory, and gone when the server stops.
    database: str = field(default="", repr=False)
    secret: str = field(default="", repr=False)
    always_on: bool = False


def from_environment(*, demo: bool) -> Settings:
    """With ``demo`` it talks to the pretend TradersPost server that `npm run demo` of the client starts."""
    port = os.environ.get("PORT") or "8000"
    api = "http://127.0.0.1:8898" if demo else "https://api.traderspost.io"

    return Settings(
        host=os.environ.get("HOST") or "127.0.0.1",
        port=int(port),
        api=os.environ.get("TRADERSPOST_BASE_URL") or api,
        address=os.environ.get("ADDRESS") or f"http://127.0.0.1:{port}",
        client_addresses=os.environ.get("CLIENT_ADDRESSES", "").split() or CLIENT_ADDRESSES,
        database=os.environ.get("DATABASE_URL") or "",
        secret=os.environ.get("SECRET") or "",
        always_on=os.environ.get("ALWAYS_ON") == "true",
    )
