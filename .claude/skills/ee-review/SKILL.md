---
name: ee-review
description: Run an independent second-engineer review of an electronics design in this workspace (a project folder, schematic revision, routed board, order package, idea folder or coordinator run) with recalculation, ngspice simulation, derating and board checks. Use when the user asks for a second opinion, a design review, or to check another AI's or a previous session's work.
argument-hint: <project or revision path> [focus]
---

Review the design at: $ARGUMENTS

Delegate the review to the `ee-reviewer` agent so its context stays separate
from the work being reviewed. Give it:
- the design path and the requirements file that governs it (the one the project's
  CURRENT.md cites; if CURRENT.md names another revision as official, tell the user);
- any focus the user named (for example power, protection or noise);
- the instruction to save simulation outputs under `build/review-<short-name>/`.

When the agent returns, give the user:
1. Verdict: pass, revise or blocked.
2. Blockers, each with reference, pin or net, the numbers and the source.
3. Warnings.
4. What was verified independently, including the simulation results and the
   corners covered.
5. Disagreements with the original engineer.
6. Who reviewed. If it was the same AI that designed, say so, and that another AI must
   review before anything is ordered, unless none is available and the user chose this
   reviewer (AGENTS.md, "Engineering Decision Ownership").

If the user wants the review recorded alongside the project, offer to run
`python -m tools.coordinator review` so that the findings are snapshotted with
hashes. Do not change the design or any approval records as part of a review.
