"""Atomic, versioned capability metadata registry, without provider SDKs.

This controls configuration, not live service startup or shutdown. A host
must stage, drain and activate implementations using a separate lifecycle
executor. No module code is imported or executed by this registry.
"""
from dataclasses import dataclass, replace
import re
from threading import RLock

Version = tuple[int, int, int]


class RegistryError(ValueError):
    """Invalid capability graph or operation."""


class StaleGeneration(RegistryError):
    """Configuration changed since the caller read it."""


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", value):
        raise RegistryError("invalid capability name")
    return value


def _version(value):
    if (not isinstance(value, tuple) or len(value) != 3
            or any(type(x) is not int or x < 0 for x in value)):
        raise RegistryError("version must be three nonnegative integers")
    return value


@dataclass(frozen=True)
class Dependency:
    capability: str
    minimum: Version
    maximum_exclusive: Version

    def __post_init__(self):
        _name(self.capability)
        if _version(self.minimum) >= _version(self.maximum_exclusive):
            raise RegistryError("empty dependency version range")

    def accepts(self, version):
        return self.minimum <= _version(version) < self.maximum_exclusive


@dataclass(frozen=True)
class Capability:
    name: str
    implementation: str
    api_version: Version
    implementation_version: Version
    dependencies: tuple[Dependency, ...] = ()
    enabled: bool = False

    def __post_init__(self):
        _name(self.name)
        _name(self.implementation)
        _version(self.api_version)
        _version(self.implementation_version)
        if type(self.enabled) is not bool:
            raise RegistryError("enabled must be boolean")
        if not isinstance(self.dependencies, tuple) or any(
                not isinstance(d, Dependency) for d in self.dependencies):
            raise RegistryError("dependencies must be a tuple of Dependency")
        names = [d.capability for d in self.dependencies]
        if self.name in names or len(names) != len(set(names)):
            raise RegistryError("self or duplicate dependency")
        object.__setattr__(self, "dependencies",
                           tuple(sorted(self.dependencies, key=lambda d: d.capability)))


@dataclass(frozen=True)
class Snapshot:
    generation: int
    capabilities: tuple[Capability, ...]
    activation_order: tuple[str, ...]

    def get(self, name):
        for item in self.capabilities:
            if item.name == name:
                return item
        raise KeyError(name)


@dataclass(frozen=True)
class Install:
    capability: Capability


@dataclass(frozen=True)
class Replace:
    capability: Capability


@dataclass(frozen=True)
class SetEnabled:
    name: str
    enabled: bool


@dataclass(frozen=True)
class Remove:
    name: str


def _validate(items):
    # All installed dependencies must resolve, even for disabled modules.
    # Enabled modules additionally require enabled providers.
    for name, item in sorted(items.items()):
        for dependency in item.dependencies:
            provider = items.get(dependency.capability)
            if provider is None:
                raise RegistryError(f"{name}: missing {dependency.capability}")
            if not dependency.accepts(provider.api_version):
                raise RegistryError(f"{name}: incompatible API of {provider.name}")
            if item.enabled and not provider.enabled:
                raise RegistryError(f"{name}: disabled dependency {provider.name}")

    # Kahn topological sort with stable tie-breaking, including disabled nodes.
    pending = {name: len(item.dependencies) for name, item in items.items()}
    children = {name: [] for name in items}
    for name, item in items.items():
        for dependency in item.dependencies:
            children[dependency.capability].append(name)
    import heapq
    ready = [name for name, degree in pending.items() if degree == 0]
    heapq.heapify(ready)
    ordered = []
    while ready:
        name = heapq.heappop(ready)
        ordered.append(name)
        for child in children[name]:
            pending[child] -= 1
            if pending[child] == 0:
                heapq.heappush(ready, child)
    if len(ordered) != len(items):
        raise RegistryError("dependency cycle")
    return tuple(name for name in ordered if items[name].enabled)


class Registry:
    """Thread-safe, in-memory configuration transactions with optimistic CAS.

    A batch is validated only against its final graph; intermediate states
    never become visible. A rejected batch leaves the old snapshot intact.
    No-op transactions do not increment the generation.
    """
    def __init__(self, snapshot=None):
        self._lock = RLock()
        if snapshot is None:
            snapshot = Snapshot(0, (), ())
        if (type(snapshot) is not Snapshot or type(snapshot.generation) is not int
                or snapshot.generation < 0 or type(snapshot.capabilities) is not tuple
                or any(type(c) is not Capability for c in snapshot.capabilities)):
            raise RegistryError("invalid snapshot")
        items = {c.name: c for c in snapshot.capabilities}
        if (tuple(items[name] for name in sorted(items)) != snapshot.capabilities
                or _validate(items) != snapshot.activation_order):
            raise RegistryError("noncanonical or invalid snapshot")
        self._snapshot = snapshot

    def snapshot(self):
        with self._lock:
            return self._snapshot

    def apply(self, operations, *, expected_generation):
        if type(expected_generation) is not int or expected_generation < 0:
            raise RegistryError("invalid expected generation")
        # Materialize user-controlled iterable before locking.
        operations = tuple(operations)
        with self._lock:
            current = self._snapshot
            if expected_generation != current.generation:
                raise StaleGeneration("registry generation changed")
            items = {c.name: c for c in current.capabilities}
            for op in operations:
                if type(op) in (Install, Replace):
                    item = op.capability
                    if type(item) is not Capability:
                        raise RegistryError("expected Capability")
                    exists = item.name in items
                    if type(op) is Install and exists:
                        raise RegistryError(f"already installed: {item.name}")
                    if type(op) is Replace and not exists:
                        raise RegistryError(f"not installed: {item.name}")
                    items[item.name] = item
                elif type(op) in (SetEnabled, Remove):
                    name = _name(op.name)
                    if name not in items:
                        raise RegistryError(f"not installed: {name}")
                    if type(op) is Remove:
                        del items[name]
                    else:
                        if type(op.enabled) is not bool:
                            raise RegistryError("enabled must be boolean")
                        items[name] = replace(items[name], enabled=op.enabled)
                else:
                    raise RegistryError("unknown registry operation")
            order = _validate(items)
            capabilities = tuple(items[name] for name in sorted(items))
            if capabilities != current.capabilities:
                self._snapshot = Snapshot(current.generation + 1, capabilities, order)
            return self._snapshot
