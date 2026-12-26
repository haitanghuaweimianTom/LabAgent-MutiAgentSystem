"""CLI for LabAgent durable runtime control."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from labagent_runtime import RuntimeSession  # noqa: E402


def _resolve_root(spec: str) -> Path:
    p = Path(spec)
    if p.is_absolute():
        return p
    for cand in (REPO_ROOT / "outputs" / spec, p):
        if (cand / "runtime" / "manifest.json").exists():
            return cand
    raise SystemExit(f"run not found: {spec}")


def main() -> int:
    ap = argparse.ArgumentParser(prog="labagent-runtime", description="Durable LabAgent control")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="check environment readiness")
    p_status = sub.add_parser("status", help="show checkpoint state of a run")
    p_status.add_argument("run")
    p_verify = sub.add_parser("verify", help="verify SHA-256 artifact ledger")
    p_verify.add_argument("run")
    p_report = sub.add_parser("report", help="print run report JSON")
    p_report.add_argument("run")
    p_resume = sub.add_parser("resume", help="resume a run from last checkpoint")
    p_resume.add_argument("run")
    p_resume.add_argument("--provider", default="auto")
    p_run = sub.add_parser("run", help="start a new run via labagent_run.py")
    p_run.add_argument("extra", nargs=argparse.REMAINDER)
    args = ap.parse_args()

    if args.cmd == "doctor":
        out = RuntimeSession.doctor(REPO_ROOT)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ready"] else 1

    runner = REPO_ROOT / "scripts" / "labagent_run.py"
    if args.cmd == "resume":
        cmd = [sys.executable, str(runner), "--profile", "full", "--problem", "resume",
               "--resume", args.run, "--provider", args.provider]
        return subprocess.call(cmd, cwd=str(REPO_ROOT))

    if args.cmd == "run":
        return subprocess.call([sys.executable, str(runner)] + args.extra, cwd=str(REPO_ROOT))

    root = _resolve_root(args.run)
    sess = RuntimeSession(root)
    if args.cmd == "status":
        print(json.dumps({
            "run_id": sess.manifest.run_id,
            "status": sess.manifest.status,
            "completed": sess.completed_steps(),
            "steps": {k: v.to_dict() for k, v in sess.steps.items()},
        }, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "verify":
        out = sess.ledger.verify()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["passed"] else 1
    if args.cmd == "report":
        print(json.dumps(sess.build_report(), ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
