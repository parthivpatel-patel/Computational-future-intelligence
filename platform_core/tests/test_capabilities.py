from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
from itertools import permutations
import unittest

from platform_core.capabilities import (
    Capability, Dependency, Install, Registry, RegistryError, Remove,
    Replace, SetEnabled, StaleGeneration,
)

V1 = (1, 0, 0)
V2 = (2, 0, 0)
V3 = (3, 0, 0)


def cap(name, *, impl=None, version=V1, release=V1, enabled=True, deps=()):
    return Capability(name, impl or name, version, release, deps, enabled)


def need(name, minimum=V1, maximum=V2):
    return Dependency(name, minimum, maximum)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        self.data = cap("data.feed")
        self.consumer = cap("analysis", deps=(need("data.feed"),))

    def apply(self, *ops):
        return self.registry.apply(ops, expected_generation=self.registry.snapshot().generation)

    def pair(self):
        return self.apply(Install(self.consumer), Install(self.data))

    def reject(self, *ops):
        before = self.registry.snapshot()
        with self.assertRaises(RegistryError):
            self.apply(*ops)
        self.assertIs(self.registry.snapshot(), before)

    def test_install_order(self):
        s = self.pair()
        self.assertEqual(s.activation_order, ("data.feed", "analysis"))
        self.assertEqual(s.generation, 1)

    def test_missing_dependency(self):
        self.reject(Install(self.consumer))

    def test_missing_disabled_dependency(self):
        self.reject(Install(cap("analysis", enabled=False, deps=(need("data.feed"),))))

    def test_disabled_provider(self):
        self.reject(Install(self.consumer), Install(cap("data.feed", enabled=False)))

    def test_compatible_replacement(self):
        before = self.pair()
        after = self.apply(Replace(cap("data.feed", impl="vendor.alternative",
                                       version=(1, 2, 0), release=(7, 1, 0))))
        self.assertEqual(after.get("analysis"), before.get("analysis"))
        self.assertEqual(after.get("data.feed").implementation, "vendor.alternative")

    def test_incompatible_replacement(self):
        self.pair()
        self.reject(Replace(cap("data.feed", version=V2)))

    def test_atomic_upgrade(self):
        self.pair()
        s = self.apply(Replace(cap("data.feed", version=V2)),
                       Replace(cap("analysis", deps=(need("data.feed", V2, V3),))))
        self.assertEqual(s.get("data.feed").api_version, V2)
        self.assertEqual(s.generation, 2)

    def test_disable_dependency_rejected(self):
        self.pair()
        self.reject(SetEnabled("data.feed", False))

    def test_atomic_disable_enable(self):
        self.pair()
        s = self.apply(SetEnabled("data.feed", False), SetEnabled("analysis", False))
        self.assertEqual(s.activation_order, ())
        s = self.apply(SetEnabled("analysis", True), SetEnabled("data.feed", True))
        self.assertEqual(s.activation_order, ("data.feed", "analysis"))

    def test_remove_dependency_rejected(self):
        self.pair()
        self.reject(Remove("data.feed"))
        self.apply(SetEnabled("analysis", False))
        self.reject(Remove("data.feed"))

    def test_atomic_remove(self):
        self.pair()
        s = self.apply(Remove("data.feed"), Remove("analysis"))
        self.assertEqual(s.capabilities, ())

    def test_unrelated_removal(self):
        self.pair()
        self.apply(Install(cap("unrelated")))
        s = self.apply(Remove("unrelated"))
        self.assertEqual(s.activation_order, ("data.feed", "analysis"))

    def test_cycle(self):
        self.reject(Install(cap("a", deps=(need("b"),))),
                    Install(cap("b", deps=(need("a"),))))

    def test_disabled_cycle(self):
        self.reject(Install(cap("a", enabled=False, deps=(need("b"),))),
                    Install(cap("b", enabled=False, deps=(need("a"),))))

    def test_transitive_dependency(self):
        self.pair()
        self.apply(Install(cap("report", deps=(need("analysis"),))))
        self.reject(SetEnabled("analysis", False), SetEnabled("data.feed", False))

    def test_bad_batch_rolls_back(self):
        self.pair()
        self.reject(Install(cap("extra")), Remove("not.installed"))
        with self.assertRaises(KeyError):
            self.registry.snapshot().get("extra")

    def test_duplicate_install(self):
        self.pair()
        self.reject(Install(self.data))

    def test_replace_missing(self):
        self.reject(Replace(self.data))

    def test_noop(self):
        s = self.pair()
        self.assertIs(self.apply(), s)
        self.assertIs(self.apply(SetEnabled("analysis", True)), s)

    def test_snapshot_immutable(self):
        s = self.pair()
        with self.assertRaises(FrozenInstanceError):
            s.generation = 99
        self.apply(SetEnabled("analysis", False))
        self.assertTrue(s.get("analysis").enabled)

    def test_stale_generation(self):
        self.pair()
        with self.assertRaises(StaleGeneration):
            self.registry.apply([Remove("analysis")], expected_generation=0)

    def test_concurrent_compare_and_swap(self):
        def writer(name):
            try:
                self.registry.apply([Install(cap(name))], expected_generation=0)
                return True
            except StaleGeneration:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(writer, ["a", "b"]))
        self.assertEqual(sum(results), 1)
        self.assertEqual(self.registry.snapshot().generation, 1)

    def test_deterministic_graph(self):
        nodes = (self.data, self.consumer, cap("audit"))
        orders = set()
        for sequence in permutations(nodes):
            r = Registry()
            s = r.apply([Install(c) for c in sequence], expected_generation=0)
            orders.add(s.activation_order)
        self.assertEqual(len(orders), 1)

    def test_dependency_range_boundaries(self):
        d = need("data.feed", (1, 1, 0), V2)
        self.assertFalse(d.accepts(V1))
        self.assertTrue(d.accepts((1, 1, 0)))
        self.assertTrue(d.accepts((1, 99, 0)))
        self.assertFalse(d.accepts(V2))

    def test_invalid_descriptors(self):
        for version in ((True, 0, 0), (1, -1, 0), (1, 0), "1.0.0"):
            with self.subTest(version=version), self.assertRaises(RegistryError):
                cap("a", version=version)
        for name in ("", "A", "bad name", "a..b", "a/b"):
            with self.subTest(name=name), self.assertRaises(RegistryError):
                cap(name)
        with self.assertRaises(RegistryError):
            need("a", V2, V1)
        with self.assertRaises(RegistryError):
            cap("a", deps=(need("a"),))
        with self.assertRaises(RegistryError):
            cap("a", deps=(need("b"), need("b")))
        with self.assertRaises(RegistryError):
            cap("a", enabled=1)
        with self.assertRaises(RegistryError):
            cap("a", deps=[need("b")])

    def test_invalid_operations(self):
        self.pair()
        self.reject(object())
        self.reject(SetEnabled("analysis", 1))
        with self.assertRaises(RegistryError):
            self.registry.apply([], expected_generation=True)

    def test_dependency_order_canonical(self):
        a = cap("c", deps=(need("b"), need("a")))
        b = cap("c", deps=(need("a"), need("b")))
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
