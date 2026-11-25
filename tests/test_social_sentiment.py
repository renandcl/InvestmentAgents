"""Offline source separation and the frozen Reddit evidence sample (spec 004/006)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from isolation_helpers import new_runtime, write_dataset
from test_time_cut_sources import COVERAGE, DAY, LAST, load_service, stamped

from agents.analysts.news_analyst import agent as news_module
from agents.analysts.social_media import agent as social_module
from runtime.core.context import RunConfig
from runtime.providers.dataset import FrozenCopy, resolve_copy


def posts(count):
    return [
        stamped(
            "reddit_posts",
            f"p{index}",
            f"2026-01-0{index % 7 + 2}T15:00:{index:02d}Z",
            {
                "id": f"p{index}",
                "title": f"Opinion {index}",
                "selftext": "Unverified bullish opinion",
                "created_utc": index,
                "subreddit": "stocks",
                "reddit_url": f"https://www.reddit.com/p{index}",
            },
        )
        for index in range(count)
    ]


class SocialSentimentTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runtime = new_runtime(self.root)
        self.serve = load_service("reddit-news-data-server").serve

    def copy(self, records, coverage=COVERAGE):
        files = [
            ("reddit_posts.json", {"source": "reddit_posts", "records": records}),
            ("coverage.json", coverage),
        ]
        dataset = self.root / f"datasets-{len(records)}-{id(coverage)}"
        digest = write_dataset(dataset, "study", [("AAPL", DAY)], files)
        config = RunConfig(
            "AAPL",
            DAY,
            output_root=self.root / "runs",
            dataset_id="study",
            dataset_hash=digest,
            dataset_root=dataset,
        )
        return FrozenCopy.open(resolve_copy(config), self.root)

    def test_news_and_sentiment_have_disjoint_providers_and_tools(self):
        sentiment = SimpleNamespace(tool_name="get_reddit_sentiment")
        other = SimpleNamespace(tool_name="get_gdelt_news")
        client = Mock()
        client.list_tools_sync.return_value = [sentiment, other]
        news = news_module.NewsAnalyst.__new__(news_module.NewsAnalyst)
        social = social_module.SocialMediaAnalyst.__new__(
            social_module.SocialMediaAnalyst
        )
        news.runtime = social.runtime = self.runtime
        with patch.object(news_module, "start_mcp", return_value=client) as start:
            news._init_mcps()
        self.assertEqual(
            [(call.args[1], call.kwargs) for call in start.call_args_list],
            [
                ("edgar-fundamentals-data-server", {"env_file": False}),
                ("gdelt-news-data-server", {"env_file": False}),
            ],
        )
        with patch.object(social_module, "start_mcp", return_value=client) as start:
            social._init_mcps()
            social._init_tools()
        start.assert_called_once_with(
            self.runtime, "reddit-news-data-server", env_file=False
        )
        self.assertEqual(social.tools, [sentiment])

    def test_sample_is_bounded_newest_first_and_has_no_engagement(self):
        result = json.loads(
            self.serve(self.copy(posts(12)), "$aapl", "2026-01-02", LAST, 5)
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sample_size"], 5)
        instants = [post["created_utc"] for post in result["posts"]]
        self.assertEqual(len(set(instants)), 5)
        for post in result["posts"]:
            self.assertEqual(
                set(post),
                {"id", "title", "selftext", "created_utc", "subreddit", "reddit_url"},
            )
        self.assertEqual(result["timezone"], "America/New_York")
        with self.assertRaises(ValueError):
            self.serve(self.copy(posts(1)), "AAPL", "2026-01-02", LAST, 101)

    def test_empty_or_truncated_samples_never_read_as_complete(self):
        empty = json.loads(self.serve(self.copy([]), "AAPL", "2026-01-02", LAST))
        self.assertEqual((empty["status"], empty["posts"]), ("no_data", []))
        truncated = {
            "reddit_posts": {
                "subreddits": {"stocks": {"reached": False, "truncated": True}}
            }
        }
        partial = json.loads(
            self.serve(self.copy(posts(2), truncated), "AAPL", "2026-01-02", LAST)
        )
        self.assertEqual(partial["status"], "partial")


if __name__ == "__main__":
    unittest.main()
