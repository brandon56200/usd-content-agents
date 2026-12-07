"""Recovery preserves model budgets, pinned evidence, and measured failures."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import control as c
import host_views
import recover_run
import recovery as r
from test_harness import Fixture


class RecoveryTests(unittest.TestCase):
    def test_inconclusive_render_gets_one_separate_followup(self):
        f = Fixture(self.base)
        f.step()
        state = f.state
        last = state["history"][-1]
        last.update(failed=["shape"], missing_observation="Locked camera", evidence_kind="host_views")
        state.update(status="needs_observation", pending=None)
        seen = []
        def measure(root, folder, candidate, kind, need, brief, session):
            seen.append(folder.name)
            if folder.name.startswith("followup"):
                self.assertIn("clipped finish", need)
            return dict(assessment=dict(usable=False, outcome="unknown", finding="clipped finish"), files=[])
        with patch("recovery.measure", side_effect=measure):
            self.assertFalse(c.supply_evidence(f.root, state, None))
            self.assertFalse(c.supply_evidence(f.root, state, None))
        self.assertEqual(seen, ["supplement-host_views","followup-host_views"] * 2)
        self.assertEqual(state["status"], "needs_observation")

    def test_operator_retry_keeps_failed_gate_and_cannot_be_repeated(self):
        f = Fixture(self.base)
        while f.stages[f.state["stage"]]["id"] != "runtime":
            f.step()
        state = f.state
        h = dict(stage="runtime", attempt="attempts/mock", candidate=state["candidate"],
                 failed=["runtime.live"], instruction="Repair missing supported reading")
        state["history"].append(h)
        state.update(status="needs_decision", blocker=None)
        state["failures"]["runtime"] = 6
        c.save(f.root/"state.json", state)
        recover_run.migrate(f.root, state["revision"], "fix", "delivery_repair")
        after = f.state
        self.assertEqual(after["stage"], state["stage"])
        self.assertEqual(after["failures"], state["failures"])
        self.assertEqual(after["accepted"], state["accepted"])
        self.assertEqual(after["status"], "ready")
        after["status"] = "needs_decision"
        c.save(f.root/"state.json", after)
        with self.assertRaises(ValueError):
            recover_run.migrate(f.root,"fix","newer","delivery_repair")

    def test_structured_missing_observation_carries_the_requested_measurement(self):
        request = {"check":"native","need":"Fixed camera repeats","why":"The host GPU is required"}
        self.assertEqual(r.evidence_need(request),"native\nFixed camera repeats\nThe host GPU is required")
        self.assertEqual(r.evidence_need("held P4"),"held P4")
        with self.assertRaises(ValueError):
            r.evidence_need({"why":"GPU"})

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

    def test_runtime_review_receives_current_build_evidence_and_resumes(self):
        f = Fixture(self.base)
        while f.stages[f.state["stage"]]["id"] != "runtime":
            f.step()
        state = f.state
        state["supplementary_evidence"] = {"runtime":dict(kind="host_views",need="locked view",
                                                        files=[],candidate_sha256="previous build")}
        folder = c.issue(f.root, state, f.stages)
        def collect(root, output, candidate, kind, need, brief, session):
            output.mkdir()
            proof = output / "view.png"
            proof.write_bytes(b"fixture view")
            return dict(candidate_sha256=candidate["sha256"],files=[r.binding(root,proof)])
        def worker(req, role, room, brief):
            if role == "review":
                measurement = req["delivery_evidence"]
                self.assertEqual(measurement["candidate_sha256"],req["build"]["sha256"])
                r.check_bindings(f.root,measurement["files"])
            return f.session(req,role,room,brief)
        with patch("recovery.collect",side_effect=collect) as collector:
            f.interrupt = True
            with self.assertRaises(InterruptedError):
                c.run_attempt(f.root,folder,state,f.stages,session=worker,witness=f.witness)
            c.run_attempt(f.root,folder,f.state,f.stages,session=worker,witness=f.witness)
            self.assertEqual(collector.call_count,1)
        self.assertIn("runtime",f.state["accepted"])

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

    def test_blocked_delivery_builder_receives_host_capture_without_reissuing_attempt(self):
        for legacy in (False,True):
            with self.subTest(legacy=legacy):
                base=self.base/str(legacy)
                base.mkdir()
                f=Fixture(base)
                while f.stages[f.state["stage"]]["id"] != "runtime":
                    f.step()
                state=f.state
                folder=c.issue(f.root,state,f.stages)
                def worker(req,role,room,brief):
                    if role=="build" and "builder_views" not in req:
                        room.mkdir()
                        block=dict(kind="tool",need="OVRTX frames",why="missing GPU")
                        if not legacy:
                            block["evidence_kind"]="host_views"
                        rec=dict(candidate=state["candidate"]["path"],sha256=state["candidate"]["sha256"],blocked=block)
                        c.save(room/"answer.json",rec)
                        return rec
                    self.assertEqual(req["builder_views"]["candidate_sha256"],state["candidate"]["sha256"])
                    return f.session(req,role,room,brief)
                def collect(root,output,candidate,kind,need,brief,session):
                    self.assertEqual(candidate,state["candidate"])
                    self.assertIn("build-",need)
                    return dict(candidate_sha256=candidate["sha256"],files=[])
                with patch("recovery.collect",side_effect=collect) as capture:
                    c.run_attempt(f.root,folder,state,f.stages,session=worker,witness=f.witness)
                    if legacy:
                        self.assertEqual(state["status"],"needs_tool")
                        recover_run.migrate(f.root,state["revision"],"fix","builder_views")
                        state=f.state
                        state.update(status="ready",blocker=None)
                        c.run_attempt(f.root,folder,state,f.stages,session=worker,witness=f.witness)
                    self.assertEqual(capture.call_count,1)
                self.assertEqual(f.state["accepted"]["runtime"]["attempt"],folder.relative_to(f.root).as_posix())


class MatchedViewTests(unittest.TestCase):
    def test_named_device_must_own_the_daemon_pid(self):
        from unittest.mock import Mock
        backend = Mock()
        backend._daemon._proc.pid = 123
        backend._daemon._proc.poll.return_value = None
        xml = b"<nvidia_smi_log><driver_version>580</driver_version><gpu><product_name>L4</product_name><uuid>GPU-A</uuid><processes><process_info><pid>123</pid><type>G</type></process_info></processes></gpu></nvidia_smi_log>"
        with patch("subprocess.check_output", return_value=xml):
            self.assertEqual(host_views.renderer_device(backend)["uuid"], "GPU-A")
            backend._daemon._proc.pid = 124
            self.assertIsNone(host_views.renderer_device(backend))

    def test_negative_gain_applies_to_whole_relative_sequence(self):
        def produce(view, i, gain, probe):
            return dict(gain=gain,statistics=dict(peak=110,deviation=10,bright=0.02,clipped=0.003))
        self.assertEqual([r["gain"] for r in host_views.render_batch([{},{}],"matched",produce,-4)],[-4,-4])
        with self.assertRaises(ValueError):
            host_views.render_batch([{}],"authored",produce,-4)

    def test_dark_second_view_restarts_all_views_with_one_gain(self):
        calls = []
        def produce(view, i, gain, probe):
            calls.append((i,gain,probe))
            lit = (gain == 10 or (i == 0 and gain == 0))
            return dict(light_gain_ev=gain, statistics=dict(peak=160 if lit else 2,
                        deviation=22 if lit else 0.1, bright=0.04 if lit else 0, clipped=0))
        views = [dict(camera="/Cam",stage=n) for n in ("left","right")]
        rows = host_views.render_batch(views,"matched",produce)
        self.assertEqual([r["light_gain_ev"] for r in rows],[10,10])
        self.assertEqual(calls[-2:],[(0,10,False),(1,10,False)])
        calls.clear()
        with self.assertRaisesRegex(ValueError,"Blank host image"):
            host_views.render_batch(views,"authored",produce)
        self.assertEqual(calls,[(0,0,False),(1,0,False)])

    def test_bad_frame_cannot_become_evidence_when_calibration_fails(self):
        def black(*_):
            return dict(statistics=dict(peak=0,deviation=0,bright=0,clipped=0))
        with self.assertRaisesRegex(ValueError,"No readable"):
            host_views.render_batch([dict(camera="/Cam",stage="stock")],"matched",black)

    def test_long_native_study_keeps_all_frames_in_order(self):
        def good(view, i, gain, probe):
            return dict(i=i,statistics=dict(peak=200,deviation=50,bright=0.1,clipped=0))
        result = host_views.render_batch([{} for _ in range(46)],"authored",good)
        self.assertEqual([r["i"] for r in result],list(range(46)))
