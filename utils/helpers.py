"""
General utility functions used across the bot.
"""
import asyncio
import functools
import time
from decimal import Decimal, ROUND_DOWN
from typing import Any, Callable, TypeVar

F = TypeVar("F", bound=Callable[..., Any])


def round_price(price: float, tick_size: float = 0.01) -> float:
    """Round price to the nearest valid tick on Polymarket (default 0.01)."""
    d = Decimal(str(price))
    tick = Decimal(str(tick_size))
    return float((d / tick).quantize(Decimal("1"), rounding=ROUND_DOWN) * tick)


def clamp(value: float, low: float, high: float) -> float:
    """Clamp a value between low and high."""
    return max(low, min(high, value))


def retry_async(
    max_attempts: int = 3,
    delay: float = 1.0,
    backoff: float = 2.0,
    exceptions: tuple = (Exception,),
):
    """
    Decorator for async functions: retries on failure with exponential backoff.

    Args:
        max_attempts: Maximum number of attempts
        delay: Initial delay in seconds between retries
        backoff: Multiplier applied to delay on each retry
        exceptions: Exception types that trigger a retry
    """
    def decorator(func: F) -> F:
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            current_delay = delay
            for attempt in range(1, max_attempts + 1):
                try:
                    return await func(*args, **kwargs)
                except exceptions as exc:
                    if attempt == max_attempts:
                        raise
                    await asyncio.sleep(current_delay)
                    current_delay *= backoff
        return wrapper  # type: ignore
    return decorator


def now_ts() -> int:
    """Return current Unix timestamp in seconds."""
    return int(time.time())
