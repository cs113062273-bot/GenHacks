"""Command line: serve the API, or run one request to a job.json file without the UI.

    python -m reflow serve [--dist]
    python -m reflow run request.json [-o job.json]
    python -m reflow validate job.json
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

from .config import ARTIFACTS, HOST, PORT, VERSION


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="reflow")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="API on 127.0.0.1:8787")
    s.add_argument("--dist", action="store_true", help="also serve the built UI from dist/")
    r = sub.add_parser("run", help="run a reflow.v1 request synchronously")
    r.add_argument("request")
    r.add_argument("-o", "--out", default=None)
    v = sub.add_parser("validate", help="check a job.json against the contract")
    v.add_argument("job")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        import uvicorn

        from .api import create_app

        app = create_app(dist=None if a.dist else Path("__none__"))
        uvicorn.run(app, host=HOST, port=PORT, log_level="warning", access_log=False)
        return 0
    if a.cmd == "validate":
        from .wire import validate_job

        validate_job(json.loads(Path(a.job).read_text(encoding="utf-8")))
        print("valid reflow.v1 job")
        return 0
    from . import runner
    from .jobs import Experiment, new_id
    from .wire import WireError, parse_json, validate_job, validate_request

    try:
        req = validate_request(parse_json(Path(a.request).read_bytes()))
    except WireError as e:
        print(e, file=sys.stderr)
        return 2
    ok, msg = runner.health()
    if not ok:
        print(msg, file=sys.stderr)
        return 3
    jid = new_id()
    root = ARTIFACTS / jid
    root.mkdir(parents=True)
    job = {"version": VERSION, "id": jid, "request": req, "status": "queued", "message": "Queued", "trials": [], "decision": None}
    last = [""]

    def emit(j):
        if j["message"] != last[0] and "elapsed" not in j["message"]:
            print(j["message"], flush=True)
        last[0] = j["message"]

    try:
        Experiment(job, root, emit=emit, cancel=threading.Event()).run()
    except KeyboardInterrupt:
        runner.kill_children()
        job.update(status="cancelled", decision=None, message="Cancelled from the command line.")
    except Exception as e:
        job.update(status="failed", decision=None, message=f"Failed: {e}")
    validate_job(job)
    from .evidence import write_json

    write_json(root / "job.json", job)
    out = Path(a.out) if a.out else root / "job.json"
    if a.out:
        write_json(out, job)
    print(f"{job['status']}: {out}")
    return 0 if job["status"] == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
