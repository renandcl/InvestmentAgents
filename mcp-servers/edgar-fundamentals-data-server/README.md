# EDGAR Fundamentals Data Server

Serves balance sheets, cash flows and income statements from SEC EDGAR
[XBRL company facts](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), insider
transactions from Form 4 filings and company events from 8-K filings. The tools read only
the run's frozen study copy and never call SEC. Only `capture.py` calls SEC, which asks automated clients to identify
themselves, so copy `.env.example` to `.env` and set `SEC_USER_AGENT` to a name and contact address before a capture.

## Tools

### get_edgar_balance_sheet
### get_edgar_cashflow
### get_edgar_income_statement

Each takes `ticker`, `freq` (`annual` for 10-K, `quarterly` for 10-Q) and `curr_date`, and returns the latest
admitted statement filed on or before `curr_date`, an inclusive New York date. A `curr_date` after the run's cutoff
is limited to the last admitted date, and the output says so.

### get_insider_transactions

Takes `ticker` and `curr_date` and returns every Form 4 line accepted in the 30 days through `curr_date`, grouped by
filing, with each transaction code explained and each cited footnote printed once per filing.

### get_company_filings

Takes `ticker`, `start_date` and `end_date` and returns at most three 8-K filings accepted in that window, newest
first, at most 30 days back. Each shows its item titles and its text from the first item, followed by its EX-99
exhibits, cut at 6,000 characters with a note.

## Study dataset capture

For the frozen study dataset ([spec 006](../../specs/006-time-cut-dataset/spec.md)), `capture.py fetch` stores the
company facts once per ticker and `capture.py normalize` turns each filing into `edgar_balance`, `edgar_cashflow` and
`edgar_income` records, public from the filing date. It also stores the submissions index and each Form 4 and 8-K accepted
in the 30 days before a candidate's cutoff. Each Form 4 transaction line becomes a `form4_transactions` record and each
8-K a `form8k_events` record, public from the acceptance time ([spec 008](../../specs/008-edgar-filings/spec.md)).
