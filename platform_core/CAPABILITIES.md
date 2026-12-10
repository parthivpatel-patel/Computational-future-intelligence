# Capability registry v1

A capability is a stable named interface (for example, data.feed), with a
replaceable implementation identifier, an API version, an implementation
version, explicit dependency ranges, and an enabled flag. API versions and
implementation releases are distinct. Versions are numeric triples; the
registry supports inclusive minimum and exclusive maximum API versions, not
the entire SemVer range syntax.

The registry accepts typed Install, Replace, SetEnabled and Remove
operations. Apply a batch against the generation returned by snapshot().
All operations are staged and the final graph is validated atomically.
Missing dependencies, incompatible versions, cycles and enabled consumers
of disabled providers fail closed. Even disabled installed components
must retain their dependency descriptors. Removing a provider requires
removing or replacing its dependents in the same transaction. No implicit
cascade or automatic module download occurs.

Example:

    from platform_core.capabilities import (
        Registry, Capability, Dependency, Install, Replace,
    )
    r = Registry()
    v1 = (1, 0, 0)
    feed = Capability("data.feed", "fixture.feed", v1, v1, enabled=True)
    consumer = Capability(
        "analysis", "fixture.analysis", v1, v1,
        (Dependency("data.feed", v1, (2, 0, 0)),), True,
    )
    s = r.apply([Install(feed), Install(consumer)], expected_generation=0)
    assert s.activation_order == ("data.feed", "analysis")
    replacement = Capability("data.feed", "alternative.feed", (1, 1, 0),
                             v1, enabled=True)
    r.apply([Replace(replacement)], expected_generation=s.generation)

Snapshots are immutable metadata; readers see a whole generation. A
thread-safe optimistic generation check prevents stale concurrent writers.
Activation order is deterministic and dependency-first. Reverse order is
suitable as input to a future shutdown planner, not an automatic runtime
shutdown guarantee. A rejected batch publishes no partial state.

The registry does not import or execute modules, verify implementation
conformance, drain active requests, migrate state, manage live process
health, or persist configurations. Compatible declared API versions are
necessary but not sufficient for safe runtime replacement. A later
lifecycle executor must validate actual contracts, stage implementations,
drain consumers, and handle migration and rollback before switching live
traffic. A registry change must not delete historical evidence.

All tests run offline with the Python standard library. No services or
provider credentials are required.
