# The coordinator: the strict, approval-gated route

One model leads and the other reviews. By default Claude leads and Codex
reviews; `--lead codex --reviewer claude` swaps them. The reviewer first derives
its own engineering checks from the requirements and supplied evidence, then
reviews the lead's exact proposal.

Before any review, Python does the following:

- resolves installed KiCad symbols and footprints;
- checks the recorded manufacturer evidence and per-rail supply ratings;
- runs electrical rule checks (floating inputs, decoupling, pull-ups);
- re-evaluates every structured calculation;
- simulates the circuit with ngspice across the proposal's corners
  ([docs/simulation.md](simulation.md)).

Hand calculations linked to a simulated measurement must agree with it. A failed
measurement, wrong arithmetic or a missing simulation blocks the proposal.

If the reviewer asks for changes, the lead revises. The lead may instead dispute
a blocker with evidence. A dispute that is still unresolved after a further
round stops the run and is recorded in `disagreement.json` for your decision.
Missing decision-critical information or unsupported work blocks generation.

## New options

- `--lead claude|codex`, `--reviewer claude|codex`: assign the roles.
- `--context FILE` (repeatable): project history, such as earlier reviews,
  calculations and requirement revisions. It is snapshotted and hashed like
  evidence but cannot be cited as manufacturer evidence.
- `--evidence` also accepts vendor SPICE model files (`.lib`, `.cir`, `.sub`,
  `.mod`, `.sp`, `.spi`). Simulation models then reference them by snapshot path.
- `--focused-review`: one review pass per engineering lens (pinout, power,
  protection, analog, thermal), merged conservatively. It makes five times as
  many reviewer calls.
- When Claude is a participant, it can open the snapshotted evidence and context
  files, including PDFs, with a read-only file tool. It has no shell, web, MCP or
  repository access. Codex receives text content only.
- Designs over 40 components declare `sheets` and are generated as hierarchical
  schematics, with ERC and the independent netlist comparison.
- Each round writes `engineering-review.md`, a readable summary of the JSON
  records.

## Independent review of an existing design

To have one model review work done elsewhere (for example a design built in an
interactive session):

```powershell
python -m tools.coordinator review .\my-device-requirements.md `
    --circuit projects\my_device\schematic_r1\source\circuit.json `
    --sheets projects\my_device\schematic_r1\source\sheets.json `
    --symbol-lib projects\my_device\schematic_r1\source\libraries `
    --context projects\my_device\engineering-review.md `
    --reviewer claude --run my-device-review
```

Add `--simulation`, `--calculations` and `--part-evidence` when they exist;
their absence is reported as a finding. The review command produces findings
only. It cannot approve, generate or modify a design.

## Fetching evidence

```powershell
python -m tools.evidence fetch https://www.ti.com/lit/ds/symlink/opa192.pdf --output projects\x\evidence\opa192.pdf
```

The command writes the file and `opa192.pdf.source.json` (URL, HTTP status,
SHA-256 and retrieval time) and refuses to overwrite. Provenance is not
authenticity: confirm the domain and cite exact pages.

## Set up in VS Code

Open this repository's folder in VS Code and use its PowerShell terminal. The
coordinator uses the project's existing Python standard-library tools and
validated KiCad installation (`tools/kicad_cli/host.py`). It needs the Windows Claude Code and Codex
executables and signed-in accounts. Claude Code needs version 2.1.248 or later
for restricted mode. See the [Claude Code Windows setup](https://code.claude.com/docs/en/setup#install-on-native-windows)
and [Codex CLI documentation](https://developers.openai.com/codex/cli/).

```powershell
python -m tools.coordinator doctor
codex login status
```

Sign in to Claude Code in VS Code or with `claude auth login` if its CLI is on
PATH. The coordinator checks PATH, the default Claude native install location
and the Windows VS Code extensions. Codex discovery also checks `.vscode` and
`.vscode-insiders` for the newest installed OpenAI extension's native CLI, matched
to x64 or ARM64. An explicit executable override takes priority; an invalid
override fails rather than silently choosing another installation. For a different installation, set the full
native `.exe` path for the current terminal.

```powershell
$env:ELECTRONICS_CLAUDE_EXE = "$env:USERPROFILE\.local\bin\claude.exe"
# If needed, use the actual path reported by Codex setup:
# $env:ELECTRONICS_CODEX_EXE = 'C:\path\to\codex.exe'
```

`doctor` checks the local executables, required flags and KiCad version.
`plan` exercises the signed-in model services. Planning sends the requirements,
shared standards, supplied text evidence and review data to the model providers.
Only include material you intend to share with those services. The run directory
retains the exact prompts, responses, process exit codes and checks locally.

## Plan, review and approve

Create a UTF-8 requirements file in VS Code. For a first schematic experiment,
you could ask for a 5 V low-voltage LED indicator with a two-pin input, 1 kΩ
±5% resistor, assumed LED drop of 1.8–2.2 V and explicit power-source
connections. State that generic parts and unverified ratings are acceptable for
this experiment. For a real design, include voltage/current limits, tolerances,
interfaces, load and environmental constraints. Request the actual deliverables
you need so unsupported items appear in the review.

```powershell
python -m tools.coordinator plan .\request.md --run led-first
```

Use repeated `--evidence` options for datasheet snapshots and focused UTF-8
excerpts. Label excerpts with the manufacturer URL, document revision and exact
page/table, including the operating conditions. The coordinator snapshots and
hashes both. Claude can open the snapshotted PDFs directly. Codex receives PDF
names and hashes only, so still supply focused text excerpts for the facts
both reviewers must check. The existing Python evidence checker verifies provenance and
recorded pin/supply consistency. Source authenticity and interpretation remain
review tasks.

```powershell
python -m tools.coordinator plan .\request.md --run sourced-first --evidence .\datasheet.pdf --evidence .\datasheet-excerpts.md
```

Open the final `round-XX` folder printed in the terminal. Read `proposal.json`,
`assessment.json` and `review.json`, and check the assumptions and cited evidence.
The assessment includes installed pad shapes, positions, and up to 40 front
silkscreen and fabrication graphics per footprint. These identify orientation
features and support the symbol-to-pad review. Connector voltage assignments
come from the schematic, and physical part identification still needs checking.
`baseline.json` holds Codex's checks before it received Claude's proposal. A
blocked run retains its findings. Incorporate new information into the request
or evidence and use a fresh run name.

The models receive explicit layout rules: optional `at` coordinates use the
1.27 mm grid (for example `[50.8, 50.8]`); omitting `at` requests automatic grid
placement. Invalid coordinates must be revised before approval. Python validates
installed libraries during planning. Neither library checks nor bad placement
should be deferred to native generation. Power flags are explicit components
when needed, and are not automatically added for passive-only LED circuits.

If you approve the exact schematic experiment and its assumptions, run the
approval command and type the digest-bound confirmation it prints. Generation
is a separate command. Changes to the reviewed inputs, reports, checked
libraries or backend require a new review.

```powershell
python -m tools.coordinator approve led-first
python -m tools.coordinator generate led-first
```

Open the printed `design.kicad_sch` in KiCad for visual inspection. ERC and the
independent exported-netlist check must both pass before the coordinator writes
a successful result. Keep edits in a new revision. A failed generation retains
its logs and any partial output in its own directory. Each attempt uses a fresh
folder under `build\coordinator`.

## Check a supplied PCB

For a board designed separately in KiCad against that exact approved schematic,
pass the generation folder name printed by `generate` and the native board
path. The coordinator copies the schematic, board and any same-stem project
and custom rules, then runs native DRC and schematic parity on the copy. Use a
self-contained board project. Inspect the report's ignored checks and rule
settings as part of review.

```powershell
python -m tools.coordinator verify-board led-first schematic-REPLACE_WITH_ID .\board\design.kicad_pcb
```

Schema-v2 automatic PCB placement and routing require a qualified backend
extension. The existing schema-v1 LED workflow and its approval records remain
available through their original commands. The coordinator's `release` command
reports the manufacturing block. Any future release path needs physical-design
qualification and a separate human release approval. ERC, DRC and parity are
checks of the recorded design. Functional, safety and manufacturing validation
require additional evidence.

The coordinator writes to fresh run folders and uses an isolated working
directory for each model call. The models cannot issue coordinator commands.
Approval receipts and hashes provide local change detection. Treat the Windows
account and project files as trusted because someone with write access can edit
local records or use the existing tools directly.

## Run the tests

```powershell
python -m unittest tests.test_coordinator -v
$env:KICAD_INTEGRATION = '1'
python -m unittest tests.test_coordinator -v
Remove-Item Env:KICAD_INTEGRATION
```

Tests substitute deterministic model replies and use a scratch directory for
the test approval. Integration mode uses real KiCad for schematic generation,
ERC, netlist verification and a mismatched-PCB rejection.
