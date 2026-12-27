"""Transactional routing orchestration, native DRC and independent verification."""
import json
from pathlib import Path
import shutil
import sys
import tempfile

from tools.kicad_cli import KiCad,OperationError,host
from tools.kicad_cli.runner import audit,command,fingerprint
from .verify import verify


def run_drc(tool,board,report):
    result=command([tool.executable,"pcb","drc","--schematic-parity","--severity-all","--exit-code-violations",
                    "--format","json","--output",report,board],tool.log)
    if result.returncode not in (0,5) or not Path(report).is_file():
        raise OperationError("Native DRC execution failed",result.returncode or 1)
    data=json.loads(Path(report).read_text(encoding="utf-8-sig"))
    return result.returncode,data


def route_board(source,output_dir,config_path,log="logs/phase2c.jsonl"):
    source=Path(source).resolve();output=Path(output_dir).resolve();config_path=Path(config_path).resolve()
    event={"type":"validation","operation":"route_board","passed":False,"source":str(source)}
    final=None;candidate_hash=None;created=False
    originals={}
    try:
        if output.exists():
            raise ValueError("Routing output directory must be new")
        if source.suffix!=".kicad_pcb" or not source.is_file():
            raise ValueError("Existing native PCB required")
        companion=source.with_suffix(".kicad_sch")
        if not companion.is_file():
            raise ValueError("Same-basename schematic required for native parity")
        # Preserve all files in the source delivery except transient GUI locks/preferences.
        protected=[p for p in source.parent.rglob("*") if p.is_file() and p.suffix not in (".lck",".kicad_prl")]
        originals={str(p):fingerprint(p) for p in protected}
        event["source_hashes"]=originals
        tool=KiCad(log=log)
        host.require(tool,"Routing")
        output.mkdir(parents=True)
        created=True
        config=json.loads(config_path.read_text(encoding="utf-8"))
        shutil.copy2(config_path,output/"routing-config.json")
        before_code,before=run_drc(tool,source,output/"source-drc.json")
        if before["violations"] or before["schematic_parity"]:
            raise ValueError("Source board has blocking ordinary DRC/parity findings")
        with tempfile.TemporaryDirectory(prefix="routing-work-",dir=output) as working:
            work=Path(working)
            temporary=work/source.name
            files=[companion]
            files.extend(p for p in (source.with_suffix(".kicad_pro"),source.with_suffix(".kicad_dru"),source.parent/"fp-lib-table") if p.is_file())
            for p in files:
                shutil.copy2(p,work/p.name)
            worker_report=output/"native-routing.json"
            response=command([host.python(tool.executable),Path(__file__).with_name("worker.py"),source,temporary,
                              "--config",output/"routing-config.json","--report",worker_report],tool.log,timeout=180)
            if temporary.is_file():
                candidate_hash=fingerprint(temporary)
            if response.returncode:
                raise OperationError(response.stderr.strip(),response.returncode)
            native=json.loads(worker_report.read_text(encoding="utf-8"))
            candidate_hash=fingerprint(temporary)
            if native["native_unconnected_count"]!=0:
                raise ValueError("Native reload still reports unconnected endpoints")
            code,after=run_drc(tool,temporary,output/"drc.json")
            if after.get("ignored_checks",[])!=before.get("ignored_checks",[]):
                raise ValueError("DRC ignored-check configuration changed")
            findings=after["violations"]+after["unconnected_items"]+after["schematic_parity"]
            if code!=0 or findings:
                # Diagnostic artifact has no .kicad_pcb suffix and is never published as success.
                shutil.copy2(temporary,output/"candidate.failed")
                raise OperationError("Routing failed native DRC; see retained report and candidate.failed",code or 1)
            netlist=output/"netlist.xml"
            tool.netlist(work/companion.name,netlist)
            physical=verify(temporary,netlist,source,native["effective_config"])
            (output/"physical-connectivity.json").write_text(json.dumps(physical,indent=2),encoding="utf-8")
            for p in files:
                shutil.copy2(p,output/p.name)
            final=output/source.name
            # Publish only after native DRC and independent physical verification pass.
            shutil.copy2(temporary,final)
        if any(fingerprint(Path(path))!=saved for path,saved in originals.items()):
            raise ValueError("Protected Stage 1 source changed")
        # Confirm copied publication uses identical settings and actually parses at its final path.
        code,published=run_drc(tool,final,output/"drc-published.json")
        if code or published["violations"] or published["unconnected_items"] or published["schematic_parity"] or published.get("ignored_checks",[])!=before.get("ignored_checks",[]):
            raise OperationError("Published-path DRC failed; publication rolled back",code or 1)
        summary={"passed":True,"manufacturing_release":False,"source_board":originals[str(source)],
                 "source_hashes":originals,"output_board":fingerprint(final),"config":fingerprint(output/"routing-config.json"),
                 "source_drc_exit":before_code,"source_unconnected":len(before["unconnected_items"]),
                 "drc_exit":code,"ordinary_violations":0,"unconnected_items":0,"schematic_parity":0,"warnings":0,
                 "ignored_checks_unchanged":True,"ignored_checks":published.get("ignored_checks",[]),
                 "physical_connectivity":physical,"segments_added":len(native["segments"]),"vias_added":0,"zones_added":0,
                 "native_identity_preserved":native["source_model"]["identities"]==native["saved_model"]["identities"],
                 "originals_unchanged":True,"gui_compatibility":"pending_manual_open_confirmation"}
        (output/"verification.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
        event.update(passed=True,summary=summary)
        return summary
    except Exception as exc:
        if final is not None and final.is_file():
            # Only this invocation's newly published file may be removed.
            if final.parent!=output or final.resolve()==source:
                raise RuntimeError("Unsafe rollback target") from exc
            final.unlink()
        event.update(error=str(exc),candidate_hash=candidate_hash,
                     source_unchanged=all(fingerprint(Path(path))==saved for path,saved in originals.items()))
        if created and output.is_dir():
            (output/"failure.json").write_text(json.dumps(event,indent=2),encoding="utf-8")
        raise
    finally:
        audit(log,event)
