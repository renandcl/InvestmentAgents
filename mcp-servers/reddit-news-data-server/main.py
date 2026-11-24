# Validate host context before importing libraries that may initialize services.
# ruff: noqa: E402
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.providers.cache import provider_context

provider_context("reddit-news-data-server")

from mcp.server.fastmcp import FastMCP

from models import RedditNewsParameters
from runtime.providers.dataset import FrozenCopy
from services import serve

mcp = FastMCP("reddit-news-data")
copy = FrozenCopy.for_provider("reddit-news-data-server")


@mcp.tool()
def get_reddit_sentiment(
    ticker: str, start_date: str, end_date: str, max_posts: int = 30
) -> str:
    """Get a sample of Reddit opinions, separately from factual news.

    Dates are inclusive New York dates; only the 7 days before the analysis date are
    available, and limited dates are noted. The sample covers selected investing
    subreddits, newest first, bounded to 1..100 posts, with no engagement data.
    """
    params = RedditNewsParameters(
        ticker=ticker, start_date=start_date, end_date=end_date
    )
    return serve(copy, params.ticker, params.start_date, params.end_date, max_posts)


if __name__ == "__main__":
    mcp.run(transport="stdio")
