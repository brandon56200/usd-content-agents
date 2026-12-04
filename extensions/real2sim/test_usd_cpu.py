"""Real OpenUSD CPU tests on a bundled USDZ. No renderer or simulator is started."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import native
import usd_inventory


@unittest.skipUnless(importlib.util.find_spec("pxr"), "OpenUSD Python bindings unavailable")
class OpenUSDTests(unittest.TestCase):
    asset = native.REPO/"apps/physics_agent/data/examples/Lightbulb01/light_bulb_01.usdz"

    def measure(self, axis="x", reference=60):
        request={"candidate":str(self.asset),"parameters":{"axis":axis,"reference_mm":reference,"tolerance_mm":0.1}}
        return subprocess.run([sys.executable,str(native.KIT/"probes/metric_span.py")],
                              input=json.dumps(request),capture_output=True,text=True,timeout=45)

    def test_inspects_real_package(self):
        data=usd_inventory.inspect(self.asset)
        self.assertGreater(data["prim_count"],len(data["meshes"]))
        self.assertTrue(data["meshes"])
        self.assertAlmostEqual(data["rest_span_m"][0],0.06,places=4)
        self.assertGreater(max(data["rest_span_m"]),0.1)

    def test_measurement_and_negative_control(self):
        for ref,expected in [(60,"pass"),(70,"fail")]:
            with self.subTest(reference_mm=ref):
                cp=self.measure(reference=ref)
                self.assertEqual(cp.returncode,0,cp.stderr)
                result=json.loads(cp.stdout)
                self.assertEqual(result["status"],expected)
                self.assertEqual(result["candidate_sha256"],native.digest(self.asset))
                self.assertAlmostEqual(result["measurement"]["value"],abs(ref-59.998),places=2)

    def test_invalid_axis_cannot_be_read_as_x(self):
        for axis in ("","xy"):
            with self.subTest(axis=axis):
                self.assertNotEqual(self.measure(axis=axis).returncode,0)

    def test_invalid_reference_rejected(self):
        for value in (-1,True,float("nan")):
            with self.subTest(value=value):
                self.assertNotEqual(self.measure(reference=value).returncode,0)

    def test_no_default_prim_or_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"empty.usda"
            path.write_text('#usda 1.0\ndef Xform "Empty" {}\n',encoding="utf-8")
            data=usd_inventory.inspect(path)
            self.assertIsNone(data["default_prim"])
            self.assertIsNone(data["rest_span_m"])
            self.assertEqual(data["meshes"],[])
