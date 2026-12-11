import unittest
from platform_core.capabilities import Capability, Dependency, Install, Registry, Replace, SetEnabled
from platform_core.lifecycle import Runtime, LifecycleError

V=(1,0,0)
V2=(1,1,0)


class Instance:
    def __init__(self,name,log,healthy=True,fail_close=False):
        self.name=name
        self.log=log
        self.ok=healthy
        self.fail_close=fail_close
        self.closed=False

    def healthy(self):
        return self.ok

    def close(self):
        if self.fail_close:
            self.fail_close=False
            raise RuntimeError("fixture")
        self.closed=True
        self.log.append(("close",self.name))


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.log=[]
        self.r=Registry()
        self.a=Capability("a","fixture.a",V,V,enabled=True)
        self.b=Capability("b","fixture.b",V,V,
            (Dependency("a",V,(2,0,0)),),True)
        self.first=self.r.apply([Install(self.a),Install(self.b)],expected_generation=0)
        def create(spec,deps):
            self.log.append(("start",spec.name,tuple(deps)))
            return Instance(spec.name,self.log)
        self.factories={("fixture.a",V):create,("fixture.b",V):create,
                        ("fixture.a",V2):create}
        self.runtime=Runtime(self.factories)
        self.addCleanup(self.runtime.close)

    def second(self):
        return self.r.apply([Replace(Capability("a","fixture.a",V,V2,enabled=True))],
                            expected_generation=1)

    def test_dependency_order_and_reverse_close(self):
        self.runtime.activate(self.first,expected_generation=0)
        self.assertEqual(self.log,[("start","a",()),("start","b",("a",))])
        self.runtime.close()
        self.assertEqual(self.log[-2:],[("close","b"),("close","a")])

    def test_old_lease_drains_after_new_generation_published(self):
        self.runtime.activate(self.first,expected_generation=0)
        with self.runtime.lease("a") as old:
            self.runtime.activate(self.second(),expected_generation=1)
            with self.runtime.lease("a") as new:
                self.assertIsNot(old,new)
                self.assertFalse(old.closed)
            self.assertFalse(old.closed)
        self.assertTrue(old.closed)

    def test_unhealthy_stage_rolls_back(self):
        self.factories[("fixture.a",V2)]=lambda *a:Instance("bad",self.log,False)
        runtime=Runtime(self.factories)
        self.addCleanup(runtime.close)
        runtime.activate(self.first,expected_generation=0)
        with self.assertRaises(LifecycleError):
            runtime.activate(self.second(),expected_generation=1)
        self.assertEqual(runtime.snapshot(),self.first)
        self.assertIn(("close","bad"),self.log)

    def test_stale_generation_rejected(self):
        self.runtime.activate(self.first,expected_generation=0)
        with self.assertRaises(LifecycleError):
            self.runtime.activate(self.second(),expected_generation=0)

    def test_missing_factory_cleans_staged(self):
        runtime=Runtime({("fixture.a",V):self.factories[("fixture.a",V)]})
        with self.assertRaises(LifecycleError):
            runtime.activate(self.first,expected_generation=0)
        self.assertEqual(runtime.snapshot().generation,0)
        self.assertEqual(self.log[-1],("close","a"))

    def test_cleanup_failure_blocks_replacement_until_retry(self):
        self.factories[("fixture.a",V)]=lambda *a:Instance("a",self.log,fail_close=True)
        runtime=Runtime(self.factories)
        self.addCleanup(runtime.close)
        runtime.activate(self.first,expected_generation=0)
        runtime.activate(self.second(),expected_generation=1)
        self.assertEqual(runtime.cleanup_failures(),((1,"a"),))
        self.assertEqual(runtime.retry_cleanup(),())

    def test_close_drains_lease(self):
        self.runtime.activate(self.first,expected_generation=0)
        with self.runtime.lease("b") as old:
            self.runtime.close()
            self.assertFalse(old.closed)
            with self.assertRaises(LifecycleError):
                with self.runtime.lease("b"):
                    pass
        self.assertTrue(old.closed)

    def test_disable(self):
        self.runtime.activate(self.first,expected_generation=0)
        next_snapshot=self.r.apply([SetEnabled("a",False),SetEnabled("b",False)],
                                   expected_generation=1)
        self.runtime.activate(next_snapshot,expected_generation=1)
        with self.assertRaises(LifecycleError):
            with self.runtime.lease("a"):
                pass


if __name__=="__main__":
    unittest.main()
