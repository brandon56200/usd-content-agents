"""Contracts for one consolidated revision of a numbered modeling pass."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def coverage(rows, checks, sources, findings, previous=()):
    """Require a source-located audit of every in-scope check and scouted region."""
    require(isinstance(rows, list), "Supply the full coverage list")
    regions = set()
    covered_checks = set()
    covered_ids = set()
    for row in rows:
        key = (row["check"], row["region"])
        require(key not in regions and key[0] in checks and isinstance(key[1], str) and key[1].strip(),
                "Give each coverage region a distinct name within its check")
        require(row["source"] in sources and isinstance(row["locator"], str) and row["locator"].strip()
                and isinstance(row["result"], str) and row["result"].strip(), "Locate and describe each inspected region")
        ids = row["finding_ids"]
        require(isinstance(ids, list) and all(findings.get(i) == key[0] for i in ids),
                "Coverage must reference findings for its own check")
        regions.add(key)
        covered_ids.update(ids)
        covered_checks.add(key[0])
    require(covered_checks == checks and covered_ids == set(findings), "Coverage omits a check or finding")
    require(all((r["check"], r["region"]) in regions for r in previous), "Reinspect every scouted region")


def checklist(request, scout):
    outstanding = request["open_findings"].get(request["stage"], {})
    result = {}
    for finding in scout["findings"]:
        key = finding["id"]
        if finding["action"] == "revise" or key in outstanding:
            result[key] = {**finding, "prior_review": outstanding.get(key)}
    for key, item in {**request.get("miscellaneous_revisions",{}), **miscellaneous(request,scout)}.items():
        if key in result:
            result[key]["miscellaneous"] = item
        else:
            result[key] = dict(item, category="miscellaneous")
    return result


def miscellaneous(request, record):
    rows = record.get("miscellaneous_findings", [])
    require(isinstance(rows,list), "Use a list for miscellaneous_findings")
    result = {}
    for row in rows:
        require(isinstance(row,dict) and all(isinstance(row.get(k),str) and row[k].strip()
                for k in ("id","finding","intervention","source","locator")), "Locate and describe each miscellaneous revision")
        require(isinstance(row.get("proof"),list) and row["proof"] and row["id"] not in result,
                "Supply evidence and a distinct ID for each miscellaneous revision")
        result[row["id"]] = dict(row, check=None, detected_stage=request["stage"], attempt=request["attempt"])
    return result


def carry_responses(queue, plan, build, attempt):
    """Close addressed items and keep unresolved edits available to the next author."""
    for key,item in plan.items():
        response = build["revision_responses"][key]
        if response["status"] == "unresolved":
            carried = dict(item.get("miscellaneous",item))
            carried.setdefault("attempt",attempt)
            carried.setdefault("finding",item.get("symptom",response["reason"]))
            queue[key] = dict(carried,last_reason=response["reason"],last_attempt=attempt)
        else:
            queue.pop(key,None)


def review_findings(request, scout, review, sources):
    checks = review["checks"]
    known = {f["id"]: f["check"] for f in scout["findings"]}
    extra = {}
    require(isinstance(review.get("additional_findings"), list), "List all additional blocking defects, or []")
    for f in review["additional_findings"]:
        require(all(isinstance(f.get(k), str) and f[k].strip() for k in
                    ("id", "check", "source", "locator", "symptom", "intervention", "negative_control")),
                "Each additional defect needs a stable ID, source, location, change and test")
        key, check = f["id"], f["check"]
        require(key not in known and check in checks and checks[check]["status"] in ("fail", "unknown"),
                "Each additional blocking defect needs its own ID and a failed check")
        require(f["source"] in sources and isinstance(f.get("proof"), list) and f["proof"]
                and set(f["proof"]) <= set(checks[check]["proof"]), "Attach independent proof for the new defect")
        known[key] = check
        extra[key] = dict(f, finding=f["symptom"], attempt=request["attempt"])
    included = {k for k in checks if request["stage"]+"."+k not in request["exemptions"]}
    coverage(review.get("coverage"), included, sources, known, scout["coverage"])
    return extra


def build_responses(checklist, build):
    answers = build.get("revision_responses")
    require(isinstance(answers, dict) and set(answers) == set(checklist),
            "Account for every entry in revision-list.json by its exact ID")
    for answer in answers.values():
        require(answer["status"] in ("changed", "retained", "unresolved")
                and isinstance(answer["reason"], str) and answer["reason"].strip(),
                "Describe the change or explain the remaining issue for each revision")
