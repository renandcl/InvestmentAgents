# Validate host context before importing libraries that may initialize services.
# ruff: noqa: E402
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.providers.cache import provider_context

provider_context("stockstats-market-data-server")

from mcp.server.fastmcp import FastMCP

from models import StockstatsIndicatorParameters
from runtime.providers.dataset import FrozenCopy
from services import serve

mcp = FastMCP("stockstats-market-data")
copy = FrozenCopy.for_provider("stockstats-market-data-server")


@mcp.tool()
def get_stockstats_indicators_report(
    symbol: str, indicator: str, curr_date: str, look_back_days: int = 30
) -> str:
    """Return daily values of one technical indicator over a lookback window.

    Args:
        symbol: Ticker symbol, e.g. AAPL
        indicator: Stockstats indicator name (e.g. rsi, macd, macdh, macds, boll, boll_ub, boll_lb, atr, vwma, mfi, close_50_sma, close_200_sma, close_10_ema)
        curr_date: Last date of the window YYYY-MM-DD, an inclusive New York date
        look_back_days: Calendar days before curr_date to include (default 30)

    Dates after the data available for this analysis are limited, and the output says so.
    """
    try:
        params = StockstatsIndicatorParameters(
            symbol=symbol,
            indicator=indicator,
            curr_date=curr_date,
            look_back_days=look_back_days,
        )
        return serve(
            copy,
            params.symbol,
            params.indicator,
            params.curr_date,
            params.look_back_days,
        )
    except Exception as e:
        return f"Error: {str(e)}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
