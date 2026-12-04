"""Shared, evidence-linked technique library. Standard library only."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid
from datetime import datetime, timezone

KIT = Path(__file__).resolve().parent
SEED = KIT / "knowledge" / "techniques.json"
SMALL_PROOF = 128 * 1024
RESULTS = {"helped", "counterexample", "inconclusive"}

def require(value, message):
    if not value:
        raise ValueError(message)

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def sha(data):
    return hashlib.sha256(data).hexdigest()

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

def write_atomic(path, data):
    tmp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def default_store():
    return Path(os.environ.get("REAL2SIM_KNOWLEDGE") or KIT.parents[1] / "runs/real2sim-library").resolve()

@contextmanager
def writer(store):
    store.mkdir(parents=True, exist_ok=True)
    with (store / ".library-lock").open("a+b") as f:
        f.seek(0, 2)
        if f.tell() == 0:
            f.write(b"1")
            f.flush()
        deadline = time.monotonic() + 45
        while True:
            try:
                f.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.08)
        yield

def words(text):
    return set(re.findall(r"[a-z0-9]+", str(text).lower()))

def clean(value, label, limit=1600):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit, "Invalid learning field: " + label)
    return value.strip()

def catalog(store):
    seed = read(SEED)
    cards = {c["id"]:dict(c, seed=seed["specimen_id"]) for c in seed["cards"]}
    events = sorted((read(p) for p in (store / "events").glob("*.json")),key=lambda e:(e["recorded_utc"],e["id"]))
    superseded = {i for e in events for i in e["supersedes"]}
    outcomes = defaultdict(list)
    for e in events:
        for obs in e["observations"]:
            k = obs["id"]
            if "card" in obs:
                cards.setdefault(k, dict(obs["card"], id=k))
            outcomes[k].append(dict(outcome=obs["outcome"], finding=obs["finding"],
                specimen_id=e["specimen_id"], corpus=e["corpus"], asset=e["asset"],
                event=e["id"], superseded=e["id"] in superseded, proof=obs["proof"]))
    for key,card in cards.items():
        rows = outcomes[key]
        positives = [r for r in rows if r["outcome"]=="helped" and not r["superseded"]]
        # Collapse shared specimen IDs OR identical evidence corpora, including transitive aliases.
        groups = []
        identities = [(card["seed"], None)] if card.get("seed") else []
        identities += [(r["specimen_id"],r["corpus"]) for r in positives if r["specimen_id"]]
        for specimen,corpus in identities:
            group = {"specimen:"+specimen}
            if corpus:
                group.add("corpus:"+corpus)
            for other in groups[:]:
                if group & other:
                    group.update(other)
                    groups.remove(other)
            groups.append(group)
        challenged = any(r["outcome"]=="counterexample" for r in rows)
        status = ("counterexample recorded" if challenged else "reproduced across specimens" if len(groups)>=2
                  else "single-specimen evidence" if groups else "reviewed observation" if positives else "provisional")
        card.update(status=status,specimens=len(groups),history=rows)
    return cards

def retrieve(store, stage, query="", limit=5, include_specialized=False):
    tokens = words(query)
    matches = []
    for card in catalog(store).values():
        if stage and stage not in card["stages"]:
            continue
        tags = set(card["tags"])
        hits = len(tokens & (tags-{"general"}))
        if not hits and "general" not in tags and not include_specialized:
            continue
        score = 4*hits + min(3,len(tokens & words(card["title"]))) + (2 if card["stages"][0]==stage else 0)
        matches.append((score,card))
    matches.sort(key=lambda item:(-item[0],item[1]["id"]))
    result = []
    for _,c in matches[:limit]:
        selected = {k:v for k,v in c.items() if k!="history"}
        history=c["history"]
        # Always show a contrary result even after many later successes.
        contrary=next((v for v in reversed(history) if v["outcome"]=="counterexample"),None)
        # Dictionary keyed by event keeps repeated selections compact.
        recent={v["event"]:v for v in ([contrary] if contrary else [])+history[-2:]}
        selected["previous_tests"]=[{k:v for k,v in r.items() if k not in ("proof","corpus")} for r in recent.values()]
        result.append(selected)
    return result

def packet(root, folder, state, stage, brief, review, failed, withdrawn, sealed):
    """Create a journal record only after the ordinary stage checks and regression checks have run."""
    req=read(folder/"request.json")
    if "knowledge" not in req:
        return None  # previously issued requests keep their original contract
    memo=review.get("learning")
    require(isinstance(memo,dict), "Review requires learning with a note and observations")
    clean(memo.get("note"),"note")
    items=memo.get("observations")
    require(isinstance(items,list) and len(items)<=12,"Supply zero to twelve concrete learning observations")
    available={c["id"] for c in req["knowledge"]["techniques"]}
    used=read(folder/"build.json").get("techniques_used")
    require(isinstance(used,list) and all(isinstance(k,str) and k in available for k in used),"Builder must list retrieved technique IDs actually used, or an empty list")
    inventory=read(root/"observations.json")
    rows=[]
    seen=set()
    for item in items:
        check=item["check"]
        require(check in stage["checks"],"Learning must cite a current gate check")
        test=review["checks"][check]
        require(test["status"]!="na","An exempt check cannot support a lesson")
        outcome=item["outcome"]
        require(outcome in RESULTS,"Choose helped, counterexample or inconclusive")
        reported=outcome
        if outcome=="helped" and (test["status"]!="pass" or failed):
            outcome="inconclusive"  # A mixed gate must still route its repair; do not strengthen the card.
        names=item.get("proof")
        require(isinstance(names,list) and names and set(names)<=set(test["proof"]),"Lesson evidence must be among the reviewed proof files for its check")
        proofs=[]
        for name in dict.fromkeys(names):
            path=(folder/name).resolve()
            rel=path.relative_to(root).as_posix()
            require(rel in sealed,"Missing sealed proof")
            proofs.append(dict(path=rel,sha256=sealed[rel],bytes=path.stat().st_size))
        row=dict(check=check,outcome=outcome,reported_outcome=reported,finding=clean(item.get("finding"),"finding"),proof=proofs,
                 check_status=test["status"],check_finding=test["finding"],
                 source_hashes={s:inventory[s] for s in test["sources"]})
        if "new" in item:
            require("id" not in item,"Use an existing ID or propose a technique")
            source=item["new"]
            card={k:clean(source.get(k),k,140 if k=="title" else 1200) for k in ("title","trigger","method","verify","limits")}
            tags=source.get("tags")
            require(isinstance(tags,list) and 1<=len(tags)<=12 and all(isinstance(t,str) and re.fullmatch(r"[a-z0-9]+",t) for t in tags),"Use lowercase learning tags")
            card.update(stages=[stage["id"]],tags=sorted(set(tags)))
            if source.get("refines"):
                require(source["refines"] in available,"A refinement must refer to a retrieved technique")
                card["refines"]=source["refines"]
            key="learned-"+sha(canonical(card))[:20]
            row["card"]=card
        else:
            key=item.get("id")
            require(key in available,"Reuse an ID from the issued request or propose a new card")
        require(key not in seen,"One reviewed outcome per technique per attempt")
        seen.add(key)
        row["id"]=key
        rows.append(row)
    unassessed=memo.get("unassessed",{})
    require(isinstance(unassessed,dict) and set(unassessed)<=set(used)-seen,"Unassessed IDs must be used, unreported techniques")
    for reason in unassessed.values():
        clean(reason,"unassessed reason")
    require(set(used)<=seen|set(unassessed),"Account for every used technique with a result or an unassessed reason")
    if not rows and not withdrawn:
        return None
    return dict(schema=1,id=state["run_id"]+"--"+folder.name,run_id=state["run_id"],attempt=folder.relative_to(root).as_posix(),
                recorded_utc=datetime.now(timezone.utc).isoformat(timespec="microseconds"),stage=stage["id"],asset=brief["asset"],
                specimen_id=str(brief.get("specimen_id") or "").strip().casefold(),
                corpus=sha(canonical(sorted(set(inventory.values())))),candidate_sha256=review["sha256"],
                review_sha256=sealed[(folder/"review.json").relative_to(root).as_posix()],reviewer=review["reviewer"],
                gate_accepted=not failed,supersedes=sorted(withdrawn),observations=rows)

def flush(root,state):
    pending=state.get("knowledge_outbox")
    if not pending:
        return
    raw=(root/pending["path"]).read_bytes()
    require(sha(raw)==pending["sha256"],"Pending learning receipt changed")
    event=json.loads(raw)
    store=Path(state["knowledge_store"])
    with writer(store):
        dest=store/"events"/(event["id"]+".json")
        dest.parent.mkdir(exist_ok=True)
        if dest.exists():
            require(dest.read_bytes()==raw,"Conflicting record for the same run and attempt")
        else:
            for row in event["observations"]:
                for proof in row["proof"]:
                    if proof["bytes"]<=SMALL_PROOF:
                        data=(root/proof["path"]).read_bytes()
                        require(sha(data)==proof["sha256"],"Learning proof changed before publication")
                        blob=store/"proofs"/(proof["sha256"]+".bin")
                        blob.parent.mkdir(exist_ok=True)
                        if not blob.exists():
                            write_atomic(blob,data)
                        else:
                            require(sha(blob.read_bytes())==proof["sha256"],"Stored learning proof differs")
            write_atomic(dest,raw)
        refresh(store)
    state["knowledge_outbox"]=None
    write_atomic(root/"state.json",canonical(state))

def refresh(store):
    from library_view import render
    write_atomic(store/"index.html",render(store,catalog(store),KIT).encode("utf-8"))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("search","render"))
    p.add_argument("--store",type=Path,default=default_store())
    p.add_argument("--stage",default="")
    p.add_argument("--query",default="")
    args=p.parse_args()
    store=args.store.resolve()
    if args.action=="render":
        with writer(store):
            refresh(store)
        print(store/"index.html")
    else:
        print(json.dumps(retrieve(store,args.stage,args.query,limit=100,include_specialized=not args.query),ensure_ascii=True,indent=2))

if __name__=="__main__":
    main()
