"""Record explicit user-reported PCB GUI inspection against an unchanged hash."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
from tools.kicad_cli.runner import audit,fingerprint


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("board")
    parser.add_argument("--statement",required=True)
    parser.add_argument("--verification",required=True)
    parser.add_argument("--output",required=True)
    parser.add_argument("--log",default="logs/phase2b.jsonl")
    parser.add_argument("--scope",default="GUI loads; outline, footprints/pads and unrouted connections visually confirmed; not interactive synchronization or manufacturing approval")
    args=parser.parse_args()
    board=Path(args.board).resolve()
    verification=json.loads(Path(args.verification).read_text(encoding="utf-8"))
    current=fingerprint(board)
    verified_board=verification.get("native_board") or verification.get("output_board")
    if board.suffix!=".kicad_pcb" or current!=verified_board or not args.statement.strip():
        raise ValueError("Explicit user statement and unchanged verified PCB are required")
    event={"type":"manual_confirmation","source":"user_reported_manual_pcb_open",
           "recorded_time_utc":datetime.now(timezone.utc).isoformat(),"board":current,
           "statement":args.statement,"gui_compatibility":"confirmed_by_user",
           "scope":args.scope}
    with Path(args.output).open("x",encoding="utf-8") as stream:
        json.dump(event,stream,indent=2)
        stream.write("\n")
    audit(args.log,event)
    print(json.dumps(event,indent=2))


if __name__=="__main__":
    main()
