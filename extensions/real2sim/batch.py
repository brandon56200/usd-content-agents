"""Run independent, initialized asset directories with bounded concurrency."""
import argparse
import concurrent.futures
from pathlib import Path
import subprocess
import sys
import json

p=argparse.ArgumentParser(description=__doc__)
p.add_argument("runs",nargs="+",type=Path)
p.add_argument("--jobs",type=int,default=1)
a=p.parse_args()
runs=[r.resolve() for r in a.runs]
if len(set(runs))!=len(runs) or a.jobs<1 or any(not (r/"state.json").is_file() for r in runs):
    p.error("Use unique, initialized run directories and --jobs >= 1")
def execute(root):
    rc=subprocess.run([sys.executable,str(Path(__file__).with_name("control.py")),"run",str(root)]).returncode
    status=json.loads((root/"state.json").read_text(encoding="utf-8"))["status"]
    return str(root),rc,status
with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as pool:
    results=list(pool.map(execute,runs))
for root,rc,status in results:
    print(root,status,rc)
sys.exit(int(any(rc or status!="complete" for _,rc,status in results)))
