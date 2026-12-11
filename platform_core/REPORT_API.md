# Scoped reporting application boundary

ReportApplication is a dependency-free WSGI callable for a trusted
single-tenant deployment. It exposes POST /v1/report and POST /v1/screen
with distinct report:read and screen:read scopes. The host injects a
context-managed private store factory and provisioned token digests.
Generate random tokens using secrets.token_urlsafe(32) or stronger;
store tokens outside Git and use token_digest only during provisioning.
Tokens are compared against digests, never returned or written by the
application. Scope enforcement occurs before request parsing or DB access.

JSON body is limited to 64 KiB; response serialization has a 2 MiB cap.
API queries have stricter graph work budgets than the library. Responses
disable caching. Invalid queries and known storage failures receive generic
errors. Output contains private source quotes and holdings, so handle it
as sensitive. The host must enforce request deadlines and connection
limits, TLS, rate limits, process/resource isolation and secure logging.
The response cap is not a bound on all intermediate allocations.

This is an application interface, not a production server or full identity
service. All authorized readers of a scope share one tenant's database.
There is no per-user data authorization, token expiry/revocation service,
persistent access audit, internet-facing deployment or TLS termination.
Do not expose directly to the internet. Tests exercise WSGI calls and
real local SQLite data; no live deployment is claimed.
