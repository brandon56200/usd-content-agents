"""Offline orchestration tests. Simulated sessions and renderers never call a provider."""
from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

import control as c
import knowledge
import native


class Fixture:
    def __init__(self, base, asset_only=False, probe=False):
        self.root = base / "run"
        self.store = base / "library"
        src = base / "incoming"
        src.mkdir()
        (src/"observation.txt").write_text("Synthetic fixture input", encoding="utf-8")
        brief = c.read(c.KIT/"examples/wrench.json")
        brief.update(limits={}, specimen_id="control-fixture")
        if probe:
            brief["probes"]={"baseline.shape":{"script":"gauge.py"}}
            (base/"gauge.py").write_text(
                "import json, sys, hashlib\nfrom pathlib import Path\nr=json.load(sys.stdin)\n"
                "p=Path(r['candidate'])\nsha=hashlib.sha256(p.read_bytes()).hexdigest()\n"
                "bad='registration' in p.as_posix()\n"
                "print(json.dumps(dict(status='fail' if bad else 'pass',candidate_sha256=sha,finding='fixture gauge')))",
                encoding="utf-8")
        b = base/"brief.json"
        c.save(b,brief)
        c.init(Namespace(run=self.root, inputs=src, brief=b, asset_only=asset_only,
                         knowledge_store=self.store, playbook=None, probe_dir=base if probe else None))
        self.stages=c.read(self.root/"workflow.json")["stages"]
        self.calls=[]
        self.rewind=False
        self.bad_disposition=False
        self.interrupt=False
        self.block=False
        self.bad_native=False

    @property
    def state(self):
        return c.read(self.root/"state.json")

    def witness(self, req, candidate, brief):
        self.calls.append((req["stage"],"native"))
        folder=Path(req["output"])
        p=folder/"fixture-render.txt"
        p.write_text("Simulated native render",encoding="utf-8")
        return dict(status="failed" if self.bad_native else "completed", candidate_sha256=c.digest(candidate),
                    revision=req["upstream_revision"],proof=[p.name])

    def session(self,req,role,room,brief):
        self.calls.append((req["stage"],role))
        room.mkdir()
        folder=Path(req["output"])
        p=room/"test.txt"
        p.write_text("Synthetic proof from "+role,encoding="utf-8")
        proof=[p.relative_to(folder).as_posix()]
        keys=req["checks"]
        source="inputs/observation.txt"
        if role=="scout":
            issues=[dict(id=k,check=k,action="verify",source=source,locator="line 1",symptom="test",alternative="different cause",
                         intervention="synthetic input",negative_control="remove input",proof=proof) for k in keys]
            for key,old in req["open_findings"].get(req["stage"],{}).items():
                if key not in keys:
                    issues.append(dict(issues[0],id=key,check=old["check"] or next(iter(keys)),action="revise"))
            coverage=[dict(check=k,region=k,source=source,locator="line 1",result="inspected",
                           finding_ids=[f["id"] for f in issues if f["check"]==k]) for k in keys]
            return dict(stage=req["stage"],attempt=folder.name,parent_sha256=req["candidate"]["sha256"],findings=issues,coverage=coverage)
        if role=="build":
            if req["stage"]=="intake":
                candidate=room/"ledger.json"
                c.save(candidate,{"test":True})
            elif req["stage"]=="film":
                candidate=room/"delivery.zip"
                with zipfile.ZipFile(candidate,"w") as z:
                    z.write(self.root/req["candidate"]["path"],"asset.usdz")
            else:
                candidate=room/"asset.usdz"
                with zipfile.ZipFile(candidate,"w") as z:
                    z.writestr("asset.usda",'#usda 1.0\ndef Xform "Fixture" {}\n')
            return dict(builder="fixture-builder",candidate=candidate.relative_to(self.root).as_posix(),
                        sha256=c.digest(candidate),reproduction="fixture",editable=[p.relative_to(self.root).as_posix()],
                        techniques_used=[],revision_responses={k:dict(status="changed",reason="fixture") for k in req.get("revision_list",{})})
        if self.interrupt:
            self.interrupt=False
            raise InterruptedError("simulated lost reviewer process")
        if self.block:
            return {"blocked":{"kind":"observation","need":"a measured fit","why":"no known dimension"}}
        checks={k:dict(status="pass",finding="synthetic",sources=[source],proof=proof) for k in keys}
        disp={f["id"]:dict(status="verified",finding="exercised",proof=proof) for f in req.get("scout",{}).get("findings",[])}
        review=dict(stage=req["stage"],attempt=folder.name,reviewer="fixture-review",sha256=req["build"]["sha256"],
                    checks=checks,residuals=[],regressions={k:dict(status="pass",reason="rechecked",proof=proof)
                        for k in req["accepted"]},dispositions=disp,coverage=deepcopy(req.get("scout",{}).get("coverage",[])),
                    additional_findings=[],learning=dict(note="Synthetic evidence",observations=[]))
        if self.rewind and req["stage"]=="placement" and not self.state["failures"]:
            checks["sweep"]["status"]="fail"
            disp["sweep"]["status"]="open"
            review["regressions"]["affordance"]["status"]="fail"
            review.update(repair_stage="affordance",repair_instruction="Repair the follower before retesting clearance")
        if self.bad_disposition and "scout" in req:
            disp.pop(next(iter(disp)))
        if req["stage"]=="contact":
            review["learning"]["observations"].append(dict(new=dict(title="Fixture gauge test",tags=["gauge"],
                trigger="ambiguous fit",method="apply fixture",verify="reverse approach",limits="synthetic"),
                check="profiles",outcome="helped",finding="synthetic only",proof=proof))
        return review

    def step(self):
        state=self.state
        folder=c.issue(self.root,state,self.stages)
        result=c.run_attempt(self.root,folder,state,self.stages,session=self.session,witness=self.witness)
        knowledge.flush(self.root,state)
        return result


class HarnessTests(unittest.TestCase):
    def test_full_loop_repairs_regression_in_current_pass_and_teaches(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Fixture(Path(tmp))
            f.rewind=True
            for _ in range(18):
                f.step()
                if f.state["status"]!="ready":
                    break
            self.assertEqual(f.state["status"],"complete")
            self.assertEqual(f.state["failures"],{"placement":1})
            self.assertEqual(f.state["open_findings"],{})
            self.assertEqual([stage for stage,role in f.calls if role=="native"],
                             [*native.PASSES[:5],*native.PASSES[4:]])
            second=[h for h in f.state["history"] if h["stage"]=="placement"][-1]
            self.assertIn("sweep",c.read(f.root/second["attempt"]/"request.json")["open_findings"]["placement"])
            self.assertIn("regression-affordance-placement",c.read(f.root/second["attempt"]/"revision-list.json"))
            self.assertEqual(f.state["miscellaneous_revisions"],{})
            self.assertTrue(any(x["title"]=="Fixture gauge test" for x in knowledge.retrieve(f.store,"contact","gauge")))
            self.assertTrue(zipfile.is_zipfile(f.root/f.state["candidate"]["path"]))

    def test_resume_does_not_rebuild_or_rerender_and_checks_proof(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Fixture(Path(tmp),asset_only=True)
            self.assertEqual([s["id"] for s in f.stages],["intake",*native.PASSES])
            f.step()
            f.interrupt=True
            with self.assertRaises(InterruptedError):
                f.step()
            self.assertEqual(set(f.state["phases"]),{"scout","build","native"})
            f.step()
            self.assertEqual(f.calls.count(("baseline","build")),1)
            self.assertEqual(f.calls.count(("baseline","native")),1)
            attempt=f.root/f.state["accepted"]["baseline"]["attempt"]
            (attempt/"fixture-render.txt").write_text("changed",encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"changed"):
                f.step()

    def test_no_disposition_or_failed_native_cannot_pass(self):
        for switch in ("bad_disposition","bad_native"):
            with self.subTest(switch=switch), tempfile.TemporaryDirectory() as tmp:
                f=Fixture(Path(tmp))
                f.step()
                setattr(f,switch,True)
                self.assertIsNone(f.step())
                self.assertEqual(f.state["status"],"needs_decision")
                self.assertNotIn("baseline",f.state["accepted"])

    def test_evidence_gap_stops_before_next_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Fixture(Path(tmp))
            f.block=True
            self.assertIsNone(f.step())
            self.assertEqual(f.state["status"],"needs_observation")
            self.assertEqual(f.state["blocker"]["need"],"a measured fit")

    def test_failed_earlier_probe_enters_current_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Fixture(Path(tmp),probe=True)
            for _ in range(3):
                f.step()
            self.assertEqual(f.state["history"][-1]["failed"],["baseline.shape"])
            self.assertEqual(f.state["history"][-1]["route"],"registration")
            self.assertEqual(set(f.state["accepted"]),{"intake","baseline"})
            self.assertIn("audit-baseline-shape",f.state["miscellaneous_revisions"])
            req=c.read(c.issue(f.root,f.state,f.stages)/"request.json")
            self.assertEqual((req["stage"],req["modeling_session"]),("registration","revision"))

    def test_real_console_entrypoint(self):
        cli=native.REPO/"agentic/packages/content_workflow_cli"
        code="import sys;sys.path.insert(0,sys.argv[1]);from content_workflow_cli.entrypoint import main;sys.exit(main(['real2sim','passes']))"
        result=subprocess.run([sys.executable,"-c",code,str(cli)],capture_output=True,text=True,check=True)
        for i,k in enumerate(native.PASSES,1):
            self.assertIn(f"{i}. {k}",result.stdout)

    def test_native_payload_must_match_current_package_and_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            candidate=root/"candidate.usdz"
            candidate.write_bytes(b"test only")
            visual=root/"visual"
            visual.mkdir()
            p=visual/"test.png"
            p.write_bytes(b"fixture")
            binding={"path":str(p),"sha256":c.digest(p)}
            identity={"path":str(candidate),"sha256":c.digest(candidate)}
            payload=dict(schema_version="content-agent-workflows.canonical-visual-evidence-payload.v2",
                         render_process_status="completed",dependency_closure_complete=True,source=identity,
                         post_mutation_output=identity,render_metadata={"views":["+x"]},backend_alias="ovrtx",
                         dependencies=[],images=[binding],camera_records=[binding],render_responses=[binding],
                         render_report=binding,usd_cli_command_receipt=binding,usd_cli_receipt_checkpoint=binding)
            c.save(visual/"canonical_visual_payload.json",payload)
            self.assertTrue(native.canonical_files(visual,candidate,candidate,"ovrtx",["+x"]))
            candidate.write_bytes(b"substituted")
            with self.assertRaisesRegex(ValueError,"different"):
                native.canonical_files(visual,candidate,candidate,"ovrtx",["+x"])
            candidate.write_bytes(b"test only")
            p.write_bytes(b"substituted")
            with self.assertRaisesRegex(ValueError,"changed"):
                native.canonical_files(visual,candidate,candidate,"ovrtx",["+x"])


if __name__ == "__main__":
    unittest.main()
