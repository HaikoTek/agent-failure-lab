"""Pieces for offline simulations: a fake clock, a token estimate, and a price table.

Nothing here calls a real model. Prices are made up for the simulation and are only
meant to be in a believable range. Do not read them as any provider's real prices.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelTier:
    name: str
    usd_per_m_input: float
    usd_per_m_output: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * self.usd_per_m_input + output_tokens * self.usd_per_m_output
        ) / 1_000_000


LARGE = ModelTier("large", usd_per_m_input=3.00, usd_per_m_output=15.00)
SMALL = ModelTier("small", usd_per_m_input=0.25, usd_per_m_output=1.25)


def estimate_tokens(text: str) -> int:
    """Rough estimate: about 4 characters per token."""
    return max(1, math.ceil(len(text) / 4))


class FakeClock:
    """A clock that only moves when the simulation says so. Use it as `clock=`."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds
