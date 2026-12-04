"""Functional tests of the public command, persisted runs and subprocess protocols."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import control
import native
from test_harness import Fixture


class OfflineCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "résumé run"
        self.src = self.base / "references"
        self.src.mkdir()
        (self.src/"sample.txt").write_text("Synthetic reference", encoding="utf-8")
        self.store = self.base / "shared library"
        self.brief = control.read(control.KIT/"examples/wrench.json")
        self.brief.update(model="fixture-model", reasoning_effort="high", limits={})

    def cli(self, *args):
        with patch.object(sys, "argv", ["real2sim", *map(str,args)]), contextlib.redirect_stdout(io.StringIO()) as out:
            rc = control.main()
        return rc or 0, out.getvalue()

    def init(self, *flags):
        path = self.base/"brief.json"
        control.save(path, self.brief)
        return self.cli("init", self.root, "--inputs", self.src, "--brief", path, "--knowledge-store", self.store, *flags)

    def test_cli_to_release_with_real_processes_and_restart(self):
        self.init()
        _, first = self.cli("next", self.root)
        self.assertEqual(first, self.cli("next", self.root)[1])
        calls = []
        execute = subprocess.run
        def offline(argv, *args, **kwargs):
            if argv[0] == "git" and argv[1:] == ["rev-parse","HEAD"]:
                return execute(argv,*args,**kwargs)
            if argv[0] not in ("codex","content-workflow-cli"):
                self.fail(f"Unexpected external call: {argv}")
            calls.append(argv)
            return execute([sys.executable, str(control.KIT/"test_support/fake_tools.py"), *argv],*args,**kwargs)

        with patch.object(native, "doctor"), patch.object(subprocess, "run", side_effect=offline), \
             patch.object(native.usd_inventory, "inspect", return_value={"fixture": True}):
            self.assertEqual(self.cli("run", self.root, "--steps", 2)[0], 0)
            status = json.loads(self.cli("status", self.root)[1])
            self.assertEqual(status["accepted_passes"], ["baseline"])
            self.assertEqual(self.cli("resume", self.root)[0], 0)
        status = json.loads(self.cli("status", self.root)[1])
        self.assertEqual(status["status"],"complete")
        self.assertEqual(status["accepted_passes"],list(native.PASSES))
        self.assertEqual(sum(c[0]=="codex" for c in calls),32)
        producers = [c for c in calls if c[0]=="content-workflow-cli"]
        self.assertEqual(len(producers),8)
        for i,cmd in enumerate(producers):
            path = Path(cmd[cmd.index("--source-usd")+1])
            previous = producers[max(0,i-1)]
            self.assertEqual(path,Path(previous[previous.index("--usd")+1]))
        delivery = self.root/status["candidate"]["path"]
        self.assertEqual(control.digest(delivery),status["candidate"]["sha256"])
        with zipfile.ZipFile(delivery) as bundle:
            self.assertEqual(bundle.read("asset.usdz"),(self.root/status["asset"]).read_bytes())

    def test_examples_initialize_and_freeze_each_stage(self):
        for example in sorted((control.KIT/"examples").glob("*.json")):
            with self.subTest(example=example.name):
                self.root = self.base/example.stem
                self.brief = control.read(example)
                self.init("--asset-only")
                self.assertEqual([s["id"] for s in control.read(self.root/"workflow.json")["stages"]],
                                 ["intake", *native.PASSES])
                path = Path(self.cli("next",self.root)[1].strip())
                self.assertEqual(control.read(path)["stage"],"intake")
                (self.root/"prompts/AUDIT.md").write_text("changed",encoding="utf-8")
                with self.assertRaisesRegex(ValueError,"changed"):
                    self.cli("next",self.root)

    def test_invalid_briefs_stop_before_creating_run(self):
        cases = [
            {"worker_timeout_s": True}, {"max_repairs": 1.5}, {"render_views":["+x","+x"]},
            {"limits":{"baseline.shape":{"unit":"mm","name":"span","max":True}}},
            {"probes":[]}, {"model":{"name":"broken"}}, {"stage_witnesses":{"unknown":"bad stage"}},
        ]
        for i,change in enumerate(cases):
            self.root=self.base/f"invalid-{i}"
            with self.subTest(change=change), patch.dict(self.brief,change):
                with self.assertRaises(ValueError):
                    self.init()
                self.assertFalse(self.root.exists())

    def test_cli_error_exit_from_outside_checkout(self):
        entry = native.REPO/"agentic/packages/content_workflow_cli"
        code = ("import sys;sys.path.insert(0,sys.argv[1]);"
                "from content_workflow_cli.entrypoint import main;sys.exit(main(sys.argv[2:]))")
        for action in (["real2sim","status",str(self.root)],["real2sim","bad-action"]):
            cp = subprocess.run([sys.executable,"-c",code,str(entry),*action],cwd=self.base,
                                capture_output=True, text=True, timeout=30)
            self.assertNotEqual(cp.returncode,0)
            self.assertNotIn("Traceback",cp.stderr)

    def test_lock_rejects_second_writer_then_releases(self):
        self.init()
        with control.lock(self.root):
            with self.assertRaises(OSError):
                self.cli("next",self.root)
        self.assertEqual(self.cli("next",self.root)[0],0)

    def test_tool_block_resume_reruns_failed_render_only(self):
        f = Fixture(self.base)
        f.step()
        f.bad_native = True
        def session(req,role,room,brief):
            if role=="review" and req["native"]["status"]=="failed":
                return {"blocked":{"kind":"tool","need":"renderer ready","why":"required views unavailable"}}
            return f.session(req,role,room,brief)
        production = control.run_attempt
        def attempt(*args):
            return production(*args,session=session,witness=f.witness)
        with patch.object(native,"doctor"), patch.object(control,"run_attempt",side_effect=attempt):
            self.assertEqual(self.cli("run",f.root,"--steps",1)[0],3)
            self.assertEqual(f.state["status"],"needs_tool")
            self.assertEqual(set(f.state["phases"]),{"scout","build"})
            f.bad_native = False
            self.assertEqual(self.cli("resume",f.root,"--steps",1)[0],0)
        self.assertEqual(f.calls.count(("baseline","build")),1)
        self.assertEqual(f.calls.count(("baseline","native")),2)
        self.assertIn("baseline",f.state["accepted"])

    def test_invalid_builder_receipt_is_retried_by_builder(self):
        for field in ["builder","techniques_used"]:
            with self.subTest(field=field):
                # Exercise separate runs so each case starts at intake.
                sub = self.base/field
                sub.mkdir()
                run = Fixture(sub)
                state = run.state
                folder = control.issue(run.root,state,run.stages)
                def omit_field_once(req,role,room,brief):
                    record = run.session(req,role,room,brief)
                    if role=="build" and "receipt_correction" not in req:
                        del record[field]
                    return record
                result = control.run_attempt(run.root,folder,state,run.stages,session=omit_field_once,witness=run.witness)
                self.assertIsNotNone(result)
                self.assertEqual(run.calls, [("intake","build"),("intake","build"),("intake","review")])

    def test_complete_delivery_includes_admitted_asset_bytes(self):
        folder = self.base/"build"
        folder.mkdir()
        archive = folder/"movie.zip"
        with zipfile.ZipFile(archive,"w") as z:
            z.writestr("asset.usdz",b"wrong asset revision")
        with self.assertRaisesRegex(ValueError,"exact accepted USDZ"):
            control.build_proof(self.base,folder,{"stage":"film","candidate":{"sha256":"0"*64}},
                                {"builder":"test","techniques_used":[],"candidate":"build/movie.zip","sha256":control.digest(archive)})
