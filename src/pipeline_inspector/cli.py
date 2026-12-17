"""Command line entry point; JSON on stdout, errors on stderr."""
import argparse
from dataclasses import asdict, is_dataclass
import json
from pathlib import Path
import sys
from . import __version__, Config, PipelineInspector
from .database import ENTITIES
from .exceptions import Blocked, Stale, InspectorError, ContractError

def _positive(value):
    result=int(value)
    if result<1:
        raise argparse.ArgumentTypeError("must be positive")
    return result

def _nonnegative(value):
    result=int(value)
    if result<0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return result

def _reject_duplicates(pairs):
    result={}
    for k,v in pairs:
        if k in result:
            raise ContractError(f"duplicate JSON key: {k}")
        result[k]=v
    return result

def _load(path):
    with path.open(encoding="utf-8") as src:
        return json.load(src,object_pairs_hook=_reject_duplicates)

def _print(value):
    print(json.dumps(asdict(value) if is_dataclass(value) else value,indent=2,default=str,allow_nan=False))

def parser():
    p=argparse.ArgumentParser(prog="pipeline-inspector",description="SQL-first transactional data reliability")
    p.add_argument("--version",action="version",version=__version__)
    p.add_argument("--database",type=Path,default=Path("inspector.sqlite"))
    p.add_argument("--engine",choices=["sqlite","duckdb"],default="sqlite")
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("init",help="Initialize a new database")
    sub.add_parser("status",help="Last committed candidate and active publication")
    v=sub.add_parser("validate",help="Inspect current validation findings")
    v.add_argument("--detailed",action="store_true")
    sub.add_parser("reconcile",help="Inspect financial reconciliation")
    sub.add_parser("published",help="Read current analytical projection")
    for cmd in ("apply","run"):
        a=sub.add_parser(cmd,help="Apply source batch"+(" and publish if READY" if cmd=="run" else " without publishing"))
        a.add_argument("batch",type=Path)
        if cmd=="run":
            a.add_argument("--expected-version",type=_nonnegative,required=True)
    a=sub.add_parser("publish",help="Publish a READY latest candidate")
    a.add_argument("sequence",type=_positive)
    a.add_argument("--expected-version",type=_nonnegative,required=True)
    a=sub.add_parser("restore",help="Restore a known-good version")
    a.add_argument("version",type=_positive)
    a.add_argument("--expected-version",type=_nonnegative,required=True)
    a.add_argument("--reason",required=True)
    a=sub.add_parser("quarantine",help="Inspect persisted evidence (payload opt-in)")
    a.add_argument("sequence",type=_positive)
    a.add_argument("--include-payload",action="store_true")
    a=sub.add_parser("request-replay",help="Queue a corrected source event request")
    a.add_argument("request_id")
    a.add_argument("sequence",type=_positive)
    a.add_argument("entity",choices=ENTITIES)
    a.add_argument("ingest_id",type=_positive)
    a.add_argument("--requested-by",required=True)
    a.add_argument("--reason",required=True)
    return p

def main(argv=None):
    args=parser().parse_args(argv)
    app=PipelineInspector(Config(args.database,args.engine))
    cmd=args.command
    try:
        if cmd=="init":
            app.init()
            result={"initialized":str(args.database),"engine":args.engine}
        elif cmd=="apply":
            result=app.apply(_load(args.batch))
            _print(result)
            return 2 if result.readiness=="BLOCKED" else 0
        elif cmd=="run":
            result=app.run(_load(args.batch),args.expected_version)
            _print(result)
            return 2 if result.batch.readiness=="BLOCKED" else 0
        elif cmd=="publish":
            result={"published_version":app.publish(args.sequence,args.expected_version)}
        elif cmd=="restore":
            result={"published_version":app.restore(args.version,args.expected_version,args.reason)}
        elif cmd=="validate":
            result=app.validate(args.detailed)
        elif cmd=="reconcile":
            result=app.reconcile()
            _print(result)
            return 2 if result["summary"]["readiness"]=="BLOCKED" else 0
        elif cmd=="quarantine":
            result=app.quarantine(args.sequence,args.include_payload)
        elif cmd=="request-replay":
            result={"request_id":app.request_replay(args.request_id,args.sequence,args.entity,args.ingest_id,args.requested_by,args.reason)}
        elif cmd=="status":
            result=app.status()
        elif cmd=="published":
            result=app.published()
        else:
            raise AssertionError(cmd)
        _print(result)
        return 0
    except Blocked as exc:
        print(f"BLOCKED: {exc}",file=sys.stderr)
        return 2
    except Stale as exc:
        print(f"STALE: {exc}",file=sys.stderr)
        return 3
    except (InspectorError,ValueError,OSError) as exc:
        print(f"ERROR: {exc}",file=sys.stderr)
        return 1
    except Exception as exc:
        # Avoid dumping potentially sensitive SQL parameters in unattended logs.
        print(f"ERROR: {type(exc).__name__}; database operation failed",file=sys.stderr)
        return 1

if __name__=="__main__":
    sys.exit(main())
