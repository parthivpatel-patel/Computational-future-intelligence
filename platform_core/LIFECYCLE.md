# Trusted capability lifecycle

Runtime activates validated registry snapshots in dependency order using
explicit version-keyed host factories. Each replacement stages a complete
independent generation, checks health and publishes atomically within the
process. Failed staging leaves the prior generation visible. Existing
leases hold the old generation until their final release; shutdown is in
reverse dependency order. Cleanup errors are retained and block additional
replacement until handled. At most four retired generations may await
drain. Factories and close operations must be trusted and idempotent;
leases must not escape their context. Activation does not persist the
configuration or coordinate an atomic durable registry transaction.

This is an in-process lifecycle executor, not a process supervisor,
distributed deployer or state migration engine. Factories must not expose
side effects before publication and must clean up their own failed
construction. Health checks and close calls may block; external deadlines,
continuous monitoring, stateful migration and crash recovery are pending.
No dynamically downloaded code or arbitrary plugins are executed.
