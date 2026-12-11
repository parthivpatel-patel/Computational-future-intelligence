from datetime import datetime,timezone
import json
import unittest

from platform_core.research_workflow import (
    Step,Workflow,execute,ExpectedResearchFailure,
)

T=datetime(2026,1,1,tzinfo=timezone.utc)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow=Workflow((
            Step("validate","validator","validate",("test","challenge")),
            Step("test","tester","test",("observe",)),
            Step("observe","observer","observe"),
            Step("challenge","challenger","challenge",("test",)),
        ))
        self.handlers={
            "observer":lambda c:{"value":1},
            "tester":lambda c:{"value":c.dependencies["observe"]["value"]+1},
            "challenger":lambda c:{"challenge":"fixture"},
            "validator":lambda c:{"accepted":False},
        }

    def run_workflow(self,**changes):
        args=dict(workflow=self.workflow,handlers=self.handlers,cutoff=T)
        return execute(**(args|changes))

    def test_order_and_no_publication_authority(self):
        r=self.run_workflow()
        self.assertEqual([s.step_id for s in r.steps],["observe","test","challenge","validate"])
        self.assertTrue(r.complete)
        self.assertFalse(r.publication_authorized)
        self.assertEqual(json.loads(r.steps[1].output_json),{"value":2})
        self.assertEqual(r,self.run_workflow())

    def test_abstention_blocks_descendants(self):
        def fail(c):
            raise ExpectedResearchFailure("private details")
        self.handlers["tester"]=fail
        r=self.run_workflow()
        self.assertEqual([s.status for s in r.steps],["completed","abstained","blocked","blocked"])
        self.assertNotIn("private details",repr(r))

    def test_budget(self):
        r=self.run_workflow(max_steps=1)
        self.assertFalse(r.complete)
        self.assertEqual(r.steps[1].reason,"step_budget")

    def test_invalid_output(self):
        for value in ({"value":float("nan")},{"value":"x"*70000},{1:"coerced"},["not object"]):
            self.handlers["tester"]=lambda c:value
            self.assertEqual(self.run_workflow().steps[1].status,"failed")

    def test_mutation_does_not_modify_prior_outputs(self):
        def mutate(c):
            c.dependencies["observe"]["value"]=99
            return {"value":99}
        self.handlers["tester"]=mutate
        r=self.run_workflow()
        self.assertEqual(json.loads(r.steps[0].output_json),{"value":1})

    def test_cycle_missing_dependency_and_unregistered(self):
        for workflow in (Workflow((Step("a","observer","observe",("b",)),
                                   Step("b","observer","observe",("a",)))),
                         Workflow((Step("a","observer","observe",("missing",)),)),
                         Workflow((Step("a","missing","observe"),))):
            with self.assertRaises(ValueError):
                self.run_workflow(workflow=workflow)

    def test_unexpected_failure_propagates(self):
        def fail(c):
            raise RuntimeError("host fault")
        self.handlers["tester"]=fail
        with self.assertRaises(RuntimeError):
            self.run_workflow()


if __name__=="__main__":
    unittest.main()
