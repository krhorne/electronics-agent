"""What protects each connector pin: a table for the reviewer, questions for the user ("Circuit Protection" in docs/engineering-standards.md).

    python -m tools.schematic.protection <netlist.xml or .kicad_sch> --answers planning/protection-rN/protection.json
      --ask         ask the user in the terminal what the drawing cannot say; each answer is saved at once, Enter leaves a question open
      --questions   print the open questions, for an AI that asks the user in the chat
      --set J3.where=outside J3.normal_v="1=2.5 5=10"      save answers given in the chat
      --start       write the file with an empty place for everything that is open, the data sheet values too

It follows each pin of each connector through resistors, coils, fuses, diodes and transistors to the first chip, and names the protection parts on the way.
"clamps" (by value of the part: working_v, clamp_v, source) and "chips" (by U6 or U6.7: max_v, max_ma, source) hold data sheet values, looked up by the engineer,
never guessed. max_v is the highest voltage the pin survives with the board on, max_ma the current it survives. "accepted" holds findings that stay, with the reason:
{"J3.5 dead": "the user connects the source last"}.

FAULT: a number is over its limit. LOOK: a place to decide on. OPEN: an answer or a data sheet value is missing. Exit code 1 only for FAULT.
The currents leave out the voltage of the chip's own diodes, so they are a little too high.
Not seen: connectors on a plug-in module, parts not fitted, series capacitors, how close the parts stand (pcb-review), the energy of a surge."""
import argparse
import json
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

from tools.synthesis.electrical import is_ground

CLAMP = re.compile(r"TVS|\bESD|transient|zener|varistor|surge|SM[ABCF]J\d|P[46]KE|PESD|TPD\dE|USBLC|BZT|BZX", re.I)
SUPPLY = re.compile(r"(^|[_+-])(V(IN|CC|DD|BAT|BUS|SYS|M)|\d+V\d*)(_|\d|$)", re.I)
DIRECT, LONG = 100, 10                                              # ohm, m: OUR OWN choice, below / above it a pin or cable is named
YES = {"y": True, "yes": True, "true": True, "n": False, "no": False, "false": False}
WHERE = {"o": "outside", "b": "bench", "i": "inside"}
QUESTIONS = {                                                       # key: kind, question, also asked for a cable on the bench (b) or inside the box (i)
    "what": ("text", "What gets plugged in here?", "bi"),
    "where": ("where", "Where does the cable go? outside = out of the box, bench = only on the workbench, inside = it stays in the box", "bi"),
    "normal_v": ("volts", "Highest normal voltage against ground, in volts? One number for all pins, or for each pin: 1=2.5 5=10", "i"),
    "wrong_v": ("volts", "Highest voltage that can get there by mistake, for example from a wrong cable? 0 = none", "b"),
    "live": ("yes", "Can it be plugged in or pulled out while the power is on?", ""),
    "dead": ("yes", "Can the other side have power while this board is switched off?", "i"),
    "turned": ("yes", "Can the plug go in the wrong way round, or into another socket?", "i"),
    "short": ("yes", "Can the wires or pins touch each other or ground, for example in a damaged cable?", "b"),
    "cable_m": ("number", "Longest cable, in metres?", "")}
short_name = lambda net: net.rsplit("/", 1)[-1]  # noqa: E731


def ohms(text):
    m = re.match(r"\s*(\d+(?:\.\d+)?)?\s*([RkKMm]?)(\d+)?", text or "")
    if not m or not (m[1] or m[3]):
        return None
    return float((m[1] or "0") + ("." + m[3] if m[3] else "")) * {"k": 1e3, "K": 1e3, "M": 1e6, "m": 1e-3}.get(m[2], 1)


def value(kind, text):
    """An answer as typed. Raises ValueError if it does not fit the question; None: leave it open."""
    text = str(text).strip()
    if text in ("", "?"):
        return None
    if kind == "yes":
        if text.lower() not in YES:
            raise ValueError("please answer y or n, or press Enter if you do not know")
        return YES[text.lower()]
    if kind == "where":
        if text[0].lower() not in WHERE:
            raise ValueError("please answer outside, bench or inside")
        return WHERE[text[0].lower()]
    if kind == "text":
        return text
    number = lambda t: abs(float(re.sub(r"[±+vVm\s]", "", t.replace(",", "."))))  # noqa: E731
    try:
        if kind == "volts" and "=" in text:
            return {k: number(v) for k, v in re.findall(r"(\w+)\s*=\s*(\S+)", text)}
        return number(text)
    except ValueError:
        raise ValueError("please give a number" + (", or 1=2.5 5=10" if kind == "volts" else "")) from None


class Circuit:
    def __init__(self, path):
        path = Path(path)
        if path.suffix == ".kicad_sch":
            from tools.kicad_cli import KiCad
            with tempfile.TemporaryDirectory() as folder:
                KiCad(log=Path(folder) / "log.jsonl").netlist(path, Path(folder) / "netlist.xml")
                root = ET.parse(Path(folder) / "netlist.xml").getroot()
        else:
            root = ET.parse(path).getroot()
        self.parts, self.nets, self.pins = {}, {}, {}
        for c in root.iter("comp"):
            lib = c.find("libsource")
            words = " ".join([c.findtext("value") or "", lib.get("part") or "", lib.get("description") or ""] + [p.get("value") or "" for p in c.findall("property") if p.get("name") == "ki_keywords"])
            if not any(p.get("name") == "dnp" for p in c.findall("property")):
                self.parts[c.get("ref")] = {"value": c.findtext("value") or "", "lib": lib.get("lib") or "", "words": words}
        for n in root.iter("net"):
            nodes = [(x.get("ref"), x.get("pin"), x.get("pinfunction") or "", x.get("pintype") or "") for x in n.iter("node") if x.get("ref") in self.parts]
            self.nets[n.get("name")] = nodes
            for r, p, f, t in nodes:
                self.pins.setdefault(r, {})[p] = (n.get("name"), f, t)

    def kind(self, ref):
        part, letters = self.parts[ref], re.match(r"[A-Za-z]+", ref)[0].upper()
        if letters in ("TP", "H", "MH", "FID", "JP", "SW", "C"):
            return "passive"
        if part["lib"].startswith("Connector") or letters in ("J", "CN", "CON"):
            return "connector"
        if CLAMP.search(part["words"]):
            return "clamp"
        return {"R": "R", "RN": "R", "L": "coil", "FB": "coil", "F": "fuse", "D": "diode", "Q": "Q"}.get(letters, "chip")

    def connectors(self):
        def usable(ref):
            nets = {v[0] for v in self.pins.get(ref, {}).values()}
            return self.kind(ref) == "connector" and any(not is_ground(short_name(n)) and not n.startswith("unconnected") for n in nets)
        return sorted((r for r in self.parts if usable(r)), key=lambda r: (re.sub(r"\d", "", r), int(re.sub(r"\D", "", r) or 0)))

    def supply(self, net):
        return bool(SUPPLY.search(short_name(net))) or any(t.startswith("power") for _, _, _, t in self.nets[net])

    def follow(self, start):
        """From a connector's net to the first chips: chips [(ref.pin, ohm, parts on the way)], clamps [(ref, other net, parts before it)]."""
        chips, clamps, seen, todo = [], [], {start}, [(start, 0.0, [])]
        while todo:
            net, r, way = todo.pop(0)
            nodes = self.nets[net]
            active = [(ref, p) for ref, p, f, t in nodes if self.kind(ref) == "chip"]
            chips += [(f"{ref}.{p}", r, way) for ref, p in active]
            for ref, p, f, t in nodes:
                kind = self.kind(ref)
                others = {n for q, (n, g, _) in self.pins[ref].items() if n != net and not (kind == "Q" and g.split("_")[0] == "G")}
                if kind == "clamp":
                    if ref not in [c[0] for c in clamps]:
                        clamps.append((ref, next((n for n in sorted(others) if is_ground(short_name(n))), min(others, default="?")), way))
                    continue
                if kind == "Q" and f.split("_")[0] == "G":
                    chips.append((f"{ref}.{p}", r, way))
                if kind not in ("R", "coil", "fuse", "diode", "Q"):
                    continue
                for other in others - seen:
                    if is_ground(short_name(other)):
                        continue
                    if kind == "diode" and not self.supply(start):      # a diode from a signal to a supply takes a surge there; in a supply line it is in series
                        clamps.append((ref, other, way))
                        continue
                    ohm = (ohms(self.parts[ref]["value"]) if kind == "R" else 0) or 0
                    if active or len(way) >= 6 or (kind == "R" and ohm >= DIRECT and self.supply(other)):   # beyond the first chip, or a pull-up
                        continue
                    seen.add(other)
                    todo.append((other, r + ohm, way + [ref]))
        return chips, clamps


def table(circuit):
    """{connector: [{pins, net, ground, chips, clamps, out, supply}]}, one entry for each net."""
    result = {}
    for ref in circuit.connectors():
        rows = {}
        for pin, (net, _, _) in sorted(circuit.pins[ref].items(), key=lambda i: (len(i[0]), i[0])):
            if net.startswith("unconnected"):
                continue
            rows.setdefault(net, {"pins": [], "net": net})["pins"].append(pin)
        for net, row in rows.items():
            row["ground"] = is_ground(short_name(net))
            row["chips"], row["clamps"] = ([], []) if row["ground"] else circuit.follow(net)
            row["out"] = [f"{r}.{p}" for r, p, f, t in circuit.nets[net] if circuit.kind(r) == "chip" and (t in ("power_out", "output") or re.match(r"V?OUT", f))]
            row["supply"] = not row["ground"] and not row["out"] and circuit.supply(net)
        result[ref] = list(rows.values())
    return result


def missing(circuit, answers):
    """[(connector, key, question)] in the order to ask them."""
    result = []
    for ref in circuit.connectors():
        have = answers.get("connectors", {}).get(ref, {})
        result += [(ref, k, text) for k, (_, text, places) in QUESTIONS.items() if have.get(k) is None and (have.get("where") or "outside")[0] in "o" + places]
    return result


def store(circuit, answers, ref, key, text):
    if ref not in circuit.connectors():
        raise ValueError(f"{ref} is not a connector of this circuit: {', '.join(circuit.connectors())}")
    if key not in QUESTIONS:
        raise ValueError(f"{key} is not a question: {', '.join(QUESTIONS)}")
    answer = value(QUESTIONS[key][0], text)
    if isinstance(answer, dict) and set(answer) - set(circuit.pins[ref]):
        raise ValueError(f"{ref} has no pin {', '.join(sorted(set(answer) - set(circuit.pins[ref])))}")
    if answer is not None:
        answers.setdefault("connectors", {}).setdefault(ref, {})[key] = answer
    return answer


def findings(circuit, answers):
    """[(level, id, text)]; data [(place in the file, what is missing)]."""
    found, data, accepted = [], {}, answers.get("accepted", {})

    def say(level, name, text):
        found.append(("ACCEPTED", name, f"{text} — stays: {accepted[name]}") if accepted.get(name) else (level, name, text))

    def look_up(group, name, keys):
        have = answers.get(group, {})
        entry, name = have.get(name) or have.get(name.split(".")[0] if group == "chips" else name) or {}, name.split(".")[0] if group == "chips" else name
        for k in (*keys, "source"):
            if entry.get(k) is None:
                data[(group, name, k)] = True
        return entry
    for ref, rows in table(circuit).items():
        a = answers.get("connectors", {}).get(ref, {})
        inside = a.get("where") == "inside"
        bare = []
        volts = lambda key, pins: (lambda v: max((v.get(p, 0) for p in pins), default=0) if isinstance(v, dict) else v)(a.get(key))  # noqa: E731
        for row in rows:
            if row["ground"]:
                continue
            at, net = f"{ref}.{row['pins'][0]}", short_name(row["net"])
            real = [c for c in row["clamps"] if circuit.kind(c[0]) == "clamp"]
            normal, wrong = volts("normal_v", row["pins"]), volts("wrong_v", row["pins"])
            near = [chip for chip, r, _ in row["chips"] if r < DIRECT]
            if near and not inside and not row["clamps"] and not row["supply"]:
                bare.append((row["pins"][0], f"{net} ({', '.join(near[:3])}{', ...' if len(near) > 3 else ''})"))
            for clamp, other, way in real:
                part = circuit.parts[clamp]["value"]
                d = look_up("clamps", part, ("working_v", "clamp_v"))
                if d.get("working_v") is not None:
                    if normal and normal > d["working_v"]:
                        say("FAULT", f"{at} working", f"{net}: {normal:g} V is normal here, but {clamp} ({part}) is made for {d['working_v']:g} V at most: it leaks or conducts")
                    if wrong and wrong > d["working_v"] and not inside:
                        say("LOOK", f"{at} wrong", f"{net}: at {wrong:g} V by mistake {clamp} ({part}, {d['working_v']:g} V) may conduct for as long as it lasts. What limits the current?")
                if not any(is_ground(short_name(o)) for _, o, _ in real):
                    say("LOOK", f"{at} return", f"{net}: {clamp} leads to {short_name(other)}, not to ground. What takes the surge there?")
            if not row["out"] and not row["supply"]:
                for chip, r, way in row["chips"]:
                    if circuit.kind(chip.split(".")[0]) != "chip" or (not real and not wrong and not a.get("dead")):
                        continue
                    d = look_up("chips", chip, ("max_v", "max_ma"))
                    if d.get("max_ma") is None or d.get("max_v") is None:
                        continue
                    through = lambda v, r=r: (v / r * 1e3) if r else (float("inf") if v > 0 else 0)  # noqa: E731
                    say_ma = lambda i: "an unlimited current" if i == float("inf") else f"{i:.1f} mA"  # noqa: E731
                    top = max([(answers.get("clamps", {}).get(circuit.parts[c[0]]["value"]) or {}).get("clamp_v") or 0 for c in real] or [0])
                    for name, v, text in (("surge", top - d["max_v"], f"while {', '.join(c[0] for c in real)} holds a surge at {top:g} V"), ("wrong", (wrong or 0) - d["max_v"], f"at {wrong or 0:g} V by mistake"),
                                          ("dead", (max(normal or 0, wrong or 0)) if a.get("dead") else 0, f"at {max(normal or 0, wrong or 0):g} V with this board switched off")):
                        if through(v) > d["max_ma"]:
                            level = "LOOK" if name == "surge" else "FAULT"      # a surge is short; the data sheet's current is for longer
                            say(level, f"{at} {name}", f"{net}: {say_ma(through(v))} into {chip} {text}, {d['max_ma']:g} mA allowed ({r:g} ohm in series)")
            if row["supply"] and not inside:
                way = {p for _, _, w in row["chips"] for p in w}
                kinds = {circuit.kind(p) for p in way}
                for absent, name, text in (("fuse" not in kinds, "fuse", "no fuse. What opens before the wire or the board burns?"),
                                           (not kinds & {"diode", "Q"}, "reversed", "nothing in series against a reversed supply"),
                                           (not real, "surge", "no surge diode")):
                    if absent:
                        say("LOOK", f"{at} {name}", f"{net}: {text}")
                if a.get("live"):
                    say("LOOK", f"{at} live", f"{net}: plugged in with the power on, the cable and the capacitors can swing up to twice the supply" + (f", {2 * normal:g} V" if normal else "") + ". Compare with the limit of every part on this net, or simulate it")
            if row["out"] and a.get("short"):
                say("LOOK", f"{at} short", f"{net} comes from {', '.join(row['out'])}: what limits the current when it touches ground or the next pin, and does the part survive it for hours?")
            if row["out"] and a.get("dead"):
                say("LOOK", f"{at} backwards", f"{net} comes from {', '.join(row['out'])}: with this board switched off, the other side can feed it backwards. Does the data sheet allow that?")
        if bare:
            say("LOOK", f"{ref}.{','.join(p for p, _ in bare)} direct", f"less than {DIRECT} ohm and no protection part between the pin and the chip, against static or a wrong voltage: " + ", ".join(t for _, t in bare))
        names = [(p, short_name(r["net"])) for r in rows for p in r["pins"] if p.isdigit()]
        if a.get("turned") and len(names) > 1:
            last, by = max(int(p) for p in circuit.pins[ref] if p.isdigit()), dict(names)
            pairs = [f"{p} {n} on {last + 1 - int(p)} {by.get(str(last + 1 - int(p)), 'open')}" for p, n in names if by.get(str(last + 1 - int(p))) != n]
            if pairs:
                say("LOOK", f"{ref} turned", "plugged in the wrong way round (one row of pins): " + ", ".join(pairs))
        if (a.get("cable_m") or 0) > LONG and not inside:
            say("LOOK", f"{ref} cable", f"{a['cable_m']:g} m of cable: surges from motors, lightning or the vehicle need a decision of their own, with the standard it follows")
    order = {"FAULT": 0, "LOOK": 1, "ACCEPTED": 2}
    return sorted(dict.fromkeys(found), key=lambda f: order[f[0]]), list(data)


def report(circuit, answers):
    lines, (found, data) = ["# Protection of the connector pins", ""], findings(circuit, answers)
    for ref, rows in table(circuit).items():
        a = answers.get("connectors", {}).get(ref, {})
        said = ", ".join(f"{k} {v if not isinstance(v, bool) else 'yes' if v else 'no'}" for k, v in a.items() if v is not None and k != "what")
        lines += [f"## {ref}: {a.get('what') or circuit.parts[ref]['value']}", "", *([said, ""] if said else []), "| Pin | Line | Protection | First chip |", "|---|---|---|---|"]
        for row in rows:
            clamps = ", ".join(f"{c} {circuit.parts[c]['value']} to {short_name(o)}" + (f" behind {'+'.join(w)}" if w else "") for c, o, w in row["clamps"])
            chips = ", ".join(f"{c} through {'+'.join(w)}" + (f" ({r:g} ohm)" if r else "") if w else c for c, r, w in row["chips"][:4]) + (f" and {len(row['chips']) - 4} more" if len(row["chips"]) > 4 else "")
            lines.append(f"| {', '.join(row['pins'])} | {short_name(row['net'])} | {'ground' if row['ground'] else clamps or '**none**'} | {chips or '-'} |")
        lines.append("")
    lines += ["## Findings", ""] + ([f"- **{level}** `{name}` {text}" for level, name, text in found] or ["None."])
    questions = missing(circuit, answers)
    lines += ["", "## Open", ""] + [f"- For the user, {ref}: {', '.join(k for r, k, _ in questions if r == ref)} (--ask or --questions)" for ref in dict.fromkeys(q[0] for q in questions)]
    lines += [f"- From the data sheet: {g} {n}: {', '.join(k for a, b, k in data if (a, b) == (g, n))}" for g, n in dict.fromkeys(d[:2] for d in data)]
    if lines[-1] == "":
        lines.append("Nothing.")
    return "\n".join(lines), any(f[0] == "FAULT" for f in found)


def ask(circuit, answers, save, read=input, write=print):
    """One question after the other. Enter: not known, stays open. q: stop; everything so far is saved."""
    write("Some short questions about what is plugged in. Enter = I do not know, q = stop. Every answer is saved at once.\n")
    shown, skipped = None, set()
    while True:
        todo = [q for q in missing(circuit, answers) if q[:2] not in skipped]
        if not todo:
            write("\nThat is all, thank you.")
            return
        ref, key, text = todo[0]
        if ref != shown:
            shown = ref
            write(f"\n{ref} \"{circuit.parts[ref]['value']}\": " + ", ".join(f"{p} {short_name(n[0])}" for p, n in sorted(circuit.pins[ref].items(), key=lambda i: (len(i[0]), i[0]))))
        try:
            typed = read(f"  {text}{' (y/n)' if QUESTIONS[key][0] == 'yes' else ''} ")
        except (EOFError, KeyboardInterrupt):
            write("\nStopped. The answers so far are saved.")
            return
        if typed.strip().lower() == "q":
            write("Stopped. The answers so far are saved.")
            return
        try:
            if store(circuit, answers, ref, key, typed) is None:
                skipped.add((ref, key))
            else:
                save()
        except ValueError as exc:
            write(f"  {exc}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("circuit")
    parser.add_argument("--answers", type=Path)
    parser.add_argument("--ask", action="store_true")
    parser.add_argument("--questions", action="store_true")
    parser.add_argument("--set", nargs="+", default=[], metavar="J3.where=outside")
    parser.add_argument("--start", action="store_true")
    parser.add_argument("--output", type=Path, help="write the report there too")
    args = parser.parse_args(argv)
    if (args.ask or args.set or args.start) and not args.answers:
        parser.error("--ask, --set and --start need --answers FILE, the place to save them")
    circuit = Circuit(args.circuit)
    answers = json.loads(args.answers.read_text(encoding="utf-8")) if args.answers and args.answers.exists() else {}

    def save():
        args.answers.parent.mkdir(parents=True, exist_ok=True)
        args.answers.write_text(json.dumps(answers, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for item in args.set:
        place, _, text = item.partition("=")
        ref, _, key = place.partition(".")
        try:
            store(circuit, answers, ref, key, text)
        except ValueError as exc:
            parser.error(f"{item}: {exc}")
    if args.set:
        save()
    if args.start:
        for ref, key, _ in missing(circuit, answers):
            answers.setdefault("connectors", {}).setdefault(ref, {}).setdefault(key, None)
        for group, name, key in findings(circuit, answers)[1]:
            answers.setdefault(group, {}).setdefault(name, {}).setdefault(key, None)
        answers.setdefault("accepted", {})
        save()
    if args.ask:
        if sys.stdin.isatty():
            ask(circuit, answers, save)
        else:
            print("No terminal here to ask in. The open questions, for the chat (save the answers with --set):\n", file=sys.stderr)
            args.questions = True
    if args.questions:
        for ref in dict.fromkeys(q[0] for q in missing(circuit, answers)):
            print(f"{ref} \"{circuit.parts[ref]['value']}\": " + ", ".join(f"{p} {short_name(n[0])}" for p, n in sorted(circuit.pins[ref].items(), key=lambda i: (len(i[0]), i[0]))))
            for r, key, text in missing(circuit, answers):
                if r == ref:
                    print(f"  {ref}.{key}: {text}")
        return 0
    text, fault = report(circuit, answers)
    print(text)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    return 1 if fault else 0


if __name__ == "__main__":
    sys.exit(main())
