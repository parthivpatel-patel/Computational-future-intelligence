# Read-only prediction-market snapshots

Configured Kalshi tickers and Polymarket Gamma numeric market IDs use their
documented public single-market GET endpoints:
https://docs.kalshi.com/api-reference/market/get-market
https://docs.polymarket.com/api-reference/markets/get-market-by-id

Both use supervised HTTPS, exact endpoint allowlists, explicit ingestion
grants, durable provider permits and the acquisition journal. The source
bytes and normalized source identity remain in SQLite. A caller can
reconstruct a typed immutable market snapshot via normalize_market(source,
cutoff=...). The normalizer version is explicit. Decimal values preserve
reported precision; missing values remain missing. Kalshi YES last price
is not copied into NO. Polymarket's outcome order is preserved. Rules and
condition/event identities are retained independently, and close/end times
are not asserted to be resolution times. Raw source snapshots are the
canonical durable record; normalized projections are computed on demand.

    request = market_request("kalshi.market", approved_ticker)
    provider = PredictionMarketProvider(request.provider, [request.key],
        user_agent=approved_user_agent, control=ProviderControl(store))
    grant = Grant(*request.identity, approved_acquisition_reference)
    receipt = Ingestor(store, [provider], UTF8Parser(), [grant]).ingest(request)
    if receipt.status in ("stored", "duplicate"):
        snapshot = normalize_market(store.source_version(receipt.version_id),
                                    cutoff=current_utc_time)

The example assumes imports from platform_core.prediction_markets,
provider_control and ingestion. A successful fetch does not establish
commercial data redistribution rights. Operators must review provider
terms and approve acquisition before activation. This increment contains
synthetic fixtures only, no live provider request, no account access,
order entry or trading. Market quotes are not calibrated forecasts, and
cross-provider identity/equivalence requires independent rules review.
No historical orderbook, websocket stream, market discovery, quote
freshness guarantee or full contract lifecycle is implemented here.
