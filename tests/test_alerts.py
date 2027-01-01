import asyncio
from typing import Any

from traderspost import AsyncClient
from traderspost.stream_messages import OrderUpdate, Snapshot
from traderspost_relay import Person

from app.alerts import Alerts


def test_a_fill_is_told_once_also_when_it_was_missed() -> None:
    asyncio.run(_hear_it_all())


async def _hear_it_all() -> None:
    told = []

    async def notify(who: Person, text: str) -> None:
        told.append(text)

    alerts = Alerts(notify)
    who = Person("one", "Test", AsyncClient("none"), lambda subscription: None)
    context = {"connection_account_id": "a", "mode": "paper"}

    def order(id_: str, filled: str) -> dict[str, Any]:
        return {"id": id_, "symbol": "AAPL", "side": "buy", "filled_quantity": filled, "average_fill_price": "200"}

    async def snapshot(*orders: dict[str, Any]) -> None:
        about = {"seq": 1, "as_of": "2026-01-01T00:00:00Z", "reason": "subscribed", "part": 1, "parts": 1}
        message = {"context": context, "channel": "orders", "data": {"orders": orders}, **about}
        await alerts.happened(who, Snapshot.model_validate(message))

    async def changed(order: dict[str, Any], fill: dict[str, str] | None = None) -> None:
        message = {"context": context, "event": "filled", "seq": 2, "data": {"order": order, "fill": fill}}
        await alerts.happened(who, OrderUpdate.model_validate(message))

    await snapshot(order("before", "5"), order("works", "0"))
    await changed(order("works", "0"))
    await changed(order("works", "3"), {"quantity": "3", "price": "199"})
    await changed(order("works", "3"))  # the same once more
    await snapshot(order("before", "5"), order("works", "10"))
    await snapshot(order("before", "5"), order("works", "10"))

    assert told == ["Filled: buy 3 AAPL at 199.", "Filled: buy 10 AAPL at 200."]
