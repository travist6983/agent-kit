#!/usr/bin/env python3
"""heal.py: apply one proposed test fix on a heal branch, prove it, and record the attempt.

    heal.py ensure  --run-key K                       # create or reuse the heal worktree, print its path
    heal.py attempt --run-key K --test-id ID --diff fix.patch --attempt 1 \\
                    --symptom "..." --root-cause "..." --fix-shape "..." [--app-map-json '[...]'] \\
                    [--previous-sha <sha256 of attempt 1's diff>] [--attempt-reason "..."] [--kb write]
    heal.py status  --run-key K                       # the branch, its commits, the worktree

The worktree is `<sandboxes_dir>/heal-<run_key>` on branch `heal/<run_key>`, cut from the repo's
current HEAD. sandboxes_dir is adapters.sandbox.config.sandboxes_dir, else `<repo>-sandboxes` beside
the repo. Untracked things the suite needs to run (conventions e2e.heal.worktree_links, default
node_modules and .env) are symlinked in from the repo, never copied and never committed.

`attempt` runs, in order, and stops at the first that decides the outcome:
  1. heal_guard.py on the diff                → violations: status rejected, nothing applied
  2. attempt > 1 repeating the previous diff  → refused (exit 2): a retry must change something
  3. git apply --check, then git apply in the worktree
  4. the test is not re-run safe              → status proposed: patch kept, change reverted
  5. suite_run.py --only <test> --cwd <worktree>
       green → commit on the heal branch (neutral message, files of the diff only): status healed
       red   → change reverted: status failed
Then heal.json is written through the contract to <evid>/<run_key>/heal/<slug>-a<n>.json.
Never merges, never pushes, never touches the repo's own checkout.

Exit 0 = healed · 1 = proposed / rejected / failed (a recorded outcome) · 2 = usage or refused · 3 = git error.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

KIT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(KIT / ".claude/skills/qa-suite-run/scripts"))
sys.path.insert(0, str(HERE))
import suite_lib as L  # noqa: E402
import heal_guard  # noqa: E402

BANNED_MESSAGE = re.compile(r"claude|anthropic|agent[- ]kit|co-authored-by|generated with|\bheal_guard\b", re.I)
DEFAULT_LINKS = ["node_modules", ".env"]


def _out(obj: Dict[str, Any], code: int) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return code


def git(cwd: Path, *args: str, input_text: Optional[str] = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, input=input_text)


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[-60:] if len(s) > 60 else s) or "test"


class Ctx:
    def __init__(self, a):
        self.stack = None if getattr(a, "no_config", False) else L.load_stack(a.config)
        self.settings = L.e2e_settings(self.stack, getattr(a, "conventions", None))
        self.repo = Path(a.repo).resolve() if getattr(a, "repo", None) else (self.stack.repo_dir() if self.stack else Path.cwd())
        sand = None
        if self.stack is not None:
            sand = self.stack.get("adapters.sandbox.config.sandboxes_dir")
        self.sandboxes = Path(a.sandboxes).resolve() if getattr(a, "sandboxes", None) else (
            Path(sand) if sand else self.repo.parent / (self.repo.name + "-sandboxes"))
        er = getattr(a, "evid_root", None)
        self.evid_root = Path(er) if er else (self.stack.evidence_root() if self.stack else Path("runs"))
        self.run_key = a.run_key
        self.worktree = self.sandboxes / ("heal-" + a.run_key)
        self.branch = "heal/" + a.run_key


def ensure(ctx: Ctx) -> Dict[str, Any]:
    if (ctx.worktree / ".git").exists():
        created = False
    else:
        ctx.sandboxes.mkdir(parents=True, exist_ok=True)
        exists = git(ctx.repo, "rev-parse", "--verify", "--quiet", "refs/heads/" + ctx.branch).returncode == 0
        args = ["worktree", "add", str(ctx.worktree)] + ([ctx.branch] if exists else ["-b", ctx.branch, "HEAD"])
        r = git(ctx.repo, *args)
        if r.returncode != 0:
            return {"ok": False, "error": "git worktree add failed: %s" % r.stderr.strip()[-300:]}
        created = True
    links = ctx.settings["conventions"]["heal"].get("worktree_links") or DEFAULT_LINKS
    linked = []
    for name in links:
        src, dst = ctx.repo / name, ctx.worktree / name
        if src.exists() and not dst.exists() and not dst.is_symlink():
            dst.symlink_to(src)
            linked.append(name)
    return {"ok": True, "worktree": str(ctx.worktree), "branch": ctx.branch, "created": created, "linked": linked}


def _suite_test(ctx: Ctx, test_id: str) -> Optional[Dict[str, Any]]:
    p = ctx.evid_root / ctx.run_key / "suite-run.json"
    try:
        for t in json.loads(p.read_text()).get("tests") or []:
            if t.get("id") == test_id:
                return t
    except (OSError, ValueError):
        return None
    return None


def cmd_ensure(a) -> int:
    res = ensure(Ctx(a))
    return _out(res, 0 if res.get("ok") else 3)


def cmd_status(a) -> int:
    ctx = Ctx(a)
    log = git(ctx.repo, "log", "--oneline", "HEAD.." + ctx.branch)
    return _out({"ok": True, "branch": ctx.branch, "worktree": str(ctx.worktree),
                 "worktree_exists": ctx.worktree.exists(),
                 "commits": [l for l in log.stdout.splitlines() if l.strip()]}, 0)


def cmd_attempt(a) -> int:
    ctx = Ctx(a)
    diff_text = Path(a.diff).read_text()
    diff_sha = L.sha256(diff_text)
    if a.attempt > 1:
        if not a.previous_sha:
            return _out({"ok": False, "error": "attempt > 1 needs --previous-sha"}, 2)
        if a.previous_sha == diff_sha:
            return _out({"ok": False, "error": "refused: attempt %d repeats the previous diff" % a.attempt}, 2)
    test = _suite_test(ctx, a.test_id) or {}
    if not test and not a.allow_unknown_test:
        return _out({"ok": False, "error": "test id not in this run's suite-run.json"}, 2)
    heal_dir = ctx.evid_root / ctx.run_key / "heal"
    heal_dir.mkdir(parents=True, exist_ok=True)
    stem = "%s-a%d" % (slug(test.get("title") or a.test_id), a.attempt)
    patch_file = heal_dir / (stem + ".patch")
    patch_file.write_text(diff_text)
    out_file = heal_dir / (stem + ".json")
    if out_file.exists():
        return _out({"ok": False, "error": "attempt %d for this test is already recorded (%s)" % (a.attempt, out_file)}, 2)

    guard = heal_guard.check(diff_text, ctx.settings["conventions"]["heal"])
    doc: Dict[str, Any] = {
        "run_key": ctx.run_key, "test_id": a.test_id, "attempt": a.attempt, "branch": ctx.branch,
        "worktree": str(ctx.worktree), "diff_file": str(patch_file), "diff_sha256": diff_sha,
        "files": guard["files"], "guard": {"ok": guard["ok"], "violations": guard["violations"], "warnings": guard["warnings"]},
        "symptom": a.symptom or ((test.get("error") or {}).get("signature") or ""),
        "root_cause": a.root_cause or "", "fix_shape": a.fix_shape or "", "area": a.area or test.get("area") or "e2e",
        "app_map_writes": json.loads(a.app_map_json) if a.app_map_json else [],
    }
    if a.previous_sha:
        doc["previous_diff_sha256"] = a.previous_sha
    if a.attempt_reason:
        doc["attempt_reason"] = a.attempt_reason

    def finish(status: str, verify: Dict[str, Any], code: int, extra: Optional[Dict[str, Any]] = None) -> int:
        doc["status"] = status
        doc["verify"] = verify
        ok, msg = L.emit("qa-suite-heal.json", out_file, doc)
        res = {"ok": ok, "status": status, "out": str(out_file), "guard_ok": guard["ok"],
               "violations": [v["rule"] for v in guard["violations"]], "warnings": [w["rule"] for w in guard["warnings"]]}
        res.update(extra or {})
        if not ok:
            res["error"] = msg
            return _out(res, 2)
        return _out(res, code)

    if not guard["ok"]:
        return finish("rejected", {"ran": False, "result": "not-run", "reason": "guard refused the diff"}, 1)

    ens = ensure(ctx)
    if not ens.get("ok"):
        return _out(ens, 3)
    wt = ctx.worktree
    dirty = git(wt, "status", "--porcelain", "--untracked-files=no").stdout.strip()
    if dirty:
        return _out({"ok": False, "error": "heal worktree has uncommitted changes; refusing to stack a fix on them",
                     "dirty": dirty.splitlines()[:10]}, 3)
    flags: List[str] = []
    chk = git(wt, "apply", "--check", str(patch_file))
    if chk.returncode != 0:
        # a hunk with no context lines (a common hand-written shape) needs --unidiff-zero
        flags = ["--unidiff-zero"]
        chk = git(wt, "apply", "--check", *flags, str(patch_file))
    if chk.returncode != 0:
        return finish("failed", {"ran": False, "result": "not-run", "reason": "diff does not apply: %s" % chk.stderr.strip()[-200:]}, 1)
    git(wt, "apply", *flags, str(patch_file))

    def revert() -> None:
        git(wt, "apply", "-R", *flags, str(patch_file))

    if test and not test.get("rerun_safe", True):
        revert()
        return finish("proposed", {"ran": False, "result": "not-run",
                                   "reason": "test is not re-run safe; the patch waits for the next full run or a person"}, 1)

    run_argv = [sys.executable, str(KIT / ".claude/skills/qa-suite-run/scripts/suite_run.py"), "run",
                "--run-key", ctx.run_key, "--only", a.test_id, "--cwd", str(wt), "--kb", a.kb,
                "--evid-root", str(ctx.evid_root), "--out", str(heal_dir / "verify" / (stem + ".json"))]
    if a.config:
        run_argv += ["--config", a.config]
    if a.no_config:
        run_argv += ["--no-config"]
    if a.conventions:
        run_argv += ["--conventions", a.conventions]
    if a.project:
        run_argv += ["--project", a.project]
    r = subprocess.run(run_argv, capture_output=True, text=True)
    try:
        rr = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        rr = {"ok": False, "status": "blocked-environment", "error": (r.stderr or r.stdout)[-300:]}
    verify = {"ran": True, "result": "passed" if rr.get("status") == "green" else "failed",
              "run_file": rr.get("out") or ""}
    if rr.get("status") != "green":
        verify["reason"] = "re-run status %s" % rr.get("status")
        revert()
        return finish("failed", verify, 1)

    title = (test.get("title") or a.test_id)[:72]
    message = "Fix test: %s\n\n%s\n" % (title, (a.fix_shape or "").strip())
    if BANNED_MESSAGE.search(message):
        revert()
        return _out({"ok": False, "error": "commit message carries tool wording; refusing"}, 2)
    files = [f for f in guard["files"] if f]
    add = git(wt, "add", "--", *files)
    if add.returncode != 0:
        revert()
        return _out({"ok": False, "error": "git add failed: %s" % add.stderr.strip()[-200:]}, 3)
    com = git(wt, "commit", "-m", message, "--", *files)
    if com.returncode != 0:
        git(wt, "reset", "-q", "HEAD", "--", *files)
        revert()
        return _out({"ok": False, "error": "git commit failed: %s" % (com.stderr or com.stdout).strip()[-300:]}, 3)
    doc["commit"] = git(wt, "rev-parse", "HEAD").stdout.strip()
    return finish("healed", verify, 0, {"commit": doc["commit"]})


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--run-key", required=True)
        p.add_argument("--repo")
        p.add_argument("--sandboxes")
        p.add_argument("--evid-root")
        p.add_argument("--config")
        p.add_argument("--conventions")
        p.add_argument("--no-config", action="store_true")

    e = sub.add_parser("ensure"); common(e); e.set_defaults(fn=cmd_ensure)
    s = sub.add_parser("status"); common(s); s.set_defaults(fn=cmd_status)
    t = sub.add_parser("attempt"); common(t)
    t.add_argument("--test-id", required=True)
    t.add_argument("--diff", required=True)
    t.add_argument("--attempt", type=int, default=1)
    t.add_argument("--previous-sha")
    t.add_argument("--attempt-reason")
    t.add_argument("--symptom")
    t.add_argument("--root-cause")
    t.add_argument("--fix-shape")
    t.add_argument("--area")
    t.add_argument("--app-map-json")
    t.add_argument("--kb", choices=["write", "dry-run", "off"], default="dry-run")
    t.add_argument("--project", default=os.environ.get("AGENT_KIT_PROJECT"))
    t.add_argument("--allow-unknown-test", action="store_true", help=argparse.SUPPRESS)
    t.set_defaults(fn=cmd_attempt)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
