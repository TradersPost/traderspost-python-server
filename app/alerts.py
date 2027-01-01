"""An example of your own code: it tells of every fill. With ALWAYS_ON it does so when no app is open too."""

from collections.abc import Awaitable, Callable

from traderspost.stream_messages import Message, OrderUpdate, Snapshot, StreamContext, StreamOrder
from traderspost_relay import Person


async def notify(who: Person, text: str) -> None:
    """Where an alert goes. Here it is only printed. A mail, a text message or a chat goes in its place."""
    print(text, flush=True)


class Alerts:
    def __init__(self, notify: Callable[[Person, str], Awaitable[None]] = notify) -> None:
        self._notify = notify
        # How much of each order was filled when it was last heard of.
        self._filled: dict[tuple[str, ...], str] = {}
        # The accounts whose orders were heard of before.
        self._known: set[tuple[str, ...]] = set()

    async def happened(self, who: Person, message: Message) -> None:
        if isinstance(message, OrderUpdate):
            order, fill = message.data.order, message.data.fill
            if self._is_news(who, message.context, order):
                text = _describe(order, fill.quantity, fill.price) if fill else _describe(order)
                await self._notify(who, text)
        elif isinstance(message, Snapshot) and message.channel == "orders":
            # The first one says what was there before. A later one comes after an interruption, and tells what was missed.
            account = _account(who, message.context)
            missed = account in self._known
            if message.part == message.parts:
                self._known.add(account)
            for order in message.data.orders or []:
                if self._is_news(who, message.context, order) and missed:
                    await self._notify(who, _describe(order))

    def _is_news(self, who: Person, context: StreamContext, order: StreamOrder) -> bool:
        """Whether more of the order is filled than was known."""
        if order.id is None:
            return False
        key = (*_account(who, context), order.id)
        before, self._filled[key] = self._filled.get(key, ""), order.filled_quantity

        return order.filled_quantity != before and order.filled_quantity.strip("0.") != ""


def _account(who: Person, context: StreamContext) -> tuple[str, ...]:
    return who.account_id, str(context.connection_account_id), str(context.mode)


def _describe(order: StreamOrder, quantity: str | None = None, price: str | None = None) -> str:
    """With the quantity and price of one execution, or else of all of them so far."""
    quantity, price = quantity or order.filled_quantity, price or order.average_fill_price
    side = order.side.value if order.side else ""

    return f"Filled: {side} {quantity} {order.symbol}" + (f" at {price}." if price else ".")
