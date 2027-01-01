"""The key figures that Spreadwise extracts."""

from enum import StrEnum


class Figure(StrEnum):
    """A key figure. Each value is the name of its IFRS concept, without the prefix."""

    REVENUE = "Revenue"
    PROFIT = "ProfitLoss"
    TOTAL_ASSETS = "Assets"
