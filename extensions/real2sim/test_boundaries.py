"""Tests of the renderer contract, worker preflight, run limits and learning recovery."""
import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import control
import knowledge
import native
from test_harness import Fixture
from test_support.fake_tools import visual


class BackendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.parent = self.root/"parent.usdz"
        self.parent.write_bytes(b"fixture parent")
        self.source = self.root/"candidate.usdz"
        self.source.write_bytes(b"fixture candidate")
        self.views = ["+x","-z"]
        self.folder = self.root/"visual"
        self.args = argparse.Namespace(output_dir=self.folder, usd=self.source, source_usd=self.parent,
                                       render_backend="remote", render_view=self.views, render_width=320, render_height=200)

    def test_command_against_pinned_upstream_arg_parser_without_starting_it(self):
        # Load only the two pure parser definitions from the actual fork. Importing the
        # full module would require all of NVIDIA's optional runtime dependencies.
        source = native.REPO/"agentic/packages/content_workflow_cli/content_workflow_cli/cli.py"
        body = ast.parse(source.read_bytes()).body
        funcs = [n for n in body if isinstance(n,ast.FunctionDef) and
                 n.name in {"_positive_int","_add_validate_produce_visual_args"}]
        namespace = {"argparse":argparse,"Path":Path}
        exec(compile(ast.Module(body=funcs,type_ignores=[]),str(source),"exec"),namespace)
        parser = argparse.ArgumentParser()
        namespace["_add_validate_produce_visual_args"](parser)
        def render(cmd, **kwargs):
            self.assertEqual(cmd[:3],["content-workflow-cli","validate","produce-canonical-visual-evidence"])
            args = parser.parse_args(cmd[3:])
            self.assertEqual((args.source_usd,args.usd),(self.parent,self.source))
            self.assertEqual((args.render_width,args.render_height),(320,200))
            self.assertEqual((args.render_backend,args.render_view),("remote",self.views))
            self.assertFalse(args.output_dir.exists())
            visual(args)
        brief=dict(render_backend="remote",render_views=self.views,render_width=320,render_height=200)
        request=dict(run=str(self.root),output=str(self.root),candidate={"path":self.parent.name})
        with patch.object(subprocess,"run",side_effect=render), patch.object(native,"revision",return_value="fixture"), \
             patch.object(native.usd_inventory,"inspect",return_value={"fixture":True}):
            report=native.witness(request,self.source,brief)
        self.assertEqual(report["status"],"completed")
        self.assertTrue(all((self.root/p).is_file() for p in report["proof"]))

    def test_canonical_bindings_reject_partial_views_and_foreign_files(self):
        visual(self.args)
        payload_path=self.folder/"canonical_visual_payload.json"
        for field,alternative in [
            ("render_responses",[]), ("backend_alias","ovrtx"), ("render_process_status","pending"),
            ("camera_records",None), ("images",None), ("dependency_closure_complete",False),
            ("dependencies",[{"path":"external.usda"}]), ("render_report",{"path":str(self.parent),"sha256":native.digest(self.parent)}),
        ]:
            with self.subTest(field=field):
                original=control.read(payload_path)
                changed={**original,field:alternative if alternative is not None else [original[field][0]]*2}
                control.save(payload_path,changed)
                try:
                    with self.assertRaises(ValueError):
                        native.canonical_files(self.folder,self.parent,self.source,"remote",self.views)
                finally:
                    control.save(payload_path,original)

    def test_timeout_and_nonzero_renderer_preserve_failed_evidence(self):
        for exc in (subprocess.TimeoutExpired("stub",1),subprocess.CalledProcessError(7,"stub")):
            with self.subTest(exc=type(exc)), patch.object(subprocess,"run",side_effect=exc), \
                 patch.object(native,"revision",return_value="fixture"):
                result=native.witness({"output":str(self.root),"run":str(self.root),"candidate":None},self.source,{})
                self.assertEqual(result["status"],"failed")
                self.assertEqual(result["candidate_sha256"],native.digest(self.source))
                self.assertIn("failed",(self.root/result["proof"][0]).read_text(encoding="utf-8"))

    def test_probe_checks_candidate_metric_identity_units_and_limit(self):
        key="baseline.shape"
        scripts=self.root/"probes"
        scripts.mkdir()
        # Echo a controlled instrument result through the real stdin/stdout protocol.
        (scripts/(key+".py")).write_text(
            "import json,sys\nr=json.load(sys.stdin)\nprint(json.dumps(r['parameters']))\n",encoding="utf-8")
        build={"candidate":self.source.name,"sha256":native.digest(self.source)}
        metric={"unit":"mm","name":"error","value":0.5}
        result={"status":"pass","candidate_sha256":build["sha256"],"finding":"synthetic gauge","measurement":metric}
        brief={"limits":{key:{"unit":"mm","name":"error","max":1}}}
        def measure(row):
            results,files=native.probe_results(self.root,self.root,build,{key:{"parameters":row}},brief)
            self.assertEqual(json.loads(files[0].read_text(encoding="utf-8")),row)
            return results[key]["status"]
        self.assertEqual(measure(result),"pass")
        self.assertEqual(measure(dict(result,measurement=dict(metric,value=2))),"fail")
        for bad in (dict(result,candidate_sha256="other"),dict(result,measurement=dict(metric,unit="m")),
                    dict(result,measurement=dict(metric,name="other")),dict(result,measurement=dict(metric,value=True))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                measure(bad)

    def test_doctor_checks_programs_skills_and_optional_probes(self):
        for play in control.read(native.KIT/"passes.json").values():
            for skill in play["skills"]:
                path = self.root/".agents/skills"/skill/"SKILL.md"
                path.parent.mkdir(parents=True,exist_ok=True)
                path.touch()
        pxr=SimpleNamespace(Usd=SimpleNamespace(GetVersion=lambda:(0,26,8)))
        with patch.object(native,"REPO",self.root), patch.object(sys,"platform","linux"), \
             patch.dict(sys.modules,{"pxr":pxr}), patch.object(native.shutil,"which",return_value="fixture"), \
             patch.object(subprocess,"run") as execute:
            native.doctor()
            self.assertEqual([c.args[0][-1] for c in execute.call_args_list],["--help"])
            execute.reset_mock()
            native.doctor(probe=True)
            self.assertEqual([c.args[0][:2] for c in execute.call_args_list],
                             [["content-workflow-cli","validate"],["content-workflow-cli","auth"],["usd-cli","render-probe"]])
            execute.reset_mock()
            path.unlink()
            with self.assertRaisesRegex(ValueError,"Missing upstream skill"):
                native.doctor()
            execute.assert_not_called()


class RecoveryTests(unittest.TestCase):
    def test_failed_film_retries_from_the_actual_asset(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Fixture(Path(tmp))
            while f.stages[f.state["stage"]]["id"]!="film":
                f.step()
            parent=f.state["candidate"]
            def reject_first(req,role,room,brief):
                record=f.session(req,role,room,brief)
                if role=="review":
                    record["checks"]["story"]["status"]="fail"
                return record
            state=f.state
            folder=control.issue(f.root,state,f.stages)
            control.run_attempt(f.root,folder,state,f.stages,session=reject_first,witness=f.witness)
            self.assertEqual(f.state["candidate"],parent)
            self.assertTrue(f.state["history"][-1]["candidate"]["path"].endswith(".zip"))
            f.step()
            self.assertEqual(f.state["status"],"complete")

    def test_legacy_pinned_policy_stops_repeat_review_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Fixture(Path(tmp))
            state=f.state
            state.pop("revision_handoffs")
            control.save(f.root/"state.json",state)
            f.step()
            def repeat(req,role,room,brief):
                record=f.session(req,role,room,brief)
                if role=="review":
                    record["checks"]["shape"]["status"]="fail"
                    record["dispositions"]["shape"]["status"]="open"
                return record
            for _ in range(2):
                state=f.state
                folder=control.issue(f.root,state,f.stages)
                control.run_attempt(f.root,folder,state,f.stages,session=repeat,witness=f.witness)
            self.assertEqual(f.state["status"],"needs_decision")
            self.assertEqual(f.state["failures"],{"baseline":2})
            self.assertIn("shape",f.state["open_findings"]["baseline"])

    def test_learning_recovery_after_journal_write_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Fixture(Path(tmp))
            while f.stages[f.state["stage"]]["id"]!="contact":
                f.step()
            with patch.object(knowledge,"refresh",side_effect=OSError("interrupted publication")):
                with self.assertRaisesRegex(OSError,"interrupted publication"):
                    f.step()
            self.assertTrue(f.state["knowledge_outbox"])
            knowledge.flush(f.root,f.state)
            knowledge.flush(f.root,f.state)
            self.assertIsNone(f.state["knowledge_outbox"])
            self.assertEqual(len(list((f.store/"events").glob("*.json"))),1)
            card=next(c for c in knowledge.retrieve(f.store,"contact","gauge") if c["title"]=="Fixture gauge test")
            self.assertEqual((card["specimens"],len(card["previous_tests"])),(1,1))
            self.assertTrue((f.store/"index.html").is_file())

    def test_batch_reports_terminal_runs_and_rejects_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            roots=[base/"a",base/"b"]
            for root in roots:
                root.mkdir()
                control.save(root/"state.json",dict(status="complete",stage=0,accepted={},candidate=None,failures={},
                                                     pending=None,phases={},open_findings={}))
                control.save(root/"workflow.json",{"stages":[]})
            cmd=[sys.executable,str(control.KIT/"batch.py")]
            ok=subprocess.run([*cmd,*map(str,roots),"--jobs","2"],capture_output=True,text=True,timeout=30)
            self.assertEqual(ok.returncode,0,ok.stderr)
            blocked=control.read(roots[1]/"state.json")
            control.save(roots[1]/"state.json",dict(blocked,status="needs_tool"))
            cp=subprocess.run([*cmd,*map(str,roots)],capture_output=True,text=True,timeout=30)
            self.assertEqual(cp.returncode,1,cp.stderr)
            self.assertIn("needs_tool",cp.stdout)
            dup=subprocess.run([*cmd,str(roots[0]),str(roots[0])],capture_output=True,text=True,timeout=30)
            self.assertEqual(dup.returncode,2)
