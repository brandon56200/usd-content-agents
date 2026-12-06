"""Narrow receipt corrections and supplementary evidence for a reviewed candidate."""
import copy
import json
import math
import uuid
from pathlib import Path

from native import digest, read, require


KINDS = ("host_views", "loaded_pickup")


def artifact(base, name):
    require(isinstance(name, str) and name and not Path(name).is_absolute(), "Expected a relative artifact path")
    path = (base / name).resolve()
    require(path.is_relative_to(base.resolve()) and path.is_file() and path.stat().st_size,
            "Missing or external supplementary artifact: " + name)
    return path


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def binding(base, path):
    return {"path": path.relative_to(base).as_posix(), "sha256": digest(path)}


def check_bindings(root, bindings):
    for entry in bindings:
        require(digest(artifact(root, entry["path"])) == entry["sha256"], "Supplementary evidence changed")


def invalid_sources(record, manifest):
    return [row for row in record.get("miscellaneous_findings", [])
            if row.get("source_kind", "observation") != "generated" and row.get("source") not in manifest]


def apply_citations(record, patch, manifest, folder, room):
    fixed = copy.deepcopy(record)
    rows = {row["id"]: row for row in invalid_sources(fixed, manifest)}
    require(isinstance(patch, dict) and set(patch) == set(rows), "Correct precisely the rejected citation IDs")
    for key, row in rows.items():
        change = patch[key]
        require(isinstance(change, dict) and set(change) == {"source_kind", "source", "locator"} and
                all(isinstance(v, str) and v.strip() for v in change.values()), "Invalid citation-only patch")
        source = change["source"]
        if change["source_kind"] == "generated":
            require(source in row["proof"] and artifact(folder, source).is_relative_to(room),
                    "Generated citations must identify the finding's own attached proof")
        else:
            require(change["source_kind"] == "observation" and source in manifest, "Select an indexed observation")
        row.update(change)
    return fixed


def correct_citations(root, folder, room, context, record, brief, session):
    manifest = read(root / "observations.json")
    invalid = invalid_sources(record, manifest)
    if not invalid:
        return record, []
    original = artifact(room, "answer.json")
    original_sha = digest(original)
    candidate = artifact(root, record["candidate"])
    require(digest(candidate) == record["sha256"], "Cannot correct citations for a changed candidate")
    receipt = folder / (room.name + "-citations.json")
    if receipt.exists():
        packet = read(receipt)
        require(packet["original_sha256"] == original_sha, "Citation correction belongs to another receipt")
        patch = packet["citations"]
    else:
        response = session(dict(context, findings=invalid, sources=list(manifest), original=str(original)),
                           "citations", folder / ("citations-" + uuid.uuid4().hex[:8]), brief)
        patch = response["citations"]
    fixed = apply_citations(record, patch, manifest, folder, room)
    require(digest(original) == original_sha and digest(candidate) == record["sha256"],
            "The original receipt or candidate changed during citation correction")
    if not receipt.exists():
        save(receipt, dict(original_sha256=original_sha, citations=patch))
    return fixed, [original, receipt]


def check_trace(path, candidate_sha):
    trace = read(path)
    require(trace.get("candidate_sha256") == candidate_sha and trace.get("engine") and trace.get("units"),
            "Trace must identify the exact candidate, solver and units")
    trials = trace["trials"]
    require(set(trials) == {"loaded", "neutral_pumping", "no_fork_colliders"}, "Missing loaded test or controls")
    wheels = None
    for name, rows in trials.items():
        require(isinstance(rows, list) and len(rows) >= 3, "Missing synchronized solver samples: " + name)
        previous = -math.inf
        for row in rows:
            values = [row[k] for k in ("time_s", "left_fork_m", "right_fork_m", "pallet_m", "load_m")]
            require(type(row["selector"]) in (str, int, float) and str(row["selector"]).strip(), "Missing selector input")
            contacts = row["wheels"]
            require(isinstance(contacts, dict), "Expected named wheel measurements")
            if wheels is None:
                wheels = set(contacts)
            require(isinstance(contacts, dict) and len(wheels) >= 2 and set(contacts) == wheels,
                    "Trace each wheel consistently in every trial")
            for contact in contacts.values():
                values.extend([contact["gap_m"], contact["normal_N"]])
                require(type(contact["normal_N"]) in (int, float) and contact["normal_N"] >= 0, "Invalid wheel reaction")
            require(all(type(x) in (int, float) and math.isfinite(x) for x in values) and values[0] > previous,
                    "Invalid or unordered solver samples")
            previous = values[0]
        if name == "loaded":
            require({"pickup", "travel", "release"} <= {r["phase"] for r in rows},
                    "Exercise pickup, neutral travel and release")
    return trace


def evidence_need(value):
    if isinstance(value, dict):
        detail = value.get("need")
        require(isinstance(detail, str) and detail.strip(), "Missing requested evidence")
        parts = [value.get("check"), detail, value.get("why")]
        return "\n".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
    require(isinstance(value, str) and value.strip(), "Missing requested evidence")
    return value


def collect(root, parent, candidate, kind, need, brief, session):
    """Produce evidence once per request/candidate. Independent assessment can report defects."""
    from host_views import render_views
    require(kind in KINDS, "Unsupported supplementary evidence request")
    need = evidence_need(need)
    path = artifact(root, candidate["path"])
    sha = candidate["sha256"]
    require(digest(path) == sha, "Supplementary candidate changed")
    parent.mkdir(exist_ok=True)
    ticket = parent / "request.json"
    req = dict(run=str(root), candidate=candidate, kind=kind, need=need)
    if ticket.exists():
        require(read(ticket) == req, "Supplementary request changed")
    else:
        save(ticket, req)
    completed = parent / "evidence.json"
    if completed.exists():
        result = read(completed)
        require(result["candidate_sha256"] == sha, "Evidence belongs to another candidate")
        check_bindings(root, result["files"])
        return result
    prepared = parent / "prepared.json"
    if prepared.exists():
        plan = read(prepared)
    else:
        work = parent / ("prepare-" + uuid.uuid4().hex[:8])
        answer = session(req, kind, work, brief)
        require(not answer.get("blocked"), str(answer.get("blocked")))
        plan = dict(answer=answer, work=work.name)
    work = (parent / plan["work"]).resolve()
    require(work.parent == parent.resolve(), "External evidence workspace")
    answer = plan["answer"]
    if kind == "host_views":
        files = render_views(root, parent, path, answer)
    else:
        trace = artifact(work, answer["trace"])
        check_trace(trace, sha)
        files = [trace, artifact(work, answer["recipe"]), artifact(work, answer["solver_log"])]
        require(len(set(files)) == 3, "Attach separate trace, recipe and solver log")
    require(digest(path) == sha, "The supplementary measurement changed the candidate")
    if not prepared.exists():
        save(prepared, plan)
    result = dict(kind=kind, need=need, candidate_sha256=sha, files=[binding(root, f) for f in [ticket, prepared, *files]])
    save(completed, result)
    return result


def measure(root, parent, candidate, kind, need, brief, session):
    result = collect(root, parent, candidate, kind, need, brief, session)
    receipt = parent / "assessment.json"
    if receipt.exists():
        assessment = read(receipt)
    else:
        assessment = session(dict(run=str(root), candidate=candidate, evidence=result), "evidence_review",
                             parent / ("assessment-" + uuid.uuid4().hex[:8]), brief)
    paths = {r["path"] for r in result["files"]}
    if kind == "host_views":
        targets = {p for p in paths if p.endswith(".png")}
    else:
        plan = read(parent / "prepared.json")
        targets = {(parent / plan["work"] / plan["answer"]["trace"]).relative_to(root).as_posix()}
    require(type(assessment.get("usable")) is bool and assessment.get("outcome") in ("pass","fail","unknown")
            and isinstance(assessment.get("finding"), str) and assessment["finding"].strip()
            and isinstance(assessment.get("files"), list) and set(assessment["files"]) <= paths
            and targets and targets <= set(assessment["files"]), "Assess the requested images or measured trace")
    check_bindings(root, result["files"])
    require(digest(artifact(root, candidate["path"])) == candidate["sha256"], "Assessed candidate changed")
    if not receipt.exists():
        save(receipt, assessment)
    return dict(result, assessment=assessment, files=[*result["files"], binding(root, receipt)])


def instructions(role):
    if role == "citations":
        return """This is a read-only citation correction. Inspect the original report, findings, attached proof and source index.
Return {"citations":{finding_id:{"source_kind":"observation","source":"exact input path","locator":"specific region/page/time"}}}.
For a defect witnessed only in generated geometry or a simulator, use source_kind "generated" and select an exact existing path from that finding's proof list. Cite its prim, frame or row. Never invent a source photo. Correct only the listed IDs."""
    if role == "host_views":
        return """Prepare a DATA-ONLY named camera render plan for the coordinator's real NVIDIA GPU. Inspect the saved review, frozen camera calibration, crop, neutral material layers and fixture files.
Reuse the existing stage(s) where possible. Each stage must compose the specified candidate USDZ (or a byte-identical copy). If needed prepare a local USDA inspection layer in your workspace. Preserve the calibrated lens, crop and transforms; supply all views in the requested poses.
Return {"lighting":"matched","views":[{"stage":"run-relative .usda path","camera":"/Absolute/CameraPrim","width":1536,"height":1024,"time_code":0,"sensor_updates":64,"label":"meaning of this view"}]}. For relative material, opposed-light or motion studies choose "matched": if the authored lights produce a black frame, the host can calibrate all authored lights by the same gain across the entire comparison while keeping the camera and its exposure locked. For a test of absolute illuminance or a deliberately dark control choose "authored". Supply each requested time and native sampling level explicitly, including both low/high repeats and moving sequences, up to 96 views. Reuse the original cameras, motion, light directions and texture cards. A previously saved blank frame is a diagnostic, not evidence. No executable scripts in the plan."""
    if role == "loaded_pickup":
        return """Actually run a coupled loaded pickup, neutral travel and release test using a real CPU solver (MuJoCo or Bullet). Inspect the exact USDZ, its editable operating fixture and prior tests. Carry the free loaded pallet on both fork colliders; connect the wheels and moving mechanism to the same floor-supported assembly. Apply the real selector/handle input through its linkage. Avoid prescribed chassis support or keying the pallet; record assumptions. Extract per-wheel normal reactions from the solver and signed gaps to the floor. Test neutral pumping and removal of fork colliders on the same rig. A physical failure is data; preserve it. Never synthesize force values or hide failures.
Save your replayable recipe, solver output log and synchronized raw JSON trace. Return {"recipe":"relative file","solver_log":"relative file","trace":"relative file"}. Trace schema: {"candidate_sha256":"...","engine":"name/version","units":"SI","trials":{"loaded":[samples],"neutral_pumping":[samples],"no_fork_colliders":[samples]}}. Each sample includes time_s, phase (loaded includes pickup, travel, release), selector (actual input), left_fork_m, right_fork_m, pallet_m, load_m, and wheels keyed by physical wheel name with gap_m and normal_N. Retain every wheel even at zero reaction."""
    if role == "evidence_review":
        return """Inspect only this requested measurement. For renders inspect every actual PNG at the fixed cameras. For simulation inspect the replay recipe, measured traces, ground coupling and load transfer. Return {"usable":true/false,"outcome":"pass or fail or unknown","finding":"a specific evidence-backed conclusion","files":["exact run-relative paths listed in evidence.files, including every PNG or the raw solver trace"]}. Usable indicates a valid measurement. Outcome indicates whether the asset passed that measurement. A measured defect can be usable."""
    raise ValueError("Unknown evidence role: " + role)
