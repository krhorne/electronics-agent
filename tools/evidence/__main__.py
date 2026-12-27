"""Fetch a manufacturer document once and record where it came from.

    python -m tools.evidence fetch URL --output projects/<p>/evidence/opa192.pdf

The file is written only if it does not already exist, together with
<file>.source.json recording the requested and final URL, HTTP status, content
type, byte count, SHA-256 and UTC retrieval time. PDFs must start with %PDF;
SPICE models and text must decode as UTF-8 or Latin-1 text. Pass the saved file
to `coordinator plan --evidence`; the snapshot hash then binds it to the review.

This records provenance, not authenticity or interpretation: confirm the URL is
the manufacturer's own site and cite the exact page/table you rely on.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from urllib.parse import urlparse
from urllib.request import Request, urlopen

SUFFIXES = {".pdf", ".lib", ".cir", ".sub", ".mod", ".sp", ".spi", ".txt", ".md", ".csv", ".json"}
LIMIT = 30_000_000


def fetch(url, output, timeout=60):
    output = Path(output)
    record_path = output.with_name(output.name + ".source.json")
    if output.exists() or record_path.exists():
        raise ValueError(f"Refusing to overwrite existing evidence: {output}")
    if urlparse(url).scheme != "https":
        raise ValueError("Use an https:// manufacturer URL")
    if output.suffix.lower() not in SUFFIXES:
        raise ValueError(f"Output suffix must be one of {sorted(SUFFIXES)}")
    request = Request(url, headers={"User-Agent": "electronics-evidence-fetch/1.0"})
    with urlopen(request, timeout=timeout) as response:
        data = response.read(LIMIT + 1)
        status, final, content_type = response.status, response.geturl(), response.headers.get("Content-Type", "")
    if len(data) > LIMIT:
        raise ValueError("Document exceeds 30 MB")
    if output.suffix.lower() == ".pdf":
        if not data.startswith(b"%PDF"):
            raise ValueError(f"Response is not a PDF (Content-Type {content_type!r}); the site may require "
                             "a browser download. Save it manually and record its URL.")
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            data.decode("latin-1")
        if data.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
            raise ValueError("Response is an HTML page, not the requested document")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as stream:
        stream.write(data)
    record = {"requested_url": url, "final_url": final, "http_status": status, "content_type": content_type,
              "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
              "retrieved_utc": datetime.now(timezone.utc).isoformat(), "file": output.name,
              "note": "Provenance only. Verify the source is the manufacturer and cite exact pages/tables."}
    with record_path.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, indent=2)
        stream.write("\n")
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("fetch")
    get.add_argument("url")
    get.add_argument("--output", required=True)
    get.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(fetch(args.url, args.output, args.timeout), indent=2))
        return 0
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
