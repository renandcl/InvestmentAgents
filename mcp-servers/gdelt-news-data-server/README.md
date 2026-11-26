# GDELT News Data Server

Serves general news from GDELT's public [GKG 2.1 bulk files](https://blog.gdeltproject.org/gdelt-2-0-our-global-world-in-realtime/).
It needs no API key.

## Tools

### get_gdelt_news

Takes `query`, `start_date` and `end_date` (inclusive New York dates) and returns up to 50 English articles from the
run's frozen copy, with title, source domain, date and URL. It never calls GDELT. Articles rank by the number of
distinct query words in their headline (lower-cased, stop words removed), plus 1 for a ticker-pool article when a
query word names the company, then newest first. Dates outside the 7 days before the cutoff are limited with a note.

## Study dataset capture

For the frozen study dataset ([spec 006](../../specs/006-time-cut-dataset/spec.md)), `capture.py fetch` downloads the
GKG 2.1 file of every even UTC hour in the 7 days before each candidate cutoff, eight at a time, and stores each slot
once under `gdelt_news/slots/` with the rows of every ticker pool and the macro pool. A row joins a ticker pool when its
page title names the company or ticker, or its organizations name the company. `capture.py normalize` drops rows first
seen after the cutoff, keeps the earliest row per URL and per title, ranks by match, tone and recency, and keeps 250
per pool. A failed slot is left for a resumed capture, and its windows are reported as unreachable.
