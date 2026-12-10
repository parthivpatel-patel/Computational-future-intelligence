# Authenticated read-only data acquisition

FRED observations and Alpaca single-symbol historical IEX raw minute bars
are fixed GET-only plans. Each plan's nonsecret parameters, including time
range, page offset or token, become its canonical source key and acquisition
grant. Each new page requires an explicit grant. The source reference
contains no query or credentials. Existing legacy imported source keys
remain supported. No orders or account operations are implemented.

The trusted supervised child obtains FRED_API_KEY or APCA_API_KEY_ID and
APCA_API_SECRET_KEY from its environment. FRED uses its documented query
credential, Alpaca uses fixed headers. Never place secrets in source keys,
Git, journal records or command arguments. Exact or URL-encoded echoed
credentials in response bytes are rejected; arbitrary transformations
are not covered. The subprocess inherits the trusted host environment,
which is not a security sandbox. Use a dedicated least-privilege service
identity and environment, not personal or trading-capable keys where
read-only access is available.

Provider control holds one request permit per scope. Authentication or
access restriction responses suspend the provider. Unexpected worker
faults retain permits. Plans and normalized pages validate response
identity/shape, pagination and range. next_plan computes one continuation;
it does not automatically execute it or guarantee full dataset coverage.
API entitlements, pricing, commercial rights, actual credentials, live
validation, complete pagination and deployment secret isolation remain
open. No live requests were made. Official documentation:
https://fred.stlouisfed.org/docs/api/fred/series_observations.html
https://docs.alpaca.markets/us/reference/stockbarsingle-1
