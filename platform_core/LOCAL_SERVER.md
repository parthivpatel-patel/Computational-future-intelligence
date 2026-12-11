# Private local evaluation server

Run from the repository root against an existing private database:

    python -m platform_core.local_server --database local.db --port 8765

Provision CFI_REPORT_TOKEN, CFI_SCREEN_TOKEN and/or CFI_RESEARCH_TOKEN in the trusted process
environment before launch. Use distinct, randomly generated URL-safe
tokens (at least 32 random bytes). Never commit them or put them in URLs,
command arguments or shared logs. The process binds only to 127.0.0.1 and
rejects external Host headers. It checks the existing database at startup;
back up before upgrading because the storage adapter may migrate it.

POST JSON to /v1/report or /v1/screen with the matching Authorization:
Bearer token and Content-Type: application/json. Query fields are the same
as in REPORT_CLI.md; screening uses event_ids and optional baseline pairs.

This is a single-threaded local development listener, not an internet-facing
deployment. Socket inactivity timeouts do not establish a total request
deadline; clients and the database directory must be trusted. No TLS,
tenant isolation, hardened HTTP server, production resource isolation or
commercial security certification is claimed. Do not proxy or tunnel it.
Tests exercise actual loopback HTTP requests, scope denial and host checks.

To retrieve a stored research run, POST {"run_id":"your-run-id"} to
/v1/research with the CFI_RESEARCH_TOKEN bearer credential. This route only
reads recorded data; it does not execute research or models.
