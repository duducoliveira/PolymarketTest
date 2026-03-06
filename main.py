"""
Entry point for the Polymarket trading bot.

Usage:
    python main.py
    python main.py --config path/to/config   # custom config directory
"""
import argparse
import asyncio
import sys
from dotenv import load_dotenv

load_dotenv()  # loads .env into environment variables


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Polymarket Trading Bot")
    parser.add_argument(
        "--config",
        default="config",
        help="Path to the config directory (default: ./config)",
    )
    return parser.parse_args()


async def main() -> None:
    # Local import so the project root is on sys.path before importing modules
    from core.bot import Bot

    args = parse_args()
    bot = Bot(config_dir=args.config)
    await bot.run()


if __name__ == "__main__":
    # Ensure the project root is on sys.path when running directly
    import os
    sys.path.insert(0, os.path.dirname(__file__))

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
