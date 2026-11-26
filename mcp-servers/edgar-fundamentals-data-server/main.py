# Validate host context before importing libraries that may initialize services.
# ruff: noqa: E402
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.providers.cache import provider_context

provider_context("edgar-fundamentals-data-server")

from mcp.server.fastmcp import FastMCP

from models import (
    CompanyFilingsParameters,
    EdgarFinancialsParameters,
    InsiderTransactionsParameters,
)
from runtime.providers.dataset import FrozenCopy
from services import serve, serve_events, serve_transactions

mcp = FastMCP("edgar-financial-data")
copy = FrozenCopy.for_provider("edgar-fundamentals-data-server")


def statement(tool: str, source: str, ticker: str, freq: str, curr_date: str) -> str:
    try:
        params = EdgarFinancialsParameters(
            ticker=ticker, freq=freq, curr_date=curr_date
        )
        return serve(copy, tool, source, params.ticker, params.freq, params.curr_date)
    except Exception as e:
        return f"Error: {str(e)}"


@mcp.tool()
async def get_edgar_balance_sheet(ticker: str, freq: str, curr_date: str) -> str:
    """
    Retrieve the latest balance sheet a company filed with the SEC by curr_date

    Args:
        ticker: ticker symbol
        freq: reporting frequency (annual/quarterly)
        curr_date: latest filing date to include (yyyy-mm-dd)

    Returns:
        str: a report of the company's most recent balance sheet
    """
    return statement(
        "get_edgar_balance_sheet", "edgar_balance", ticker, freq, curr_date
    )


@mcp.tool()
async def get_edgar_cashflow(ticker: str, freq: str, curr_date: str) -> str:
    """
    Retrieve the latest cash flow statement a company filed with the SEC by curr_date

    Args:
        ticker: ticker symbol
        freq: reporting frequency (annual/quarterly)
        curr_date: latest filing date to include (yyyy-mm-dd)

    Returns:
        str: a report of the company's most recent cash flow statement
    """
    return statement("get_edgar_cashflow", "edgar_cashflow", ticker, freq, curr_date)


@mcp.tool()
async def get_edgar_income_statement(ticker: str, freq: str, curr_date: str) -> str:
    """
    Retrieve the latest income statement a company filed with the SEC by curr_date

    Args:
        ticker: ticker symbol
        freq: reporting frequency (annual/quarterly)
        curr_date: latest filing date to include (yyyy-mm-dd)

    Returns:
        str: a report of the company's most recent income statement
    """
    return statement(
        "get_edgar_income_statement", "edgar_income", ticker, freq, curr_date
    )


@mcp.tool()
async def get_insider_transactions(ticker: str, curr_date: str) -> str:
    """
    Retrieve insider transactions from the Form 4 filings a company's insiders filed
    with the SEC in the 30 days through curr_date

    Args:
        ticker: ticker symbol
        curr_date: last acceptance date to include (yyyy-mm-dd)

    Returns:
        str: each filing's transaction lines with their codes explained and footnotes
    """
    try:
        params = InsiderTransactionsParameters(ticker=ticker, curr_date=curr_date)
        return serve_transactions(copy, params.ticker, params.curr_date)
    except Exception as e:
        return f"Error: {str(e)}"


@mcp.tool()
async def get_company_filings(ticker: str, end_date: str) -> str:
    """
    Retrieve the company's own 8-K filings, such as earnings releases and leadership
    changes, accepted by the SEC in the 30 days through end_date

    Args:
        ticker: ticker symbol
        end_date: last acceptance date to include (yyyy-mm-dd)

    Returns:
        str: at most three filings, newest first, with their items and text
    """
    try:
        params = CompanyFilingsParameters(ticker=ticker, end_date=end_date)
        return serve_events(copy, params.ticker, params.end_date)
    except Exception as e:
        return f"Error: {str(e)}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
