"""Local, operator-only JSON candidate relationship report.

No network access. Run against an existing private database. The SQLite
adapter may migrate the schema on open; take a verified backup first.
"""
import argparse
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys

from .exposure import Holding, candidate_exposures
from .storage import SQLiteStore, StorageError

MAX_INPUT_BYTES = 256 * 1024


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate input key")
        obj[key] = value
    return obj


def _time(value):
    if not isinstance(value,str):
        raise ValueError("expected offset-aware timestamp")
    return datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)


def load_query(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES+1)
    if len(raw)>MAX_INPUT_BYTES:
        raise ValueError("query exceeds limit")
    query = json.loads(raw,object_pairs_hook=_unique)
    fields = {"event_id","holdings","predicates","cutoff","effective_at"}
    budgets = {"max_depth","max_edges","max_paths","max_evidence"}
    if not isinstance(query,dict) or not fields <= query.keys() or query.keys()-fields-budgets:
        raise ValueError("invalid query fields")
    if not isinstance(query["holdings"],list) or not 1 <= len(query["holdings"]) <= 1000:
        raise ValueError("invalid holdings")
    holdings=[]
    for row in query["holdings"]:
        if not isinstance(row,dict) or set(row)!={"holding_id","entity"}:
            raise ValueError("invalid holding")
        holdings.append(Holding(**row))
    return dict(event_id=query["event_id"],holdings=holdings,
                predicates=query["predicates"],cutoff=_time(query["cutoff"]),
                effective_at=_time(query["effective_at"]),
                **{k:query[k] for k in budgets if k in query})


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database",required=True)
    parser.add_argument("--query",required=True)
    args=parser.parse_args(argv)
    try:
        query=load_query(args.query)
        path=Path(args.database)
        if not path.is_file():
            raise ValueError("existing database required")
        with SQLiteStore(path) as store:
            result=candidate_exposures(store,**query)
        report={"schema_version":1,"kind":"candidate_relationship_report",
                "scope_notice":"Candidate relationships only; unmatched does not establish no exposure.",
                "result":asdict(result)}
        print(json.dumps(report,default=lambda v:v.isoformat()
                         if isinstance(v,datetime) else str(v),
                         ensure_ascii=True,sort_keys=True))
        return 0
    except (ValueError,TypeError,OSError,StorageError,sqlite3.Error,RecursionError):
        # Do not leak private paths, quotes, or query values into error output.
        print("Report failed: invalid input or unavailable storage.",file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())
