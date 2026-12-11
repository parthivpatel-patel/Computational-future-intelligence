"""Trusted in-process capability generations with lease-based draining.

Factories must create independent instances without externally visible
activation side effects. Stateful migrations and external process supervision
are deliberately outside this interface.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from threading import RLock

from .capabilities import Registry, Snapshot


class LifecycleError(RuntimeError):
    pass


@dataclass
class _Generation:
    snapshot: Snapshot
    instances: dict
    leases: int = 0
    retired: bool = False


class Runtime:
    """Stage a complete generation, check health, then publish atomically.

    A lease sees only one generation. Old generations close in reverse
    dependency order after the last lease leaves. No dynamic imports or
    untrusted factory execution. Host must manage deadlines and recovery.
    """
    def __init__(self, factories):
        self._factories=dict(factories)
        self._lock=RLock()
        self._current=_Generation(Registry().snapshot(),{})
        self._retired=[]
        self._failed=[]
        self._closed=False
        self._changing=False

    def snapshot(self):
        with self._lock:
            return self._current.snapshot

    def cleanup_failures(self):
        with self._lock:
            return tuple((g,n) for g,n,_ in self._failed)

    def _dispose(self, gen):
        for name in reversed(gen.snapshot.activation_order):
            if name not in gen.instances:
                continue
            instance=gen.instances.pop(name)
            try:
                instance.close()
            except Exception:
                self._failed.append((gen.snapshot.generation,name,instance))

    def activate(self, snapshot, *, expected_generation):
        if type(snapshot) is not Snapshot or type(expected_generation) is not int:
            raise LifecycleError("invalid activation request")
        Registry(snapshot)
        with self._lock:
            if self._closed or self._changing:
                raise LifecycleError("runtime unavailable")
            old=self._current
            if old.snapshot.generation!=expected_generation:
                raise LifecycleError("stale runtime generation")
            if snapshot==old.snapshot:
                return snapshot
            if snapshot.generation!=expected_generation+1:
                raise LifecycleError("activation must advance exactly one generation")
            if self._failed or len(self._retired)>=4:
                raise LifecycleError("pending cleanup or retired generation limit")
            self._changing=True
            staged=_Generation(snapshot,{})
            try:
                for name in snapshot.activation_order:
                    spec=snapshot.get(name)
                    factory=self._factories.get((spec.implementation,spec.implementation_version))
                    if factory is None:
                        raise LifecycleError("implementation not registered")
                    dependencies={d.capability:staged.instances[d.capability]
                                  for d in spec.dependencies}
                    instance=factory(spec,dependencies)
                    # Shared instances would be closed while another generation uses them.
                    generations=[old,*self._retired,staged]
                    if any(instance is other for g in generations for other in g.instances.values()):
                        raise LifecycleError("factory reused active instance")
                    staged.instances[name]=instance
                    if instance.healthy() is not True:
                        raise LifecycleError("staged implementation unhealthy")
            except BaseException:
                self._dispose(staged)
                raise
            finally:
                self._changing=False
            self._current=staged
            old.retired=True
            if old.leases:
                self._retired.append(old)
            else:
                self._dispose(old)
            return snapshot

    @contextmanager
    def lease(self,name):
        with self._lock:
            if self._closed or self._changing:
                raise LifecycleError("runtime unavailable")
            gen=self._current
            if name not in gen.instances:
                raise LifecycleError("capability inactive")
            instance=gen.instances[name]
            gen.leases+=1
        try:
            yield instance
        finally:
            with self._lock:
                gen.leases-=1
                if gen.retired and not gen.leases:
                    self._retired.remove(gen)
                    self._dispose(gen)

    def retry_cleanup(self):
        """Only trusted idempotent close implementations may be retried."""
        with self._lock:
            pending,self._failed=self._failed,[]
            for generation,name,instance in pending:
                try:
                    instance.close()
                except Exception:
                    self._failed.append((generation,name,instance))
            return self.cleanup_failures()

    def close(self):
        with self._lock:
            if self._changing:
                raise LifecycleError("activation in progress")
            if self._closed:
                return
            self._closed=True
            gen=self._current
            gen.retired=True
            if gen.leases:
                self._retired.append(gen)
            else:
                self._dispose(gen)
