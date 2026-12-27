"""Snapshot actual logged generation/test evidence; never synthesize test outcomes."""
import argparse
import json
from pathlib import Path
import re

from tools.kicad_cli.runner import audit, fingerprint


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="projects/led_test")
    parser.add_argument("--log", default="logs/phase2a.jsonl")
    parser.add_argument("--development-log", default="logs/development.jsonl")
    args = parser.parse_args()
    project = Path(args.project).resolve()
    events = [json.loads(line) for line in Path(args.log).read_text(encoding="utf-8").splitlines()]
    generation = next(event for event in reversed(events)
                      if event.get("operation") == "schematic_generate" and event.get("passed")
                      and Path(event["output"]).parent == project)
    manifest = generation["manifest"]
    for key in ("specification", "schematic"):
        if fingerprint(Path(manifest[key]["path"])) != manifest[key]:
            raise ValueError(f"Generation evidence no longer matches {key}")
    commands = [json.loads(line) for line in Path(args.development_log).read_text(encoding="utf-8").splitlines()]
    run = next(event for event in reversed(commands)
               if event.get("type") == "command" and "unittest" in event.get("argv", [])
               and "test_schematic" in event.get("stderr", "") + event.get("stdout", ""))
    output = run["stdout"] + run["stderr"]
    tests = [{"method": m[1], "class": m[2], "observed_status": m[3]}
             for m in re.finditer(r"^(test_\w+) \(([^)]+)\) \.\.\. (\w+)", output, re.MULTILINE)]
    summary = re.search(r"Ran (\d+) tests in ([\d.]+)s", output)
    if run["exit_code"] != 0 or not summary or len(tests) != int(summary[1]) or any(t["observed_status"] != "ok" for t in tests):
        raise ValueError("Latest test evidence is incomplete, skipped, or failing; not publishing a passing summary")
    results = {"source_log": str(Path(args.development_log).resolve()), "test_run_time_utc": run["time_utc"],
               "argv": run["argv"], "exit_code": run["exit_code"], "test_count": int(summary[1]),
               "test_duration_seconds": float(summary[2]), "tests": tests, "raw_output": output}
    for name, data in (("library_manifest.json", manifest), ("test-results.json", results)):
        path = project / name
        with path.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
        audit(args.log, {"type": "validation", "operation": "evidence_snapshot", "passed": True,
                         "artifact": fingerprint(path)})
    print(json.dumps({"tests": len(tests), "exit_code": run["exit_code"], "project": str(project)}))


if __name__ == "__main__":
    main()
