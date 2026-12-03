"""Create blank, contiguous source windows for independent annotation.

Keep generated files private. No predicted claims or labels are supplied.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from score import load_documents, PROTOTYPE


def windows(doc, limit):
    if type(limit) is not int or limit < 200:
        raise ValueError("Window size must be an integer of at least 200")
    if doc.metadata.get("format") == "pdf" and "govinfo.gov" in doc.metadata["url"] and doc.scope is None:
        raise ValueError("Federal Register scope must be resolved first")
    start, stop = doc.scope or (0, len(doc.text))
    if not 0 <= start < stop <= len(doc.text):
        raise ValueError("Empty or invalid source scope")
    result = []
    while start < stop:
        end = min(start+limit, stop)
        if end < stop:
            boundary = doc.text.rfind("\n", start+limit//2, end)
            if boundary < 0:
                boundary = doc.text.rfind(". ", start+limit//2, end)
                if boundary >= 0:
                    boundary += 1
            if boundary >= 0:
                end = boundary+1
        key = f"{doc.document_id}:{doc.provenance()['text_sha256']}:{start}:{end}"
        result.append({"window_id": hashlib.sha256(key.encode()).hexdigest(),
                       "document_id":doc.document_id,"source":doc.provenance(),
                       "start":start,"end":end,"quote":doc.text[start:end],
                       "review":{"reviewer":"","second_reviewer":"","decision":"pending",
                                 "coverage":"unreviewed","adjudication":""},
                       "labels":[]})
        start = end
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--catalog",type=Path,required=True)
    p.add_argument("--documents-dir",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--window-chars",type=int,default=3000)
    p.add_argument("--source",action="append",required=True)
    a = p.parse_args()
    try:
        catalog=json.loads(a.catalog.read_text(encoding="utf-8"))
        docs=load_documents(a.documents_dir,catalog)
        dev=json.loads((PROTOTYPE/"real_documents"/"sources.json").read_text(encoding="utf-8"))
        families=sorted({s["case_id"] for s in dev["sources"]})
        selected=set(a.source)
        missing=selected-set(docs)
        if missing:
            raise ValueError(f"Missing local documents: {sorted(missing)}")
        entries=[w for ident in sorted(selected) for w in windows(docs[ident],a.window_chars)]
        result={"schema_version":1,"release_status":"draft",
                "public_development_families":families,"windows":entries}
        a.output.parent.mkdir(parents=True,exist_ok=True)
        with a.output.open("x",encoding="utf-8") as f:
            json.dump(result,f,indent=2,ensure_ascii=False)
            f.write("\n")
        print(f"Prepared {len(entries)} unlabelled windows; no ground truth approval")
        return 0
    except (OSError,ValueError,KeyError,TypeError,ImportError,RuntimeError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
