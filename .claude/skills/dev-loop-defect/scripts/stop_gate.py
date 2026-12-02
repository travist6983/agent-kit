#!/usr/bin/env python3
"""stop_gate — hand a loop's work to a human before the first stage that commits or pushes.

Some adopters do not let agents commit at all: a human reviews the change, commits it and pushes it.
`loop.stop_before` in stack.config.json names the first stage the loop must NOT run:

    "loop": { "stop_before": "dev-pre-pr" }     # or "infra-ship", "stage", "infra-prod-verify", null

The recipe calls this gate right before each outward stage, in the order below. When the configured
stage is at or before the one about to run, the gate HANDS OFF instead:

  - saves the sandbox's uncommitted change (tracked + untracked) as <evid>/<KEY>/handoff.patch, using a
    throwaway index so the sandbox's own index is never touched,
  - writes <evid>/<KEY>/handoff.json and the marker <evidence.root>/handoffs/<sandbox-key>.json, which
    makes `sandbox.sh teardown` KEEP the worktree (the work is not lost in the recipe's finally),
  - prints {"action": "handoff", ...} and exits 3.

Otherwise it prints {"action": "continue"} and exits 0. An unknown stop_before value fails CLOSED
(handoff), because a typo must not let a loop commit where the adopter said it may not.

Usage:
  stop_gate.py --before dev-pre-pr|infra-ship|stage|infra-prod-verify --key KEY
               --sandbox-key SANDBOX_KEY --sandbox-dir DIR [--evid EVID_ROOT/KEY]
Exit: 0 continue · 3 handoff · 1 usage / could not save the change (the recipe escalates; never advance)
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

ORDER = ["dev-pre-pr", "infra-ship", "stage", "infra-prod-verify"]
_REPO_ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "..", ".."))


def _stack():
    sys.path.insert(0, _REPO_ROOT)
    from lib.adapters.config import load_config  # stdlib-only loader
    return load_config()


def stop_before(stack):
    """(value, valid). LOOPS_CFG__LOOP__STOP_BEFORE overrides through the normal config loader."""
    v = stack.get("loop.stop_before")
    if v in (None, "", False):
        return None, True
    return v, v in ORDER


def save_patch(sandbox_dir, out_path):
    """Diff of the worktree against HEAD, untracked files included, without touching its index."""
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"))
        def git(*args):
            return subprocess.run(["git", "-C", sandbox_dir, *args], env=env, capture_output=True)
        for step in (("read-tree", "HEAD"), ("add", "-A")):
            r = git(*step)
            if r.returncode != 0:
                raise RuntimeError(f"git {' '.join(step)}: {r.stderr.decode(errors='replace').strip()}")
        r = git("diff", "--cached", "--binary", "HEAD")
        if r.returncode != 0:
            raise RuntimeError(f"git diff: {r.stderr.decode(errors='replace').strip()}")
        with open(out_path, "wb") as fh:
            fh.write(r.stdout)
        stat = git("diff", "--cached", "--stat", "HEAD").stdout.decode(errors="replace").strip()
    return stat


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--sandbox-key", required=True)
    ap.add_argument("--sandbox-dir", required=True)
    ap.add_argument("--evid", default=None)
    a = ap.parse_args()

    def out(doc, code):
        print(json.dumps(doc))
        sys.exit(code)

    if a.before not in ORDER:
        out({"action": "error", "reason": f"--before must be one of {ORDER}"}, 1)
    stack = _stack()
    value, valid = stop_before(stack)
    if value is None:
        out({"action": "continue", "stop_before": None}, 0)
    if valid and ORDER.index(value) > ORDER.index(a.before):
        out({"action": "continue", "stop_before": value}, 0)

    reason = (f"loop.stop_before={value!r} is not one of {ORDER}: failing CLOSED, handing off"
              if not valid else f"loop.stop_before={value}: a human takes it from here (no {a.before})")
    evid = a.evid or os.path.join(str(stack.evidence_root()), a.key)
    os.makedirs(evid, exist_ok=True)
    patch = os.path.join(evid, "handoff.patch")
    try:
        stat = save_patch(a.sandbox_dir, patch)
    except Exception as e:  # noqa: BLE001 — any failure here means the work is not safely saved
        out({"action": "error", "reason": f"could not save the sandbox change: {e}; escalate, keep the sandbox"}, 1)
    doc = {
        "action": "handoff",
        "reason": reason,
        "stopped_before": a.before,
        "key": a.key,
        "sandbox_key": a.sandbox_key,
        "sandbox_dir": os.path.abspath(a.sandbox_dir),
        "patch": patch,
        "diffstat": stat,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "next": "Review the change in sandbox_dir (or apply the patch), then commit and push it yourself. "
                "Remove the sandbox afterwards with sandbox.sh teardown --key <sandbox_key> --force.",
    }
    with open(os.path.join(evid, "handoff.json"), "w") as fh:
        json.dump(doc, fh, indent=2)
    marker_dir = os.path.join(str(stack.evidence_root()), "handoffs")
    os.makedirs(marker_dir, exist_ok=True)
    with open(os.path.join(marker_dir, f"{a.sandbox_key}.json"), "w") as fh:
        json.dump(doc, fh, indent=2)
    out(doc, 3)


if __name__ == "__main__":
    main()
