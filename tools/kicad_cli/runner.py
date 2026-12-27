"""Standard-library-only KiCad CLI runner with append-only JSONL evidence."""

from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone


def audit(path, event):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"time_utc": datetime.now(timezone.utc).isoformat(),
                                 **event}, ensure_ascii=False) + "\n")


def command(argv, log, timeout=120):
    """Run argv without a shell. Record actual exit codes, including failures."""
    argv = [str(arg) for arg in argv]
    event = {"type": "command", "argv": argv, "cwd": str(Path.cwd()),
             "exit_code": None, "stdout": "", "stderr": ""}
    start = time.monotonic()
    try:
        result = subprocess.run(argv, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        event.update(exit_code=result.returncode, stdout=result.stdout, stderr=result.stderr)
        return result
    except (OSError, subprocess.TimeoutExpired) as exc:
        event["error"] = str(exc)
        if isinstance(exc, subprocess.TimeoutExpired):
            for key, value in (("stdout", exc.stdout), ("stderr", exc.stderr)):
                event[key] = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""
        raise
    finally:
        event["duration_seconds"] = round(time.monotonic() - start, 4)
        audit(log, event)


class OperationError(RuntimeError):
    def __init__(self, message, exit_code=1):
        super().__init__(message)
        self.exit_code = exit_code


def discover(explicit=None):
    """Explicit path, KICAD_CLI, PATH, then Windows versioned installs."""
    override = explicit or os.environ.get("KICAD_CLI")
    if override:
        found = shutil.which(str(override))
        candidate = Path(found or override)
        if not candidate.is_file():
            raise FileNotFoundError(f"KiCad CLI override does not exist: {override}")
        return candidate.resolve()
    found = shutil.which("kicad-cli")
    if found:
        return Path(found).resolve()
    candidates = []
    for base in {os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")}:
        candidates.extend(Path(base).glob("KiCad/*/bin/kicad-cli.exe"))
    candidates.sort(key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.parts[-3])),
                    reverse=True)
    if candidates:
        return candidates[0].resolve()
    from .host import MAC
    if (MAC / "MacOS/kicad-cli").is_file():
        return MAC / "MacOS/kicad-cli"
    raise FileNotFoundError("KiCad CLI not found; specify --kicad-cli or KICAD_CLI")


def fingerprint(path):
    return {"path": str(path), "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


class KiCad:
    """Verification/export only. Never modifies source files intentionally."""

    def __init__(self, executable=None, log="logs/kicad.jsonl", timeout=120):
        self.log = Path(log).resolve()
        self.timeout = timeout
        try:
            self.executable = discover(executable)
            result = self._run(["version"])
            self.version = result.stdout.strip()
            if result.returncode or not re.match(r"10\.\d+", self.version):
                raise OperationError(f"Expected KiCad 10.x; detected {self.version!r}")
            audit(self.log, {"type": "discovery", "version": self.version,
                             "executable": str(self.executable),
                             "siblings": {name: str(self.executable.with_name(name + '.exe'))
                                          for name in ("kicad", "eeschema", "pcbnew", "gerbview")
                                          if self.executable.with_name(name + '.exe').is_file()}})
        except Exception as exc:
            audit(self.log, {"type": "validation", "operation": "discovery",
                             "passed": False, "error": str(exc)})
            raise

    def _run(self, args):
        return command([self.executable, *args], self.log, self.timeout)

    def inspect(self):
        """Capture the installed binary's actual operation help."""
        for args in (["sch", "erc"], ["pcb", "drc"], ["sch", "export", "bom"],
                     ["pcb", "export", "gerbers"], ["pcb", "export", "drill"]):
            result = self._run([*args, "--help"])
            if result.returncode:
                raise OperationError(result.stderr, result.returncode)
        return {"version": self.version, "executable": str(self.executable)}

    def erc(self, source, output):
        return self.execute("erc", source, output)

    def drc(self, source, output):
        return self.execute("drc", source, output)

    def bom(self, source, output):
        return self.execute("bom", source, output)

    def netlist(self, source, output):
        return self.execute("netlist", source, output)

    def gerbers(self, source, output, layers):
        return self.execute("gerbers", source, output, layers=layers)

    def drill(self, source, output):
        return self.execute("drill", source, output)

    def execute(self, operation, source, output, *, layers=None):
        event = {"type": "validation", "operation": operation, "passed": False}
        try:
            if operation not in {"erc", "drc", "bom", "netlist", "gerbers", "drill"}:
                raise ValueError(f"Unknown operation: {operation}")
            source, output = Path(source).resolve(), Path(output).resolve()
            event.update(source=str(source), output=str(output))
            suffix = ".kicad_sch" if operation in {"erc", "bom", "netlist"} else ".kicad_pcb"
            if not source.is_file() or source.suffix.lower() != suffix:
                raise ValueError(f"Input must be an existing {suffix} file: {source}")
            directory = operation in {"gerbers", "drill"}
            if output == source or (directory and source.is_relative_to(output)):
                raise ValueError("Output must not contain or replace the source")
            if self.log == output or (directory and self.log.is_relative_to(output)):
                raise ValueError("Audit log must be outside the output destination")
            if output.exists() and (not directory or not output.is_dir() or any(output.iterdir())):
                raise ValueError("Output must be new (or an empty directory); stale results refused")
            before = fingerprint(source)
            if operation in {"erc", "drc"}:
                args = ["sch" if operation == "erc" else "pcb", operation,
                        "--format", "json", "--severity-error", "--severity-warning",
                        "--exit-code-violations"]
            elif operation == "netlist":
                args = ["sch", "export", "netlist", "--format", "kicadxml"]
            elif operation == "bom":
                args = ["sch", "export", "bom", "--fields", "Reference,Value,Footprint,QUANTITY,DNP",
                        "--labels", "Refs,Value,Footprint,Qty,DNP", "--field-delimiter", ",",
                        "--string-delimiter", '"', "--group-by", "Value,Footprint"]
            elif operation == "gerbers":
                if not layers or any(not layer.strip() for layer in layers.split(",")):
                    raise ValueError("Explicit comma-separated Gerber layers required")
                args = ["pcb", "export", "gerbers", "--layers", layers,
                        "--no-protel-ext", "--check-zones"]
            else:
                args = ["pcb", "export", "drill", "--format", "excellon",
                        "--excellon-units", "mm", "--drill-origin", "absolute",
                        "--excellon-separate-th"]
            if directory:
                output.mkdir(parents=True, exist_ok=True)
            else:
                output.parent.mkdir(parents=True, exist_ok=True)
            # A trailing separator makes KiCad treat directory outputs unambiguously.
            destination = str(output) + os.sep if directory else str(output)
            result = self._run([*args, "--output", destination, str(source)])
            event["exit_code"] = result.returncode
            event["source_unchanged"] = fingerprint(source) == before
            if not event["source_unchanged"]:
                raise OperationError("Source file changed during operation")
            artifacts = sorted(output.glob("*.gbr" if operation == "gerbers" else "*.drl")) if directory else [output]
            if not artifacts or any(not p.is_file() or p.stat().st_size == 0 for p in artifacts):
                raise OperationError("Expected nonempty artifacts were not produced", result.returncode or 1)
            if operation in {"erc", "drc"}:
                report = json.loads(output.read_text(encoding="utf-8-sig"))
                if not isinstance(report, dict) or "kicad_version" not in report:
                    raise OperationError("Unrecognized KiCad JSON report")
                if operation == "erc":
                    entries = [v for sheet in report["sheets"] for v in sheet["violations"]]
                else:
                    entries = report["violations"] + report["unconnected_items"] + report["schematic_parity"]
                counts = {severity: sum(v.get("severity") == severity for v in entries)
                          for severity in ("error", "warning", "exclusion")}
                event["findings"] = counts
                event["ignored_checks"] = report.get("ignored_checks", [])
                event["included_severities"] = report.get("included_severities", [])
                if counts["error"] or counts["warning"]:
                    event["artifacts"] = [fingerprint(p) for p in artifacts]
                    raise OperationError("ERC/DRC findings remain; see JSON report", result.returncode or 5)
            elif operation == "netlist":
                root = ET.parse(output).getroot()
                if root.tag != "export" or root.find("components") is None or root.find("nets") is None:
                    raise OperationError("Unrecognized KiCad XML netlist")
                event["component_count"] = len(root.findall("components/comp"))
                event["net_count"] = len(root.findall("nets/net"))
            elif operation == "bom":
                with output.open(encoding="utf-8-sig", newline="") as stream:
                    rows = list(csv.reader(stream))
                if not rows or rows[0] != ["Refs", "Value", "Footprint", "Qty", "DNP"]:
                    raise OperationError("Unexpected BOM columns")
                if any(len(row) != 5 for row in rows[1:]):
                    raise OperationError("Malformed BOM row")
                event["bom_rows"] = len(rows) - 1
            else:
                for artifact in artifacts:
                    text = artifact.read_text(encoding="utf-8", errors="replace")
                    if operation == "gerbers" and ("%FS" not in text or "M02*" not in text):
                        raise OperationError(f"Invalid Gerber framing: {artifact}")
                    if operation == "drill" and ("M48" not in text or "M30" not in text):
                        raise OperationError(f"Invalid Excellon framing: {artifact}")
                if operation == "gerbers" and len(artifacts) != len(set(layers.split(","))):
                    raise OperationError("Gerber file count does not match requested layers")
            event["artifacts"] = [fingerprint(p) for p in artifacts]
            if result.returncode:
                raise OperationError(f"KiCad exited with {result.returncode}: {result.stderr}", result.returncode)
            event["passed"] = True
            return event
        except Exception as exc:
            event["error"] = str(exc)
            raise
        finally:
            audit(self.log, event)
