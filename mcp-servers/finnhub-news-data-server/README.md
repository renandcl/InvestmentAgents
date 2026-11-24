# Finnhub News Data Server

This MCP server provides access to company news data for trading agents and other applications.

## Features

- **Company News Data**: Retrieve recent news articles for a given ticker from Finnhub

## Tools

### get_finnhub_news
Get recent news articles for a company ticker within a specified look-back period (in days).

## Usage

The agents start the server for each run with the run's dataset variables:
```bash
uv run main.py
```

The tool reads only the run's frozen study copy ([spec 006](../../specs/006-time-cut-dataset/spec.md)): up to 50
articles published in the requested inclusive New York dates, newest first, limited to the 7 days before the cutoff
with a note. It needs no API key.

## Environment

- Only `capture.py` calls Finnhub, with `FINNHUB_API_KEY` from this server's `.env`.
