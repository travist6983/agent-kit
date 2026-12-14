#!/usr/bin/env python3
"""fail_without_fix.py: prove the branch's new or changed tests fail without the fix.

    python3 fail_without_fix.py --cwd <app checkout>                      # base = project.default_branch
    python3 fail_without_fix.py --cwd <app checkout> --base release/2.4
    python3 fail_without_fix.py --cwd <app> --link web/node_modules --out "$EVID/fail-without-fix.json"
    python3 fail_without_fix.py --cwd <app> --tests api/tests/test_discount.py

A test that passes with and without the fix caught nothing. A PR that says "added a test for the
bug" is a claim until that test has been run against the code BEFORE the fix and seen to fail. This
script runs that check with no model call:

  1. Changed test files = the test-path files (`conventions.test_path_regex`) that changed vs the
     merge-base of --base and HEAD, uncommitted and untracked files included (resolve_projects.py,
     so the project → command mapping is the one qa-regression and dev-pre-pr already use).
     Runnable test files are the ones whose NAME looks like a test (test_x.py, x_test.go,
     x.test.ts, x.spec.js, x_spec.rb, XTest.java); support files under a test path (conftest.py,
     fixtures, helpers) are copied but not passed to the runner. --tests replaces the selection.
  2. Branch run: the project's `unit_test` command with the runnable files appended, in --cwd, or
     in --cwd/<working_dir> with the files relative to it when the project sets `working_dir`.
  3. Base run: a throwaway DETACHED `git worktree` at the merge-base (outside the checkout, always
     removed), the branch's changed test-path files copied in, the same command, the same files.
     --link PATH symlinks a dependency directory (node_modules, .venv) from --cwd into it; a link
     whose contents reach back into the branch's code (an editable install, a workspace symlink)
     is refused, because then "base" would run the fix.
  4. Each test that PASSED on the branch is put in exactly one bucket by its base result:
       fails-on-base      it ran on base and an assertion failed            → proof
       errors-on-base     it did not run on base, or failed because the code
                          is absent (import / missing name) or on an
                          environment error (connection refused, timeout)   → not proof
       passes-on-base     it passed without the fix                         → not proof (a guard
                                                                               test at best)
       skipped-on-base    it was skipped on base                             → not proof
     A test that did not pass on the branch is `not-green-on-branch` (qa-regression's own run
     reports why); it is never counted as proof. `new` is false when the test's name already
     appears in the base version of the changed test files (an edited, not added, test).

Verdict:
  proven             >= 1 test passes on the branch and fails on base
  weak               no test fails on base, >= 1 errors on base (code absent)
  unproven           no changed test failed or errored on base
  no-changed-tests   the branch changed no runnable test file
  blocked            a run could not be judged (no unit_test command, no fresh report, timeout,
                     a refused --link, every base failure looks like the environment, git failed)
NEW tests that pass on base do not lower the verdict: a fix's test suite normally holds guard tests
for cases the old code already got right (tried on a real fix, Dec 2026: 5 catches, 3 guards). They
are counted (counts.new_passes_on_base) and the PR Testing section lists them as a caveat, so one easy
failing test cannot silently carry the rest. Edited existing tests that pass on base are counted apart
(counts.existing_passes_on_base).

Prints ONE JSON object (the `fail_without_fix` field of regression.json, contract
contracts/qa-regression.json v2.2.0) and exits
  0  verdict proven
  1  verdict weak, unproven or no-changed-tests (a result, not proof)
  2  usage / config / git error (nothing judged)
  3  blocked (environment: see `detail`)

Stdlib only. Runs the project's own test command twice (branch, base) over the changed test files
only; no build, no lint, no network of its own, no brain write. It never edits the checkout: the
base run happens in the throwaway worktree, and the only files the branch run changes are the test
reports the runner itself writes (run it after qa-regression has parsed its own reports).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import parse_test_report as ptr  # noqa: E402
import resolve_projects as rp  # noqa: E402  (also puts the repo root on sys.path)
from lib.adapters.config import load_config  # noqa: E402

PROOF, ABSENT, PASSES, SKIPPED, NOT_GREEN = (
    "fails-on-base", "errors-on-base", "passes-on-base", "skipped-on-base", "not-green-on-branch")

# A runnable test file, by its basename. Support files under a test path are copied, not run.
RUNNABLE_RX = re.compile(
    r"^(test_[^/]+\.\w+|[^/]+_test\.\w+|[^/]+_spec\.\w+|[^/]+[.-](test|spec)\.\w+|[^/]+Tests?\.\w+)$")
NOT_RUNNABLE_RX = re.compile(r"(^|/)(fixtures?|mocks?|testdata|__snapshots__)/")
# A base failure whose message says the code under test is not there: not a caught bug.
ABSENT_RX = re.compile(
    r"ModuleNotFoundError|ImportError|cannot import name|has no attribute|NameError|is not defined"
    r"|Cannot find module|Failed to resolve import|does not provide an export named|is not a function"
    r"|is not exported|undefined method|uninitialized constant|NoMethodError|LoadError"
    r"|cannot find symbol|undefined: ", re.I)
# A base failure whose message says the machine, not the code, broke.
ENV_RX = re.compile(
    r"ECONNREFUSED|Connection refused|could not connect|ETIMEDOUT|timed out|EADDRINUSE"
    r"|command not found|getaddrinfo|ENOTFOUND|OperationalError|Permission denied", re.I)
DEFAULT_TIMEOUT = 900
TAIL = 1200


class Blocked(Exception):
    """A run that cannot be judged. Fails closed: never proof, never a pass."""


# ---------------------------------------------------------------- git
def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    if r.returncode != 0:
        raise ValueError("git %s failed in %s: %s" % (" ".join(args), cwd, (r.stderr or r.stdout).strip()))
    return r.stdout


def changed_with_renames(cwd: Path, merge_base: str) -> Tuple[List[str], Dict[str, str]]:
    """Paths changed vs merge_base (tracked + untracked, deletions dropped) and new → old for renames."""
    out = git(cwd, "diff", "--name-status", "-M", merge_base)
    paths: List[str] = []
    renamed: Dict[str, str] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if not parts or not parts[0]:
            continue
        st = parts[0][0]
        if st == "D":
            continue
        if st in ("R", "C") and len(parts) >= 3:
            renamed[parts[2]] = parts[1]
            paths.append(parts[2])
        elif len(parts) >= 2:
            paths.append(parts[1])
    paths += [p for p in git(cwd, "ls-files", "--others", "--exclude-standard").splitlines() if p.strip()]
    return list(dict.fromkeys(p.strip() for p in paths)), renamed


def base_text(cwd: Path, merge_base: str, path: str) -> str:
    r = subprocess.run(["git", "show", "%s:%s" % (merge_base, path)], cwd=str(cwd),
                       capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


# ---------------------------------------------------------------- selection
def is_runnable(path: str) -> bool:
    name = PurePosixPath(path).name
    return bool(RUNNABLE_RX.match(name)) and not NOT_RUNNABLE_RX.search(path) and name != "conftest.py"


# ---------------------------------------------------------------- reports
def _snapshot(root: Path, pattern: str) -> Dict[str, Tuple[float, int]]:
    import glob as globmod
    snap = {}
    for f in globmod.glob(str(root / pattern), recursive=True):
        try:
            st = os.stat(f)
            snap[f] = (st.st_mtime, st.st_size)
        except OSError:
            pass
    return snap


def _norm(text: str, roots: Iterable[str]) -> str:
    for r in roots:
        if r:
            text = text.replace(r.rstrip("/") + "/", "").replace(r.rstrip("/"), "")
    while text.startswith("./"):
        text = text[2:]
    return text


def _junit_cases(path: Path, roots: List[str]) -> List[Dict[str, Any]]:
    root = ET.parse(str(path)).getroot()
    out = []
    for case in root.iter("testcase"):
        name = case.get("name") or "?"
        owner = case.get("file") or case.get("classname") or ""
        status, kind, message = "passed", None, ""
        for child in case:
            tag = child.tag.lower()
            if tag in ("failure", "error"):
                status, kind = "failed", tag
                message = ((child.get("message") or "") + "\n" + (child.text or ""))[:2000]
                break
            if tag == "skipped":
                status = "skipped"
                break
        out.append({"id": _norm("%s > %s" % (owner, name) if owner else name, roots), "name": name,
                    "status": status, "kind": kind, "message": message.strip()})
    return out


def _json_cases(path: Path, roots: List[str]) -> List[Dict[str, Any]]:
    tests, _ = ptr._parse_json(path)
    return [{"id": _norm(t["spec"], roots), "name": t["spec"].split(" > ")[-1], "status": t["status"],
             "kind": "failure" if t["status"] == "failed" else None, "message": t.get("message") or ""}
            for t in tests]


def run_tests(cmd: str, files: List[str], cwd: Path, fmt: str, pattern: str, timeout: int,
              roots: List[str], workdir: str = "") -> Dict[str, Any]:
    """Run `<cmd> <files>` in cwd/workdir (files relative to it) and read ONLY the report files it
    wrote or rewrote. The report glob stays relative to the checkout root, as everywhere else."""
    before = _snapshot(cwd, pattern)
    run_dir = cwd / workdir if workdir else cwd
    if not run_dir.is_dir():
        raise Blocked("working_dir %s does not exist in %s" % (workdir, cwd.name))
    args = [os.path.relpath(f, workdir) if workdir else f for f in files]
    full = cmd + " " + " ".join(shlex.quote(f) for f in args)
    try:
        r = subprocess.run(["bash", "-c", full], cwd=str(run_dir), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Blocked("the test run timed out after %ss in %s" % (timeout, cwd.name))
    after = _snapshot(cwd, pattern)
    fresh = sorted(f for f, sig in after.items() if before.get(f) != sig)
    tail = ((r.stdout or "") + (r.stderr or ""))[-TAIL:]
    if not fresh:
        raise Blocked("the runner wrote no fresh report matching %s (exit %s): %s" % (pattern, r.returncode, tail.strip()))
    cases: List[Dict[str, Any]] = []
    for f in fresh:
        try:
            cases += _junit_cases(Path(f), roots) if fmt == "junit" else _json_cases(Path(f), roots)
        except (ET.ParseError, json.JSONDecodeError, OSError, ValueError) as e:
            raise Blocked("unreadable report %s: %s" % (f, e))
    return {"exit": r.returncode, "cases": cases, "reports": [_norm(f, roots) for f in fresh]}


# ---------------------------------------------------------------- the base worktree
def link_reaches_branch(src: Path, branch_root: Path) -> Optional[str]:
    """Return why a dependency dir would make the 'base' run import the branch's code, else None."""
    real_src = Path(os.path.realpath(src))
    real_branch = Path(os.path.realpath(branch_root))
    needles = {str(branch_root), str(real_branch)}
    # 1. symlinks inside it that land in the branch checkout outside the linked dir (workspaces)
    base_depth = len(real_src.parts)
    for dirpath, dirnames, filenames in os.walk(real_src, followlinks=False):
        if len(Path(dirpath).parts) - base_depth >= 3:
            dirnames[:] = []
        for n in dirnames + filenames:
            p = Path(dirpath) / n
            if p.is_symlink():
                tgt = Path(os.path.realpath(p))
                if _inside(tgt, real_branch) and not _inside(tgt, real_src):
                    return "%s links to %s inside the branch checkout" % (p.relative_to(real_src), tgt)
    # 2. editable installs (.pth / direct_url.json) that point at the branch checkout
    sites = []
    for pat in ("lib/python*/site-packages", "lib64/python*/site-packages", "Lib/site-packages", "site-packages"):
        sites += [d for d in real_src.glob(pat) if d.is_dir()]
    if real_src.name == "site-packages":
        sites.append(real_src)
    for site in sites:
        for f in list(site.glob("*.pth")) + list(site.glob("*.dist-info/direct_url.json")):
            try:
                if f.stat().st_size > 65536:
                    continue
                text = f.read_text(errors="replace")
            except OSError:
                continue
            if any(n in text for n in needles):
                return "%s points at the branch checkout (an editable install)" % f.relative_to(real_src)
    return None


def _inside(p: Path, root: Path) -> bool:
    try:
        p.relative_to(root)
        return True
    except ValueError:
        return False


def make_base(branch_root: Path, merge_base: str, copy: List[str], links: List[str]) -> Tuple[Path, Path]:
    holder = Path(tempfile.mkdtemp(prefix="fwf-base-"))
    wt = holder / "base"
    try:
        git(branch_root, "worktree", "add", "--detach", "--quiet", str(wt), merge_base)
        for rel in copy:
            src = branch_root / rel
            if src.is_file():
                dst = wt / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        for rel in links:
            src, dst = branch_root / rel, wt / rel
            if not src.exists():
                raise Blocked("--link %s: no such path in the branch checkout" % rel)
            if dst.exists() or dst.is_symlink():
                raise Blocked("--link %s: the base commit already has that path" % rel)
            why = link_reaches_branch(src, branch_root)
            if why:
                raise Blocked("--link %s refused: %s, so the base run would test the fix" % (rel, why))
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(os.path.realpath(src), dst)
    except BaseException:
        drop_base(branch_root, holder)
        raise
    return holder, wt


def drop_base(branch_root: Path, holder: Path) -> None:
    wt = holder / "base"
    subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=str(branch_root), capture_output=True)
    shutil.rmtree(holder, ignore_errors=True)
    subprocess.run(["git", "worktree", "prune"], cwd=str(branch_root), capture_output=True)


# ---------------------------------------------------------------- judging
def needle(name: str) -> str:
    n = re.sub(r"\[.*\]$", "", name.strip())
    return n.split(" > ")[-1].strip()


def existed_on_base(name: str, text: str) -> bool:
    n = needle(name)
    return bool(n) and re.search(r"(?<![\w])" + re.escape(n) + r"(?![\w])", text) is not None


def bucket_of(branch_case: Dict[str, Any], base_case: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    if branch_case["status"] != "passed":
        return NOT_GREEN, "the test %s on the branch" % branch_case["status"]
    if base_case is None:
        return ABSENT, "not collected on base (the code it imports is absent)"
    if base_case["status"] == "passed":
        return PASSES, "passes without the fix"
    if base_case["status"] == "skipped":
        return SKIPPED, "skipped on base"
    msg = base_case.get("message") or ""
    if ENV_RX.search(msg):
        return ABSENT, "environment error on base"
    if base_case.get("kind") == "error" or ABSENT_RX.search(msg):
        return ABSENT, "errors on base (the code under test is absent)"
    return PROOF, "fails without the fix"


def judge_project(p: Dict[str, Any], runnable: List[str], branch_root: Path, base_root: Path,
                  merge_base: str, renamed: Dict[str, str], timeout: int) -> Dict[str, Any]:
    report = p.get("test_report") or {}
    fmt, pattern = report.get("format") or "junit", report.get("glob")
    if not p.get("unit_test"):
        raise Blocked("project %s has no unit_test command" % p["name"])
    if not pattern:
        raise Blocked("project %s has no test_report.glob" % p["name"])
    workdir = p.get("working_dir") or ""
    if not isinstance(workdir, str) or workdir.startswith("/") or ".." in PurePosixPath(workdir).parts:
        raise Blocked("project %s: working_dir must be a path inside the checkout, got %r" % (p["name"], workdir))
    workdir = PurePosixPath(workdir).as_posix().strip("/") if workdir else ""
    workdir = "" if workdir == "." else workdir
    roots = [str(branch_root), os.path.realpath(branch_root), str(base_root), os.path.realpath(base_root)]
    branch = run_tests(p["unit_test"], runnable, branch_root, fmt, pattern, timeout, roots, workdir)
    base = run_tests(p["unit_test"], runnable, base_root, fmt, pattern, timeout, roots, workdir)
    base_by_id = {c["id"]: c for c in base["cases"]}
    old_text = "\n".join(base_text(branch_root, merge_base, renamed.get(f, f)) for f in runnable)
    tests = []
    for c in branch["cases"]:
        b, why = bucket_of(c, base_by_id.get(c["id"]))
        row = {"spec": c["id"], "new": not existed_on_base(c["name"], old_text), "bucket": b, "reason": why}
        base_c = base_by_id.get(c["id"])
        if base_c and base_c.get("message") and b in (PROOF, ABSENT):
            row["base_message"] = base_c["message"].splitlines()[0][:300]
        tests.append(row)
    if not branch["cases"]:
        raise Blocked("project %s: the branch run reported no tests for %s" % (p["name"], ", ".join(runnable)))
    base_failed = [t for t in tests if t["bucket"] in (PROOF, ABSENT)]
    if base_failed and all(t["reason"] == "environment error on base" for t in base_failed) \
            and not any(t["bucket"] == PROOF for t in tests):
        raise Blocked("project %s: every base failure looks like an environment error (%s)"
                      % (p["name"], base_failed[0].get("base_message", "")))
    return {"name": p["name"], "test_files": runnable, "status": "ran", "tests": tests,
            "branch_exit": branch["exit"], "base_exit": base["exit"]}


def verdict_of(tests: List[Dict[str, Any]]) -> Tuple[str, Dict[str, int]]:
    green = [t for t in tests if t["bucket"] != NOT_GREEN]
    counts = {
        "fails_on_base": sum(t["bucket"] == PROOF for t in tests),
        "errors_on_base": sum(t["bucket"] == ABSENT for t in tests),
        "passes_on_base": sum(t["bucket"] == PASSES for t in tests),
        "skipped_on_base": sum(t["bucket"] == SKIPPED for t in tests),
        "not_green_on_branch": sum(t["bucket"] == NOT_GREEN for t in tests),
        "new_passes_on_base": sum(t["bucket"] == PASSES and t["new"] for t in tests),
        "existing_passes_on_base": sum(t["bucket"] == PASSES and not t["new"] for t in tests),
    }
    if not green:
        return "unproven", counts
    if counts["fails_on_base"]:
        return "proven", counts
    if counts["errors_on_base"]:
        return "weak", counts
    return "unproven", counts


def summary_of(verdict: str, counts: Dict[str, int], n: int) -> str:
    if verdict == "no-changed-tests":
        return "fail-without-fix: no new or changed test file to check against the base commit."
    if verdict == "blocked":
        return "fail-without-fix: blocked, the check could not run (see detail)."
    s = ("fail-without-fix: %d new or changed test(s): %d fail without the fix, %d error on base "
         "(code absent), %d pass on base" % (n, counts["fails_on_base"], counts["errors_on_base"],
                                            counts["passes_on_base"]))
    if counts["passes_on_base"]:
        s += " (%d new)" % counts["new_passes_on_base"]
    if counts["not_green_on_branch"]:
        s += ", %d not green on the branch" % counts["not_green_on_branch"]
    return s + ". Verdict: %s." % verdict


# ---------------------------------------------------------------- main
def check(cwd: Path, stack, base: Optional[str], tests_override: Optional[List[str]], links: List[str],
          timeout: int, keep: bool = False) -> Dict[str, Any]:
    base_branch = rp._resolve_base(stack, base)
    merge_base = git(cwd, "merge-base", base_branch, "HEAD").strip()
    head = git(cwd, "rev-parse", "HEAD").strip()
    changed, renamed = changed_with_renames(cwd, merge_base)
    resolved = rp.resolve(changed, stack, base_branch)
    groups = [p for p in resolved["projects"]] + ([resolved["other"]] if resolved["other"] else [])
    all_test_paths = [f for p in groups for f in p.get("changed_tests") or []]
    out: Dict[str, Any] = {"verdict": "no-changed-tests", "base": base_branch, "base_commit": merge_base,
                           "head": head, "counts": verdict_of([])[1], "tests": [], "projects": [],
                           "linked": list(links)}
    if tests_override is not None:
        wanted = [t.replace(os.sep, "/") for t in tests_override]
        sel = rp.resolve(wanted, stack, base_branch)
        groups = [p for p in sel["projects"]] + ([sel["other"]] if sel["other"] else [])
        plan = [(p, list(p["changed_files"])) for p in groups]
    else:
        plan = [(p, [f for f in p.get("changed_tests") or [] if is_runnable(f) and (cwd / f).is_file()])
                for p in groups]
    plan = [(p, files) for p, files in plan if files]
    if not plan:
        out["summary"] = summary_of("no-changed-tests", out["counts"], 0)
        return out

    holder, wt = make_base(cwd, merge_base, [f for f in all_test_paths + [f for _, fs in plan for f in fs]
                                             if (cwd / f).is_file()], links)
    try:
        tests: List[Dict[str, Any]] = []
        for p, files in plan:
            res = judge_project(p, files, cwd, wt, merge_base, renamed, timeout)
            tests += [dict(t, project=p["name"]) for t in res.pop("tests")]
            out["projects"].append(res)
    finally:
        if not keep:
            drop_base(cwd, holder)
    verdict, counts = verdict_of(tests)
    out.update(verdict=verdict, counts=counts, tests=tests)
    out["summary"] = summary_of(verdict, counts, len(tests))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cwd", metavar="DIR", help="the app checkout under test (default: app.repo_dir, else .)")
    ap.add_argument("--base", metavar="BRANCH", help="merge-base branch (default: project.default_branch)")
    ap.add_argument("--config", metavar="PATH", help="an alternate stack.config.json")
    ap.add_argument("--tests", nargs="+", metavar="FILE", help="run exactly these test files (repo-relative)")
    ap.add_argument("--link", action="append", default=[], metavar="PATH",
                    help="symlink this dependency dir from --cwd into the base worktree (repeatable)")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="seconds per test run (default 900)")
    ap.add_argument("--out", metavar="FILE", help="also write the JSON object here")
    ap.add_argument("--keep-worktree", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    try:
        stack = load_config(args.config) if args.config else load_config()
        cwd = Path(args.cwd) if args.cwd else (stack.repo_dir() or Path.cwd())
        cwd = Path(git(cwd, "rev-parse", "--show-toplevel").strip())
        if any(os.path.isabs(l) or ".." in PurePosixPath(l).parts for l in args.link):
            raise ValueError("--link takes a repo-relative path inside the checkout")
        out = check(cwd, stack, args.base, args.tests, args.link, args.timeout, args.keep_worktree)
        rc = 0 if out["verdict"] == "proven" else 1
    except Blocked as e:
        out = {"verdict": "blocked", "counts": verdict_of([])[1], "tests": [], "detail": str(e),
               "summary": summary_of("blocked", {}, 0)}
        rc = 3
    except (FileNotFoundError, KeyError, ValueError) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    text = json.dumps(out, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return rc


if __name__ == "__main__":
    sys.exit(main())
