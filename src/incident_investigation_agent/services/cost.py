"""Token counts for one run, and a dollar cost when a price is configured.

The provider reports tokens. This module does not read the note. A price of
zero means the cost was not configured, so the cost stays empty.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal

_MAX_TOKENS = 100_000_000
_MILLION = Decimal(1_000_000)
_usage: ContextVar["RunUsage | None"] = ContextVar("run_usage", default=None)


@dataclass(frozen=True)
class RunUsage:
    input_tokens: int
    output_tokens: int


def usage_from_metrics(metrics: object) -> RunUsage | None:
    """Input and output tokens, or nothing when the provider did not report them."""
    usage = getattr(metrics, "accumulated_usage", None)
    if not isinstance(usage, dict):
        return None
    try:
        incoming = int(usage.get("inputTokens") or 0)
        outgoing = int(usage.get("outputTokens") or 0)
    except (TypeError, ValueError):
        return None
    if incoming < 0 or outgoing < 0 or incoming > _MAX_TOKENS or outgoing > _MAX_TOKENS:
        return None
    if incoming == 0 and outgoing == 0:
        return None
    return RunUsage(incoming, outgoing)


def cost_usd(
    usage: RunUsage | None,
    input_per_million: Decimal,
    output_per_million: Decimal,
) -> Decimal | None:
    """USD for these tokens. Empty when either the tokens or both prices are missing."""
    if usage is None:
        return None
    if input_per_million < 0 or output_per_million < 0:
        return None
    if input_per_million == 0 and output_per_million == 0:
        return None
    amount = (
        Decimal(usage.input_tokens) * input_per_million
        + Decimal(usage.output_tokens) * output_per_million
    ) / _MILLION
    return amount.quantize(Decimal("0.000001"))


def cost_text(value: Decimal | None) -> str | None:
    """Six decimal places, or nothing when this run has no price."""
    if value is None:
        return None
    return f"{Decimal(value):.6f}"


def remember_usage(usage: RunUsage | None) -> None:
    _usage.set(usage)


def take_usage() -> RunUsage | None:
    """The usage recorded for this run, then clear it so the next run starts empty."""
    usage = _usage.get()
    _usage.set(None)
    return usage


def clear_usage() -> None:
    _usage.set(None)
