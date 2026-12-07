"""Upgrade a paused run to a descendant checkout, retaining its original checkpoint."""
import argparse
import shutil
import subprocess
from pathlib import Path

import control as c
import native
import recovery


def migrate(root, old, new, kind):
    path = root / "state.json"
    state = c.read(path)
    if state["revision"] == new and any(
        entry["from"] == old and entry["to"] == new and entry["kind"] == kind
        for entry in state.get("checkout_upgrades", [])
    ):
        return "already migrated"
    c.require(state["revision"] == old and old != new, "Unexpected checkpoint revision")
    c.check_inputs(root, state)
    if kind == "citations":
        c.require(state["status"] == "needs_decision" and state.get("blocker", {}).get("need") ==
                  "Cite an observation for the miscellaneous finding", "Expected the rejected citation receipt")
        folder = c.local(root, state["pending"] + "/request.json").parent
        request = c.read(folder / "request.json")
        c.require(c.digest(folder / "request.json") == state["request_sha256"] and
                  request.get("modeling_session") == "revision" and state["revision_sessions"].get(request["stage"]) == folder.name,
                  "Expected the original issued revision")
        receipt = c.local(folder, state["revision_build_workspace"] + "/answer.json")
        report = c.read(receipt)
        c.require(c.digest(c.local(root, report["candidate"])) == report["sha256"] and
                  recovery.invalid_sources(report, c.read(root / "observations.json")), "Expected an intact built candidate and rejected source")
        state.update(status="ready", blocker=None)
    elif kind == "delivery_repair":
        h = state["history"][-1]
        stage = c.read(root / "workflow.json")["stages"][state["stage"]]["id"]
        c.require(state["status"] == "needs_decision" and not state["pending"] and not state.get("blocker")
                  and stage in ("runtime", "closeups", "film") and h["stage"] == stage
                  and h["candidate"] == state["candidate"] and h.get("failed") and h.get("instruction")
                  and not h.get("missing_observation")
                  and state["failures"].get(stage, 0) > c.read(root/"brief.json").get("max_repairs", 3)
                  and stage not in state.get("operator_delivery_repairs", {}),
                  "Expected an exhausted delivery stage with a measured defect and an unused operator repair")
        state.setdefault("operator_delivery_repairs", {})[stage] = dict(attempt=h["attempt"], failed=h["failed"])
        state.update(status="ready", blocker=None)
    elif kind == "builder_views":
        c.require(state["status"] == "needs_tool" and state["pending"] and
                  "ovrtx" in str(state.get("blocker", {})).lower(), "Expected a pending OVRTX tool request")
        folder = c.local(root, state["pending"] + "/request.json").parent
        answers = [p for p in folder.glob("build-*/answer.json") if c.read(p).get("blocked") == state["blocker"]]
        c.require(len(answers) == 1, "Identify a unique matching blocked builder receipt")
        c.queue_builder_views(root,folder,state,answers[0])
    else:
        c.require(kind in recovery.KINDS and state["status"] == "needs_observation" and not state["pending"],
                  "Expected a paused independent review")
        h = state["history"][-1]
        c.require(h["candidate"] == state["candidate"] and h.get("missing_observation") and h["failed"] and
                  h["stage"] not in state["revision_sessions"], "Expected a missing measurement before revision")
        state.setdefault("evidence_requests", {})[h["attempt"]] = kind
    archive = root / ("pre-upgrade-" + c.digest(path) + ".json")
    if not archive.exists():
        shutil.copyfile(path, archive)
    c.require(c.digest(archive) == c.digest(path), "Original checkpoint backup differs")
    state.setdefault("checkout_upgrades", []).append(dict(
        kind=kind, checkpoint=archive.name, checkpoint_sha256=c.digest(archive), **{"from":old,"to":new}))
    state["revision"] = new
    c.save(path, state)
    return "migrated"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--from-revision", required=True)
    parser.add_argument("--kind", choices=("citations", "builder_views", "delivery_repair", *recovery.KINDS), required=True)
    args = parser.parse_args()
    new = native.revision()
    subprocess.run(["git", "merge-base", "--is-ancestor", args.from_revision, new], cwd=native.REPO, check=True)
    root = args.run.resolve()
    with c.lock(root):
        print(migrate(root, args.from_revision, new, args.kind), args.kind, new)


if __name__ == "__main__":
    main()
