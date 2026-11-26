# 008 - Insider transactions and company events from SEC filings

**Prepared:** 2026-11-24
**Status:** Proposed.
**Extends:** [spec 006](../006-time-cut-dataset/spec.md) and [spec 007](../007-remove-finnhub/spec.md).

## Outcome

The fundamentals analyst gets insider transactions back, read from the Form 4 filings
themselves, and the news analyst gets the company's own 8-K events with their exact
acceptance times. Both come from SEC EDGAR, which is public domain, so these records may
be published with the paper.

## Evidence

Fetched for AAPL on 2026-11-24 from `data.sec.gov/submissions/CIK0000320193.json`:

- Between 2025-10-01 and 2025-11-06 the index lists six Form 4 filings and the 8-K
  accepted at 2025-10-30T20:30:35Z (items 2.02 and 9.01). Each filing carries
  `acceptanceDateTime` to the second.
- Chris Kondo's Form 4 of 2025-10-17 holds two common-stock lines (code `M`, 7,371 shares
  acquired; code `F`, 3,619 shares withheld at $249.34) and four RSU lines, with the
  footnote "No shares were sold."
- The 8-K's Exhibit 99.1 is the earnings release, about 13,500 characters of text.
- A live probe of AAPL, MSFT, NVDA and TSLA at four cutoffs took 5 to 9 requests and
  under 3 seconds per ticker and date. Earnings 8-Ks held 13,500 to 40,000 characters of
  exhibit text. NVDA's 30 days held 64 Form 4 lines, and every line cited a footnote.
  NVDA's exhibits are named `q3fy26pr.htm`, so only the index type identifies them.

## Requirements

- EF-001: The EDGAR provider captures each ticker's submissions index and, for each
  Form 4, 4/A and 8-K accepted in the 30 days before a candidate's cutoff, the filing's
  primary document. 8-K captures also take the exhibits whose filing-index type is EX-99,
  because exhibit file names differ by company. Requests follow SEC fair access:
  `SEC_USER_AGENT` and at most 10 requests per second. The capture also takes each older
  submissions page whose filing dates overlap a candidate's lookback, and a Form 4 counts
  only when its issuer CIK is the ticker's own.
- EF-002: `public_at` is the filing's `acceptanceDateTime`. Timestamps follow the
  timestamped rule of spec 006 TC-002, not the date-only rule.
- EF-003: Each Form 4 transaction line, derivative or not, is one `form4_transactions`
  record with owner, title, security, transaction date, code, shares, price, acquired or
  disposed, shares held after, and the text of the footnotes it cites. Lines from a 4/A
  are marked as amendments.
- EF-004: `get_insider_transactions(ticker, curr_date)` moves to the EDGAR server and
  serves 30 days of records by acceptance time, newest first, at most 100. Its output
  groups lines by filing, prints each cited footnote once per filing and explains the
  transaction codes it contains.
- EF-005: Each 8-K is one `form8k_events` record with its items, their official titles
  and the plain text of the filing and its EX-99 exhibits.
- EF-006: The news analyst gets `get_company_filings(ticker, end_date)` on the EDGAR
  server. It serves the 30 days through `end_date`, because events are rare and a one-week
  window missed an earnings 8-K by a day. It returns at most 3 filings, newest first, and
  cuts each to its first 6,000 characters with a note, so one call stays near 5,000 tokens.
- EF-007: Coverage for both sources requires that the submissions index and the older
  pages the candidates need were reachable. A window with no filing is reachable but empty
  and does not break the calendar. Build fails, asking to resume the capture, when a
  filing the index lists for a candidate window has no captured document.
- EF-010: A copy built before a source existed has no file for it. Its tool then returns
  no data with the miss reason `source_missing`, distinct from `no_records`.
- EF-008: No insider sentiment score is computed. The design's Alternative R stays
  rejected, and `get_insider_sentiment` is not restored.
- EF-009: The fundamentals and news prompts gain only the sentences that name the new or
  moved tool.

Out of scope: Form 144, other 8-K exhibits, 10-K and 10-Q text, and filings by other
companies that mention the ticker.

## Acceptance

| ID | Criterion |
|---|---|
| AT-EF-01 | A Form 4 with common-stock and RSU lines normalizes to one record per line with footnote text, and an F line is never described as a sale. |
| AT-EF-02 | A filing accepted exactly at the cutoff is served, and one accepted a second later is not, for both tools. |
| AT-EF-03 | An 8-K longer than 6,000 characters is served cut with a note and its item titles, and an exhibit is found by its index type whatever its file name. |
| AT-EF-04 | A window with no filing is reported as `no_records` without breaking the calendar, and an unreachable index fails coverage. |
| AT-EF-05 | Every capture request sends `SEC_USER_AGENT`, and no more than 10 requests go out in any second. |
