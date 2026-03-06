"""
Thin async wrapper around py-clob-client for Polymarket's CLOB API.

All blocking SDK calls are run in a thread pool so they don't block the
event loop.  This keeps the rest of the bot fully async.
"""
import asyncio
from typing import Any

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import (
    ApiCreds,
    BookParams,
    MarketOrderArgs,
    OrderArgs,
    OrderType,
)
from py_clob_client.constants import POLYGON

from utils.helpers import retry_async
from utils.logger import setup_logger

logger = setup_logger("market_client")


class MarketClient:
    """
    Async wrapper around ClobClient.

    Usage:
        client = MarketClient(private_key="0x...", api_key="...", ...)
        await client.connect()
        markets = await client.get_markets()
    """

    def __init__(
        self,
        private_key: str,
        api_key: str,
        api_secret: str,
        api_passphrase: str,
        host: str = "https://clob.polymarket.com",
        chain_id: int = POLYGON,
    ):
        self._private_key = private_key
        self._host = host
        self._chain_id = chain_id
        self._creds = ApiCreds(
            api_key=api_key,
            api_secret=api_secret,
            api_passphrase=api_passphrase,
        )
        self._client: ClobClient | None = None
        self._loop = asyncio.get_event_loop()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Initialise the underlying sync client (non-blocking)."""
        self._client = await self._run(self._build_client)
        logger.info("MarketClient connected to %s", self._host)

    def _build_client(self) -> ClobClient:
        client = ClobClient(
            host=self._host,
            chain_id=self._chain_id,
            key=self._private_key,
            creds=self._creds,
        )
        return client

    @property
    def client(self) -> ClobClient:
        if self._client is None:
            raise RuntimeError("Call await client.connect() first.")
        return self._client

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _run(self, func, *args, **kwargs) -> Any:
        """Run a blocking function in the default thread pool."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, lambda: func(*args, **kwargs))

    # ------------------------------------------------------------------
    # Market data
    # ------------------------------------------------------------------

    @retry_async(max_attempts=3, delay=1.0)
    async def get_markets(self, next_cursor: str = "") -> dict:
        """Fetch a page of active markets."""
        return await self._run(self.client.get_markets, next_cursor)

    @retry_async(max_attempts=3, delay=1.0)
    async def get_market(self, condition_id: str) -> dict:
        """Fetch a single market by condition ID."""
        return await self._run(self.client.get_market, condition_id)

    @retry_async(max_attempts=3, delay=1.0)
    async def get_orderbook(self, token_id: str) -> dict:
        """Fetch the live order book for a token."""
        params = BookParams(token_id=token_id)
        return await self._run(self.client.get_order_book, params)

    @retry_async(max_attempts=3, delay=1.0)
    async def get_last_trade_price(self, token_id: str) -> float:
        """Return the last traded price for a token (0–1 scale)."""
        resp = await self._run(self.client.get_last_trade_price, token_id)
        return float(resp.get("price", 0))

    @retry_async(max_attempts=3, delay=1.0)
    async def get_midpoint(self, token_id: str) -> float:
        """Return the current midpoint price for a token."""
        resp = await self._run(self.client.get_midpoint, token_id)
        return float(resp.get("mid", 0))

    # ------------------------------------------------------------------
    # Account / positions
    # ------------------------------------------------------------------

    @retry_async(max_attempts=3, delay=1.0)
    async def get_balance(self) -> float:
        """Return USDC balance available for trading."""
        resp = await self._run(self.client.get_balance_allowance)
        return float(resp.get("balance", 0))

    @retry_async(max_attempts=3, delay=1.0)
    async def get_open_orders(self) -> list[dict]:
        """Return all open orders for the account."""
        return await self._run(self.client.get_orders)

    @retry_async(max_attempts=3, delay=1.0)
    async def get_positions(self) -> list[dict]:
        """Return current token positions."""
        return await self._run(self.client.get_positions)

    # ------------------------------------------------------------------
    # Order management
    # ------------------------------------------------------------------

    @retry_async(max_attempts=3, delay=2.0)
    async def place_limit_order(
        self,
        token_id: str,
        side: str,          # "BUY" or "SELL"
        price: float,       # 0.01 – 0.99
        size: float,        # USDC amount
    ) -> dict:
        """
        Place a GTC limit order.

        Returns the order response from the API.
        """
        args = OrderArgs(
            token_id=token_id,
            price=price,
            size=size,
            side=side,
        )
        signed = await self._run(self.client.create_order, args)
        resp = await self._run(self.client.post_order, signed, OrderType.GTC)
        logger.info("Limit order placed | %s %s @ %.4f size=%.2f", side, token_id[:8], price, size)
        return resp

    @retry_async(max_attempts=3, delay=2.0)
    async def place_market_order(
        self,
        token_id: str,
        side: str,          # "BUY" or "SELL"
        amount: float,      # USDC amount to spend / shares to sell
    ) -> dict:
        """Place a FOK market order."""
        args = MarketOrderArgs(
            token_id=token_id,
            amount=amount,
            side=side,
        )
        signed = await self._run(self.client.create_market_order, args)
        resp = await self._run(self.client.post_order, signed, OrderType.FOK)
        logger.info("Market order placed | %s %s amount=%.2f", side, token_id[:8], amount)
        return resp

    @retry_async(max_attempts=3, delay=1.0)
    async def cancel_order(self, order_id: str) -> dict:
        """Cancel a single open order by ID."""
        resp = await self._run(self.client.cancel, order_id)
        logger.info("Order cancelled | %s", order_id)
        return resp

    @retry_async(max_attempts=3, delay=1.0)
    async def cancel_all_orders(self) -> dict:
        """Cancel all open orders for the account."""
        resp = await self._run(self.client.cancel_all)
        logger.info("All orders cancelled")
        return resp
