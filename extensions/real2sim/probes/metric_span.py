"""Measure one authored rest-pose span in millimeters against an operator's reference."""
import hashlib
import json
import math
from pathlib import Path
import sys

from pxr import Usd, UsdGeom

request = json.load(sys.stdin)
path = Path(request["candidate"])
options = request["parameters"]
if options.get("axis") not in ("x","y","z"):
    raise ValueError("Choose exactly one span axis: x, y or z")
for key in ("reference_mm","tolerance_mm"):
    value=options.get(key)
    if type(value) not in (int,float) or not math.isfinite(value) or value<0:
        raise ValueError(f"{key} must be a nonnegative finite number")
stage = Usd.Stage.Open(str(path))
root = stage.GetDefaultPrim() or stage.GetPseudoRoot()
bound = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
box = bound.ComputeWorldBound(root).ComputeAlignedRange()
if box.IsEmpty():
    raise ValueError("Empty rest-pose bounds")
span = box.GetSize()["xyz".index(options["axis"])] * UsdGeom.GetStageMetersPerUnit(stage) * 1000
error = abs(span - options["reference_mm"])
with path.open("rb") as stream:
    sha = hashlib.file_digest(stream, "sha256").hexdigest()
print(json.dumps({"status": "pass" if error <= options["tolerance_mm"] else "fail", "candidate_sha256": sha,
                  "finding": f"Authored rest span {span:.5f} mm along {options['axis']}.",
                  "measurement": {"name": "Absolute span error", "unit": "mm", "value": error}}))
