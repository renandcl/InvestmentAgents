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

Measured on 2026-11-24 with the free plan:

- Company news for AAPL from 2025-10-31 to 2025-11-06 returned 0 rows, and a month of
  MSFT news in November 2025 returned 4. Design open question "Finnhub history" is
  answered: news older than about one year is unavailable, so every study date lacks it.
  The coverage rule still passed it as reachable but empty.
- Insider transactions flatten each Form 4. Chris Kondo's filing of 2025-10-17 became one
  row with code `M` and price 0, dropping the tax-withholding line and its footnote "No
  shares were sold." The fundamentals analyst then reported insider selling.
- The free plan's terms limit use to personal, non-commercial purposes.

## Requirements

- RF-001: Capture, build and serving have no `insider_transactions`, `insider_sentiment`
  or `finnhub_news` source. Coverage rules and the shared calendar no longer consider
  them, and `FINNHUB_API_KEY` is not read anywhere.
- RF-002: The `finnhub-fundamentals-data-server` and `finnhub-news-data-server` workspace
  members are deleted. The fundamentals analyst starts only the EDGAR server and the news
  analyst only the GDELT server.
- RF-003: In the fundamentals and news prompts, only the sentences that name a removed
  source or tool change. All other prompt text stays unchanged.
- RF-004: Existing captures, datasets and runs that hold Finnhub records stay on disk
  unchanged. They are not migrated or deleted, and runs on those datasets ignore their
  Finnhub files.

Out of scope: replacing the removed data, which spec 008 covers.

## Acceptance

| ID | Criterion |
|---|---|
| AT-RF-01 | A capture and build with no `FINNHUB_API_KEY` in the parent environment succeed offline with fake providers, and the manifest's coverage lists no Finnhub source. |
| AT-RF-02 | The fundamentals and news analysts start only the EDGAR and GDELT servers respectively, and their tool lists contain no Finnhub tool. |
| AT-RF-03 | The offline suite has no test, fixture or import that refers to a Finnhub server. |
