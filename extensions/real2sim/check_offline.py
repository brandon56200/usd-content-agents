"""Compile the extension and run its offline pre-deployment suite from any directory."""
import argparse
from pathlib import Path
import sys
import unittest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-openusd",action="store_true",help="Fail if CPU-only USD checks cannot run")
    args=parser.parse_args()
    here=Path(__file__).resolve().parent
    cli=here.parents[1]/"agentic/packages/content_workflow_cli/content_workflow_cli"
    files=[*sorted(here.rglob("*.py")),cli/"entrypoint.py",cli/"cli.py"]
    for path in files:
        compile(path.read_bytes(),str(path),"exec")
    print(f"Compiled {len(files)} Python files on {sys.platform}, Python {sys.version.split()[0]}.",flush=True)
    if args.require_openusd:
        try:
            from pxr import Usd, UsdGeom, UsdPhysics, UsdShade
        except ImportError as exc:
            parser.exit(1,f"Required OpenUSD CPU bindings unavailable: {exc}\n")
    suite=unittest.defaultTestLoader.discover(str(here),pattern="test_*.py")
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__=="__main__":
    sys.exit(main())
