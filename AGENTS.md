# Rules for working on this server

For AI coding agents and for people. It is the server of a trading app on [TradersPost](https://docs.traderspost.io), made with the
[TradersPost Python SDK](https://github.com/TradersPost/traderspost-python-sdk#readme). Read the README of the SDK before you call something new: never guess a name.

## Commands

| Command | What it does |
| ------- | ------------ |
| `uv run python -m app --demo` | Runs the server on the invented accounts that `npm run demo` of the client starts. **Use this while you work** |
| `uv run python -m app` | Runs it with the real TradersPost |
| `uv run pytest` | The tests. They need no account and no network. With `TEST_DATABASE_URL` they test PostgreSQL too |
| `uv run ruff check && uv run mypy && uv run pytest` | Everything that has to pass before a change is done |
| `uv run ruff format` | Formats the code |
| `uv add <package>` | Adds a package |

Start the server again after each change: it keeps running with the code it was started with.

## Where things are

| File | What is in it |
| ---- | ------------- |
| `app/main.py` | **Your own code starts here.** `ALLOWED` and `SCOPES` too |
| `app/alerts.py` | An example of your own code: it tells of every fill |
| `app/settings.py` | What the environment says |
| `app/postgres.py` | Keeps the sign-ins in PostgreSQL. `store.py` in the package says what another store must do |
| `app/__main__.py` | Starts the server |

`traderspost.json` has the commands for tools.

The sign-in, the calls, the live data and the encryption are in the package `traderspost-relay`. Its README, and `config.py` and `store.py` in
`.venv/lib/python*/site-packages/traderspost_relay/`, show what it offers. Never copy it into this app, and never change it in `.venv`: for its fixes, put
its newer tag into `pyproject.toml` and run `uv sync`.

## Never break these

1. **A token of TradersPost never leaves this server.** Not in an answer, an address, a log or an error. The client has a token of this server and nothing else.
2. **Never send an order again by yourself,** and never let an HTTP library do it. When an order got no answer, the broker may have it: look at the orders first.
3. **Allow only the calls the app needs.** Add one line to `ALLOWED` for each, as narrow as it can be, and a test that its neighbors are still refused.
4. **One renewal of a token at a time,** in all processes together. TradersPost ends a sign-in when it gets a refresh token that it already renewed.
5. **A sign-in only goes back to `CLIENT_ADDRESSES`.** Never to an address that merely looks like one of them.
6. **No cookies.** The token comes in the `Authorization` header. With a cookie any page could make calls for the person.
7. **Trade in paper accounts unless the person says otherwise.** Real money needs `write:trading:live` in `SCOPES` and a clear yes from them.
8. **Everybody trades only in accounts of their own.** Never use one person's sign-in for another, and never copy trades between people. TradersPost does not allow it.
9. **Never use a real account to try something.**
10. **`happened` can hear a thing twice, and miss one.** After an interruption there is a snapshot of what is true now. Compare it with what you knew, as
    `app/alerts.py` does, before you act. Code that sends orders must look at the open orders and the position first.
11. **After a restart your own code knows nothing.** Only sign-ins are kept. What else must last goes in a database.
12. **Without `ALWAYS_ON` your own code begins when the app opens live data, and stops when it is closed.** Say so to the person who asks for an alert or a strategy, and that it needs a host that
    never sleeps.
13. **Nothing may block.** The server is one program for everybody. Never use `time.sleep()`, `requests`, psycopg2, the `Client` of the SDK instead of its `AsyncClient`, or a file or
    program that is slow: they stop it for all people while they wait. Use `asyncio.sleep()`, httpx, asyncpg and the like, or `asyncio.to_thread()`.
14. **More than one process can run.** What is in memory is in one of them only. Your own code runs for a person in one at a time.

A change of what the server does comes with a test.

## About this server

Nothing yet. Say here what it does, for whom, and what was decided, so that the next agent knows it too.
