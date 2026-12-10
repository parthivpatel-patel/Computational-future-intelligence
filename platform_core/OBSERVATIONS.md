# Economic and equity observation projections

The first read-side adapters normalize authorized raw JSON exports from
FRED series observations and Alpaca single-symbol historical bars. They use
the durable source store, exact decimal arithmetic and explicit UTC
recording cutoffs. They do not make authenticated network calls.

Official formats:
- https://fred.stlouisfed.org/docs/api/fred/series_observations.html
- https://fred.stlouisfed.org/docs/api/fred/realtime_period.html
- https://docs.alpaca.markets/us/reference/stockbarsingle-1

FRED: register UTF-8 original JSON under the ingestion identity
["fred.observations","SERIES_ID"] and reference
https://api.stlouisfed.org/fred/series/observations (without API key or query).
Only units=lin and output_type=1 are supported. Preserve the actual series
and vintage query in trusted acquisition records; response does not echo
series ID. normalize_fred returns an immutable page, explicit pagination,
date-only vintage intervals and missing values as None. select_vintage
uses both vintage date and source recording cutoff and rejects conflicting
values. It does not establish exact release time, complete series history,
or historical availability before acquisition.

Alpaca: identity ["alpaca.bars","SYMBOL:1Min:iex:raw"] and reference
https://data.alpaca.markets/v2/stocks/SYMBOL/bars. Only ascending,
completed one-minute raw IEX bars are supported; feed and adjustment are
caller-supplied request metadata, not certified by the response. Preserve
OHLC, volume, optional trade count and VWAP, and continuation token.
Reject impossible OHLC, duplicates, incomplete bars, unsupported precision
and malformed payloads. Do not treat IEX as consolidated market data,
or ticker strings as permanent security identities.

Both projections are computed on demand from canonical original bytes.
Synthetic tests exercise strict validation and point-in-time selection.
No live API access, credentials, entitlement, complete dataset, revision
coverage, production performance or trading use has been demonstrated.
Authenticated acquisition, durable nonsecret request manifests including
page/query parameters, pagination orchestration, actual data validation,
commercial rights and freshness monitoring remain pending. Do not place
API keys in source references, journal records, Git or logs.
