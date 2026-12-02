"""Bounded public Government Publishing Office acquisition and rules replay."""
from __future__ import annotations
import json
import time
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT/"real_documents"))
from download_documents import fetch

def main():
    catalog=json.loads((ROOT/"real_documents"/"sources.json").read_text())
    wanted={s["id"] for s in catalog["sources"] if s["url"].startswith("https://www.govinfo.gov/")}
    status={"acquisition":[],"external_model_calls":0}
    with tempfile.TemporaryDirectory() as directory:
        local=Path(directory)
        for s in catalog["sources"]:
            if s["id"] not in wanted:
                continue
            try:
                record=fetch(s,"ComputationalFutureIntelligence research https://github.com/parthivpatel-patel/Computational-future-intelligence",local)
                status["acquisition"].append({"id":s["id"],"sha256":record["sha256"],"bytes":record["bytes"]})
            except (HTTPError,URLError,OSError,ValueError) as exc:
                status["acquisition"].append({"id":s["id"],"error":str(exc)})
                # Do not retry or circumvent a source access restriction.
                if isinstance(exc,HTTPError) and exc.code in (403,429,503):
                    break
            time.sleep(1.0)
        obtained={r["id"] for r in status["acquisition"] if "sha256" in r}
        if obtained:
            output=local/"output"
            subprocess.run([sys.executable,str(ROOT/"extract_evidence.py"),"--documents-dir",str(local),"--output",str(output),"--env-file",str(local/"absent.env")],check=True)
            # Score only the acquired subset, with the selection made explicit.
            suite=json.loads((ROOT/"evaluation"/"cases.json").read_text())
            suite["cases"]=[c for c in suite["cases"] if c["document_id"] in obtained]
            path=local/"suite.json"
            path.write_text(json.dumps(suite),encoding="utf-8")
            report=local/"report.json"
            result=subprocess.run([sys.executable,str(ROOT/"evaluation"/"score.py"),"--suite",str(path),"--claims",str(output/"claims.jsonl"),"--manifest",str(output/"manifest.json"),"--documents-dir",str(local),"--output",str(report)],capture_output=True,text=True)
            status["evaluation_exit"]=result.returncode
            if report.is_file():
                scored=json.loads(report.read_text())
                status["diagnostics"]={k:scored[k] for k in ("case_counts","integrity","document_blockers","case_results")}
            else:
                status["evaluation_error"]=result.stderr[-2000:]
        status["requested_ids"]=sorted(wanted)
        status["source_count_requested"]=len(wanted)
        status["source_count_acquired"]=len(obtained)
        status["unacquired_ids"]=sorted(wanted-obtained)
    print(json.dumps(status,indent=2,sort_keys=True))
    return 0 if not status["unacquired_ids"] and status.get("evaluation_exit")==0 else 1

if __name__=="__main__":
    raise SystemExit(main())
