# Reddit Data Server

This run-owned MCP server supplies bounded Reddit post samples for social sentiment from the run's frozen study copy
([spec 006](../../specs/006-time-cut-dataset/spec.md)). It never calls Reddit.

## Tools

- `get_reddit_sentiment(ticker, start_date, end_date, max_posts=30)`: a JSON sample of posts from the active
  investing subreddits. Dates are inclusive New York dates, limited to the 7 days before the cutoff with a note.
  Each post holds `id`, `title`, `selftext`, `created_utc`, `subreddit` and `reddit_url`, with no engagement counts.
  Posts are newest first and bounded to 1..100. `status` is `no_data` for an empty window, `partial` when an active
  subreddit's capture was truncated or did not reach the window start, and `ok` otherwise. Each subreddit's `coverage` entry also says whether any of its searches was `capped` at 200 or more posts. Empty results mean
  insufficient evidence, not neutral sentiment.

## Capture and credentials

`capture.py fetch` searches each subreddit for the symbol, the `$` symbol and the company name, newest first and up
to 250 posts per search; a search with 200 or more posts counts as capped. Set `REDDIT_CLIENT_ID`,
`REDDIT_CLIENT_SECRET` and `REDDIT_USERNAME` in this server's `.env` before a capture. Study runs receive no Reddit
keys.

Use `uv run python -B -m utils.purge_reddit --apply` after research to purge captured Reddit posts, frozen copies and
stored tool results in finished runs. For abandoned runs, use `--abandoned-run <run_id>` only after confirming the
owner and its children stopped.
