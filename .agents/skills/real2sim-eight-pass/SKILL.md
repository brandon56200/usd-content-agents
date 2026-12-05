---
name: real2sim-eight-pass
description: Reconstruct one observed asset through eight evidence-gated Real2Sim refinement passes with NVIDIA USD Content Agents. Use for a new observation-to-asset run or to inspect, resume, or repair an existing eight-pass run.
---

Start at the repository root. Check the task contract and input folder. Use the extension CLI and the procedures in [the operator guide](../../../extensions/real2sim/README.md). A stable specimen ID lets the library recognize repeat observations of the same object.

Run `python extensions/real2sim/control.py doctor` on the execution host. Initialize one run, inspect its state, and use `run` to process it. The coordinator owns pass order, fresh sessions, native evidence, forward-only routing of current and miscellaneous revisions and admissions. An individual pass worker executes only its assigned role, using the native capabilities appropriate for that asset. It returns the requested receipt to the coordinator. Keep stage-specific experiments, source uncertainty and uncovered regions visible.
