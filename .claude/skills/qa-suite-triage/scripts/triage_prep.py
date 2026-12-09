#!/usr/bin/env python3
"""triage_prep.py: everything the triager needs for each red test, gathered without a model.

    triage_prep.py --run <evid>/<key>/suite-run.json [--kb write|dry-run|off] [--project P]

Writes <evid>/<key>/triage-brief.json and prints a short JSON summary. For every failed or flaky
test that is not quarantined, the brief holds:

  * the error, its signature, the failure location and the attachment paths (screenshot first);
  * the page snapshot Playwright saved at the failure (error-context.md, trimmed) and the test
    source around the failing line;
  * re-run history inside this run (reruns/*.json) and the brain's flake rate for the test;
  * a deterministic pre-class: `environment` (an environment signature matched), `flaky-known`
    (the brain's rate is at the R7 threshold over enough runs), `flaky-flipped` (a re-run in this
    run passed), or null (the triager decides);
  * brain recall, BEFORE any source is read: fix_lessons by signature, app_map for the area,
    lessons by title + signature, in this project and each conventions e2e.recall_projects entry.
    This is where a run gets faster than the last one: a recalled fix shape is the first hypothesis.

`rerun_candidates` lists re-run-safe failures with no pre-class and no re-run yet: the recipe
re-runs those (suite_run.py --only ... --repeat N) before anyone classifies them, so a flake is
never healed and never filed as an app bug.

Reads only. The brain is queried, never written (kb mode 'off' skips recall).
Exit 0 = brief written · 2 = usage / unreadable run.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

KIT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(KIT / ".claude/skills/qa-suite-run/scripts"))
import suite_lib as L  # noqa: E402

SNAPSHOT_CHARS = 4000
SOURCE_CONTEXT = 12


def _r7() -> Dict[str, Any]:
    p = KIT / ".claude/loops/loop-limits.json"
    try:
        return (json.loads(p.read_text()) or {}).get("r7_flake_quarantine") or {}
    except (OSError, ValueError):
        return {}


def _snapshot(path: Optional[str]) -> str:
    if not path or not Path(path).exists():
        return ""
    text = Path(path).read_text(errors="replace")
    # keep the page snapshot and the source excerpt; drop Playwright's own instructions header
    cut = text.find("# Error details")
    return (text[cut:] if cut >= 0 else text)[:SNAPSHOT_CHARS]


def _source(location: str, cwd: str) -> str:
    if not location or ":" not in location:
        return ""
    file_, _, line = location.rpartition(":")
    p = Path(file_)
    if not p.is_absolute():
        p = Path(cwd) / p
    try:
        lines = p.read_text(errors="replace").splitlines()
        n = int(line)
    except (OSError, ValueError):
        return ""
    lo, hi = max(1, n - SOURCE_CONTEXT), min(len(lines), n + SOURCE_CONTEXT)
    return "\n".join("%s%4d | %s" % (">" if i == n else " ", i, lines[i - 1]) for i in range(lo, hi + 1))


def _reruns(run_dir: Path) -> Dict[str, List[str]]:
    seen: Dict[str, List[str]] = {}
    for f in sorted((run_dir / "reruns").glob("*.json")) if (run_dir / "reruns").exists() else []:
        try:
            doc = json.loads(f.read_text())
        except ValueError:
            continue
        for t in doc.get("tests") or []:
            if t.get("status") != "skipped":
                seen.setdefault(t["id"], []).append(t["status"])
    return seen


def _hits(res: Dict[str, Any], fields: List[str], limit: int = 5) -> List[Dict[str, Any]]:
    out = []
    for row in (res.get("results") or res.get("rows") or [])[:limit]:  # search → results, read → rows
        item = {"id": row.get("id")}
        for f in fields:
            if row.get(f) not in (None, ""):
                v = row.get(f)
                item[f] = v if not isinstance(v, str) else v[:300]
        out.append(item)
    return out


def recall(kb: L.KB, t: Dict[str, Any], projects: List[Optional[str]], min_sim: float = 0.6) -> Dict[str, Any]:
    sig = (t.get("error") or {}).get("signature") or t.get("title")
    query = "%s %s" % (t.get("title"), sig)
    found: Dict[str, Any] = {"fix_lessons": [], "app_map": [], "lessons": []}
    for proj in projects:
        r = kb.read("search", "fix_lessons", "--query", sig, "--k", "3", "--min-similarity", str(min_sim), project=proj)
        found["fix_lessons"] += [dict(h, project=proj or kb.project) for h in
                                 _hits(r, ["symptom", "root_cause", "fix_shape", "area", "occurrences", "similarity"])]
        r = kb.read("search", "lessons", query, "--k", "3", "--min-score", "0.45", project=proj)
        found["lessons"] += [dict(h, project=proj or kb.project) for h in _hits(r, ["text", "kind", "similarity"])]
    r = kb.read("read", "app_map", "--area", t.get("area") or "e2e")
    found["app_map"] = _hits(r, ["kind", "key", "value", "last_confirmed_at"], limit=15)
    return found


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="suite-run.json of the full run")
    ap.add_argument("--out")
    ap.add_argument("--kb", choices=["write", "dry-run", "off"], default="dry-run")
    ap.add_argument("--project", default=os.environ.get("AGENT_KIT_PROJECT"))
    ap.add_argument("--config")
    ap.add_argument("--conventions")
    ap.add_argument("--no-config", action="store_true")
    a = ap.parse_args(argv)

    run_path = Path(a.run)
    try:
        run = json.loads(run_path.read_text())
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": "unreadable run: %s" % e}))
        return 2
    stack = None if a.no_config else L.load_stack(a.config)
    settings = L.e2e_settings(stack, a.conventions)
    conv = settings["conventions"]
    r7 = _r7()
    threshold, min_runs = float(r7.get("flake_rate_threshold", 0.3)), int(r7.get("min_runs", 5))
    run_dir = run_path.parent
    reruns = _reruns(run_dir)
    kb = L.KB("off" if a.kb == "off" else "dry-run", project=a.project, run_key=run.get("run_key"))
    projects: List[Optional[str]] = [None] + list(conv.get("recall_projects") or [])
    quarantined = set(run.get("quarantined_failing") or [])

    items: List[Dict[str, Any]] = []
    for t in run.get("tests") or []:
        if t.get("status") not in ("failed", "flaky") or t.get("id") in quarantined:
            continue
        err = t.get("error") or {}
        history = reruns.get(t["id"], [])
        pre = None
        env_hit = L.env_signature_hit(err.get("message", ""), conv)
        if env_hit:
            pre = "environment"
        elif t.get("status") == "flaky" or "passed" in history:
            pre = "flaky-flipped"
        elif (t.get("flake_runs") or 0) >= min_runs and (t.get("flake_rate") or 0) >= threshold:
            pre = "flaky-known"
        att = t.get("attachments") or {}
        items.append({
            "test_id": t["id"], "file": t.get("file"), "line": t.get("line"), "title": t.get("title"),
            "area": t.get("area"), "tags": t.get("tags") or [], "scenario_ids": t.get("scenario_ids") or [],
            "rerun_safe": t.get("rerun_safe", True), "status": t.get("status"),
            "error": err, "env_signature": env_hit,
            "screenshot": att.get("screenshot"), "trace": att.get("trace"),
            "page_snapshot": _snapshot(att.get("error_context")),
            "source_excerpt": _source(err.get("location", ""), run.get("cwd") or "."),
            "flake": {"rate": t.get("flake_rate"), "runs": t.get("flake_runs"), "threshold": threshold, "min_runs": min_runs},
            "reruns": history, "pre_class": pre,
            "brain": recall(kb, t, projects, float(conv.get("recall_min_similarity", 0.6))) if a.kb != "off" else {},
        })
    env_share = (sum(1 for i in items if i["pre_class"] == "environment") / len(items)) if items else 0.0
    brief = {
        "run_key": run.get("run_key"), "run_status": run.get("status"), "results": run.get("results"),
        "global_errors": run.get("global_errors") or [],
        "environment_suspected": bool(run.get("status") == "blocked-environment" or env_share > 0.5),
        "failures": items,
        "rerun_candidates": [i["test_id"] for i in items if i["rerun_safe"] and i["pre_class"] is None and not i["reruns"]],
        "brain_reads": len(kb.calls),
    }
    out = Path(a.out) if a.out else run_dir / "triage-brief.json"
    L.write_json(out, brief)
    print(json.dumps({"ok": True, "out": str(out), "failures": len(items),
                      "pre_classes": {i["test_id"]: i["pre_class"] for i in items},
                      "rerun_candidates": brief["rerun_candidates"],
                      "environment_suspected": brief["environment_suspected"],
                      "brain_hits": sum(len(i.get("brain", {}).get("fix_lessons", [])) for i in items)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
