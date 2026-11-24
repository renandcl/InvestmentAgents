# EDGAR Fundamentals Data Server

Serves balance sheets, cash flows and income statements from SEC EDGAR
[XBRL company facts](https://www.sec.gov/search-filings/edgar-application-programming-interfaces). The tools read only
the run's frozen study copy and never call SEC. Only `capture.py` calls SEC, which asks automated clients to identify
themselves, so copy `.env.example` to `.env` and set `SEC_USER_AGENT` to a name and contact address before a capture.

## Tools

### get_edgar_balance_sheet
### get_edgar_cashflow
### get_edgar_income_statement

Each takes `ticker`, `freq` (`annual` for 10-K, `quarterly` for 10-Q) and `curr_date`, and returns the latest
admitted statement filed on or before `curr_date`, an inclusive New York date. A `curr_date` after the run's cutoff
is limited to the last admitted date, and the output says so.

## Study dataset capture

For the frozen study dataset ([spec 006](../../specs/006-time-cut-dataset/spec.md)), `capture.py fetch` stores the
company facts once per ticker and `capture.py normalize` turns each filing into `edgar_balance`, `edgar_cashflow` and
`edgar_income` records, public from the filing date.
