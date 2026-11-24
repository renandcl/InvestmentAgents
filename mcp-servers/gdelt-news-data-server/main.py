# Validate host context before importing libraries that may initialize services.
# ruff: noqa: E402
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.providers.cache import provider_context

provider_context("gdelt-news-data-server")

from mcp.server.fastmcp import FastMCP

from models import GdeltNewsParameters
from runtime.providers.dataset import FrozenCopy
from services import serve

mcp = FastMCP("gdelt-news-data")
copy = FrozenCopy.for_provider("gdelt-news-data-server")


@mcp.tool()
def get_gdelt_news(query: str, start_date: str, end_date: str) -> str:
    """
    Search worldwide English news articles from GDELT within a date range.

    Articles are ranked by how many query words their headline shares, then newest
    first, at most 50. Only the 7 days before the analysis date are available; dates
    outside them are limited, and the output says so.

    Args:
        query: Query string to search for (company name or topic)
        start_date: start date in yyyy-mm-dd format, inclusive New York date
        end_date: end date in yyyy-mm-dd format, inclusive New York date

    Returns:
        str: Markdown of news articles (title, source domain, date, URL).
    """
    try:
        params = GdeltNewsParameters(
            query=query, start_date=start_date, end_date=end_date
        )
        return serve(copy, params.query, params.start_date, params.end_date)
    except Exception as e:
        return f"Error: {str(e)}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
