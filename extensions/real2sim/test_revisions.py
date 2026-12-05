"""Exercise the one-session policy across persisted stage decisions."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import control
from test_harness import Fixture


class RevisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.f = Fixture(Path(tmp.name))
        self.f.step()

    def step(self, change):
        state = self.f.state
        folder = control.issue(self.f.root, state, self.f.stages)
        def worker(request, role, room, brief):
            record = self.f.session(request, role, room, brief)
            change(request, role, record)
            return record
        return control.run_attempt(self.f.root, folder, state, self.f.stages, session=worker, witness=self.f.witness)

    @staticmethod
    def add_defects(record, names):
        check = record["checks"]["shape"]
        check["status"] = "fail"
        region = next(r for r in record["coverage"] if r["check"] == "shape")
        for name in names:
            record["additional_findings"].append(dict(id=name, check="shape", source=check["sources"][0],
                locator="source photo, "+name, symptom="missing "+name, intervention="restore "+name,
                negative_control="keep the neighboring opening", proof=check["proof"]))
            region["finding_ids"].append(name)

    def first_review(self, request, role, record):
        if role == "review":
            self.add_defects(record, ["left-guard", "right-guard"])
            record["checks"]["package"]["status"] = "fail"
            record["dispositions"]["package"]["status"] = "open"

    def test_multiple_same_check_and_late_scout_discovery_share_one_session(self):
        self.step(self.first_review)
        self.assertEqual(set(self.f.state["open_findings"]["baseline"]), {"left-guard","right-guard","package"})
        expected = {"left-guard", "right-guard", "package", "first_action"}
        def revision(req, role, record):
            self.assertEqual(req["modeling_session"], "revision")
            if role == "scout":
                next(f for f in record["findings"] if f["id"] == "first_action")["action"] = "revise"
            else:
                self.assertEqual(set(req["revision_list"]), expected)
                self.assertEqual(control.read(Path(req["output"])/"revision-list.json"), req["revision_list"])
        self.step(revision)
        state = self.f.state
        self.assertIn("baseline", state["accepted"])
        self.assertEqual(state["open_findings"], {})
        self.assertEqual(len(state["revision_sessions"]), 1)
        self.assertEqual(self.f.calls.count(("baseline","build")), 2)  # initial + one revision
        self.assertEqual(self.f.calls.count(("baseline","review")), 1)
        handoff = control.read(self.f.root/state["revision_handoffs"]["baseline"]["receipt"])
        self.assertEqual(set(handoff["revision_responses"]), expected)
        self.assertEqual(handoff["candidate"], state["candidate"])

    def test_revision_hands_unresolved_items_to_next_pass_without_another_review(self):
        self.step(self.first_review)
        def revised(req, role, record):
            self.assertNotEqual(role,"review")
            if role == "build":
                record["revision_responses"]["right-guard"] = dict(status="unresolved", reason="Occluded flange")
        self.step(revised)
        state = self.f.state
        folder = control.issue(self.f.root, state, self.f.stages)
        req = control.read(folder/"request.json")
        self.assertEqual(req["stage"],"registration")
        entry = req["prior_revision_handoffs"]["baseline"]
        self.assertEqual(entry["outstanding"], ["right-guard"])
        self.assertEqual(control.read(self.f.root/entry["receipt"])["residuals"]["right-guard"]["reason"],"Occluded flange")
        self.assertFalse((self.f.root/state["accepted"]["baseline"]["attempt"]/"review.json").exists())

    def test_failed_revision_render_retries_only_renderer_before_handoff(self):
        self.step(self.first_review)
        self.f.bad_native=True
        self.f.step()
        state=self.f.state
        self.assertEqual(state["status"],"needs_tool")
        self.assertNotIn("baseline",state["accepted"])
        self.assertNotIn("native",state["phases"])
        self.f.bad_native=False
        control.save(self.f.root/"state.json",dict(state,status="ready"))
        self.f.step()
        self.assertEqual(self.f.calls.count(("baseline","build")),2)
        self.assertEqual(self.f.calls.count(("baseline","review")),1)
        self.assertIn("baseline",self.f.state["accepted"])

    def test_failed_independent_measurement_stops_the_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.f = Fixture(Path(tmp), probe=True)
            self.f.step()
            self.step(self.first_review)
            measure = control.native.probe_results
            def fail_measurement(*args):
                rows, files = measure(*args)
                rows["baseline.shape"]["status"] = "fail"
                return rows, files
            with patch.object(control.native,"probe_results",side_effect=fail_measurement):
                self.f.step()
            state = self.f.state
            self.assertEqual(state["blocker"]["kind"],"measurement")
            self.assertNotIn("baseline",state["accepted"])
            self.assertEqual(self.f.calls.count(("baseline","review")),1)

    def test_passing_span_probe_cannot_replace_failed_visual_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.f = Fixture(Path(tmp), probe=True)
            self.f.step()
            h = self.step(self.first_review)
            instrument = control.read(self.f.root/h["attempt"]/"probes.json")["baseline.shape"]
            self.assertEqual(instrument["status"], "pass")
            opened = self.f.state["open_findings"]["baseline"]
            self.assertEqual(opened["left-guard"]["finding"], "missing left-guard")
            self.assertEqual(opened["right-guard"]["finding"], "missing right-guard")
            self.assertNotIn("audit-baseline-shape", opened)

    def test_incomplete_builder_receipt_does_not_launch_a_second_revision(self):
        self.step(self.first_review)
        self.step(lambda req, role, record: record["revision_responses"].pop("right-guard") if role == "build" else None)
        self.assertEqual(self.f.state["blocker"]["kind"], "receipt")
        self.assertEqual(self.f.calls.count(("baseline","build")), 2)

    def test_review_must_cover_all_scouted_regions(self):
        def omit(req, role, record):
            if role == "scout":
                row = next(r for r in record["coverage"] if r["check"] == "shape")
                record["coverage"].append(dict(row, region="back face", finding_ids=[]))
            elif role == "review":
                record["coverage"].pop()
        self.step(omit)
        self.assertIn("scouted region", self.f.state["blocker"]["need"])
        self.assertNotIn("baseline", self.f.state["accepted"])

    def test_later_regression_with_spent_baseline_revision_uses_registration_slot(self):
        self.step(self.first_review)
        self.f.step()
        accepted = self.f.state["accepted"]["baseline"]
        def review(req,role,record):
            if role=="review":
                self.add_misc(record,"bracket")
                record["regressions"]["baseline"].update(status="fail",reason="Bracket crosses the crossmember",
                                                         finding_ids=["bracket"])
                record["repair_stage"]="baseline"
        self.step(review)
        state=self.f.state
        self.assertEqual(state["status"],"ready")
        self.assertEqual(state["accepted"]["baseline"],accepted)
        self.assertEqual(state["history"][-1]["route"],"registration")
        self.assertIn("baseline",state["miscellaneous_revisions"]["bracket"]["regressions"])
        def fixed(req,role,record):
            if role=="build":
                self.assertEqual(set(req["revision_list"]),{"bracket"})
                self.assertEqual(req["modeling_session"],"revision")
        self.step(fixed)
        self.assertEqual(self.f.state["stage"],3)
        self.assertEqual(self.f.state["accepted"]["baseline"],accepted)
        self.assertEqual(self.f.state["miscellaneous_revisions"],{})

    @staticmethod
    def add_misc(record,key):
        evidence=next(iter(record["checks"].values()))["proof"]
        record["miscellaneous_findings"]=[dict(id=key,finding="Misplaced fixture",intervention="Align it",
            source="inputs/observation.txt",locator="photo 1",proof=evidence)]

    def test_optional_finding_travels_to_next_build_then_delivery(self):
        self.step(lambda q,role,r: self.add_misc(r,"fixture") if role=="review" else None)
        self.assertEqual(self.f.state["stage"],2)
        def defer(req,role,record):
            if role=="build":
                self.assertIn("fixture",req["revision_list"])
                record["revision_responses"]["fixture"]=dict(status="unresolved",reason="Needs a clearer view")
        for _ in range(10):
            self.step(defer)
            if self.f.state["status"]=="complete":
                break
        self.assertEqual(self.f.state["status"],"complete")
        self.assertEqual(self.f.state["miscellaneous_revisions"]["fixture"]["last_reason"],"Needs a clearer view")

    def test_interrupted_revision_recovers_existing_answer_without_another_build(self):
        self.step(self.first_review)
        state = self.f.state
        folder = control.issue(self.f.root, state, self.f.stages)
        def interrupt(request, role, room, brief):
            record = self.f.session(request, role, room, brief)
            if role == "build":
                control.save(room/"answer.json", record)
                raise InterruptedError("after answer was written")
            return record
        with self.assertRaises(InterruptedError):
            control.run_attempt(self.f.root, folder, state, self.f.stages, session=interrupt, witness=self.f.witness)
        self.f.step()
        self.assertIn("baseline", self.f.state["accepted"])
        self.assertEqual(self.f.calls.count(("baseline","build")), 2)
