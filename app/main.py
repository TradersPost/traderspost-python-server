"""Your own code. Your server starts here.

It must not block: while ``time.sleep()``, requests or psycopg2 waits, nobody else is served. Use ``asyncio.sleep()`` and
libraries for asyncio, as ``postgres.py`` does."""

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from traderspost import Scope
from traderspost.stream_messages import Message
from traderspost.streaming import Subscription
from traderspost_relay import Allow, Change, Config, Person, Relay, Store

from app.alerts import Alerts
from app.settings import Settings

# What the client may call: it can read everything, and open the live data. Anything else is refused, orders too. Add what
# your app needs, one line each, such as `Allow("POST", "/v1/connection-accounts/[^/]+/orders")`.
ALLOWED = [
    Allow("GET", "/v1(/[A-Za-z0-9%][A-Za-z0-9._~:=!%-]*)+"),
    Allow("POST", "/v1/streaming/sessions"),
]

# What the client may ask for. Trading with real money is not in it.
SCOPES = [
    Scope.READ_ACCOUNT,
    Scope.READ_TRADING,
    Scope.WRITE_TRADING_PAPER,
    Scope.STREAM_MARKET,
    Scope.STREAM_TRADING,
]

alerts = Alerts()


async def start(who: Person) -> None:
    """Called when your code begins for a person: when their app opens live data, or with ALWAYS_ON as soon as they signed
    in and after each restart. What it subscribes to goes on until they close the app, or with ALWAYS_ON for as long as
    they are signed in."""
    who.subscribe(Subscription.trading())
    # Prices for a strategy of your own come the same way, from the data of TradersPost or of a broker account:
    #
    #     who.subscribe(Subscription.bars(["AAPL"], "1m", sources=["traderspost"]))


async def happened(who: Person, message: Message) -> None:
    """Gets all of it, in order: orders, positions and prices. `who.client` is the SDK for the person."""
    await alerts.happened(who, message)


async def before(change: Change) -> None:
    """Called before the client changes something, such as an order. Refuse it with `raise Refused(...)`, or change its
    body."""


async def hello(request: Request, who: Person) -> Response:
    """A call of your own."""
    return JSONResponse({"hello": who.name})


def make(settings: Settings, store: Store | None = None) -> Relay:
    relay = Relay(
        Config(
            name="traderspost-python-server",
            api=settings.api,
            address=settings.address,
            client_addresses=settings.client_addresses,
            allowed=ALLOWED,
            scopes=SCOPES,
            store=store,
            secret=settings.secret,
            always_on=settings.always_on,
            start=start,
            happened=happened,
            before=before,
        )
    )
    relay.handle("GET /hello", hello)

    return relay
