# SEC filing metadata projection

SEC's public submissions API provides issuer metadata and recent filing
history in column-oriented arrays. See:
https://www.sec.gov/search-filings/edgar-application-programming-interfaces

normalize_submissions(source, cutoff=...) validates a durable source
version, CIK, endpoint, original UTF-8 text, required column lengths,
accession uniqueness, dates and primary document filenames. It returns
immutable typed filing metadata with source version and recording time.
The stored source is the canonical durable record; the projection is
computed on demand with an explicit version.

Acceptance timestamps are reported by the provider, not verified first
public availability. A newly ingested filing list cannot be replayed before
its source recording time. Current ticker/exchange fields are not historical
security identifiers. The index reports whether older history exists but
does not fetch it. This component does not fetch filing contents, classify
events, extract evidence, interpret financial statements, or provide price
data. A source can be stored even if projection validation fails; the raw
source remains available for diagnosis. Tests use synthetic fixtures,
not a live SEC response.
