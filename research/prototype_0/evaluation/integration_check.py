"""Exercise the actual pinned extractor and evaluator without external models."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent

def run():
    with tempfile.TemporaryDirectory() as directory:
        d=Path(directory)
        source=d/"fixture.html"
        data=b"<html><body><p>On July 19, 2024, Example Corporation experienced an outage.</p></body></html>"
        source.write_bytes(data)
        meta={"id":"fixture","url":"https://example.invalid/fixture","format":"html",
              "sha256":hashlib.sha256(data).hexdigest(),"rights_review":"pending"}
        source.with_name(source.name+".metadata.json").write_text(json.dumps(meta),encoding="utf-8")
        output=d/"output"
        subprocess.run([sys.executable,str(ROOT/"extract_evidence.py"),"--documents-dir",str(d),
                        "--output",str(output),"--env-file",str(d/"absent.env")],check=True)
        sys.path.insert(0,str(ROOT))
        from evidence.documents import load_document
        from score import evaluate
        doc=load_document(source)
        claims=[json.loads(line) for line in (output/"claims.jsonl").read_text().splitlines()]
        manifest=json.loads((output/"manifest.json").read_text())
        suite={"schema_version":1,"release_status":"fixture",
               "cases":[{"id":"fixture-event","document_id":"fixture","kind":"positive",
                         "anchor":"experienced an outage","expect":{"categories":["event_report"],"dates":["2024-07-19"]}}]}
        result=evaluate(suite,claims,manifest,{"fixture":doc})
        if not result["diagnostic_gate_passed"] or manifest["llm"]["enabled"]:
            raise RuntimeError(json.dumps(result))
        print("Extractor-to-evaluator fixture passed; no external model usage.")
if __name__=="__main__":
    run()
