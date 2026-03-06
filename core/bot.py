"""
Bot orchestrator.

Responsibilities:
  - Load global config and per-agent configs from YAML files
  - Instantiate and register agents dynamically
  - Start / stop all agents concurrently
  - Handle OS signals for graceful shutdown
"""
import asyncio
import importlib
import os
import signal
from pathlib import Path
from typing import Type

import yaml

from core.agent_base import AgentBase
from core.market_client import MarketClient
from utils.logger import setup_logger

logger = setup_logger("bot")


class Bot:
    """
    Central orchestrator that owns the MarketClient and manages agents.

    Config lookup order:
      1. config/bot.yaml          → global settings (credentials, etc.)
      2. config/agents/<name>.yaml → per-agent parameters
    """

    def __init__(self, config_dir: str = "config"):
        self._config_dir = Path(config_dir)
        self._global_config: dict = {}
        self._agents: list[AgentBase] = []
        self._client: MarketClient | None = None
        self._shutdown_event = asyncio.Event()

    # ------------------------------------------------------------------
    # Configuration loading
    # ------------------------------------------------------------------

    def _load_yaml(self, path: Path) -> dict:
        with open(path, "r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}

    def _load_global_config(self) -> dict:
        path = self._config_dir / "bot.yaml"
        if not path.exists():
            raise FileNotFoundError(f"Global config not found: {path}")
        cfg = self._load_yaml(path)
        # Allow env vars to override credentials
        cfg.setdefault("polymarket", {})
        pm = cfg["polymarket"]
        pm["private_key"] = os.getenv("POLYMARKET_PRIVATE_KEY", pm.get("private_key", ""))
        pm["api_key"] = os.getenv("POLYMARKET_API_KEY", pm.get("api_key", ""))
        pm["api_secret"] = os.getenv("POLYMARKET_API_SECRET", pm.get("api_secret", ""))
        pm["api_passphrase"] = os.getenv("POLYMARKET_API_PASSPHRASE", pm.get("api_passphrase", ""))
        return cfg

    def _load_agent_configs(self) -> list[tuple[str, dict]]:
        """Return a list of (agent_name, config_dict) for every enabled YAML in config/agents/."""
        agents_dir = self._config_dir / "agents"
        if not agents_dir.exists():
            logger.warning("No agents config directory found at %s", agents_dir)
            return []

        results = []
        for yaml_file in sorted(agents_dir.glob("*.yaml")):
            name = yaml_file.stem
            cfg = self._load_yaml(yaml_file)
            if not cfg.get("enabled", True):
                logger.info("Agent '%s' is disabled — skipping.", name)
                continue
            results.append((name, cfg))
            logger.info("Loaded agent config: %s", name)
        return results

    # ------------------------------------------------------------------
    # Agent registration
    # ------------------------------------------------------------------

    def _resolve_agent_class(self, name: str, config: dict) -> Type[AgentBase]:
        """
        Dynamically import the agent class.

        The YAML must contain:
            module: agents.my_agent       # Python module path
            class:  MyAgent               # Class name inside that module

        If omitted, defaults to agents.<name> / <CamelCase(name)>.
        """
        module_path = config.get("module", f"agents.{name}")
        class_name = config.get("class", "".join(w.title() for w in name.split("_")))
        try:
            mod = importlib.import_module(module_path)
            cls = getattr(mod, class_name)
        except (ImportError, AttributeError) as exc:
            raise ImportError(
                f"Cannot load agent '{name}' from {module_path}.{class_name}: {exc}"
            ) from exc
        if not issubclass(cls, AgentBase):
            raise TypeError(f"{class_name} must subclass AgentBase")
        return cls

    def register_agent(self, agent: AgentBase) -> None:
        """Manually register a pre-instantiated agent (useful for testing)."""
        self._agents.append(agent)
        logger.info("Agent '%s' registered.", agent.name)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def setup(self) -> None:
        """Load configs, connect to Polymarket, instantiate all agents."""
        logger.info("=== Polymarket Bot starting ===")
        self._global_config = self._load_global_config()

        pm = self._global_config["polymarket"]
        self._client = MarketClient(
            private_key=pm["private_key"],
            api_key=pm["api_key"],
            api_secret=pm["api_secret"],
            api_passphrase=pm["api_passphrase"],
            host=pm.get("host", "https://clob.polymarket.com"),
        )
        await self._client.connect()

        for name, cfg in self._load_agent_configs():
            try:
                cls = self._resolve_agent_class(name, cfg)
                agent = cls(name=name, config=cfg, client=self._client)
                self.register_agent(agent)
            except Exception as exc:
                logger.error("Failed to load agent '%s': %s", name, exc)

        if not self._agents:
            logger.warning("No agents loaded. The bot will idle.")

    async def run(self) -> None:
        """Start all agents and run until a shutdown signal is received."""
        await self.setup()
        self._install_signal_handlers()

        tasks = [agent.start() for agent in self._agents]
        logger.info("%d agent(s) running. Press Ctrl+C to stop.", len(tasks))

        await self._shutdown_event.wait()
        await self._shutdown(tasks)

    async def _shutdown(self, tasks: list[asyncio.Task]) -> None:
        logger.info("Shutting down gracefully…")
        for agent in self._agents:
            await agent.stop()
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("All agents stopped. Goodbye.")

    def _install_signal_handlers(self) -> None:
        """Register SIGINT / SIGTERM to trigger graceful shutdown."""
        loop = asyncio.get_running_loop()

        def _handle_signal():
            logger.info("Shutdown signal received.")
            self._shutdown_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _handle_signal)
            except NotImplementedError:
                # Windows doesn't support add_signal_handler for all signals
                pass
