"""Retry one connector call. A recorded failure does not stop the other sources."""

from __future__ import annotations

import random
import time
from collections.abc import Callable


def call_with_retry(action: Callable[[], str], *, attempts: int = 3, pause: Callable[[float], None] | None = None) -> str:
    """Try the call a few times. The wait grows, and a little jitter keeps retries apart."""
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            return action()
        except Exception as exc:
            last = exc
            if attempt + 1 >= attempts:
                break
            delay = 0.2 * (2**attempt) + random.random() * 0.1
            (pause or time.sleep)(delay)
    assert last is not None
    raise last
