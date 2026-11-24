# Finnhub Fundamentals Data Server

This MCP server provides access to insider trading data for trading agents.

## Features

- **Insider Trading Data**: SEC insider sentiment and transaction information

## Tools

### get_insider_sentiment
Returns the latest admitted month with an insider sentiment row, at most three months before `curr_date`.

### get_insider_transactions
Returns insider transactions whose filing date falls in the 30 days through `curr_date`, newest first, at most 100.

Both read only the run's frozen study copy ([spec 006](../../specs/006-time-cut-dataset/spec.md)) and need no API key.
`curr_date` is an inclusive New York date; a date after the run's cutoff is limited to the last admitted date, and the
output says so. Only `capture.py` calls Finnhub, with `FINNHUB_API_KEY` from `.env`.

## Usage

The agents start the server for each run with the run's dataset variables:
```bash
uv run main.py
```

The server will start in stdio transport mode for MCP communication.
