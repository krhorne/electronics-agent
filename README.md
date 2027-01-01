# electronics-agent

AI agents that design KiCad boards, with a second AI checking the work.

You describe a circuit in plain words. An AI coding agent (Claude Code, Codex or Gemini) works as the electrical engineer: it picks parts from data sheets, calculates, simulates, draws the schematic and routes the board. A second AI then checks the result without relying on the first one's conclusions. You approve the steps that matter.

This repository holds the rules the agents follow, and the Python and C++ tools they run. The agents themselves are not included.

> **Status: experimental.** No board made with this workflow has been built and measured yet. Passing checks and simulations do not prove that a circuit works, is safe or meets any standard. Have a qualified person review a design before you build it.

## How it works

### The parts of the agent

```mermaid
flowchart TD
    You["<b>You</b><br/>describe, answer,<br/>approve, order"]
    Rules["<b>Rules and skills</b><br/>AGENTS.md, standards,<br/>step-by-step guides"]
    Lead["<b>Lead AI</b><br/>designs"]
    Tools["<b>Tools</b><br/>calculate, simulate,<br/>draw, route, check"]
    Programs["<b>Other programs</b><br/>KiCad, ngspice,<br/>Freerouting (optional)"]
    Files["<b>Project folder</b><br/>revisions, calculations,<br/>checks, report"]
    Second["<b>Second AI</b><br/>checks independently"]
    You <-->|"request, questions, approval"| Lead
    Rules --> Lead
    Lead --> Tools
    Tools --> Programs
    Tools --> Files
    Files --> Second
    Second -->|findings| Lead
```

You follow the work in the project's report. Both AIs follow the same rules and run the same tools. Claude, Codex or Gemini can take either part, and nobody reviews their own work. If you have only one of them, the agent asks who shall review: another session of the same AI, or somebody you bring in.

### The steps of a design

```mermaid
flowchart TD
    A["You: what the device must do"] --> B["Requirements as numbers,<br/>open questions back to you"]
    B --> C["Parts and data sheets,<br/>hand calculations"]
    C --> D["Simulation at the limits of supply,<br/>tolerance and temperature"]
    D --> R1["The second AI reviews the plan"]
    R1 -->|findings| C
    R1 -->|no open findings| K1{"You approve<br/>the plan"}
    K1 --> E["KiCad schematic, rule check,<br/>netlist compared with the plan"]
    E --> F["Placement, critical copper by hand"]
    F --> G["Freerouting routes the rest"]
    G -->|passes| I["Checks of the finished board:<br/>return paths, currents, weak vias, heat, radio noise"]
    G -->|does not pass| H["Our own router"]
    H --> I
    I --> J["The second AI reviews the board"]
    J -->|findings| F
    J -->|no open findings| N["Program for the processor, if there is one:<br/>compiled, tested without the board, reviewed"]
    N -->|the board needs a change| E
    N --> L["Order files, compared<br/>with the reviewed board"]
    L --> K2{"You approve<br/>the order"}
    K2 --> M["You place the order"]
```

The agent never orders, uploads or pays for anything.

There are two ways to work:

- **Everyday route.** You open this folder in your AI tool and ask. [AGENTS.md](AGENTS.md) tells the agent what to do. It shows you the steps at the start and stops three times: for your answers to its questions, for your approval of the plan, and for your decision about the order. These are written rules: the agent is told to follow them, but no program enforces them.
- **Strict route.** `tools.coordinator` runs two AIs against each other, one designing and one reviewing. Code enforces your approval before a schematic is generated. It works with Claude and Codex, and ends at the schematic. Its guide was written for Windows. See [docs/coordinator.md](docs/coordinator.md).

### Following a design

Every project has a report from its first day, and the agent updates it after each step. Open `projects/<name>/REPORT.html` in your browser. It shows what needs your answer, how the circuit works, the design choices with their reasons, the schematic, the board, the simulation results, the heat and the radio noise, and how much margin is left to each limit.

You can answer the agent's questions there, or in the chat. In the report you click a choice or write your own answer, press **Copy answers**, and paste the text into the chat. The page itself sends nothing, and an approval counts only in the chat.

![Part of the report of the LED test: the design choices, the schematic, the board and the simulation](docs/report-example.png)

For heat and radio noise the report also shows a 3D view that you can turn: how the air moves through the case and how warm each part gets, and how strong the radio noise is around the board and its cables. Here with two invented examples:

![Two 3D views. Top: a box with air slots, colored by temperature, with the paths of the air and a list of parts with their limits. Bottom: a dome around a board on a table, red where the radio noise is over the limit for homes and blue where it is under, with the noise at each frequency beside it](docs/3d-views.png)

Both are calculated, not measured.

A project can also have a section with animations, such as a slowed-down vibration. Each runs in the report while you look at it. The agent writes these pages for the project; there is no tool for them here.

The agent writes the words in `REPORT.md`, as in the [LED test](projects/led_test/REPORT.md). It also writes the block diagram there, as a few lines of text that GitHub and the report draw. In the report its boxes are arranged like the parts on the board, and the check compares them with the schematic. The pictures, curves and margins come from the project's own files. To make the page yourself, run `python -m tools.report update projects/led_test`.

The same command finds steps without evidence, values over their limit, checks that belong to an older board, and a report that is older than the project. It cannot tell whether every sentence is true.

## What you need

| | |
|---|---|
| KiCad | **10.0.8 on Windows or 10.0.9 on a Mac.** The tools refuse other versions until they are tested (`tools/kicad_cli/host.py`). Linux has not been tried |
| Python | 3.14 is what we tested. Most tools need only its standard library |
| numpy | For the current, heat and radio noise tools |
| C++ compiler | `clang++` or `g++`, for our router and the heat solver |
| An AI agent | Claude Code, Codex or Gemini, with your own account |
| Freerouting 2.5.0 | Optional. See below |

ngspice comes with KiCad. The heat solver runs on a Mac only.

## Set up

```sh
git clone https://github.com/krhorne/electronics-agent.git
cd electronics-agent
python3.14 -m venv ~/.venvs/electronics-agent
~/.venvs/electronics-agent/bin/python -m pip install numpy
source ~/.venvs/electronics-agent/bin/activate
python -m tools.ready
```

The `python3` that comes with a Mac is too old, so install 3.14 first. On Windows, start with `py -3.14 -m venv` and activate with `Scripts\Activate.ps1`. The last command only looks: it says what this computer has, what is missing, and what does not work without it. At the start of every project the agent lists for you what is missing.

**Freerouting** is a separate program under the GPL-3.0 licence and is not included. To use it, get version 2.5.0 from [its own releases page](https://github.com/freerouting/freerouting/releases/tag/v2.5.0) and put it here:

- Mac: `build/tools/freerouting-2.5.0/freerouting.app`
- Windows: `build/tools/freerouting-2.5.0/freerouting-2.5.0.jar`, with a Java runtime in `build/tools/jdk-25.0.5+8-jre`

Git leaves `build/` out, so a second copy of this repository does not have it. There, a link is enough: `mkdir -p build && ln -s /path/to/the/first/copy/build/tools build/tools`.

Without it our own router works alone. That one needs a four-layer board with ground on the second layer and all surface parts on top.

## Try it

This makes a small LED board from a [text description of the circuit](projects/led_test/circuit_pcb_stage1.json). It needs KiCad but no AI:

```sh
python -m tools.pcb projects/led_test/circuit_pcb_stage1.json --output-dir build/led
python -m tools.routing build/led/led_test.kicad_pcb --config projects/led_test/routing.json --output-dir build/led-routed
```

Open `build/led-routed/led_test.kicad_pcb` in KiCad. The same board, with all its reports, is in [projects/led_test](projects/led_test/CURRENT.md). It is a test of the tools, not a product.

Then open the folder in your AI agent and ask for something small, for example what is written in [examples/led-request.md](examples/led-request.md).

## The tools

| Task | Command or folder |
|---|---|
| The report of a project, as a page for you, and its check | `tools.report` |
| What this computer has and lacks for the tools | `tools.ready` |
| Rule checks and exports with KiCad | `tools.kicad_cli` |
| Schematic from a circuit description | `tools.schematic`, `tools.synthesis` |
| Questions and checks for connector protection | `tools.schematic.protection` |
| Circuit simulation with ngspice, over all corners | `tools.simulation`, [guide](docs/simulation.md) |
| Hand calculations, evaluated again by Python | `tools/calculations.py` |
| Routing: Freerouting first, then our router | `tools.routing.auto` |
| Return paths, weak vias, fast pairs | `tools.pcb.route_review` |
| Length and vias from each supply pin to its capacitor | `tools.pcb.decoupling` |
| Current, heating and voltage loss in the copper | `tools.pcb.currents` |
| Temperatures of a board in its case, with a picture and a 3D view of the moving air | `tools.thermal` |
| Estimate of radio noise, about ±10 dB at best, with a 3D view of the field and the cables | `tools.emi` |
| Order files for JLCPCB and PCBWay, and their check | `tools.pcb.jlcpcb`, `tools.pcb.pcbway` |

The engineering rules behind them are in [docs/engineering-standards.md](docs/engineering-standards.md). The skills in `.claude/skills` and `.agents/skills` describe the longer jobs step by step.

The files `docs/phase*.md` record how the older tools were built and tested.

## Tests

```sh
KICAD_INTEGRATION=1 python -m unittest discover -s tests
```

In PowerShell, set it first with `$env:KICAD_INTEGRATION = '1'`. Without this setting the tests that need KiCad are skipped, and the run still says "OK". The Freerouting test is skipped when Freerouting is not installed.

## Limits

- Nothing here has been confirmed on real hardware.
- This version was tested on one Mac. The older parts were also tested on a Windows PC.
- The simulations are only as good as their models. An AI wrote some of them.
- The radio noise tool can compare two designs. It cannot tell you that one will pass a test.
- The AI can be wrong in ways that the checks do not catch. The review by a second AI helps, but it does not replace an engineer.
- When you use an AI agent, your requirements and design files go to its provider.
- The tools that search for parts at JLCPCB send part numbers to two public services, easyeda.com and jlcsearch.tscircuit.com.

## Licence

[MIT](LICENSE). It covers this repository, not KiCad, Freerouting, or the data sheets and libraries of part makers, which have their own terms.

KiCad, Freerouting, JLCPCB, PCBWay and the AI providers are not involved in this project and do not endorse it.
