"""Recovery preserves model budgets, pinned evidence, and measured failures."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import control as c
import recover_run
import recovery as r
from test_harness import Fixture


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_receipt_patch_only_permitted_fields_and_owned_sources(self):
        room = self.base / "build"
        room.mkdir()
        proof = room / "solver.log"
        proof.write_text("measured")
        record = {"miscellaneous_findings":[dict(id="contact", finding="lost contact", source="our trace", proof=["build/solver.log"])]}
        fix = dict(source_kind="generated", source="build/solver.log", locator="step 42")
        corrected = r.apply_citations(record, {"contact":fix}, {}, self.base, room)
        self.assertEqual(corrected["miscellaneous_findings"][0]["source_kind"], "generated")
        self.assertEqual(record["miscellaneous_findings"][0]["source"], "our trace")
        for bad in (dict(fix, finding="passes"), dict(fix, source="other.log"), dict(fix, source_kind="observation")):
            with self.assertRaises(ValueError):
                r.apply_citations(record, {"contact":bad}, {}, self.base, room)

    def test_citation_repair_uses_original_build_and_can_resume_without_a_second_worker(self):
        room = self.base / "build"
        room.mkdir()
        data = room / "mesh"
        data.write_text("synthetic")
        rec = dict(candidate="build/mesh", sha256=c.digest(data), miscellaneous_findings=[
            dict(id="x", source="my output", proof=["build/mesh"])])
        c.save(room / "answer.json", rec)
        c.save(self.base / "observations.json", {})
        fix = dict(source_kind="generated",source="build/mesh",locator="face 2")
        def worker(req, role, *_):
            self.assertEqual(role, "citations")
            return {"citations":{"x":fix}}
        first = r.correct_citations(self.base, self.base, room, {}, rec, {}, worker)
        self.assertEqual(first, r.correct_citations(self.base, self.base, room, {}, rec, {}, None))
        data.write_text("changed")
        with self.assertRaises(ValueError):
            r.correct_citations(self.base, self.base, room, {}, rec, {}, None)

    def test_measurement_migration_and_forward_revision(self):
        f = Fixture(self.base)
        f.step()
        state = f.state
        folder = c.issue(f.root, state, f.stages)
        def worker(req, role, room, brief):
            rec = f.session(req, role, room, brief)
            if role == "review":
                rec["checks"]["shape"]["status"] = "unknown"
                rec["dispositions"]["shape"]["status"] = "unknown"
                rec["missing_observation"] = "Inspect registered side view"
            return rec
        c.run_attempt(f.root, folder, state, f.stages, session=worker, witness=f.witness)
        self.assertFalse(c.supply_evidence(f.root, state, None))
        before = c.digest(f.root / "state.json")
        old = state["revision"]
        self.assertEqual(recover_run.migrate(f.root, old, "fix", "host_views"), "migrated")
        state = f.state
        entry = state["checkout_upgrades"][-1]
        self.assertEqual(c.digest(f.root / entry["checkpoint"]), before)
        self.assertEqual(recover_run.migrate(f.root, old, "fix", "host_views"), "already migrated")
        result = dict(files=[],kind="host_views",need="fixed view",assessment=dict(usable=True,outcome="fail",finding="lip missing"))
        with patch("recovery.measure", return_value=result):
            self.assertTrue(c.supply_evidence(f.root, state, None))
            rev = c.issue(f.root, state, f.stages)
            self.assertEqual(c.read(rev / "request.json")["modeling_session"], "revision")
            c.run_attempt(f.root, rev, state, f.stages, session=f.session, witness=f.witness)
        self.assertEqual(state["stage"], 2)
        self.assertIn("supplement-host_views", state["miscellaneous_revisions"])
        self.assertIn("supplement-host_views", state["revision_handoffs"]["baseline"]["outstanding"])

    def test_solver_controls_and_synchronization(self):
        row = dict(selector="up", left_fork_m=0.1,right_fork_m=0.1,pallet_m=0.09,load_m=0.12,
                   wheels={k:dict(gap_m=0.001,normal_N=100) for k in ("front","rear")})
        rows = [dict(row,time_s=i,phase=phase) for i,phase in enumerate(("pickup","travel","release"))]
        trace = dict(candidate_sha256="abc",engine="fixture",units="SI",
                     trials={k:copy.deepcopy(rows) for k in ("loaded","neutral_pumping","no_fork_colliders")})
        path = self.base / "trace.json"
        c.save(path,trace)
        r.check_trace(path, "abc")
        with self.assertRaises(ValueError):
            r.check_trace(path,"different")
        del trace["trials"]["neutral_pumping"][1]["wheels"]["front"]
        c.save(path,trace)
        with self.assertRaises(ValueError):
            r.check_trace(path,"abc")
