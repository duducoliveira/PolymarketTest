"""
ExampleAgent — template / reference implementation.

This agent does NOT place real trades. It demonstrates how to:
  - Read parameters from the YAML config
  - Fetch market data from Polymarket
  - Implement your trading logic inside run_cycle()

Copy this file, rename it, adjust the class name, create a matching
YAML in config/agents/, and start implementing your own strategy.
"""
from core.agent_base import AgentBase
from core.market_client import MarketClient
from utils.helpers import round_price


class ExampleAgent(AgentBase):
    """
    A minimal agent that periodically prints the mid-price of a market.

    Config parameters (config/agents/example_agent.yaml):
        token_id        : Token ID to observe (YES token of a market)
        min_price       : Lower bound — ignore market if price is below this
        max_price       : Upper bound — ignore market if price is above this
        interval_seconds: How often to run (inherited from AgentBase)
        dry_run         : If true, never place real orders (inherited)
    """

    def __init__(self, name: str, config: dict, client: MarketClient):
        super().__init__(name, config, client)

        # Agent-specific parameters from YAML
        self.token_id: str = config["token_id"]
        self.min_price: float = config.get("min_price", 0.01)
        self.max_price: float = config.get("max_price", 0.99)

        # Internal state (persists between cycles)
        self._cycle_count = 0

    # ------------------------------------------------------------------
    # Optional lifecycle hooks
    # ------------------------------------------------------------------

    async def on_start(self) -> None:
        self.log_info("ExampleAgent initialised for token %s", self.token_id[:12])
        balance = await self.client.get_balance()
        self.log_info("Current USDC balance: %.2f", balance)

    async def on_stop(self) -> None:
        self.log_info("ExampleAgent shutting down after %d cycles.", self._cycle_count)

    # ------------------------------------------------------------------
    # Trading logic — implement YOUR strategy here
    # ------------------------------------------------------------------

    async def run_cycle(self) -> None:
        """
        Called every `interval_seconds`.

        Steps in this example:
          1. Fetch current mid price
          2. Check if price is within configured bounds
          3. Log the observation (no real trades in this template)
        """
        self._cycle_count += 1

        # 1. Fetch live price
        mid = await self.client.get_midpoint(self.token_id)
        mid = round_price(mid)
        self.log_info("Cycle #%d | mid=%.4f", self._cycle_count, mid)

        # 2. Guard: only act when price is in target range
        if not (self.min_price <= mid <= self.max_price):
            self.log_info(
                "Price %.4f outside range [%.2f, %.2f] — skipping.",
                mid, self.min_price, self.max_price,
            )
            return

        # 3. ----- INSERT YOUR STRATEGY HERE -----
        #
        # Example: place a small BUY order when you think YES is underpriced.
        #
        # order = await self.safe_place_limit_order(
        #     token_id=self.token_id,
        #     side="BUY",
        #     price=mid - 0.01,   # bid slightly below mid
        #     size=10.0,          # 10 USDC
        # )
        # if order:
        #     self.log_info("Order placed: %s", order)
        #
        # safe_place_* respects dry_run automatically.
        # ----------------------------------------

        self.log_info(
            "Cycle #%d complete. (This is a template — add your strategy above.)",
            self._cycle_count,
        )
