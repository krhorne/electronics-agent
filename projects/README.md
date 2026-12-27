# Projects

The rules are in [AGENTS.md](../AGENTS.md). In each project, the report (`REPORT.md`, and `REPORT.html` made from it) tells a person how the design is going, and `CURRENT.md` says what is official.

| Project | What it is | State |
|---|---|---|
| [led_test](led_test/CURRENT.md) | A plug, a resistor and an LED: the first schematic and board made with these tools | Finished as a test of the tools. Not for manufacture |

## A new project

Make `projects/<name>/` with the two files below, run `python -m tools.report new projects/<name>` for its `REPORT.md`, and add a line above. The report is needed from the first day and is updated after every step. Choose a name that stays true when a value changes.

`README.md`: what it is, for whom, the main numbers, and "Read CURRENT.md first".

`CURRENT.md`, shortest form:

```markdown
# Current revision
- **Lead:** who, since when. **Branch:** name.
- **Official:** schematic rN, board rN, case rN, with links. Asked for by the user on <date>.
- **Requirements:** link.
- **Reviewed:** by whom, result, link. **Not done yet:** list.
- **Open decisions for the user:** list.
- **Next free numbers:** schematic rN+1, board rN+1.
```

## A new idea

Make `projects/<project>/ideas/<idea>/README.md`:

```markdown
# <the question in one sentence>
- **State:** exploring | adopted in <revision> | dropped. **Who, since when:** ...
- **Why it is worth a look:** ...
- **Result:** numbers, with the calculation, simulation or source next to them.
- **What it would change in the project:** parts, board size, cost, tests.
```

An idea counts its own revisions from r1 and changes nothing outside its folder. When one is adopted, it goes into the project's next official revision.
