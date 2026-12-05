"""Subprocess stand-ins for protocol tests. No SDK, provider, GPU, or credentials."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile


def binding(path):
    raw = path.read_bytes()
    return {"path": str(path.resolve()), "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}


def visual(args):
    folder = args.output_dir
    folder.mkdir()

    def artifact(name):
        path = folder / name
        path.write_text("Fixture " + name, encoding="utf-8")
        return binding(path)

    views = args.render_view
    payload = {
        "schema_version": "content-agent-workflows.canonical-visual-evidence-payload.v2",
        "source": binding(args.source_usd), "post_mutation_output": binding(args.usd),
        "dependencies": [], "dependency_closure_complete": True,
        "backend_alias": args.render_backend, "render_process_status": "completed",
        "render_metadata": {"views": views, "image_width": args.render_width, "image_height": args.render_height},
        "render_report": artifact("report.json"),
        "images": [artifact(f"image-{i}.png") for i in range(len(views))],
        "camera_records": [artifact(f"camera-{i}.json") for i in range(len(views))],
        "render_responses": [artifact(f"response-{i}.json") for i in range(len(views))],
        "usd_cli_command_receipt": artifact("receipt.jsonl"), "usd_cli_receipt_checkpoint": artifact("checkpoint.json"),
    }
    (folder/"canonical_visual_payload.json").write_text(json.dumps(payload), encoding="utf-8")


def agent(args):
    prompt = sys.stdin.buffer.read().decode("utf-8")
    marker = "Open the referenced files to inspect their contents.\n"
    request, _ = json.JSONDecoder().raw_decode(prompt.split(marker, 1)[1])
    room, run = args.cd, Path(request["run"])
    assert args.output_last_message.parent == room and room.parent == Path(request["output"])
    assert args.sandbox == "workspace-write" and args.ephemeral and args.skip_git_repo_check
    assert args.model == "fixture-model" and args.c == 'model_reasoning_effort="high"'
    role, stage = request["role"], request["stage"]
    source = next(iter(json.loads((run/request["inputs"]).read_text(encoding="utf-8"))))
    proof = room / "evidence.txt"
    proof.write_text(f"Synthetic {stage} {role}, source {source}", encoding="utf-8")
    paths = [proof.relative_to(room.parent).as_posix()]
    checks = request["checks"]
    if role == "scout":
        record = dict(stage=stage, attempt=request["attempt"], parent_sha256=request["candidate"]["sha256"],
                      coverage=[dict(check=k,region=k,source=source,locator="fixture",result="inspected",finding_ids=[k]) for k in checks],
                      findings=[dict(id=k, check=k, action="verify", source=source, locator="fixture", symptom="fixture",
                                     alternative="fixture", intervention="fixture", negative_control="fixture", proof=paths)
                                for k in checks])
    elif role == "build":
        if request["pass_number"]:
            assert request["scout"]["stage"] == stage
        if stage == "intake":
            candidate = room / "ledger.json"
            candidate.write_text('{"fixture":true}', encoding="utf-8")
        elif stage == "film":
            candidate = room / "delivery.zip"
            with zipfile.ZipFile(candidate,"w") as archive:
                archive.write(run/request["candidate"]["path"], "asset.usdz")
        else:
            candidate = room / "asset.usdz"
            with zipfile.ZipFile(candidate,"w") as archive:
                archive.writestr("asset.usda",f'#usda 1.0\ndef Xform "{stage}" {{}}\n')
        record = dict(builder="stub-builder", candidate=candidate.relative_to(run).as_posix(),
                      sha256=binding(candidate)["sha256"], reproduction="fixture", techniques_used=[],
                      editable=[proof.relative_to(run).as_posix()],revision_responses={k:dict(status="changed",reason="fixture") for k in request.get("revision_list",{})})
    elif role == "review":
        sha = binding(run/request["build"]["candidate"])["sha256"]
        if request["pass_number"]:
            assert request["native"]["candidate_sha256"] == sha
            assert all((room.parent/item).is_file() for item in request["native"]["proof"])
        record = dict(stage=stage, attempt=request["attempt"], reviewer="stub-reviewer", sha256=sha, residuals=[],
                      checks={k:dict(status="pass", finding="tested", sources=[source], proof=paths) for k in checks},
                      regressions={k:dict(status="pass", reason="tested", proof=paths) for k in request["accepted"]},
                      dispositions={k:dict(status="verified", finding="tested", proof=paths) for k in checks},
                      coverage=request.get("scout",{}).get("coverage",[]),additional_findings=[],
                      learning=dict(note="No transferable test result", observations=[]))
    else:
        raise ValueError(role)
    args.output_last_message.write_text(json.dumps(record), encoding="utf-8")


if __name__ == "__main__":
    command = sys.argv[1:]
    parser = argparse.ArgumentParser()
    if command[:2] == ["codex", "exec"]:
        parser.add_argument("--cd", type=Path, required=True)
        parser.add_argument("--output-last-message", type=Path, required=True)
        parser.add_argument("--ephemeral", action="store_true")
        parser.add_argument("--skip-git-repo-check", action="store_true")
        parser.add_argument("--sandbox", required=True)
        parser.add_argument("--model")
        parser.add_argument("-c")
        parser.add_argument("stdin_flag", choices=["-"])
        agent(parser.parse_args(command[2:]))
    elif command[:3] == ["content-workflow-cli", "validate", "produce-canonical-visual-evidence"]:
        parser.add_argument("--usd", type=Path, required=True)
        parser.add_argument("--source-usd", type=Path, required=True)
        parser.add_argument("--output-dir", type=Path, required=True)
        parser.add_argument("--render-backend", choices=["remote", "ovrtx"], required=True)
        parser.add_argument("--render-width", type=int, required=True)
        parser.add_argument("--render-height", type=int, required=True)
        parser.add_argument("--render-view", action="append", required=True)
        visual(parser.parse_args(command[3:]))
    else:
        parser.error("Unsupported fixture command")
