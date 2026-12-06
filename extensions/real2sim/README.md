# Eight-pass Real2Sim extension

Give USD Content Agents a folder of observations, a description of the specimen, and what the finished asset must do. This extension conducts the sequence of audits developed on a forklift, runs a fresh builder and reviewer for each pass, and hands the next pass the admitted USDZ and its evidence. Start from the root of this fork.

## Run it

Complete the [upstream setup](../../README.md#2-quick-start) in this checkout. Activate its environment and have an authenticated `codex` executable available to launch the outer audit sessions. Native Linux supports local OVRTX. On WSL2 configure remote OVRTX and set `render_backend` to `remote` in the brief. Configure any geometry provider, target simulator, and asset-specific tools selected for your task. Their absence can limit the claims you can deliver.

```bash
source .venv/bin/activate
content-workflow-cli real2sim doctor --probe
content-workflow-cli real2sim passes
cp extensions/real2sim/examples/wrench.json wrench-brief.json
# Edit the example's specimen, task, target runtime and evidence-based tolerances.
content-workflow-cli real2sim init runs/wrench-01 --inputs /data/wrench-observations --brief wrench-brief.json
content-workflow-cli real2sim run runs/wrench-01
content-workflow-cli real2sim status runs/wrench-01
```

For an asset-only run, add `--asset-only` at initialization. Otherwise the eight modeling passes are followed by target-runtime verification, closest-view inspection and production of the media requested in the brief. Intake precedes P1 in both modes. For a first checkout, `run ... --steps 1` runs intake alone. `next` writes the next frozen request without starting an agent. You can inspect prompts and initialize a run without a GPU via `python extensions/real2sim/control.py`.

Supported input folders contain the original images, video, measurements, documentation and any known geometry. Put the provenance for each observation next to the file. Download linked references before intake or configure an authorized collection step. An opaque interior, an illegible character, or missing force–displacement data can legitimately remain unknown. Define the required claims so the controller can distinguish those cases from blockers.

## The loop

```mermaid
flowchart TD
    O[Original observations and use contract] --> I[Intake and evidence ledger]
    I --> P[Select next pass, earlier findings and techniques]
    P --> S[Scout inspects parent and sources, designs discriminating tests]
    S --> B[Builder uses the appropriate NVIDIA skills, authors or retains USDZ]
    B --> N[NVIDIA creates digest-bound OVRTX views of the exact package]
    N --> R[Fresh reviewer runs task-specific probes and checks earlier passes]
    R --> D{Decision}
    D -->|Accepted| A[Seal candidate, editable sources and proof]
    A -->|More passes| P
    A -->|Eight complete| H[Asset handoff or optional runtime and demo]
    D -->|Revision needed| F[Combine current-pass fixes and miscellaneous revisions]
    F --> G[One revision session addresses the whole list]
    G --> V[Check the package, registered measurements and render]
    V -->|Passed| A
    V -->|Failed automated check| X
    D -->|Insufficient observations or exhausted budget| X[Pause with exact need and retained evidence]
    R --> K[Record evidence for or against a technique]
    K -. next attempt .-> P
```

| Pass | What the agent corrects | Audit that can expose a shortcut |
| --- | --- | --- |
| 1. Metric baseline | Scale, massing, orientation, voids, rest state | Reopen with a plain material and measure a second dimension or section. |
| 2. Registered fit | Landmark placement, visible text, depth and configuration | Freeze the camera for before/after overlays, then inspect an unused landmark or view. |
| 3. Surface depth | Decals masquerading as relief and scuffs turned into dents | Relight at grazing angles and inspect silhouette and task-facing contact. |
| 4. Affordance | Correct endpoints produced by the wrong mechanism | Change an input, track the driver and followers through intermediate states, repeat with a negative control. |
| 5. Placement | Detached, misaligned or intersecting parts through motion | Sweep the whole working range and section the worst signed gap. |
| 6. Decomposition | Fused pieces, invented splits, unsupported interiors | Pick the corresponding parts in USD against segmented views or open states. |
| 7. Collision | Visual surfaces that disagree with the solver | Measure cooked first contact, empty space, fit and near miss with an independent fixture. |
| 8. Finish | Stretched textures, baked light, unnatural wear, temporal noise | Compare material families under matched and novel light, inspect the closest use scale and rerun affected checks. |

The scout can discover an unexpected defect and invent a test. The stable commitments are the pass objective, the signed use, the evidence, and the decision rules. For example, on P4, a wrench can demonstrate seating and turning an independent hex. A forklift needs steering and staged mast motion. For an apple, gentle handling calls for a support-and-release trial. A squeeze claim additionally needs an observed deformation and recovery response. Each claim sets its own tolerance and source basis.

## Customize the audits

**Pass order is forward-only.** Each pass improves the asset along its stated objective. A completed pass stays completed. When a later comparison reveals a problem with earlier work, the coordinator records the affected feature and its evidence in `miscellaneous_revisions`. The current revision takes the item if that revision is still ahead. Otherwise the next pass receives it. A new miscellaneous observation by itself can travel forward without blocking the current pass. Unresolved items keep their IDs, are visible in `status`, and accompany the final handoff when no modeling passes remain. Failed automated measurements pause at the current step.

Each numbered pass gets an initial build and an independent review. The scout and reviewer inventory relevant parts, views and states. A clean first review advances immediately. Otherwise, the coordinator collects the defects in `revision-list.json` and the builder answers every ID in one revision session. Once the package, registered measurements and native render pass, the next stage starts directly. The handoff records builder-reported changes, unresolved items and the exact evidence in `revision-handoff.json`. Later stages receive its path and outstanding IDs. Automatic admission establishes which checks ran. Visual judgments remain attributed to the builder or to the earlier review.

- [Pass prompts](passes.json) select possible NVIDIA capabilities and give the scout, builder and reviewer different instructions. Edit a copy and supply `--playbook my-passes.json` at initialization. All eight objectives remain in order.
- [Acceptance checks](workflow.json) specify the shortcut to investigate, observations to collect and tests to satisfy. [Role prompts](prompts) supply the common evidence and receipt contracts. Initialization freezes both the prompts and the playbook into the run.
- Copy a [worked brief](examples) to set `stage_witnesses`, task-specific numerical `limits`, declared `exemptions` and tool availability. `max_repairs` applies to intake and post-modeling stages. Each of the eight modeling passes has one consolidated revision. Set a stable `specimen_id` and domain `knowledge_tags` for learning. Optional `model`, `reasoning_effort`, `worker_timeout_s`, `render_views`, `render_width` and `render_height` apply per run. The example tolerances are illustrative.
- [The technique library](knowledge/README.md) starts with 21 single-specimen lessons. Every attempt retrieves a shortlist, records the techniques actually tried, and binds a transferable result or counterexample to the review evidence.

For a measurement you already trust, register an executable probe in the brief. This example is an illustrative 60 mm reference along the object's X axis. Replace the reference and uncertainty with values for the specimen.

```json
{
  "probes": {
    "baseline.shape": {
      "script": "metric_span.py",
      "parameters": {"axis": "x", "reference_mm": 60, "tolerance_mm": 0.2}
    }
  }
}
```

The supplied [metric span probe](probes/metric_span.py) reopens the USD through OpenUSD. To add a solver, fixture, or optical test, register its standalone Python program using `--probe-dir` at initialization. Programs in that directory are operator-owned executable code. The controller freezes and hashes each selected script, sends a JSON request containing the candidate, digest, check, and parameters on standard input, and reads its JSON result on standard output. Return the independently calculated `candidate_sha256`, a `pass` or `fail` status and a finding. Return a named numerical measurement with matching units when the brief sets a limit. Installed tool dependencies must be available on the worker. Registered probes run again on subsequent modeling, runtime and close-up candidates. A failed instrument goes into the current revision. At a revision handoff, a failing instrument pauses the current step.

## What gets saved

### Recovering evidence on a paused run

An original observation uses its exact indexed path and a locator. A miscellaneous finding about generated geometry or simulation may instead use `source_kind="generated"` and cite a file in that finding's own proof. A read-only citation worker can amend the source fields of an existing builder receipt. The coordinator verifies the package digest and retains both receipts.

For missing evidence the reviewer may request `host_views` for frozen-camera NVIDIA renders or `loaded_pickup` for a coupled CPU physics trial. The first needs an inspection stage composed with the exact USDZ. The second needs an installed CPU solver, individual wheel measurements, a supported loaded trial and two counterfactuals. Each has an independent assessment and repeats on the revised package. Negative results remain visible to the next pass. Requests for genuinely missing real-world observations still pause for input.

A named-view plan can specify up to 96 views with a camera, resolution, time code and OVRTX sensor update count per view. The default keeps the authored lighting. A relative optical study can request `lighting="matched"`. If a frame is effectively black, the renderer tests a bounded light adjustment, then rerenders the whole set with one gain. The receipt records the gain, per-frame sampling and image statistics. Absolute photometric tests should use authored lighting. Runtime and close-up reviewers receive native evidence bound to their current build.

A delivery builder that needs a GPU take may submit a tool blocker with `evidence_kind="host_views"`, its saved camera setup, and the path and digest of its candidate. The coordinator captures the requested frames on the host and passes them back to the builder and reviewer in the same attempt. For an older pending delivery with a matching OVRTX tool blocker, use `--kind builder_views` with the checkpoint migration command below.

For an existing paused run with one of these specific blockers, check out the intended descendant commit and run `python extensions/real2sim/recover_run.py RUN --from-revision OLD_COMMIT --kind citations` (or `host_views` or `loaded_pickup` for a reviewed observation gap). Then use the usual `content-workflow-cli real2sim resume RUN`. The upgrade retains a digest-named copy of the original checkpoint, verifies the existing evidence and leaves the modeling-session count intact.

An attempt records the original request, pre-edit findings, prompts, session logs, editable source, build receipt, native visual evidence, reviewer measurements, decisions and unresolved issues. The supervisor checks file identity and numerical limits, requires a disposition for every scout finding, and routes regressions into the upcoming edit while preserving completed passes. The reviewer must establish the physical meaning of the measurements. Physical validation requires the relevant simulator and task-specific probes. The canonical stills cover only visual readback.

Use `status` to find the accepted passes, USDZ path, delivery candidate, active checkpoint and open findings. Use `resume` after fixing a tool outage or interrupted process. Completed phases are reused by hash. Supply changed observations or a revised use contract in a new versioned run, with the prior receipts and package in the inputs if useful. A blocked run returns exit code 3. A command or integrity error returns nonzero with the attempt intact. Per-run locks serialize asset edits. `python extensions/real2sim/batch.py runs/a runs/b --jobs 2` runs independent initialized assets with bounded concurrency. Provider billing limits belong to your execution environment.

## Offline pre-deployment check

From the checkout root, use the Python 3.12 environment intended for deployment. This command compiles the extension and both CLI integration modules, runs the unit and functional tests, and requires the CPU-only OpenUSD tests to execute.

```bash
python extensions/real2sim/check_offline.py --require-openusd
```

The suite drives intake, all eight passes, runtime verification and delivery with disposable files and stand-in agent and render processes. It tests repair routing, worker interruptions and receipts, retry limits, independent measurement failures, evidence integrity, knowledge publication recovery, and the asset inside the final ZIP. The CPU tests reopen NVIDIA's bundled lightbulb USDZ and measure it against a passing and a deliberately wrong reference. It requires no model login, renderer, GPU or cloud connection. On a machine with only Python and Git, omit `--require-openusd` to run the controller suite and see explicit skips for the CPU USD cases.

On the L4, `content-workflow-cli real2sim doctor --probe` is a separate live check of provider authentication and OVRTX readiness. A new specimen still requires a live run to evaluate the quality of its reconstruction and physical behavior.
