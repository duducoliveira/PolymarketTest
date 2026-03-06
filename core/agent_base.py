"""
Abstract base class for all trading agents.

Each agent:
  - Receives a MarketClient (shared connection to Polymarket)
  - Has its own config dict loaded from a YAML file
  - Implements the `run_cycle()` method with its trading logic
  - Is managed (started / stopped) by the Bot orchestrator
"""
import asyncio
from abc import ABC, abstractmethod
from typing import Any

from core.market_client import MarketClient
from utils.logger import setup_logger


class AgentBase(ABC):
    """
    Base class for every trading agent.

    Subclass this, implement `run_cycle()`, and optionally override
    `on_start()` / `on_stop()` for setup/teardown logic.
    """

    def __init__(self, name: str, config: dict[str, Any], client: MarketClient):
        """
        Args:
            name:   Unique agent identifier (matches YAML filename).
            config: Dictionary loaded from config/agents/<name>.yaml.
            client: Shared MarketClient instance.
        """
        self.name = name
        self.config = config
        self.client = client
        self.logger = setup_logger(f"agent.{name}")

        # Agent lifecycle state
        self._running = False
        self._task: asyncio.Task | None = None

        # Read common parameters that every agent supports
        self.interval_seconds: float = config.get("interval_seconds", 60.0)
        self.enabled: bool = config.get("enabled", True)
        self.dry_run: bool = config.get("dry_run", False)

    # ------------------------------------------------------------------
    # Lifecycle hooks (optional overrides)
    # ------------------------------------------------------------------

    async def on_start(self) -> None:
        """Called once before the main loop starts. Override for setup."""
        pass

    async def on_stop(self) -> None:
        """Called once after the main loop stops. Override for cleanup."""
        pass

    # ------------------------------------------------------------------
    # Core interface — MUST be implemented by subclasses
    # ------------------------------------------------------------------

    @abstractmethod
    async def run_cycle(self) -> None:
        """
        Execute one iteration of the agent's trading logic.

        This method is called repeatedly every `interval_seconds`.
        It should be idempotent: safe to call even if no action is needed.

        Raise an exception only for unrecoverable errors; for transient
        issues, log and return normally so the loop continues.
        """
        ...

    # ------------------------------------------------------------------
    # Internal loop (managed by Bot)
    # ------------------------------------------------------------------

    async def _loop(self) -> None:
        """Main async loop: call run_cycle() every interval_seconds."""
        self.logger.info("Agent '%s' started (interval=%.1fs, dry_run=%s)",
                         self.name, self.interval_seconds, self.dry_run)
        await self.on_start()
        self._running = True

        while self._running:
            try:
                await self.run_cycle()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.logger.exception("Unhandled error in run_cycle: %s", exc)
                # Brief pause before retrying to avoid a tight error loop
                await asyncio.sleep(min(self.interval_seconds, 10.0))
                continue

            try:
                await asyncio.sleep(self.interval_seconds)
            except asyncio.CancelledError:
                break

        await self.on_stop()
        self.logger.info("Agent '%s' stopped.", self.name)

    def start(self) -> asyncio.Task:
        """Schedule the agent loop as an asyncio Task and return it."""
        self._task = asyncio.create_task(self._loop(), name=f"agent-{self.name}")
        return self._task

    async def stop(self) -> None:
        """Gracefully stop the agent."""
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    # ------------------------------------------------------------------
    # Convenience helpers available to all agents
    # ------------------------------------------------------------------

    def log_info(self, msg: str, *args) -> None:
        self.logger.info(msg, *args)

    def log_warning(self, msg: str, *args) -> None:
        self.logger.warning(msg, *args)

    def log_error(self, msg: str, *args) -> None:
        self.logger.error(msg, *args)

    async def safe_place_limit_order(
        self, token_id: str, side: str, price: float, size: float
    ) -> dict | None:
        """
        Place a limit order unless dry_run is enabled.

        In dry_run mode, logs the intended action and returns None.
        """
        if self.dry_run:
            self.logger.info(
                "[DRY RUN] Would place %s limit order: token=%s price=%.4f size=%.2f",
                side, token_id[:12], price, size,
            )
            return None
        return await self.client.place_limit_order(token_id, side, price, size)

    async def safe_place_market_order(
        self, token_id: str, side: str, amount: float
    ) -> dict | None:
        """Place a market order unless dry_run is enabled."""
        if self.dry_run:
            self.logger.info(
                "[DRY RUN] Would place %s market order: token=%s amount=%.2f",
                side, token_id[:12], amount,
            )
            return None
        return await self.client.place_market_order(token_id, side, amount)
