from __future__ import annotations

import datetime
import json
import os
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

import praw

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import NEW_YORK, Record, clamp, parse_instant
from runtime.providers.universe import STUDY_COMPANIES

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

# Reddit's API rules require <platform>:<app ID>:<version> (by /u/<username>).
REDDIT_USERNAME = os.getenv("REDDIT_USERNAME", "unknown")
REDDIT_USER_AGENT = (
    f"python:investmentagents.reddit-news:0.1.0 (by /u/{REDDIT_USERNAME})"
)
SENTIMENT_SUBREDDITS = (
    "stocks",
    "investing",
    "finance",
    "ValueInvesting",
    "Daytrading",
    "options",
)
SENTIMENT_SEARCH_LIMIT = 250
SENTIMENT_CAPPED_POSTS = 200
ACTIVE_SUBREDDITS = ("stocks", "investing", "ValueInvesting", "Daytrading", "options")
REACHED_SUBREDDITS = 3
SOURCE = "reddit_posts"
LOOKBACK_DAYS = 7
POST_FIELDS = ("id", "title", "selftext", "created_utc", "subreddit", "reddit_url")


def _queries(ticker: str) -> dict[str, str]:
    return {"symbol": ticker, "cashtag": f"${ticker}", "name": STUDY_COMPANIES[ticker]}


def fetch(request: dict[str, Any], output: Path) -> None:
    """Store newest-first searches without engagement counts, which postdate D."""
    reddit = praw.Reddit(
        client_id=os.environ["REDDIT_CLIENT_ID"],
        client_secret=os.environ["REDDIT_CLIENT_SECRET"],
        user_agent=REDDIT_USER_AGENT,
    )
    reddit.read_only = True
    for name in SENTIMENT_SUBREDDITS:
        for variant, query in _queries(request["ticker"]).items():
            slice_name = f"{name}-{variant}"
            if slice_finished(output, slice_name):
                continue
            posts = [
                {
                    "id": str(post.id),
                    "title": post.title,
                    "selftext": post.selftext,
                    "created_utc": post.created_utc,
                    "subreddit": post.subreddit.display_name,
                    "reddit_url": "https://www.reddit.com" + post.permalink,
                }
                for post in reddit.subreddit(name).search(
                    query, sort="new", time_filter="all", limit=SENTIMENT_SEARCH_LIMIT
                )
            ]
            write_slice(output, slice_name, posts)


def _searches(request: dict[str, Any], raw: Path) -> dict[str, list[list[dict]]]:
    return {
        name: [
            read_slice(raw, f"{name}-{variant}")
            for variant in _queries(request["ticker"])
        ]
        for name in SENTIMENT_SUBREDDITS
    }


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    records = []
    for searches in _searches(request, raw).values():
        for posts in searches:
            for post in posts:
                if post.get("created_utc") is None:
                    continue
                public_at = datetime.datetime.fromtimestamp(
                    post["created_utc"], tz=datetime.timezone.utc
                )
                payload = {field: post.get(field) for field in POST_FIELDS}
                records.append(Record(payload["id"], public_at, SOURCE, payload))
    return records


def search_reached(posts: list[dict[str, Any]], required: float) -> bool:
    """A capped search reaches the start only when it holds an older post."""
    if len(posts) < SENTIMENT_CAPPED_POSTS:
        return True
    return any((post.get("created_utc") or required) < required for post in posts)


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    """Three of the five active subreddits must reach the 7-day lookback."""
    searches = _searches(request, raw)
    records = normalize(request, raw)
    dropped = sum(
        post.get("created_utc") is None
        for found in searches.values()
        for posts in found
        for post in posts
    )
    entries = {}
    for item in request["candidates"]:
        cutoff = parse_instant(item["cutoff"])
        required = cutoff - datetime.timedelta(days=LOOKBACK_DAYS)
        subreddits = {
            name: {
                "reached": (
                    reached := all(
                        search_reached(posts, required.timestamp()) for posts in found
                    )
                ),
                "truncated": not reached,
                "capped": any(len(posts) >= SENTIMENT_CAPPED_POSTS for posts in found),
            }
            for name, found in searches.items()
        }
        admitted = {r.id for r in records if required <= r.public_at <= cutoff}
        entries[item["date"]] = {
            SOURCE: {
                "reachable": True,
                "records": len(admitted),
                "truncated": any(s["truncated"] for s in subreddits.values()),
                "required_start": required.astimezone(NEW_YORK).date().isoformat(),
                "coverage_rule_met": sum(
                    subreddits[name]["reached"] for name in ACTIVE_SUBREDDITS
                )
                >= REACHED_SUBREDDITS,
                "subreddits": subreddits,
                "dropped_rows": dropped,
            }
        }
    return entries


TOOL = "get_reddit_sentiment"
LIMITATIONS = (
    "Posts are a bounded sample. Text is as captured and may have been edited after"
    " publication."
)


def serve(
    copy: FrozenCopy, ticker: str, start_date: str, end_date: str, max_posts: int = 30
) -> str:
    """A bounded, newest-first sample of posts with each subreddit's coverage."""
    if not 1 <= max_posts <= 100:
        raise ValueError("max_posts must be between 1 and 100")
    arguments = {
        "ticker": ticker,
        "start_date": start_date,
        "end_date": end_date,
        "max_posts": max_posts,
    }
    if not copy.owns(ticker):
        return copy.miss(TOOL, arguments, "other_ticker")
    window = clamp(
        date.fromisoformat(start_date),
        date.fromisoformat(end_date),
        copy.binding.cutoff,
        LOOKBACK_DAYS,
    )
    if window.miss_reason in ("invalid_window", "after_cutoff"):
        return copy.miss(TOOL, arguments, window.miss_reason)
    if window.miss_reason:
        copy.miss(TOOL, arguments, window.miss_reason)
    posts = [record.payload for record in copy.window(SOURCE, window)][:max_posts]
    coverage = copy.coverage().get(SOURCE, {}).get("subreddits", {})
    partial = any(
        coverage.get(name, {}).get("truncated", True) for name in ACTIVE_SUBREDDITS
    )
    if not posts:
        copy.miss(TOOL, arguments, "no_records")
    result = {
        "status": "no_data" if not posts else "partial" if partial else "ok",
        "coverage": coverage,
        "ticker": copy.binding.ticker,
        "start_date": window.start.isoformat(),
        "end_date": window.end.isoformat(),
        "timezone": "America/New_York",
        "subreddits": sorted({post["subreddit"] for post in posts}),
        "sample_size": len(posts),
        "max_posts": max_posts,
        "posts": posts,
        "limitations": LIMITATIONS,
    }
    return "\n".join([*window.notes, json.dumps(result, ensure_ascii=False)])
