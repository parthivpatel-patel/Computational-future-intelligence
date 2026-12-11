# Durable storage v1

SQLiteStore implements the existing ledger methods and persistent capability
configuration. LedgerPort is a structural typing contract; the old in-memory
Ledger is still available. Record validation is shared. No service or paid
dependency is required.

    from platform_core.storage import SQLiteStore
    with SQLiteStore("local.db") as store:
        with store.transaction():
            # register sources, candidate evidence and event proposals
            # or apply capability configuration changes atomically
            pass
        store.check_integrity()
        store.backup_to("backup.db")  # must not exist

The database has an application ID and schema version. Version zero is
initialized only for an empty database, in one transaction. Unknown versions
and foreign databases are rejected; no destructive migration or automatic
downgrade occurs. Schema v2 adds the acquisition journal in a transaction;
existing v1 sources, evidence and registry history are preserved. Backup
before upgrading deployed data. Historical v1 acquisitions are not invented.

Source bytes and exact parser text are stored with hashes. Evidence references
source versions; event-evidence links use foreign keys. UTC timestamps use
fixed microsecond precision to preserve lexical comparison. Reads reconstruct
and validate records, and as-of queries use recording cutoffs. Registry
snapshots retain each committed generation and use the existing graph
validation and compare-and-swap rules.

Writes use BEGIN IMMEDIATE and nested savepoints; one connection per thread.
Separate connections serialize writers and do not observe uncommitted data.
A failed transaction rolls back all included operations. SQLite's normal
rollback journal and FULL synchronous mode are used, not a distributed store.
Backups use SQLite's online backup API, refuse overwrite and are integrity
checked; restore by opening the verified backup as a separate database.
Backups contain original source bytes and must remain private as appropriate.

Schema v3–v7 add provider control/history, temporal relationships, forecasts
and durable research records. Schema v8 adds the private extraction archive;
prior records are preserved, and no missing historical archive is fabricated.
The integrity and backup checks validate archived payload digests and mappings
against source versions and evidence. Backups also contain extraction metadata.

Limitations: no tenant isolation, encryption
or access policy, authenticated audit log, retention policy, large-scale
performance measurements, external object storage, live feeds or production
availability guarantees. Hash and consistency checks detect selected accidental
corruption, not an attacker able to rewrite all records and metadata. The
current adapter is a local reference implementation; run workloads and
recovery drills before production. The next step is source adapter ingestion.
