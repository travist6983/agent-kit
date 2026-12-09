#!/usr/bin/env python3
"""suite_run.py: run a browser spec suite once, record every test in the brain, write suite-run.json.

    suite_run.py run --run-key E2E-20260101-0900                         # the whole suite
    suite_run.py run --run-key K --only '<test id>' --repeat 2           # re-run named tests (flake check)
    suite_run.py run --run-key K --only '<test id>' --cwd <worktree>     # prove a heal in its worktree
    suite_run.py run --run-key K --report path/to/report.json            # parse an existing report (tests)
    suite_run.py list [--cwd DIR]                                        # every test id, tags, re-run safety

The command comes from stack.config `stack.e2e.command` (default `npx playwright test`), run in
`app.repo_dir` (or --cwd). The JSON reporter is added on the command line and the report, the
attachments (`--output`) and the log all land in `<evidence.root>/<run_key>/`, so the target repo
needs no change and gets no run output.

Re-runs refuse any test whose tags are in conventions `e2e.rerun_unsafe_tags` (exit 2): such a test
creates real records or counts against a lockout, so its flake rate comes from history across runs.

--kb write | dry-run | off (default dry-run). In write mode every executed attempt becomes one
`kb write flakiness` data point (pass or fail), so flake_rate = failures / runs is a real rate; a
test's quarantine and rate are read BEFORE this run's point is written.

Exit: 0 green · 1 red · 2 usage or refused re-run · 3 blocked (no report, crashed runner, zero tests).
Prints one JSON object: {ok, status, out, results, ...}.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suite_lib as L  # noqa: E402


def _print(obj: Dict[str, Any], code: int) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return code


def _command(settings: Dict[str, Any]) -> List[str]:
    return shlex.split(settings["stack"]["command"])


def list_tests(settings: Dict[str, Any], cwd: Path, scratch: Path) -> Dict[str, Any]:
    scratch.mkdir(parents=True, exist_ok=True)
    out = scratch / "list.json"
    argv = _command(settings) + ["--list", "--reporter=json"]
    env = dict(os.environ, PLAYWRIGHT_JSON_OUTPUT_NAME=str(out))
    r = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, env=env, timeout=600)
    if not out.exists():
        # older reporters print to stdout
        try:
            report = json.loads(r.stdout)
        except ValueError:
            return {"ok": False, "error": "list produced no report (exit %s): %s" % (r.returncode, (r.stderr or r.stdout)[-400:])}
    else:
        report = json.loads(out.read_text())
    parsed = L.parse_playwright(report, settings["conventions"])
    return {"ok": True, "tests": [{"id": t["id"], "file": t["file"], "line": t["line"], "tags": t["tags"],
                                   "rerun_safe": t["rerun_safe"], "area": t["area"]} for t in parsed["tests"]]}


def cmd_list(a) -> int:
    stack = L.load_stack(a.config)
    settings = L.e2e_settings(stack)
    cwd = Path(a.cwd).resolve() if a.cwd else stack.repo_dir()
    res = list_tests(settings, cwd, Path(a.scratch or (stack.evidence_root() / "_list")))
    return _print(res, 0 if res.get("ok") else 3)


def cmd_run(a) -> int:
    stack = L.load_stack(a.config) if not a.no_config else None
    settings = L.e2e_settings(stack, a.conventions)
    conv = settings["conventions"]
    cwd = Path(a.cwd).resolve() if a.cwd else (stack.repo_dir() if stack else Path.cwd())
    evid_root = Path(a.evid_root) if a.evid_root else (stack.evidence_root() if stack else Path("runs"))
    evid = evid_root / a.run_key
    rerun = bool(a.only)
    if rerun and a.out:
        tag = "rerun-" + Path(a.out).stem  # e.g. a heal's verify run: kept out of reruns/
        out = Path(a.out)
    elif rerun:
        n = len(list((evid / "reruns").glob("*.json"))) + 1 if (evid / "reruns").exists() else 1
        tag = "rerun-%d" % n
        out = evid / "reruns" / ("%d.json" % n)
    else:
        tag = "full"
        out = Path(a.out) if a.out else evid / "suite-run.json"
    report_file = Path(a.report) if a.report else evid / ("playwright-report.%s.json" % tag)
    command_str = ""
    exit_code = 0
    started = time.time()

    if not a.report:
        argv = _command(settings)
        if rerun:
            listed = list_tests(settings, cwd, evid / "_list")
            if not listed.get("ok"):
                return _print({"ok": False, "status": "blocked-environment", "error": listed.get("error")}, 3)
            by_id = {t["id"]: t for t in listed["tests"]}
            missing = [i for i in a.only if i not in by_id]
            if missing:
                return _print({"ok": False, "error": "unknown test id(s)", "missing": missing}, 2)
            unsafe = [i for i in a.only if not by_id[i]["rerun_safe"]]
            if unsafe:
                return _print({"ok": False, "error": "refused: re-run unsafe test(s) (conventions e2e.rerun_unsafe_tags)",
                               "unsafe": unsafe}, 2)
            argv += ["%s:%s" % (by_id[i]["file"], by_id[i]["line"]) for i in a.only]
            argv += ["--retries=0"]
            if a.repeat and a.repeat > 1:
                argv += ["--repeat-each=%d" % a.repeat]
        argv += ["--reporter=list,json", "--output=%s" % (evid / ("test-results.%s" % tag))]
        command_str = " ".join(shlex.quote(x) for x in argv)
        evid.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, PLAYWRIGHT_JSON_OUTPUT_NAME=str(report_file))
        with open(evid / ("suite-run.%s.log" % tag), "w") as log:
            try:
                r = subprocess.run(argv, cwd=str(cwd), stdout=log, stderr=subprocess.STDOUT, env=env,
                                   timeout=a.timeout)
                exit_code = r.returncode
            except subprocess.TimeoutExpired:
                exit_code = 124
    duration = int((time.time() - started) * 1000)

    doc: Dict[str, Any] = {"run_key": a.run_key, "mode": "rerun" if rerun else "full", "cwd": str(cwd),
                           "command": command_str or "(parsed existing report)", "exit_code": exit_code,
                           "report_file": str(report_file), "duration_ms": duration, "kb_mode": a.kb}
    if a.project:
        doc["project"] = a.project

    if not report_file.exists():
        doc.update({"status": "blocked-environment", "report_found": False,
                    "results": {"passed": 0, "failed": 0, "flaky": 0, "skipped": 0, "total": 0}, "tests": [],
                    "global_errors": ["the runner wrote no report (exit %s)" % exit_code]})
        ok, msg = L.emit("qa-suite-run.json", out, doc)
        return _print({"ok": ok, "status": doc["status"], "out": str(out), "error": msg or None}, 3)

    try:
        report = json.loads(report_file.read_text())
    except ValueError as e:
        doc.update({"status": "blocked-environment", "report_found": False,
                    "results": {"passed": 0, "failed": 0, "flaky": 0, "skipped": 0, "total": 0}, "tests": [],
                    "global_errors": ["the report is not JSON: %s" % e]})
        ok, msg = L.emit("qa-suite-run.json", out, doc)
        return _print({"ok": ok, "status": doc["status"], "out": str(out)}, 3)

    parsed = L.parse_playwright(report, conv)
    kb = L.KB(a.kb, project=a.project, run_key=a.run_key)
    writes = 0
    quarantined_failing: List[str] = []
    for t in parsed["tests"]:
        outcomes = t.pop("_outcomes", [])
        if t["status"] == "skipped":
            continue
        row = kb.flake_row(t["id"]) if a.kb != "off" else None
        if row:
            t["quarantined"] = bool(row.get("quarantined"))
            try:
                t["flake_rate"] = float(row.get("flake_rate") or 0)
            except (TypeError, ValueError):
                pass
            t["flake_runs"] = int(row.get("runs") or 0)
        for o in outcomes:
            args = ["write", "flakiness", "--spec", t["id"], "--area", t["area"], "--source", "qa-suite-run"]
            if o == "failed":
                args.append("--failed")
            res = kb.write(*args)
            if res.get("ok") and not res.get("planned"):
                writes += 1
        if t["status"] in ("failed", "flaky") and t.get("quarantined"):
            quarantined_failing.append(t["id"])
    for t in parsed["tests"]:
        t.pop("_outcomes", None)

    res = parsed["results"]
    gating = [t for t in parsed["tests"] if t["status"] in ("failed", "flaky") and t["id"] not in quarantined_failing]
    crashed = exit_code not in (0, 1) and not a.report
    if res["total"] == 0:
        status = "blocked-empty"
    elif crashed or (parsed["global_errors"] and not parsed["tests"]):
        status = "blocked-environment"
    elif gating:
        status = "red"
    else:
        status = "green"
    if crashed and res["total"] == 0:
        status = "blocked-environment"
    doc.update({"status": status, "report_found": True, "results": res, "tests": parsed["tests"],
                "quarantined_failing": quarantined_failing, "global_errors": parsed["global_errors"],
                "flakiness_writes": writes})
    ok, msg = L.emit("qa-suite-run.json", out, doc)
    summary = {"ok": ok, "status": status, "out": str(out), "results": res,
               "failing": [t["id"] for t in gating], "quarantined_failing": quarantined_failing,
               "flakiness_writes": writes, "kb_calls": len(kb.calls)}
    if a.kb == "dry-run":
        summary["kb_plan"] = [c["args"] for c in kb.calls if c["kind"] == "write"]
    if not ok:
        summary["error"] = msg
        return _print(summary, 2)
    return _print(summary, {"green": 0, "red": 1}.get(status, 3))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--run-key", required=True)
    r.add_argument("--cwd")
    r.add_argument("--only", action="append", help="a test id to re-run (repeatable)")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--out")
    r.add_argument("--report", help="parse this existing Playwright JSON report instead of running")
    r.add_argument("--kb", choices=["write", "dry-run", "off"], default="dry-run")
    r.add_argument("--project", help="brain project (default: $AGENT_KIT_PROJECT, then kb's own resolution)")
    r.add_argument("--config")
    r.add_argument("--conventions", help="a conventions.json to read the e2e block from (overrides stack.config)")
    r.add_argument("--no-config", action="store_true", help="tests: use only --conventions and defaults")
    r.add_argument("--evid-root")
    r.add_argument("--timeout", type=int, default=3600)
    r.set_defaults(fn=cmd_run)
    li = sub.add_parser("list")
    li.add_argument("--cwd")
    li.add_argument("--config")
    li.add_argument("--scratch")
    li.set_defaults(fn=cmd_list)
    a = ap.parse_args(argv)
    if getattr(a, "project", None) is None and os.environ.get("AGENT_KIT_PROJECT"):
        a.project = os.environ["AGENT_KIT_PROJECT"]
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
