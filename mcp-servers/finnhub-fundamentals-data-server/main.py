# Validate host context before importing libraries that may initialize services.
# ruff: noqa: E402
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.providers.cache import provider_context

provider_context("finnhub-fundamentals-data-server")

from mcp.server.fastmcp import FastMCP

from models import InsiderSentimentParameters, InsiderTransactionsParameters
from runtime.providers.dataset import FrozenCopy
from services import serve_sentiment, serve_transactions

mcp = FastMCP("finnhub-fundamental-data")
copy = FrozenCopy.for_provider("finnhub-fundamentals-data-server")


@mcp.tool()
async def get_insider_sentiment(ticker: str, curr_date: str) -> str:
    """
    Retrieve a company's latest monthly insider sentiment (from public SEC information)

    Args:
        ticker: ticker symbol for the company
        curr_date: latest date to include (yyyy-mm-dd), an inclusive New York date

    Returns:
        str: the latest admitted month with data, at most three months before curr_date
    """
    try:
        params = InsiderSentimentParameters(ticker=ticker, curr_date=curr_date)
        return serve_sentiment(copy, params.ticker, params.curr_date)
    except Exception as e:
        return f"Error: {str(e)}"


@mcp.tool()
async def get_insider_transactions(ticker: str, curr_date: str) -> str:
    """
    Retrieve insider transactions of a company (from public SEC information) filed in the past 30 days

    Args:
        ticker: ticker symbol
        curr_date: last filing date to include (yyyy-mm-dd), an inclusive New York date

    Returns:
        str: insider transactions whose filing date falls in the 30 days through curr_date
    """
    try:
        params = InsiderTransactionsParameters(ticker=ticker, curr_date=curr_date)
        return serve_transactions(copy, params.ticker, params.curr_date)
    except Exception as e:
        return f"Error: {str(e)}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
