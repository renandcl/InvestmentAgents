# Validate host context before importing libraries that may initialize services.
# ruff: noqa: E402
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.providers.cache import provider_context

provider_context("finnhub-news-data-server")

from mcp.server.fastmcp import FastMCP

from models import FinnhubNewsParameters
from runtime.providers.dataset import FrozenCopy
from services import serve

mcp = FastMCP("finnhub-news-data")
copy = FrozenCopy.for_provider("finnhub-news-data-server")


@mcp.tool()
def get_finnhub_news(ticker: str, start_date: str, end_date: str) -> str:
    """
    Retrieve news about a given stock from Finnhub within a date range, newest first

    Args:
        ticker: ticker symbol for the company
        start_date: start date in yyyy-mm-dd format, an inclusive New York date
        end_date: end date in yyyy-mm-dd format, an inclusive New York date

    Returns:
        str: up to 50 articles published from start_date to end_date. Only the 7 days
        before the analysis date are available; dates outside them are limited, and
        the output says so.
    """
    try:
        params = FinnhubNewsParameters(
            ticker=ticker, start_date=start_date, end_date=end_date
        )
        return serve(copy, params.ticker, params.start_date, params.end_date)
    except Exception as e:
        return f"Error: {str(e)}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
