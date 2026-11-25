# Validate host context before importing libraries that may initialize services.
# ruff: noqa: E402
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.providers.cache import provider_context

provider_context("yfin-market-data-server")

from mcp.server.fastmcp import FastMCP

from models import YFinDataParameters
from runtime.providers.dataset import FrozenCopy
from services import serve

mcp = FastMCP("yfin-market-data-server", "Frozen weekly market data")
copy = FrozenCopy.for_provider("yfin-market-data-server")


@mcp.tool()
def get_yfin_market_data(symbol: str, start_date: str, end_date: str) -> str:
    """Return weekly adjusted OHLCV bars for a symbol, at most two years back.

    Args:
        symbol: Ticker symbol, e.g. AAPL
        start_date: Start date yyyy-mm-dd
        end_date: End date yyyy-mm-dd

    Returns a markdown table with prices rounded to 2 decimals, one row per week
    labeled by its last trading day. Dates outside the data available for this
    analysis are limited, and the output says so.
    """
    try:
        params = YFinDataParameters(
            symbol=symbol, start_date=start_date, end_date=end_date
        )
        return serve(copy, params.symbol, params.start_date, params.end_date)
    except Exception as e:
        return f"Error: {str(e)}"


if __name__ == "__main__":
    mcp.run()
