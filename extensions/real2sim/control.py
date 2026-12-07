"""Evidence-gated Real2Sim run coordinator."""
import argparse
import contextlib
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import zipfile
import knowledge
import native
import recovery
import revisions

KIT = Path(__file__).resolve().parent

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def save(path, obj):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)

def require(condition, detail):
    if not condition:
        raise ValueError(detail)

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def local(root, rel):
    require(isinstance(rel, str) and rel and not Path(rel).is_absolute(), "Use a relative file path")
    path = (root / rel).resolve()
    require(path.is_relative_to(root.resolve()) and path.is_file() and path.stat().st_size, f"Missing or out-of-scope file: {rel}")
    return path

@contextlib.contextmanager
def lock(root):
    with (root / ".run-lock").open("a+b") as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b"1")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # OS releases the lock when the file closes, including on process exit.

def init(args):
    root, src = args.run.resolve(), args.inputs.resolve()
    require(src.is_dir() and not root.is_relative_to(src), "Place the new run outside the observation folder")
    brief = read(args.brief)
    require(isinstance(brief,dict), "Use a JSON object for the brief")
    for field in ("model","reasoning_effort"):
        if field in brief:
            require(isinstance(brief[field],str) and brief[field].strip(), "Invalid "+field)
    if brief.get("specimen_id") is not None:
        require(isinstance(brief["specimen_id"],str) and bool(brief["specimen_id"].strip()), "Use a stable specimen ID across repeated runs")
    if "knowledge_tags" in brief:
        require(isinstance(brief["knowledge_tags"],list) and all(isinstance(t,str) for t in brief["knowledge_tags"]), "Use a list of retrieval tags")
    workflow = read(KIT / "workflow.json")
    stages = workflow["stages"]
    plays = read(args.playbook or KIT / "passes.json")
    require(isinstance(plays,dict) and set(plays) == set(native.PASSES), "The playbook must define all eight named passes")
    for play in plays.values():
        require(isinstance(play,dict) and all(isinstance(play.get(k), str) and play[k].strip() for k in ("inspect","build","challenge"))
                and isinstance(play.get("skills"), list) and play["skills"]
                and all(isinstance(s, str) and s and Path(s).name == s and s not in (".","..") for s in play["skills"]),
                "Every pass needs inspect, build, challenge and upstream skill names")
    require(all(brief.get(k) for k in ("asset", "task", "deliverables", "runtime")), "Complete the task, deliverables and runtime")
    require(brief.get("render_backend", "ovrtx") in ("ovrtx","remote"), "Choose local ovrtx or remote")
    views = brief.get("render_views", list(native.VIEWS))
    require(isinstance(views,list) and views and all(isinstance(v,str) and v.strip() for v in views)
            and len(set(views)) == len(views), "Use distinct canonical camera view tokens")
    for setting in ("render_width", "render_height", "worker_timeout_s"):
        require(type(brief.get(setting, 1)) is int and brief.get(setting,1)>0, "Invalid "+setting)
    require(isinstance(brief.get("limits"), dict), "Use a limits object for calibrated numerical checks")
    contract = brief.get("use_contract", {})
    if contract or not brief["limits"]:
        require(isinstance(contract, dict) and all(contract.get(k) for k in ("required", "positive", "negative", "acceptance")), "Supply the required use, positive and negative controls, and observable acceptance criteria")
    witnesses = brief.get("stage_witnesses", {})
    require(isinstance(witnesses, dict) and all(k in {s["id"] for s in stages} and isinstance(v, str) and v.strip() for k,v in witnesses.items()), "Stage witnesses must refer to a defined stage and describe a concrete test")
    require(type(brief.get("max_repairs",3)) is int and 1 <= brief.get("max_repairs", 3) <= 25, "max_repairs must be 1..25 per stage")
    metrics = {f"{g['id']}.{k}" for g in stages for k in g["checks"]}
    for key, rule in brief["limits"].items():
        require(key in metrics and isinstance(rule,dict) and rule.get("unit") and rule.get("name") and any(x in rule for x in ("min", "max")), "Invalid limit "+key)
        require(all(type(rule[x]) in (float,int) and math.isfinite(rule[x]) for x in ("min","max") if x in rule), "Invalid range "+key)
        require(rule.get("min",-math.inf) <= rule.get("max",math.inf), "Reversed range "+key)
    for field in ("exemptions","probes"):
        require(isinstance(brief.get(field,{}),dict), "Use an object for "+field)
    for key, reason in brief.get("exemptions", {}).items():
        require(key in metrics and key not in brief["limits"] and isinstance(reason,str) and reason.strip(), "Invalid exemption "+key)
    probe_source=(args.probe_dir or KIT/"probes").resolve()
    probe_files={}
    for key,spec in brief.get("probes",{}).items():
        require(isinstance(spec,dict) and isinstance(spec.get("script"),str), "Supply a script for "+key)
        require(key in metrics and key.split(".")[0] in native.PASSES and key not in brief.get("exemptions",{}),
                "Bind each operator probe to an in-scope numbered pass check")
        script=local(probe_source,spec["script"])
        require(script.suffix==".py" and isinstance(spec.get("parameters",{}),dict), "Supply a Python probe and JSON parameters")
        probe_files[key]=script
    if args.asset_only:
        workflow["stages"] = [g for g in stages if g["id"] == "intake" or g["id"] in native.PASSES]
    commit = native.revision()
    inventory = sorted(p for p in src.rglob("*") if p.is_file())
    require(inventory and all(p.resolve().is_relative_to(src) for p in inventory), "Empty or external input set")
    root.mkdir(parents=True, exist_ok=False)
    save(root / "workflow.json", workflow)
    save(root / "passes.json", plays)
    shutil.copytree(KIT / "prompts", root / "prompts")
    if probe_files:
        (root/"probes").mkdir()
        for key,script in probe_files.items():
            shutil.copyfile(script,root/"probes"/(key+".py"))
    manifest = {}
    for p in inventory:
        dest = root / "inputs" / p.relative_to(src)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p,dest)
        manifest[dest.relative_to(root).as_posix()] = digest(dest)
    save(root / "observations.json",manifest)
    save(root / "brief.json",brief)
    pins = {n:digest(root/n) for n in ("observations.json","brief.json","workflow.json","passes.json",
                                        "prompts/BUILD.md","prompts/AUDIT.md","prompts/SCOUT.md")}
    pins.update({p.relative_to(root).as_posix():digest(p) for p in (root/"probes").glob("*.py")})
    store=(args.knowledge_store or knowledge.default_store()).resolve()
    save(root / "state.json",dict(stage=0, status="ready", candidate=None, accepted={}, history=[], failures={}, pins=pins, pending=None,
         run_id=uuid.uuid4().hex,knowledge_store=str(store),revision=commit,phases={},open_findings={},revision_sessions={},revision_handoffs={},miscellaneous_revisions={}))
    print(f"Indexed {len(manifest)} files for {brief['asset']} in {root}")

def check_inputs(root, state):
    for result in state.get("supplementary_evidence", {}).values():
        recovery.check_bindings(root, result["files"])
    for file, checksum in {**state["pins"], **read(root/"observations.json")}.items():
        require(digest(local(root,file)) == checksum, "Run input changed: "+file)
    if state["candidate"]:
        p=state["candidate"]
        require(digest(local(root,p["path"]))==p["sha256"], "Sealed candidate changed")
    for item in state["accepted"].values():
        for path,h in item["sealed"].items():
            require(digest(local(root,path))==h, "Previously accepted evidence changed: "+path)
    for files in state["phases"].values():
        for path,h in files.items():
            require(digest(local(root,path))==h, "Checkpoint changed: "+path)

def issue(root,state,stages):
    require(state["status"]=="ready", "A paused run cannot issue another attempt")
    check_inputs(root,state)
    g=stages[state["stage"]]
    brief=read(root/"brief.json")
    if state["pending"]:
        if state.get("request_sha256"):
            require(digest(root/state["pending"]/"request.json")==state["request_sha256"],"Issued stage request changed")
        return root / state["pending"]
    folder=root/"attempts"/(f"{len(state['history'])+1:03}-{g['id']}-"+uuid.uuid4().hex[:6])
    folder.mkdir(parents=True)
    request=dict(stage=g["id"], asset=brief["asset"], task=brief["task"], attempt=folder.name,
                 run=str(root), output=str(folder), brief="brief.json", inputs="observations.json",
                 candidate=state["candidate"], accepted=state["accepted"], previous_feedback=state["history"][-1:] ,
                 audit_method=g["method"], traps=g["pitfall"], checks=g["checks"],
                 limits={k:v for k,v in brief["limits"].items() if k.startswith(g["id"]+".")},
                 exemptions=brief.get("exemptions",{}), envelope=readme_contract())
    request["play"] = read(root/"passes.json").get(g["id"], {})
    request["pass_number"] = native.PASSES.index(g["id"])+1 if g["id"] in native.PASSES else None
    request["upstream_revision"] = state["revision"]
    if g["id"] in state.get("supplementary_evidence", {}):
        request["supplementary_evidence"] = state["supplementary_evidence"][g["id"]]
    request["open_findings"] = state["open_findings"]
    request["miscellaneous_revisions"] = state.get("miscellaneous_revisions",{})
    if "revision_handoffs" in state:
        request["prior_revision_handoffs"] = state["revision_handoffs"]
    if g["id"] in native.PASSES and "revision_sessions" in state:
        stage = g["id"]
        is_revision = bool(state["open_findings"].get(stage) or state["failures"].get(stage))
        if is_revision:
            require(stage not in state["revision_sessions"], "This pass already used its consolidated revision")
            state["revision_sessions"][stage] = folder.name
        if is_revision:
            request["modeling_session"] = "revision"
            if "revision_handoffs" in state:
                request["after_revision"] = "advance_after_automated_checks"
                request["envelope"] = ("Deliver one self-contained revision with a response for every batch item. "
                                       "The coordinator verifies the package, native render and registered probes, "
                                       "then sends the results and remaining limitations to the next stage.")
        elif any(h["stage"]==stage for h in state["history"]):
            request["modeling_session"] = "recheck"
        else:
            request["modeling_session"] = "initial"
    request["prior_findings"] = [dict(stage=h["stage"], attempt=h["attempt"], failed=h["failed"],
                                     instruction=h.get("instruction"), residuals=h["residuals"])
                                 for h in state["history"] if h["failed"] or h["residuals"]]
    if "correction" in g:
        request.update(correction=g["correction"], use_contract=brief.get("use_contract", {}),
                       task_witness=brief.get("stage_witnesses", {}).get(g["id"],
                           "Derive the witness from this asset's declared task, sources and closest use distance. Specify a positive case, a negative control and the observation that can falsify the claim."))
    if "knowledge_store" in state:
        context=[brief["asset"],brief["task"],brief.get("use_contract",{}).get("required",[]),
                 brief.get("knowledge_tags",[]),brief.get("stage_witnesses",{}).get(g["id"],"")]
        if state["history"]:
            context.append(state["history"][-1].get("instruction",""))
        techniques=knowledge.retrieve(Path(state["knowledge_store"]),g["id"],context)
        request["knowledge"]={"techniques":techniques,"snapshot_sha256":knowledge.sha(knowledge.canonical(techniques)),
                              "seed_index":"knowledge/techniques.json","store":state["knowledge_store"],
                              "use":"Prior case evidence. Test applicability on this candidate and report learning in the review receipt."}
    save(folder/"request.json",request)
    state["pending"]=folder.relative_to(root).as_posix()
    state["request_sha256"]=digest(folder/"request.json")
    save(root/"state.json",state)
    return folder

def miscellaneous_proof(root, folder, room, req, record):
    items = revisions.miscellaneous(req,record)
    if not items:
        return []
    sources = read(root/"observations.json")
    paths = []
    for item in items.values():
        if item.get("source_kind", "observation") == "generated":
            require(item["source"] in item["proof"], "A generated source must be the finding's own attached proof")
        else:
            require(item.get("source_kind", "observation") == "observation" and item["source"] in sources,
                    "Cite an observation for the miscellaneous finding")
        for name in item["proof"]:
            p = local(folder,name)
            require(p.is_relative_to(room.resolve()) and p.name not in {"answer.json","prompt.txt","session.log"},
                    "Attach evidence from the reporting worker for a miscellaneous finding")
            paths.append(p)
    return paths

def readme_contract():
    return ("Build in the attempt folder. Return a run-relative, self-contained candidate file: observation briefing at intake, packaged asset for model stages and the agreed asset/media bundle at release. "
            "A new review session reopens the exact candidate, tests each gate with direct evidence, and reruns all affected earlier invariants. "
            "Include provenance, commands, raw results, sampled domain, units and residuals. Cite original observations. Past case measurements are examples. "
            "Never publish evidence from a different package as a current result. Use non-applicability only for a check explicitly exempted in the brief.")

def validate(root,folder,state,stages):
    g=stages[state["stage"]]
    req=read(folder/"request.json")
    brief=read(root/"brief.json")
    build,review=read(folder/"build.json"),read(folder/"review.json")
    if state.get("request_sha256"):
        require(digest(folder/"request.json")==state["request_sha256"],"Issued stage request changed")
    path=local(root,build["candidate"])
    old=state["candidate"]
    require(path.is_relative_to(folder) or (old and build["candidate"]==old["path"]), "Candidate must be new in this attempt or the admitted parent")
    sha=digest(path)
    require(build["sha256"]==sha==review["sha256"],"Candidate digest differs from build or review")
    require(review["stage"]==g["id"] and review["attempt"]==folder.name,"Review identity differs")
    require(isinstance(review.get("residuals"),list) and review.get("reviewer") and build.get("builder") and build["builder"]!=review["reviewer"], "Separate builder/reviewer labels and a residuals list required")
    require(set(review["checks"])==set(g["checks"]), "Check list differs from the gate")
    sealed={build["candidate"]:sha}
    for files in state["phases"].values():
        sealed.update(files)
    def evidence(names):
        require(isinstance(names,list) and names, "Include at least one proof file")
        for name in names:
            proof=local(folder,name)
            workspace=folder/review["_workdir"]
            require(proof.is_relative_to(workspace.resolve()) and proof!=path and proof.name not in
                    {"answer.json","prompt.txt","session.log"},"Attach independent proof made in the review workspace")
            sealed[proof.relative_to(root).as_posix()]=digest(proof)
    inputs=read(root/"observations.json")
    queue=state.setdefault("miscellaneous_revisions",{})
    plan=read(folder/"revision-list.json") if "modeling_session" in req else req.get("miscellaneous_revisions",{})
    revisions.carry_responses(queue,plan,build,folder.name)
    queue.update(revisions.miscellaneous(req,build))
    for p in miscellaneous_proof(root,folder,folder/review["_workdir"],req,review):
        sealed[p.relative_to(root).as_posix()]=digest(p)
    queue.update(revisions.miscellaneous(req,review))
    failed=[]
    for key,test in review["checks"].items():
        full=g["id"]+"."+key
        flag=test["status"]
        require(flag in ("pass","fail","unknown","na") and test.get("finding"), "Missing finding for "+full)
        if flag=="na":
            require(full in brief.get("exemptions",{}), "Undeclared exemption: "+full)
            continue
        evidence(test["proof"])
        sources=test["sources"]
        require(isinstance(sources,list) and sources and all(p in inputs for p in sources),"Use observation manifest paths for "+full)
        if flag!="pass":
            failed.append(full)
        if full in brief["limits"] and flag=="pass":
            rule=brief["limits"][full]
            m=test["measurement"]
            require(m["name"]==rule["name"] and m["unit"]==rule["unit"] and type(m["value"]) in (int,float) and math.isfinite(m["value"]),"Metric identity or unit differs")
            if not rule.get("min",-math.inf)<=m["value"]<=rule.get("max",math.inf):
                failed.append(full)
    instruments={}
    if "probes" in state["phases"]:
        instruments=read(folder/"probes.json")
        for full, measured in instruments.items():
            owner,key=full.split(".")
            if measured["status"]=="fail" and full not in failed:
                failed.append(full)
            if owner != g["id"]:
                if measured["status"]=="fail":
                    queue["audit-"+owner+"-"+key] = dict(check=None, origin_check=full, detected_stage=g["id"],
                        finding=measured["finding"], proof=[measured["proof"]], attempt=folder.name)
                continue
            verdict=review["checks"][key]
            if full in brief["limits"] and verdict["status"]=="pass":
                require(verdict["measurement"]==measured["measurement"], "Use the registered probe measurement: "+full)
    if g["id"] in native.PASSES:
        if read(folder/"native.json")["status"] != "completed":
            require(failed, "Missing native evidence. Diagnose the failed candidate or report a tool blocker")
        scout=read(folder/"scout.json")
        findings=scout["findings"]
        decisions=review.get("dispositions", {})
        require(set(decisions)=={f["id"] for f in findings}, "Review must account for every scout finding")
        for f in findings:
            d=decisions[f["id"]]
            test=review["checks"][f["check"]]
            require(d.get("finding") and d.get("proof") and set(d["proof"])<=set(test.get("proof",[])),
                    "Finding disposition needs independent proof for its own check")
            require(d["status"] in ("resolved","verified","open","unknown"), "Invalid finding disposition")
            require(d["status"] not in ("open","unknown") or test["status"] in ("fail","unknown"),
                    "An open finding must reopen its check")
        open_items = revisions.review_findings(req,scout,review,inputs) if "modeling_session" in req else {}
        for f in findings:
            d = decisions[f["id"]]
            if d["status"] in ("open","unknown"):
                open_items[f["id"]] = dict(f, finding=d["finding"], proof=d["proof"], attempt=folder.name)
        if "modeling_session" in req:
            for key,test in review["checks"].items():
                if test["status"] in ("fail","unknown"):
                    require(any(item["check"]==key for item in open_items.values()),
                            "List every blocking defect individually for "+key)
        for key,test in review["checks"].items():
            full=g["id"]+"."+key
            instrument=instruments.get(full,{})
            if full not in failed:
                continue
            audit_id="audit-"+g["id"]+"-"+key
            if instrument.get("status")=="fail":
                item=open_items.setdefault(audit_id, dict(check=key, finding=instrument["finding"], attempt=folder.name))
                item["instrument_finding"]=instrument["finding"]
            elif not any(item["check"]==key for item in open_items.values()):
                open_items[audit_id] = dict(check=key, finding=test["finding"], attempt=folder.name)
        if open_items:
            state["open_findings"][g["id"]] = open_items
            for key,item in open_items.items():
                if key in req.get("miscellaneous_revisions",{}) or (key in plan and
                        ("miscellaneous" in plan[key] or plan[key].get("category")=="miscellaneous")):
                    queue[key] = item
        else:
            state["open_findings"].pop(g["id"],None)
    # Every admitted earlier gate gets an explicit carry-forward or fresh regression witness.
    require(set(review["regressions"])==set(state["accepted"]), "Missing prior-gate disposition")
    for key,r in review["regressions"].items():
        require(r["status"] in ("pass","fail","unchanged") and r.get("reason"),"Invalid regression")
        if r["status"]=="unchanged":
            require(sha==state["accepted"][key]["candidate_sha256"],"Use a fresh equivalence or test witness for a changed package")
        else:
            evidence(r["proof"])
        if r["status"]=="fail":
            failed.append(key)
            links=r.get("finding_ids",[])
            current=state["open_findings"].get(g["id"],{})
            require(isinstance(links,list) and all(i in current or i in queue for i in links),
                    "Link a regression to reported finding IDs")
            for issue in links or ["regression-"+key+"-"+g["id"]]:
                item=queue.setdefault(issue,dict(current.get(issue,{})))
                item.setdefault("finding",r["reason"])
                item.update(check=None,detected_stage=g["id"])
                item.setdefault("regressions",{})[key]=dict(reason=r["reason"],proof=r["proof"],attempt=folder.name)
    for n in ("review.json","build.json","request.json"):
        sealed[(folder/n).relative_to(root).as_posix()]=digest(folder/n)
    candidate=dict(path=path.relative_to(root).as_posix(),sha256=sha)
    hist=dict(stage=g["id"], attempt=folder.relative_to(root).as_posix(), candidate=candidate, failed=failed, residuals=review["residuals"])
    if failed:
        target=g["id"]
        instruction=review.get("repair_instruction") or "Address these findings together in the current revision: "+", ".join(failed)
        hist.update(route=target,instruction=instruction)
        state["failures"][target]=state["failures"].get(target,0)+1
        exhausted = target in state.get("revision_sessions",{})
        if exhausted or (("revision_sessions" not in state or target not in native.PASSES)
                         and state["failures"][target]>brief.get("max_repairs",3)):
            state["status"]="needs_decision"
            if exhausted:
                state["blocker"]=dict(kind="revision",need="Review remaining defects for "+target,
                                      why="The single consolidated revision was used. See open_findings and the latest review.")
        if review.get("missing_observation"):
            require(any(c["status"]=="unknown" for c in review["checks"].values()),"An evidence escalation needs a required unknown")
            hist["missing_observation"]=review["missing_observation"]
            if review.get("evidence_kind") in recovery.KINDS:
                hist["evidence_kind"] = review["evidence_kind"]
            state["status"]="needs_observation"
    else:
        state["accepted"][g["id"]]=dict(attempt=hist["attempt"],candidate_sha256=sha,sealed=sealed)
        state["stage"]+=1
        if state["stage"]==len(stages):
            state["status"]="complete"
    if "knowledge_store" in state:
        event=knowledge.packet(root,folder,state,g,brief,review,failed,[],sealed)
        if event:
            eventpath=folder/"knowledge-event.json"
            save(eventpath,event)
            state["knowledge_outbox"]={"path":eventpath.relative_to(root).as_posix(),"sha256":digest(eventpath)}
            hist["knowledge_event"]=event["id"]
    # An editorial retry needs the model as its parent, not the rejected ZIP.
    working_asset=old if failed and g["id"]=="film" else candidate
    state.update(candidate=working_asset,pending=None,request_sha256=None,phases={})
    state.pop("revision_build_workspace",None)
    state["history"].append(hist)
    save(root/"state.json",state)
    return hist

def scout_proof(root, folder, room, req, scout):
    parent = req["candidate"]
    require(scout["stage"] == req["stage"] and scout["attempt"] == req["attempt"] and
            scout["parent_sha256"] == (parent["sha256"] if parent else None), "Scout examined a different parent or pass")
    checks = {k for k in req["checks"] if req["stage"]+"."+k not in req["exemptions"]}
    findings = scout["findings"]
    require(isinstance(findings,list) and {f["check"] for f in findings} == checks, "Scout needs a baseline test for each in-scope check")
    require(len({f["id"] for f in findings}) == len(findings), "Duplicate finding ID")
    index = {f["id"]: f["check"] for f in findings}
    for key, old in req["open_findings"].get(req["stage"],{}).items():
        require(key in index and (old["check"] is None or index[key] == old["check"]),
                "Carry the outstanding finding and check into this audit: "+key)
    inputs = read(root/"observations.json")
    proof = []
    for f in findings:
        require(all(isinstance(f.get(k),str) and f[k].strip() for k in ("id","locator","symptom","alternative","intervention","negative_control"))
                and f["source"] in inputs, "A scout finding needs a source location, alternative and discriminating intervention")
        require(isinstance(f.get("proof"),list) and f["proof"], "Supply the scout's baseline evidence")
        for name in f["proof"]:
            p = local(folder,name)
            require(p.is_relative_to(room) and p.name not in ("answer.json","prompt.txt","session.log"), "Scout must create its baseline proof")
            proof.append(p)
    if "modeling_session" in req:
        revisions.coverage(scout.get("coverage"), checks, inputs, index)
        require(all(f.get("action") in ("revise","verify") for f in findings), "Classify every scout finding as revise or verify")
    return proof + miscellaneous_proof(root,folder,room,req,scout)


def build_proof(root, room, req, build):
    require(isinstance(build.get("builder"),str) and build["builder"].strip(), "Supply a builder identity")
    if "knowledge" in req:
        available={card["id"] for card in req["knowledge"]["techniques"]}
        used=build.get("techniques_used")
        require(isinstance(used,list) and all(isinstance(k,str) and k in available for k in used),
                "List the retrieved techniques used in techniques_used, or supply an empty list")
    p = local(root,build["candidate"])
    old = req["candidate"]
    require(p.is_relative_to(room) or (old and build["candidate"] == old["path"]), "Build must return its own artifact or the admitted parent")
    require(build["sha256"] == digest(p), "Build returned an incorrect candidate hash")
    if req["stage"] in (*native.PASSES, "runtime", "closeups"):
        require(p.suffix.lower() == ".usdz" and zipfile.is_zipfile(p), "Return a self-contained USDZ for this gate")
    paths = [p] + miscellaneous_proof(root,room.parent,room,req,build)
    if "revision_list" in req:
        revisions.build_responses(req["revision_list"],build)
    if req["stage"] in native.PASSES:
        if "modeling_session" in req:
            if req["modeling_session"]=="recheck":
                require(build["candidate"]==old["path"], "Recheck the current package before scheduling another edit")
        require(build.get("reproduction") and isinstance(build.get("editable"),list) and build["editable"],
                "Supply editable source or a reproducible construction recipe in editable[]")
        for name in build["editable"]:
            item = local(root,name)
            require(item.is_relative_to(room) or any(name in a["sealed"] for a in req["accepted"].values()),
                    "Editable source must be current or already admitted")
            paths.append(item)
    if req["stage"] == "film":
        require(zipfile.is_zipfile(p) and old, "Release must include the admitted USDZ in a ZIP")
        with zipfile.ZipFile(p) as package:
            members = [n for n in package.namelist() if n.lower().endswith(".usdz")]
            for n in members:
                h = hashlib.sha256()
                with package.open(n) as stream:
                    for block in iter(lambda:stream.read(1024*1024),b""):
                        h.update(block)
                if h.hexdigest() == old["sha256"]:
                    break
            else:
                raise ValueError("Release bundle is missing the exact accepted USDZ")
    return paths


def advance_revision(root, folder, state, stages, *, existing_findings=None):
    """Seal the builder's completed batch and objective checks without commissioning a second review."""
    req = read(folder/"request.json")
    stage = stages[state["stage"]]["id"]
    require(stage in native.PASSES and req["stage"] == stage and req["modeling_session"] == "revision"
            and state["revision_sessions"].get(stage) == folder.name, "Handoff requires this pass's issued revision")
    check_inputs(root,state)
    require(digest(folder/"request.json") == state["request_sha256"], "Issued revision request changed")
    build = read(folder/"build.json")
    plan = read(folder/"revision-list.json")
    revisions.build_responses(plan,build)
    candidate = dict(path=build["candidate"], sha256=build["sha256"])
    require(digest(local(root,candidate["path"])) == candidate["sha256"], "Revision candidate changed")
    brief = read(root/"brief.json")
    required = {k for k in brief.get("probes",{}) if k.split(".")[0] in {*req["accepted"],stage}}
    expected = {"scout","build","native"} | ({"probes"} if required else set())
    require(expected <= state["phases"].keys(), "Revision is missing required producer checkpoints")
    measurements = read(folder/"probes.json") if required else {}
    require(set(measurements) == required, "Incomplete revision measurements")
    require(all(m["candidate_sha256"] == candidate["sha256"] and m["status"] in ("pass","fail")
                for m in measurements.values()), "Probe receipt does not match the revision")
    failures = [k for k,m in measurements.items() if m["status"] == "fail"]
    render = read(folder/"native.json")
    require(render["candidate_sha256"] == candidate["sha256"], "Render receipt does not match the revision")
    if failures:
        state.update(status="needs_decision",blocker=dict(kind="measurement",need=", ".join(failures),
                     why="A registered measurement failed on the revised package. See probes.json."))
        save(root/"state.json",state)
        return None
    if render["status"] != "completed":
        state["phases"].pop("native",None)
        state.update(status="needs_tool",blocker=dict(kind="tool",need="Completed native render",
                     why="The revised package has no completed render. Resume to retry rendering."))
        save(root/"state.json",state)
        return None
    residuals = {key:dict(reason=row["reason"], check=plan[key]["check"])
                 for key,row in build["revision_responses"].items() if row["status"]=="unresolved"}
    residuals.update(existing_findings or {})
    queue=state.setdefault("miscellaneous_revisions",{})
    revisions.carry_responses(queue,plan,build,folder.name)
    new_items=revisions.miscellaneous(req,build)
    queue.update(new_items)
    queue.update(existing_findings or {})
    residuals.update(new_items)
    report = dict(stage=stage, candidate=candidate, admission="automated_revision_handoff",
                  revision_responses=build["revision_responses"], measurements=measurements,
                  render="native.json", residuals=residuals)
    receipt = folder/"revision-handoff.json"
    save(receipt,report)
    relative = folder.relative_to(root).as_posix()
    handoff = dict(receipt=receipt.relative_to(root).as_posix(), outstanding=list(residuals))
    sealed = {path:sha for files in state["phases"].values() for path,sha in files.items()}
    sealed.update({candidate["path"]:candidate["sha256"],relative+"/request.json":state["request_sha256"],
                   handoff["receipt"]:digest(receipt)})
    state["accepted"][stage] = dict(attempt=relative,candidate_sha256=candidate["sha256"],sealed=sealed,
                                    admission=report["admission"])
    state["revision_handoffs"][stage] = handoff
    state["open_findings"].pop(stage,None)
    hist = dict(stage=stage,attempt=relative,candidate=candidate,failed=[],residuals=list(residuals),
                admission=report["admission"],handoff=handoff["receipt"])
    state["history"].append(hist)
    state["stage"] += 1
    state.update(candidate=candidate,pending=None,request_sha256=None,phases={},blocker=None,
                 status="complete" if state["stage"]==len(stages) else "ready")
    state.pop("revision_build_workspace",None)
    save(root/"state.json",state)
    return hist


def supply_evidence(root, state, session=native.session):
    if state["status"] != "needs_observation" or state["pending"] or not state["history"]:
        return False
    last = state["history"][-1]
    kind = state.get("evidence_requests", {}).get(last["attempt"], last.get("evidence_kind"))
    if kind not in recovery.KINDS or last["stage"] in state.get("revision_sessions", {}):
        return False
    require(last["candidate"] == state["candidate"] and bool(last["failed"]), "Evidence request has a stale parent")
    check_inputs(root, state)
    parent = (root / last["attempt"]).resolve()
    require(parent.parent == (root / "attempts").resolve(), "Invalid evidence attempt")
    result = recovery.measure(root, parent / ("supplement-" + kind), state["candidate"], kind,
                              last["missing_observation"], read(root / "brief.json"), session)
    if kind == "host_views" and not result["assessment"]["usable"]:
        # One fresh camera plan can address a failed measurement. Keep both receipts.
        original = parent / ("supplement-" + kind) / "assessment.json"
        need = (recovery.evidence_need(last["missing_observation"]) + "\nPrevious measurement: " +
                result["assessment"]["finding"] + "\nPrevious plan and images: " +
                original.parent.relative_to(root).as_posix() +
                ". Produce a complete corrected set on the current candidate. Keep the locked controls. "
                "Include explicitly requested repeats, orbit sampling and high-update holds. For saturated "
                "relative studies, use a bounded common negative light_gain_ev with matched lighting or "
                "a matched study-specific inspection light calibration. Use the new per-frame driver receipts.")
        previous_files = result["files"]
        result = recovery.measure(root, parent / ("followup-" + kind), state["candidate"], kind,
                                  need, read(root / "brief.json"), session)
        result = dict(result, files=[*previous_files, *result["files"]])
    if not result["assessment"]["usable"]:
        state["blocker"] = dict(kind="observation", need=last["missing_observation"], why=result["assessment"]["finding"])
        save(root / "state.json", state)
        return False
    state.setdefault("supplementary_evidence", {})[last["stage"]] = result
    state.update(status="ready", blocker=None)
    save(root / "state.json", state)
    return True


def queue_builder_views(root, folder, state, answer):
    """Only delivery builders may delegate a capture of a specific saved USDZ."""
    req = read(folder / "request.json")
    require(req["stage"] in ("runtime", "closeups", "film") and state["pending"] == folder.relative_to(root).as_posix()
            and digest(folder / "request.json") == state["request_sha256"], "Expected the pinned delivery request")
    require(answer.parent.parent == folder and answer.parent.name.startswith("build-") and answer.name == "answer.json",
            "Expected this attempt's delivery builder receipt")
    record = read(answer)
    block = record["blocked"]
    require(block["kind"] == "tool" and block.get("need") and block.get("why"), "Expected a render tool blocker")
    candidate = dict(path=record["candidate"], sha256=record["sha256"])
    path = local(root, candidate["path"])
    require(path.suffix.lower() == ".usdz" and digest(path) == candidate["sha256"] and
            (path.is_relative_to(answer.parent) or candidate == state["candidate"]), "Expected the builder's exact USDZ")
    need = (block["need"] + " " + block["why"] + " Use the registered capture in " +
            answer.parent.relative_to(root).as_posix() + ". Read the saved capture settings and cover its complete sequence and repeats.")
    request = folder / "builder_view_request.json"
    save(request, dict(candidate=candidate,need=need,blocked_receipt=answer.relative_to(root).as_posix()))
    state["phases"]["builder_view_request"] = {p.relative_to(root).as_posix():digest(p) for p in (request, answer)}


def run_attempt(root, folder, state, stages, *, session=native.session, witness=native.witness):
    req = read(folder/"request.json")
    brief = read(root/"brief.json")
    owners = {*req["accepted"], req["stage"]}
    instruments={k:v for k,v in brief.get("probes",{}).items() if k.split(".")[0] in owners}
    extra=["probes"] if instruments else []
    handoff = req.get("after_revision") == "advance_after_automated_checks"
    if req["stage"] in native.PASSES:
        roles = ("scout","build",*extra,"native")
        if not handoff:
            roles += ("review",)
    elif req["stage"] in ("runtime","closeups"):
        measurements = ("delivery_evidence",) if req.get("supplementary_evidence") else ()
        roles = ("build",*extra,*measurements,"review")
    else:
        roles = ("build","review")
    if "builder_view_request" in state["phases"]:
        roles = ("builder_views", *roles)
    for role in roles:
        if role in state["phases"]:
            continue
        check_inputs(root,state)
        require(digest(folder/"request.json")==state["request_sha256"], "Issued request changed")
        context = dict(req, role=role, upstream_revision=state["revision"])
        for prev in state["phases"]:
            context[prev] = read(folder/(prev+".json"))
        if "modeling_session" in req and "scout" in state["phases"]:
            context["revision_list"] = read(folder/"revision-list.json")
        elif req.get("miscellaneous_revisions") and "modeling_session" not in req:
            context["revision_list"] = req["miscellaneous_revisions"]
        if role == "probes":
            record,files=native.probe_results(root,folder,context["build"],instruments,brief)
        elif role == "builder_views":
            capture = context["builder_view_request"]
            record = recovery.collect(root,folder/"builder-host-views",capture["candidate"],"host_views",
                                      capture["need"],brief,session)
            files = [local(root, row["path"]) for row in record["files"]]
        elif role == "delivery_evidence":
            previous = req["supplementary_evidence"]
            build = context["build"]
            candidate = dict(path=build["candidate"], sha256=build["sha256"])
            if previous["candidate_sha256"] == candidate["sha256"]:
                record = previous
            else:
                record = recovery.collect(root,folder/"delivery-evidence",candidate,previous["kind"],
                                          previous["need"],brief,session)
            recovery.check_bindings(root, record["files"])
            files = [local(root, row["path"]) for row in record["files"]]
        elif role == "native":
            record = witness(context, local(root,context["build"]["candidate"]), brief)
            require(record["candidate_sha256"] == context["build"]["sha256"] and record["revision"] == state["revision"]
                    and record["proof"], "Native witness identity differs")
            files = [local(folder,name) for name in record["proof"]]
        else:
            single_builder = role=="build" and req.get("modeling_session")=="revision"
            for iteration in range(2):
                room = folder/(role+"-"+uuid.uuid4().hex[:8])
                try:
                    if single_builder and state.get("revision_build_workspace"):
                        room=folder/state["revision_build_workspace"]
                        require((room/"answer.json").is_file(),
                                "Interrupted revision has no builder receipt. Inspect the saved workspace before another edit")
                        record=read(room/"answer.json")
                    else:
                        if single_builder:
                            state["revision_build_workspace"]=room.name
                            save(root/"state.json",state)
                        record = session(context,role,room,brief)
                    if record.get("blocked"):
                        block = record["blocked"]
                        require(block.get("kind") in ("observation","tool") and block.get("need") and block.get("why"),
                                "Describe the missing observation or tool and what it prevents")
                        if (role == "build" and req["stage"] in ("runtime","closeups","film")
                                and block.get("kind") == "tool" and block.get("evidence_kind") == "host_views"
                                and "builder_view_request" not in state["phases"]):
                            queue_builder_views(root,folder,state,room/"answer.json")
                            save(root/"state.json",state)
                            return run_attempt(root,folder,state,stages,session=session,witness=witness)
                        state.update(status="needs_"+block["kind"], blocker=block)
                        if single_builder and block["kind"]=="tool":
                            state.pop("revision_build_workspace",None)
                        if role=="review" and block["kind"]=="tool" and context.get("native",{}).get("status")=="failed":
                            state["phases"].pop("native")
                        save(root/"state.json",state)
                        return None
                    record["_workdir"] = room.name
                    if role == "scout":
                        files = scout_proof(root,folder,room,context,record)
                        if "modeling_session" in req:
                            plan=folder/"revision-list.json"
                            save(plan,revisions.checklist(req,record))
                            files.append(plan)
                    elif role == "build":
                        record, citation_files = recovery.correct_citations(root,folder,room,context,record,brief,session)
                        files = build_proof(root,room,context,record)
                        files.extend(citation_files)
                    else:
                        # Recheck all producer checkpoints after the independent reviewer ran.
                        check_inputs(root,state)
                        save(folder/"review.json",record)
                        next_state = copy.deepcopy(state)
                        result = validate(root,folder,next_state,stages)
                        state.update(next_state)
                        return result
                    break
                except (ValueError, KeyError, TypeError) as exc:
                    if iteration or single_builder:
                        state.update(status="needs_decision",blocker={"kind":"receipt","need":str(exc),
                                     "why":f"The {role} receipt could not be accepted. Inspect {room.name}."})
                        save(root/"state.json",state)
                        return None
                    context["receipt_correction"] = f"Prior submission rejected: {exc}. Its workspace is {room}. Reinspect the evidence and return a corrected submission."
        check_inputs(root,state)
        receipt = folder/(role+".json")
        save(receipt,record)
        state["phases"][role] = {p.relative_to(root).as_posix():digest(p) for p in [*files,receipt]}
        save(root/"state.json",state)
    if handoff:
        if req.get("supplementary_evidence"):
            previous = req["supplementary_evidence"]
            build = read(folder / "build.json")
            candidate = dict(path=build["candidate"], sha256=build["sha256"])
            result = recovery.measure(root, folder / "revised-evidence", candidate, previous["kind"],
                                      previous["need"], brief, session)
            if not result["assessment"]["usable"]:
                state.update(status="needs_observation", blocker=dict(kind="observation", need=previous["need"],
                             why=result["assessment"]["finding"]))
                save(root / "state.json", state)
                return None
            measured = folder / "supplementary-result.json"
            save(measured, result)
            state["phases"]["supplementary-result"] = {row["path"]:row["sha256"] for row in result["files"]}
            state["phases"]["supplementary-result"][measured.relative_to(root).as_posix()] = digest(measured)
            if result["assessment"]["outcome"] != "pass":
                residual = {"supplement-" + previous["kind"]:dict(check=None, finding=result["assessment"]["finding"],
                            attempt=folder.name, detected_stage=req["stage"], proof=[measured.name])}
                return advance_revision(root,folder,state,stages,existing_findings=residual)
        return advance_revision(root,folder,state,stages)
    raise ValueError("Attempt ended before independent review")

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action",choices=["init","status","next","run","resume","doctor","passes"])
    cli.add_argument("run",type=Path,nargs="?")
    cli.add_argument("--inputs",type=Path)
    cli.add_argument("--brief",type=Path)
    cli.add_argument("--playbook",type=Path,help="Custom inspect/build/challenge prompts for the eight named passes")
    cli.add_argument("--probe-dir",type=Path,help="Trusted operator-owned Python probes named in the brief")
    cli.add_argument("--asset-only",action="store_true",help="Stop after pass eight, before target-runtime and media delivery")
    cli.add_argument("--probe",action="store_true",help="Also check provider auth and real OVRTX readiness with doctor")
    cli.add_argument("--knowledge-store",type=Path,help="Shared technique library for a new run; defaults to REAL2SIM_KNOWLEDGE or the kit library")
    cli.add_argument("--steps",type=int,default=64,help="Maximum gate decisions in this invocation")
    args=cli.parse_args()
    if args.action=="passes":
        plays=read(args.playbook or KIT/"passes.json")
        for number, key in enumerate(native.PASSES,1):
            print(f"{number}. {key}\n   Inspect: {plays[key]['inspect']}\n   Build: {plays[key]['build']}\n   Audit: {plays[key]['challenge']}")
        return
    if args.action=="doctor":
        native.doctor(args.probe)
        print("Ready:", native.revision())
        return
    require(args.run,"Supply the run directory")
    if args.action=="init":
        require(args.inputs and args.brief,"Supply --inputs and --brief")
        init(args)
        return
    root=args.run.resolve()
    with lock(root):
        state=read(root/"state.json")
        knowledge.flush(root,state)
        stages=read(root/"workflow.json")["stages"]
        if args.action=="resume" and state["status"]=="needs_tool":
            state.update(status="ready", blocker=None)
            save(root/"state.json",state)
        if args.action in ("run","resume") and state["status"] == "needs_observation":
            require(native.revision() == state["revision"], "Checkout revision changed")
            supply_evidence(root, state)
        if args.action=="status" or state["status"]!="ready":
            summary={k:state[k] for k in ("status","stage","pending","candidate","failures")}
            summary["stage_name"]=stages[state["stage"]]["title"] if state["stage"]<len(stages) else "Released"
            if state["status"] in ("needs_decision","needs_observation"):
                summary["latest_finding"]=state["history"][-1] if state["history"] else None
            summary["blocker"]=state.get("blocker")
            summary["completed_phases"]=list(state["phases"])
            summary["open_findings"]=state["open_findings"]
            summary["miscellaneous_revisions"]=state.get("miscellaneous_revisions",{})
            if "revision_sessions" in state:
                summary["revision_sessions"]=state["revision_sessions"]
            if "revision_handoffs" in state:
                summary["revision_handoffs"]=state["revision_handoffs"]
            summary["accepted_passes"]=[s for s in native.PASSES if s in state["accepted"]]
            if "finish" in state["accepted"]:
                latest=next(k for k in ("closeups","runtime","finish") if k in state["accepted"])
                summary["asset"]=read(root/state["accepted"][latest]["attempt"]/"build.json")["candidate"]
            print(json.dumps(summary,indent=2))
            if args.action in ("run","resume") and state["status"] not in ("ready","complete"):
                return 3
            return
        require(args.steps>0,"--steps must be positive")
        if args.action in ("run","resume"):
            require(native.revision() == state["revision"], "Checkout revision changed; use the run's recorded revision")
            native.doctor()
        for _ in range(args.steps):
            folder=issue(root,state,stages)
            if args.action=="next":
                print(folder/"request.json")
                return
            result=run_attempt(root,folder,state,stages)
            if result is None:
                print(json.dumps(state["blocker"]))
                return 3
            knowledge.flush(root,state)
            print(result["stage"],"repair" if result["failed"] else "accepted",state["status"],flush=True)
            if state["status"] == "needs_observation":
                supply_evidence(root, state)
            if state["status"]!="ready":
                return 0 if state["status"]=="complete" else 3

if __name__=="__main__":
    try:
        sys.exit(main())
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
