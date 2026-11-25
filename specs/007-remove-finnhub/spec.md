# 007 - Remove Finnhub from the study sources

**Prepared:** 2026-11-24
**Status:** Proposed.
**Amends:** [spec 006](../006-time-cut-dataset/spec.md) and its [design](../../docs/designs/time-cut-dataset.md), which list Finnhub company news, insider transactions and insider sentiment as sources.

## Outcome

Study datasets and runs use no Finnhub data and need no Finnhub key. Every analyst keeps
at least one source: market keeps yfinance and stockstats, fundamentals keeps the EDGAR
statements, news keeps GDELT and social media keeps Reddit.
[Spec 008](../008-edgar-filings/spec.md) later restores insider transactions and adds
company events from SEC filings.

## Evidence

Captured on 2026-11-24 with the free plan:

- For each of the seven tickers, company news from 2025-10-31 to 2025-11-29 returned 4 to
  13 articles, and from 2025-11-30 to 2025-12-18 it returned 237 to 247. This answers the
  design's open question "Finnhub history": news older than about one year is missing.
  The coverage rule still passed the empty AAPL week of 2025-11-07.
- Insider transactions keep one row per Form 4. Chris Kondo's filing of 2025-10-17 became
  a single row with code `M` and price 0, without its tax-withholding line or the
  footnote "No shares were sold."
- The free plan is for personal, non-commercial use.

## Requirements

- RF-001: Capture, build and serving have no `insider_transactions`, `insider_sentiment`
  or `finnhub_news` source. Coverage rules and the shared calendar no longer consider
  them, and `FINNHUB_API_KEY` is not read anywhere. The design's source, coverage and tool
  tables drop the Finnhub rows.
- RF-002: The `finnhub-fundamentals-data-server` and `finnhub-news-data-server` workspace
  members are deleted. The fundamentals analyst starts only the EDGAR server and the news
  analyst only the GDELT server.
- RF-003: In the fundamentals and news prompts, only the sentences that name a removed
  source or tool change. All other prompt text stays unchanged.
- RF-004: Existing captures, datasets and runs that hold Finnhub records stay on disk
  unchanged. They are not migrated or deleted, and runs on those datasets ignore their
  Finnhub files.
- RF-005: Each run records a `source_policy` naming the analysts' source set. The batch
  refuses an output root whose runs carry another policy, or none, so results from before
  and after this change never share a chain, and persistent memory seeds only from runs
  with the same policy.

Out of scope: replacing the removed data, which spec 008 covers.

## Acceptance

| ID | Criterion |
|---|---|
| AT-RF-01 | A capture and build with no `FINNHUB_API_KEY` in the parent environment succeed offline with fake providers, and the manifest's coverage lists no Finnhub source. |
| AT-RF-02 | The fundamentals and news analysts start only the EDGAR and GDELT servers respectively, and their tool lists contain no Finnhub tool. |
| AT-RF-03 | A batch on an output root holding a run with another source policy exits 1 without running, and a memory source with another policy is not seeded. |
