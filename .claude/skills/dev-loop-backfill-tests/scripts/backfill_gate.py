#!/usr/bin/env python3
"""backfill_gate: the integrity gate and the only writer of route status in the backfill ledger.

No model is in this file. It reads files, runs the route's tests and StrykerJS, and decides.

Status (PENDING, CLAIMS_READY, APPROVED, TESTED, BLOCKED) moves only here:

  init     seam-map.json            -> ledger with every route PENDING (existing routes keep theirs)
  claims   claims/<route>.json      -> checked, triage file written      PENDING      -> CLAIMS_READY
  lock     triage/<route>.md        -> marks hashed and locked           CLAIMS_READY -> APPROVED
  gate     tests/routes/<route>/    -> the four checks, classified       APPROVED     -> TESTED | BLOCKED
  waive    triage/<route>.waivers.md-> approved waivers locked           (no status move)
  block    a person parks a route                                        any          -> BLOCKED
  reset    a person reopens a route                                      BLOCKED      -> APPROVED | CLAIMS_READY
  check    re-derives every status from the evidence beside it; exit 1 on one it cannot back
  suite    every TESTED route's files together, shuffled, five times; exit 1 names a leak
  report   the PR section, rendered from the ledger

Every path is relative to the app root (--app), where backfill.config.json lives.
The gate's checks, in order, each a failure class the recipe routes on:
  lock (stale-claims) · harness (harness-changed) · allowlist · structure · boundary ·
  green (red-test, todo-green) · stable (flaky) · mutation (survivors, vacuous-test,
  unclaimed-survivor, waiver-pending, scope-too-large). Infra faults spend no round.

Exit codes: 0 the command ran and wrote its result (read `action`), 1 a check command found a
problem, 2 bad usage or unreadable input. --replay DIR swaps node, git and StrykerJS for recorded
output so the suite runs offline.
"""
import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import random
import re
import subprocess
import sys

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", "..", "..", ".."))
EMIT = os.path.join(ROOT, "contracts", "emit.py")
C_GATE = os.path.join(ROOT, "contracts", "dev-loop-backfill-tests.json")

STATUSES = ["PENDING", "CLAIMS_READY", "APPROVED", "TESTED", "BLOCKED"]
MARKS = ["intended", "known-bug", "unknown"]
DEFAULT_LIMITS = {
    "max_rounds": 3, "stable_runs": 5, "max_mutants_per_route": 400, "mutation_timeout_min": 20,
    "timezones": ["UTC", "Pacific/Kiritimati", "America/Los_Angeles", "Asia/Kolkata", "Pacific/Pago_Pago"],
}
WRITER_CLASSES = ["allowlist-violation", "structure", "boundary-violation", "flaky", "vacuous-test", "survivors"]
TRIAGE_CLASSES = ["red-test", "todo-green", "unclaimed-survivor", "waiver-pending"]
TEST_CODE = re.compile(r"```|\bassert\s*[.(]|\bexpect\s*\(|\brequire\s*\(|\b(?:it|test|describe|scenario)\s*\(|=>")
BANNED = [
    (r"\bmock\w*\s*[.(]", "a mock"), (r"\b(?:sinon|proxyquire|jest|rewire|testdouble)\b", "a mocking library"),
    (r"require\s*\.\s*cache", "require.cache"), (r"\bcreateRequire\b", "createRequire"),
    (r"\bprocess\s*\.\s*(?:binding|env|dlopen)\b", "process internals or env"),
    (r"\b(?:eval|Function)\s*\(", "eval"), (r"\bglobalThis\b|\bglobal\s*\.", "globals"),
    (r"\.\s*only\s*\(|\bonly\s*:", "only"), (r"\.\s*skip\s*\(|\bskip\s*:", "skip"),
    (r"child_process|node:vm|worker_threads", "a process or vm module"),
]


class Usage(Exception):
    pass


class Infra(Exception):
    pass


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha(data):
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def read_json(path, what):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        raise Usage("%s unreadable: %s (%s)" % (what, path, e))


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def file_sha(path):
    try:
        with open(path, "rb") as fh:
            return sha(fh.read())
    except OSError:
        return None


class Ctx:
    """Paths and config for one app."""

    def __init__(self, a):
        self.app = os.path.realpath(a.app)
        self.cfg = read_json(os.path.join(self.app, "backfill.config.json"), "backfill.config.json")
        self.state = self.cfg.get("state_dir", "tests/backfill")
        self.tests_root = self.cfg.get("tests_root", "tests/routes")
        self.harness = self.cfg.get("harness_dir", "tests/harness")
        self.writable = list(self.cfg.get("writable_globs") or [self.tests_root + "/**"])
        self.ledger_path = self.p(self.state, "ledger.json")
        lim = dict(DEFAULT_LIMITS)
        lp = getattr(a, "limits", None) or os.path.join(ROOT, ".claude", "loops", "loop-limits.json")
        try:
            with open(lp) as fh:
                lim.update({k: v for k, v in (json.load(fh).get("backfill_tests") or {}).items() if k in lim})
        except (OSError, ValueError):
            pass
        self.limits = lim

    def p(self, *parts):
        return os.path.join(self.app, *parts)

    def claims_path(self, rid):
        return self.p(self.state, "claims", rid + ".json")

    def triage_path(self, rid):
        return self.p(self.state, "triage", rid + ".md")

    def lock_path(self, rid):
        return self.p(self.state, "locks", rid + ".lock.json")

    def waiver_proposed(self, rid):
        return self.p(self.state, "waivers", rid + ".proposed.json")

    def waiver_triage(self, rid):
        return self.p(self.state, "triage", rid + ".waivers.md")

    def waiver_lock(self, rid):
        return self.p(self.state, "locks", rid + ".waivers.json")

    def harness_sha(self):
        acc = []
        base = self.p(self.harness)
        for d, dirs, files in os.walk(base):
            dirs[:] = sorted(x for x in dirs if x != "node_modules")
            for f in sorted(files):
                full = os.path.join(d, f)
                acc.append(os.path.relpath(full, base) + ":" + (file_sha(full) or ""))
        if not acc:
            raise Usage("harness directory is empty or missing: %s" % base)
        return sha("\n".join(acc))


# ---------- the ledger: one writer, sealed, history kept ----------

def seal(ledger):
    return sha(canon([[r["id"], r["status"], r["rounds"], r["blocked_reason"], r["history"]] for r in ledger["routes"]]))


class Ledger:
    def __init__(self, ctx, must_exist=True):
        self.ctx = ctx
        self.fh = None
        os.makedirs(os.path.dirname(ctx.ledger_path), exist_ok=True)
        if fcntl:
            self.fh = open(ctx.ledger_path + ".lock", "w")
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        if os.path.exists(ctx.ledger_path):
            self.doc = read_json(ctx.ledger_path, "ledger")
        elif must_exist:
            raise Usage("no ledger at %s: run `init` first" % ctx.ledger_path)
        else:
            self.doc = None

    def route(self, rid):
        for r in self.doc["routes"]:
            if r["id"] == rid:
                return r
        raise Usage("route %r is not in the ledger" % rid)

    def move(self, r, to, command, reason, by="gate"):
        if to != r["status"]:
            r["history"].append({"at": now(), "from": r["status"], "to": to, "by": by,
                                 "command": command, "reason": reason})
            r["status"] = to
        r["blocked_reason"] = reason if to == "BLOCKED" else None

    def save(self):
        self.doc["seal"] = seal(self.doc)
        write_json(self.ctx.ledger_path, self.doc)

    def close(self):
        if self.fh:
            self.fh.close()


def new_route(sr):
    return {
        "id": sr["id"], "method": sr["method"], "path": sr["path"], "handler": sr["handler"],
        "reach": sr["reach"], "owner_of": sr.get("owner_of", []), "churn": sr.get("churn", 0),
        "risk": sr["risk"], "status": "PENDING", "rounds": 0, "blocked_reason": None,
        "counts": {"claims": 0, "intended": 0, "known_bug": 0, "unknown": 0, "tests": 0, "todo": 0, "waived": 0},
        "evidence": {}, "history": [],
    }


def cmd_init(a, ctx):
    seam = read_json(a.seam, "seam map")
    fl = ctx.p(ctx.state, "foundation.lock.json")
    if not os.path.exists(fl):
        raise Usage("no foundation lock at %s: the foundation stage comes first (foundation_check.py --sign)" % fl)
    flock = read_json(fl, "foundation lock")
    moved = [p for p, h in sorted((flock.get("files") or {}).items()) if file_sha(ctx.p(p)) != h]
    if moved or not flock.get("by"):
        raise Usage("the foundation lock no longer matches %s: review and sign again" % (", ".join(moved) or "a named reviewer"))
    led = Ledger(ctx, must_exist=False)
    try:
        old = {r["id"]: r for r in (led.doc or {}).get("routes", [])}
        routes = []
        for sr in seam["routes"]:
            if sr["id"] in old:
                r = old[sr["id"]]
                for k in ("method", "path", "handler", "reach", "churn", "risk"):
                    r[k] = sr[k]
                r["owner_of"] = sr.get("owner_of", [])
            else:
                r = new_route(sr)
            routes.append(r)
        gone = sorted(set(old) - {r["id"] for r in routes})
        led.doc = {"version": "1.0.0", "project": seam["project"], "commit": seam.get("commit", ""),
                   "seam_map_sha256": file_sha(a.seam), "harness_sha256": ctx.harness_sha(),
                   "limits": {"max_rounds": ctx.limits["max_rounds"], "stable_runs": ctx.limits["stable_runs"]},
                   "routes": routes, "removed_routes": gone, "seal": ""}
        led.save()
    finally:
        led.close()
    out({"ok": True, "routes": len(routes), "pending": sum(r["status"] == "PENDING" for r in routes),
         "removed": gone, "ledger": ctx.ledger_path})


# ---------- stage 2 -> 3: claims checked, triage file written ----------

def scope_paths(r):
    return {e["path"] for e in r["reach"] if e["kind"] != "edge"}


def check_claims(ctx, r, doc):
    errs = []
    if not isinstance(doc, dict) or not isinstance(doc.get("claims"), list) or not doc["claims"]:
        return ["claims file needs a non-empty `claims` list"]
    if doc.get("route") != r["id"]:
        errs.append("`route` is %r, expected %r" % (doc.get("route"), r["id"]))
    seen, reach = set(), scope_paths(r)
    for c in doc["claims"]:
        cid = c.get("id", "?")
        if not re.fullmatch(r"C[0-9]+", str(cid)):
            errs.append("%s: id must look like C1" % cid)
        if cid in seen:
            errs.append("%s: duplicate id" % cid)
        seen.add(cid)
        st = c.get("statement", "")
        if not isinstance(st, str) or not (10 <= len(st) <= 400):
            errs.append("%s: statement must be 10 to 400 characters of plain language" % cid)
        elif TEST_CODE.search(st):
            errs.append("%s: statement holds code; a claim is plain language, never test code" % cid)
        if c.get("observable") not in ("response", "database", "outbound"):
            errs.append("%s: observable must be response, database or outbound" % cid)
        if c.get("suspect") and not c.get("suspect_reason"):
            errs.append("%s: suspect needs suspect_reason" % cid)
        cites = c.get("cites") or []
        if not cites:
            errs.append("%s: no cite; every claim names the lines it describes" % cid)
        for ct in cites:
            path = ct.get("path", "")
            if path not in reach:
                errs.append("%s: cites %s, which this route does not reach" % (cid, path))
                continue
            try:
                with open(ctx.p(path)) as fh:
                    n = sum(1 for _ in fh)
            except OSError:
                errs.append("%s: cited file missing: %s" % (cid, path))
                continue
            ls, le = ct.get("line_start"), ct.get("line_end")
            if not (isinstance(ls, int) and isinstance(le, int) and 1 <= ls <= le <= n):
                errs.append("%s: cite %s:%s-%s is outside the file (%d lines)" % (cid, path, ls, le, n))
    return errs


def parse_triage(text):
    """### C1 sections with `- mark:` and `- expected:` lines. HTML comments are ignored."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"^###\s+([A-Z][0-9]+)\b", line)
        if m:
            cur = m.group(1)
            out[cur] = {}
            continue
        m = re.match(r"^\s*-\s*(mark|expected|approve|mutant|reason)\s*:\s*(.*)$", line)
        if m and cur:
            out[cur][m.group(1)] = m.group(2).strip().strip("`*_ ")
    return out


def render_triage(r, doc, prior):
    lines = ["# Triage: %s %s (`%s`)" % (r["method"], r["path"], r["id"]), "",
             "Mark every claim. `intended` gets a test that must pass. `known-bug` gets a todo test that",
             "asserts what you write under `expected`, and must fail today. `unknown` gets no test.",
             "A claim left at `unknown` produces nothing, so that is the safe default.", ""]
    for c in doc["claims"]:
        was = prior.get(c["id"], {})
        keep = was.get("_key") == claim_key(c)
        lines += ["### %s" % c["id"], "", c["statement"], ""]
        lines += ["- cites: " + ", ".join("%s:%d-%d" % (x["path"], x["line_start"], x["line_end"]) for x in c["cites"])]
        lines += ["- observable: %s" % c["observable"]]
        if c.get("suspect"):
            lines += ["- the claim writer suspects a bug: %s" % c["suspect_reason"]]
        lines += ["- mark: %s" % (was.get("mark", "unknown") if keep else "unknown"),
                  "- expected: %s" % (was.get("expected", "") if keep else ""), ""]
    return "\n".join(lines)


def claim_key(c):
    return sha(canon([c["statement"], c["cites"], c["observable"]]))


def cmd_claims(a, ctx):
    led = Ledger(ctx)
    try:
        r = led.route(a.route)
        if r["status"] not in ("PENDING", "CLAIMS_READY", "APPROVED", "TESTED"):
            raise Usage("route is %s; only a person reopens a BLOCKED route (`reset`)" % r["status"])
        path = ctx.claims_path(r["id"])
        doc = read_json(path, "claims")
        errs = check_claims(ctx, r, doc)
        if errs:
            out({"ok": False, "route": r["id"], "status": r["status"], "errors": errs})
            return 1
        prior = {}
        if os.path.exists(ctx.lock_path(r["id"])):
            for c in read_json(ctx.lock_path(r["id"]), "lock")["claims"]:
                prior[c["id"]] = {"mark": c["mark"], "expected": c.get("expected", ""), "_key": c["key"]}
        os.makedirs(os.path.dirname(ctx.triage_path(r["id"])), exist_ok=True)
        with open(ctx.triage_path(r["id"]), "w") as fh:
            fh.write(render_triage(r, doc, prior))
        r["counts"].update({"claims": len(doc["claims"]), "intended": 0, "known_bug": 0, "unknown": 0})
        r["evidence"] = {"claims_sha256": file_sha(path)}
        r["rounds"] = 0
        led.move(r, "CLAIMS_READY", "claims", "%d claims checked; waiting for triage" % len(doc["claims"]))
        led.save()
    finally:
        led.close()
    out({"ok": True, "route": a.route, "status": "CLAIMS_READY", "claims": len(doc["claims"]),
         "suspect": sum(1 for c in doc["claims"] if c.get("suspect")), "triage": ctx.triage_path(a.route)})


# ---------- stage 3: a person's marks, hashed and locked ----------

def answer_evidence(a):
    """The ask_human answer that says a person did this. Returns (id, error)."""
    if not a.answers:
        return (None, None) if a.no_answer_evidence else (None, "pass --answers <answers.jsonl> --answer-id <id>, "
                                                           "or --no-answer-evidence to record that there is none")
    try:
        with open(a.answers) as fh:
            rows = [json.loads(x) for x in fh if x.strip()]
    except (OSError, ValueError) as e:
        return None, "answers file unreadable: %s" % e
    for row in rows:
        if str(row.get("id")) == str(a.answer_id) and row.get("by") == "human":
            return str(a.answer_id), None
    return None, "no answer with id %r written by a person in %s" % (a.answer_id, a.answers)


def src_hashes(ctx, r):
    return {p: file_sha(ctx.p(p)) for p in sorted(scope_paths(r))}


def lock_digest(lock):
    return sha(canon([lock["route"], lock["claims"], lock["src"], lock["claims_sha256"]]))


def git(ctx, *args):
    p = subprocess.run(["git", "-C", ctx.app] + list(args), capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def cmd_lock(a, ctx):
    if not a.by:
        raise Usage("--by <name>: a lock records the person who triaged")
    aid, err = answer_evidence(a)
    if err:
        raise Usage(err)
    led = Ledger(ctx)
    try:
        r = led.route(a.route)
        if r["status"] != "CLAIMS_READY":
            raise Usage("route is %s; lock needs CLAIMS_READY" % r["status"])
        doc = read_json(ctx.claims_path(r["id"]), "claims")
        errs = check_claims(ctx, r, doc)
        try:
            with open(ctx.triage_path(r["id"])) as fh:
                marks = parse_triage(fh.read())
        except OSError as e:
            raise Usage("triage file unreadable: %s" % e)
        ids = [c["id"] for c in doc["claims"]]
        errs += ["triage file has no section for %s" % i for i in ids if i not in marks]
        errs += ["triage file has a section for %s, which is not a claim" % i for i in marks if i not in ids]
        locked = []
        for c in doc["claims"]:
            m = marks.get(c["id"], {})
            mark, exp = m.get("mark", ""), m.get("expected", "")
            if mark not in MARKS:
                errs.append("%s: mark %r is not one of %s" % (c["id"], mark, ", ".join(MARKS)))
            if mark == "known-bug" and len(exp) < 10:
                errs.append("%s: a known bug needs `expected`: what the route should do, in the reviewer's words" % c["id"])
            if mark == "known-bug" and TEST_CODE.search(exp):
                errs.append("%s: `expected` holds code; say it in plain language" % c["id"])
            locked.append({"id": c["id"], "key": claim_key(c), "statement": c["statement"], "cites": c["cites"],
                           "observable": c["observable"], "mark": mark, "expected": exp if mark == "known-bug" else ""})
        if errs:
            out({"ok": False, "route": r["id"], "status": r["status"], "errors": errs})
            return 1
        lock = {"route": r["id"], "by": a.by, "at": now(), "answer_id": aid,
                "base_commit": a.base_commit or git(ctx, "rev-parse", "HEAD"),
                "claims_sha256": file_sha(ctx.claims_path(r["id"])), "claims": locked, "src": src_hashes(ctx, r)}
        lock["sha256"] = lock_digest(lock)
        write_json(ctx.lock_path(r["id"]), lock)
        n = {m: sum(1 for c in locked if c["mark"] == m) for m in MARKS}
        r["counts"].update({"claims": len(locked), "intended": n["intended"], "known_bug": n["known-bug"],
                            "unknown": n["unknown"], "tests": 0, "todo": 0, "waived": 0})
        r["evidence"] = {"claims_sha256": lock["claims_sha256"], "lock_sha256": lock["sha256"],
                         "triaged_by": a.by, "answer_id": aid}
        r["rounds"] = 0
        if n["intended"] + n["known-bug"] == 0:
            led.move(r, "BLOCKED", "lock", "nothing-approved: every claim is unknown, so there is nothing to test")
        else:
            led.move(r, "APPROVED", "lock", "triaged by %s: %d intended, %d known bug, %d unknown"
                     % (a.by, n["intended"], n["known-bug"], n["unknown"]))
        status = r["status"]
        led.save()
    finally:
        led.close()
    out({"ok": True, "route": a.route, "status": status, "marks": n, "lock": ctx.lock_path(a.route),
         "answer_evidence": bool(aid)})


# ---------- waivers: the writer proposes, a person approves ----------

def fingerprint(path, m):
    loc = m["location"]["start"]
    return "%s:%d:%d:%s:%s" % (path, loc["line"], loc.get("column", 0), m["mutatorName"],
                               sha(m.get("replacement") or "")[:8])


def load_waivers(ctx, rid):
    p = ctx.waiver_lock(rid)
    if not os.path.exists(p):
        return {}
    w = read_json(p, "waiver lock")
    if w.get("sha256") != sha(canon(w["waivers"])):
        raise Usage("waiver lock for %s does not match its own hash" % rid)
    return {x["fingerprint"]: x for x in w["waivers"]}


def pending_waivers(ctx, rid):
    p = ctx.waiver_proposed(rid)
    if not os.path.exists(p):
        return []
    done = load_waivers(ctx, rid)
    decided = set(done)
    wl = ctx.waiver_lock(rid)
    if os.path.exists(wl):
        decided |= set(read_json(wl, "waiver lock").get("refused", []))
    rows = read_json(p, "waiver proposals").get("waivers", [])
    return [w for w in rows if isinstance(w, dict) and w.get("fingerprint") and w["fingerprint"] not in decided]


def write_waiver_triage(ctx, r, pend):
    lines = ["# Waivers: %s %s (`%s`)" % (r["method"], r["path"], r["id"]), "",
             "Each is a mutant the test writer says no test can kill through the route. `approve: yes`",
             "takes it out of the gate for this route. Leave `no` and the writer must kill it.", ""]
    for i, w in enumerate(pend, 1):
        lines += ["### W%d" % i, "", "- mutant: %s" % w["fingerprint"],
                  "- change: %s" % w.get("change", ""), "- reason: %s" % w.get("reason", ""), "- approve: no", ""]
    os.makedirs(os.path.dirname(ctx.waiver_triage(r["id"])), exist_ok=True)
    with open(ctx.waiver_triage(r["id"]), "w") as fh:
        fh.write("\n".join(lines))


def cmd_waive(a, ctx):
    if not a.by:
        raise Usage("--by <name>: a waiver records the person who approved it")
    aid, err = answer_evidence(a)
    if err:
        raise Usage(err)
    led = Ledger(ctx)
    try:
        r = led.route(a.route)
        try:
            with open(ctx.waiver_triage(r["id"])) as fh:
                marks = parse_triage(fh.read())
        except OSError as e:
            raise Usage("waiver triage file unreadable: %s" % e)
        prop = {w["fingerprint"]: w for w in pending_waivers(ctx, r["id"])}
        have = load_waivers(ctx, r["id"])
        refused = []
        wl = ctx.waiver_lock(r["id"])
        if os.path.exists(wl):
            refused = read_json(wl, "waiver lock").get("refused", [])
        errs = ["no decision for proposed waiver %s" % fp for fp in prop
                if fp not in {m.get("mutant") for m in marks.values()}]
        for wid, m in marks.items():
            fp = m.get("mutant", "")
            if fp not in prop:
                errs.append("%s: %r is not an open proposal" % (wid, fp))
            elif m.get("approve") not in ("yes", "no"):
                errs.append("%s: approve must be yes or no" % wid)
            elif m["approve"] == "yes":
                have[fp] = {"fingerprint": fp, "reason": prop[fp].get("reason", ""), "by": a.by, "at": now(), "answer_id": aid}
            else:
                refused.append(fp)
        if errs:
            out({"ok": False, "route": r["id"], "errors": errs})
            return 1
        ws = [have[k] for k in sorted(have)]
        write_json(wl, {"route": r["id"], "waivers": ws, "refused": sorted(set(refused)), "sha256": sha(canon(ws))})
        r["counts"]["waived"] = len(ws)
        r["evidence"]["waivers_sha256"] = sha(canon(ws))
        led.save()
    finally:
        led.close()
    out({"ok": True, "route": a.route, "approved": len(ws), "refused": len(set(refused))})


# ---------- runners: live, or recorded output for the offline suite ----------

class LiveRunner:
    def __init__(self, ctx, evid):
        self.ctx, self.evid = ctx, evid

    def changed(self, base):
        if not git(self.ctx, "rev-parse", "--git-dir"):
            raise Infra("the app is not in a git checkout; the diff allowlist cannot be checked")
        names = set()
        for args in (["diff", "--name-only", "--relative", base, "--", "."], ["ls-files", "--others", "--exclude-standard", "--", "."]):
            p = subprocess.run(["git", "-C", self.ctx.app] + args, capture_output=True, text=True)
            if p.returncode != 0:
                raise Infra("git failed: %s" % p.stderr.strip()[:200])
            names |= {x for x in p.stdout.splitlines() if x}
        return sorted(names)

    def run_file(self, rel, tz, run):
        env = dict(os.environ, TZ=tz, NODE_ENV="test", BACKFILL_RUN=str(run))
        env.pop("NODE_OPTIONS", None)
        try:
            p = subprocess.run(["node", "--test-reporter=tap", rel], cwd=self.ctx.app, env=env,
                               capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return 124, "not ok 1 - timed out after 120s\n"
        except OSError as e:
            raise Infra("node did not start: %s" % e)
        return p.returncode, p.stdout + ("\n" + p.stderr if p.returncode else "")

    def mutation(self, rid, files, mutate, rnd):
        work = os.path.join(self.evid, "gate", rid, "round-%d" % rnd)
        os.makedirs(work, exist_ok=True)
        report = os.path.join(work, "mutation.json")
        if os.path.exists(report):
            os.remove(report)
        conf = {
            "testRunner": "tap", "plugins": ["@stryker-mutator/tap-runner"],
            "tap": {"testFiles": files},
            "mutate": mutate, "reporters": ["json"], "jsonReporter": {"fileName": report},
            "disableBail": True, "coverageAnalysis": "perTest", "ignoreStatic": False,
            "concurrency": int((self.ctx.cfg.get("stryker") or {}).get("concurrency", 2)),
            "tempDirName": ".stryker-tmp", "cleanTempDir": "always",
            "timeoutMS": int((self.ctx.cfg.get("stryker") or {}).get("timeout_ms", 20000)),
            "ignorePatterns": [self.ctx.state, ".stryker-tmp", "reports"],
            "allowEmpty": True,
        }
        cpath = os.path.join(work, "stryker.conf.json")
        write_json(cpath, conf)
        env = dict(os.environ, NODE_ENV="test", TZ="UTC")
        try:
            p = subprocess.run(["npx", "--no-install", "stryker", "run", cpath], cwd=self.ctx.app, env=env,
                               capture_output=True, text=True, timeout=60 * int(self.ctx.limits["mutation_timeout_min"]))
        except subprocess.TimeoutExpired:
            raise Infra("StrykerJS ran past mutation_timeout_min")
        except OSError as e:
            raise Infra("StrykerJS did not start: %s" % e)
        with open(os.path.join(work, "stryker.log"), "w") as fh:
            fh.write(p.stdout + "\n" + p.stderr)
        if not os.path.exists(report):
            raise Infra("StrykerJS wrote no report (exit %d): %s" % (p.returncode, (p.stdout + p.stderr).strip()[-400:]))
        return read_json(report, "mutation report"), report


class ReplayRunner:
    """Recorded output: changed.json, tap/<run>/<file>.tap (falls back to tap/<file>.tap), mutation.json."""

    def __init__(self, d):
        self.d = d

    def changed(self, base):
        return read_json(os.path.join(self.d, "changed.json"), "replay changed.json")

    def run_file(self, rel, tz, run):
        name = os.path.basename(rel) + ".tap"
        for p in (os.path.join(self.d, "tap", str(run), name), os.path.join(self.d, "tap", name)):
            if os.path.exists(p):
                with open(p) as fh:
                    text = fh.read()
                if text.startswith("INFRA"):
                    return 70, "Bail out! infra: " + text[5:].strip()
                return (1 if re.search(r"^not ok(?!.*# TODO)", text, re.M) else 0), text
        raise Usage("replay has no TAP for %s" % rel)

    def mutation(self, rid, files, mutate, rnd):
        p = os.path.join(self.d, "mutation.json")
        if not os.path.exists(p):
            raise Infra("replay has no mutation.json")
        return read_json(p, "replay mutation report"), p


def parse_tap(text):
    """Top-level test points only: [(ok, name, directive)]."""
    pts = []
    for line in text.splitlines():
        m = re.match(r"^(not ok|ok)\s+\d+\s*-?\s*(.*?)(?:\s+#\s*(TODO|SKIP)\b.*)?$", line)
        if m:
            pts.append((m.group(1) == "ok", m.group(2).strip(), (m.group(3) or "").upper()))
    return pts


# ---------- the gate ----------

def strip_comments(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(^|[^:'\"`])//[^\n]*", r"\1", src)


def boundary(ctx, rel, text, todo):
    probs = []
    code = strip_comments(text)
    hdir = os.path.normpath(ctx.harness)
    specs = [m.group(2) for m in re.finditer(r"""(?:require|import)\s*\(\s*(['"`])([^'"`]+)\1\s*\)""", code)]
    specs += [m.group(2) for m in re.finditer(r"""\bimport\s+(?:[^'"`;]+?\s+from\s+)?(['"])([^'"]+)\1""", code)]
    nreq = len(re.findall(r"\b(?:require|import)\s*\(", code))
    if nreq != len([1 for m in re.finditer(r"""(?:require|import)\s*\(\s*(['"`])([^'"`]+)\1\s*\)""", code)]):
        probs.append("a require or import whose target is not a plain string")
    if not specs:
        probs.append("does not import the harness")
    for s in specs:
        tgt = os.path.normpath(os.path.join(os.path.dirname(rel), s))
        if not s.startswith(".") or tgt not in (hdir, os.path.join(hdir, "index"), os.path.join(hdir, "index.js")):
            probs.append("imports %r; a test may import the harness and nothing else" % s)
    for pat, what in BANNED:
        if re.search(pat, code):
            probs.append("uses %s" % what)
    if not re.search(r"\.\s*request\s*\(", code):
        probs.append("never calls the route through the harness (`h.request`)")
    if not re.search(r"\bassert\s*[.(]", code):
        probs.append("has no assertion")
    plain = len(re.findall(r"\bscenario\s*\(", code))
    todos = len(re.findall(r"\bscenario\s*\.\s*todo\s*\(", code))
    if todo and (plain or todos != 1):
        probs.append("a known-bug file holds exactly one `scenario.todo(...)` and no plain scenario")
    if not todo and (todos or plain != 1):
        probs.append("a claim's file holds exactly one `scenario(...)` and no todo")
    return probs


def mutate_scope(ctx, r):
    """What StrykerJS may mutate for this route: the handler's lines, the modules it reaches, and
    the shared files (every route's by default; only the owner's when the app's config sets
    shared_mutation to "owner", which trades coverage for time on a large shared layer). In a
    shared file only the lines this route's tests run count: the rest belong to other routes.
    Edge modules are faked in tests, so they are never in scope."""
    spec, ranges = [], {}
    owner_only = ctx.cfg.get("shared_mutation", "every") == "owner"
    for e in r["reach"]:
        if e["kind"] == "edge" or (e["kind"] == "shared" and owner_only and e["path"] not in r.get("owner_of", [])):
            continue
        if e.get("line_start"):
            spec.append("%s:%d-%d" % (e["path"], e["line_start"], e["line_end"]))
            ranges.setdefault(e["path"], []).append((e["line_start"], e["line_end"]))
        else:
            spec.append(e["path"])
            ranges[e["path"]] = None
    return spec, ranges


def claim_for(lock, path, line):
    """Which locked claims cite this line. known-bug wins on its own lines: the mutant that would
    fix the bug must not be killed by a test that pins it."""
    hit = {"known-bug": [], "intended": [], "unknown": []}
    for c in lock["claims"]:
        for ct in c["cites"]:
            if ct["path"] == path and ct["line_start"] <= line <= ct["line_end"]:
                hit[c["mark"]].append(c["id"])
                break
    for mark in ("known-bug", "intended", "unknown"):
        if hit[mark]:
            return mark, hit[mark]
    return None, []


def gate_result(r, rnd, ctx):
    return {"route": r["id"], "round": rnd, "max_rounds": ctx.limits["max_rounds"], "status_before": r["status"],
            "status_after": r["status"], "action": "escalate", "failure_class": "none", "reason": "",
            "checks": {k: "skipped" for k in ("lock", "harness", "allowlist", "structure", "boundary", "green", "stable", "mutation")},
            "gaps": [], "retriage": [],
            "mutation": {"total": 0, "killed": 0, "timeout": 0, "survived": 0, "no_coverage": 0, "waived": 0,
                         "deferred": 0, "unknown_claim": 0, "errors": 0},
            "stable": {"runs": 0, "seed": 0, "timezones": []},
            "evidence": {"report_sha256": "", "tests_sha256": "", "lock_sha256": ""}}


def item(kind, detail, claim="", file="", line=0, mutator="", replacement="", fingerprint=""):
    return {"kind": kind, "claim": claim, "file": file, "line": line, "mutator": mutator,
            "replacement": replacement, "fingerprint": fingerprint, "detail": detail}


def tests_sha(ctx, files):
    return sha("\n".join("%s:%s" % (f, file_sha(ctx.p(f))) for f in sorted(files)))


def run_gate(a, ctx, led, r, res, runner):
    """Fills `res`; returns the failure class. Raises Infra for a fault that is nobody's work."""
    rid, ck = r["id"], res["checks"]
    lock = read_json(ctx.lock_path(rid), "lock")

    # 1. the lock: claims, marks and the source they describe are what was approved
    stale = []
    if lock.get("sha256") != lock_digest(lock) or lock["sha256"] != r["evidence"].get("lock_sha256"):
        stale.append("the lock file does not match the hash the ledger recorded")
    if file_sha(ctx.claims_path(rid)) != lock["claims_sha256"]:
        stale.append("the claims file changed after it was locked")
    cur = src_hashes(ctx, r)
    stale += ["%s changed after the claims were approved" % p for p in sorted(lock["src"]) if cur.get(p) != lock["src"][p]]
    if stale:
        ck["lock"] = "fail"
        res["retriage"] = [item("stale-claims", s) for s in stale]
        return "stale-claims"
    ck["lock"] = "pass"
    res["evidence"]["lock_sha256"] = lock["sha256"]

    # 2. the harness is the thing that judges the tests; nobody edits it mid-run
    if ctx.harness_sha() != led.doc["harness_sha256"]:
        ck["harness"] = "fail"
        return "harness-changed"
    ck["harness"] = "pass"

    # 3. the diff allowlist
    allowed = ctx.writable + [ctx.state + "/**"]
    bad = [f for f in runner.changed(lock["base_commit"]) if not any(fnmatch.fnmatch(f, g) for g in allowed)]
    if bad:
        ck["allowlist"] = "fail"
        res["gaps"] = [item("allowlist", "changed outside %s; this stage may not touch it" % ", ".join(ctx.writable), file=f) for f in bad]
        return "allowlist-violation"
    ck["allowlist"] = "pass"

    # 4. one file per approved claim, and nothing else
    tdir = os.path.join(ctx.tests_root, rid)
    want = {}
    for c in lock["claims"]:
        if c["mark"] == "intended":
            want["%s/%s.test.js" % (tdir, c["id"])] = c
        elif c["mark"] == "known-bug":
            want["%s/%s.todo.test.js" % (tdir, c["id"])] = c
    have = set()
    if os.path.isdir(ctx.p(tdir)):
        have = {"%s/%s" % (tdir, f) for f in os.listdir(ctx.p(tdir)) if f.endswith(".js")}
    gaps = [item("missing-test", "no test file for this approved claim", claim=want[f]["id"], file=f) for f in sorted(set(want) - have)]
    gaps += [item("unclaimed-test", "no approved claim stands behind this file", file=f) for f in sorted(have - set(want))]
    if gaps:
        ck["structure"] = "fail"
        res["gaps"] = gaps
        return "structure"
    ck["structure"] = "pass"
    files = sorted(want)
    plain = [f for f in files if want[f]["mark"] == "intended"]
    res["evidence"]["tests_sha256"] = tests_sha(ctx, files)

    # 5. real boundary and outcomes only: the import allowlist
    for f in files:
        with open(ctx.p(f)) as fh:
            for prob in boundary(ctx, f, fh.read(), want[f]["mark"] == "known-bug"):
                gaps.append(item("boundary", prob, claim=want[f]["id"], file=f))
    if gaps:
        ck["boundary"] = "fail"
        res["gaps"] = gaps
        return "boundary-violation"
    ck["boundary"] = "pass"

    # 6 + 7. green, todo red, and the same answer on every shuffled run
    n = int(ctx.limits["stable_runs"])
    seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1, 2 ** 31)
    tzs = ctx.limits["timezones"]
    res["stable"] = {"runs": 0, "seed": seed, "timezones": [tzs[i % len(tzs)] for i in range(n)]}
    first = {}
    for run in range(1, n + 1):
        order = list(files)
        if run > 1:
            random.Random(seed + run).shuffle(order)
        tz = tzs[(run - 1) % len(tzs)]
        for f in order:
            rc, text = runner.run_file(f, tz, run)
            if rc == 70 or "Bail out! infra" in text:
                raise Infra("the test database or harness is not up: %s" % text.strip()[-200:])
            pts = parse_tap(text)
            c = want[f]
            if c["mark"] == "known-bug":
                state = "todo-red" if pts and all((not ok) and d == "TODO" for ok, _, d in pts) and rc == 0 else "todo-green"
            else:
                state = "green" if pts and rc == 0 and all(ok and not d for ok, _, d in pts) else "red"
            if run == 1:
                first[f] = state
            elif state != first[f]:
                ck["green"], ck["stable"] = "pass", "fail"
                res["gaps"].append(item("flaky", "run 1 was %s, run %d was %s (seed %d, TZ %s, order %s)"
                                        % (first[f], run, state, seed, tz, [os.path.basename(x) for x in order]),
                                        claim=c["id"], file=f))
        if run == 1:
            for f in files:
                if first[f] == "red":
                    res["retriage"].append(item("red-test", "the test for an intended claim fails against the code as it "
                                                "is: the claim contradicts the code, so a person reclassifies it",
                                                claim=want[f]["id"], file=f))
                if first[f] == "todo-green":
                    res["retriage"].append(item("todo-green", "the todo test passes today: the bug is gone or the test "
                                                "cannot fail", claim=want[f]["id"], file=f))
            if res["retriage"]:
                ck["green"] = "fail"
                return "red-test" if any(x["kind"] == "red-test" for x in res["retriage"]) else "todo-green"
            ck["green"] = "pass"
        if res["gaps"]:
            return "flaky"
        res["stable"]["runs"] = run
    ck["stable"] = "pass"

    # 8. mutation: every test file kills something, and nothing approved survives
    if not plain:
        ck["mutation"] = "skipped"
        return "none"
    spec, ranges = mutate_scope(ctx, r)
    for p in ranges:
        try:
            with open(ctx.p(p)) as fh:
                if re.search(r"Stryker\s+(disable|restore)", fh.read()):
                    ck["mutation"] = "fail"
                    res["reason"] = "%s carries a Stryker directive that hides mutants" % p
                    return "stryker-directive"
        except OSError:
            pass
    report, rpath = runner.mutation(rid, plain, spec, res["round"])
    res["evidence"]["report_sha256"] = file_sha(rpath) or ""
    tid = {}
    for fname, tf in (report.get("testFiles") or {}).items():
        for t in tf.get("tests", []):
            tid[t["id"]] = fname
    shared = [e for e in r["reach"] if e["kind"] == "shared"]

    def in_shared(path, line):
        return any(e["path"] == path and (not e.get("line_start") or e["line_start"] <= line <= e["line_end"]) for e in shared)

    def only_shared(c):  # a claim whose every cited line is shared code
        return all(in_shared(ct["path"], ct["line_start"]) for ct in c["cites"])
    waivers = load_waivers(ctx, rid)
    pend = {w["fingerprint"]: w for w in pending_waivers(ctx, rid)}
    mu, killers, unclaimed, waiting = res["mutation"], set(), [], []
    for path, fd in sorted((report.get("files") or {}).items()):
        for m in fd.get("mutants", []):
            mu["total"] += 1
            st, line, fp = m["status"], m["location"]["start"]["line"], fingerprint(path, m)
            if st == "Killed":
                mu["killed"] += 1
                killers |= {tid.get(t) for t in (m.get("killedBy") or [])}
            elif st == "Timeout":
                mu["timeout"] += 1
            elif st in ("Survived", "NoCoverage"):
                mu["survived" if st == "Survived" else "no_coverage"] += 1
                if st == "NoCoverage" and in_shared(path, line):
                    continue  # a shared line this route never runs is another route's to prove
                mark, cids = claim_for(lock, path, line)
                row = dict(file=path, line=line, mutator=m["mutatorName"], replacement=m.get("replacement") or "", fingerprint=fp)
                if fp in waivers:
                    mu["waived"] += 1
                elif mark == "known-bug":
                    mu["deferred"] += 1
                elif mark == "unknown":
                    mu["unknown_claim"] += 1
                elif fp in pend:
                    waiting.append(item("waiver-pending", "a waiver is proposed and waits for a person", claim=",".join(cids), **row))
                elif mark == "intended":
                    gaps.append(item("survivor", "claim %s covers this line and no test notices the change (%s)"
                                     % (",".join(cids), "never run" if st == "NoCoverage" else "run, not caught"),
                                     claim=",".join(cids), **row))
                else:
                    unclaimed.append(item("unclaimed-survivor", "no approved claim covers this line; propose a claim "
                                          "and let a person triage it", **row))
            elif st not in ("Ignored",):
                mu["errors"] += 1
    if mu["total"] > int(ctx.limits["max_mutants_per_route"]):
        ck["mutation"] = "fail"
        res["reason"] = "%d mutants in scope, over max_mutants_per_route" % mu["total"]
        return "scope-too-large"
    owner_only = ctx.cfg.get("shared_mutation", "every") == "owner"
    for f in plain:
        if f not in killers and not (owner_only and only_shared(want[f])):
            gaps.append(item("vacuous-test", "this file kills no mutant: nothing shows it can fail", claim=want[f]["id"], file=f))
    res["gaps"], res["retriage"] = gaps, unclaimed + waiting
    if any(g["kind"] == "vacuous-test" for g in gaps) and not any(g["kind"] == "survivor" for g in gaps):
        ck["mutation"] = "fail"
        return "vacuous-test"
    if gaps:
        ck["mutation"] = "fail"
        return "survivors"
    if waiting:
        write_waiver_triage(ctx, r, list(pend.values()))
        ck["mutation"] = "fail"
        return "waiver-pending"
    if unclaimed:
        ck["mutation"] = "fail"
        return "unclaimed-survivor"
    ck["mutation"] = "pass"
    r["counts"].update({"tests": len(plain), "todo": len(files) - len(plain), "waived": mu["waived"]})
    return "none"


REASONS = {
    "none": "every check passed",
    "stale-claims": "what was approved no longer matches the files; triage again",
    "harness-changed": "the test harness changed since the foundation was locked; a person looks at it",
    "allowlist-violation": "the test writer changed a file outside its allowlist",
    "structure": "the test files do not match the approved claims one to one",
    "boundary-violation": "a test reaches past the harness",
    "red-test": "a test for an intended claim fails: the claim contradicts the code",
    "todo-green": "a known-bug test passes today",
    "flaky": "a test gave two answers across the shuffled runs",
    "vacuous-test": "a test file kills no mutant",
    "survivors": "mutants survive on lines an approved claim covers",
    "unclaimed-survivor": "mutants survive on lines no approved claim covers",
    "waiver-pending": "waivers wait for a person",
    "stryker-directive": "",
    "scope-too-large": "",
    "infra": "",
}


def cmd_gate(a, ctx):
    led = Ledger(ctx)
    try:
        r = led.route(a.route)
        rnd = r["rounds"] + 1
        res = gate_result(r, rnd, ctx)
        paused = str(a.paused).lower()
        cap = a.budget_cap
        if paused not in ("false", "0", "no", "off"):
            res.update(action="halt-paused", failure_class="paused", reason="global pause is set or unreadable (R9)")
        elif cap is not None and a.budget_spent >= cap:
            res.update(action="stop-budget", failure_class="budget", reason="spend %.2f is at or over the cap %.2f (R5)" % (a.budget_spent, cap))
        elif r["status"] not in ("APPROVED", "TESTED"):
            raise Usage("route is %s; the gate needs APPROVED (BLOCKED is reopened by a person with `reset`)" % r["status"])
        else:
            runner = ReplayRunner(a.replay) if a.replay else LiveRunner(ctx, a.evid)
            try:
                fc = run_gate(a, ctx, led, r, res, runner)
            except Infra as e:
                fc = "infra"
                res["reason"] = str(e)
            res["failure_class"] = fc
            res["reason"] = res["reason"] or REASONS[fc]
            if fc == "none":
                res["action"] = "advance"
                r["evidence"]["gate"] = {"round": rnd, "at": now(), "report_sha256": res["evidence"]["report_sha256"],
                                         "tests_sha256": res["evidence"]["tests_sha256"], "seed": res["stable"]["seed"],
                                         "mutation": res["mutation"]}
                led.move(r, "TESTED", "gate", "round %d: every check passed" % rnd)
            elif fc == "infra":
                res["action"] = "retry-infra"
            elif fc == "stale-claims":
                res["action"] = "retriage"
                r["rounds"] = 0
                r["counts"].update({"tests": 0, "todo": 0})
                led.move(r, "CLAIMS_READY", "gate", res["reason"])
            elif fc in ("harness-changed", "stryker-directive"):
                res["action"] = "escalate"
            elif fc == "scope-too-large":
                res["action"] = "blocked"
                led.move(r, "BLOCKED", "gate", "scope-too-large: " + res["reason"])
            elif fc in TRIAGE_CLASSES:
                res["action"] = "retriage"
                if r["status"] == "TESTED":
                    led.move(r, "APPROVED", "gate", res["reason"])
            else:  # the test writer's work: a round is spent
                r["rounds"] = rnd
                if rnd >= int(ctx.limits["max_rounds"]):
                    res["action"] = "blocked"
                    led.move(r, "BLOCKED", "gate", "%s: still failing after %d rounds" % (fc, rnd))
                else:
                    res["action"] = "rewrite"
                    if r["status"] == "TESTED":
                        led.move(r, "APPROVED", "gate", res["reason"])
            res["status_after"] = r["status"]
            led.save()
        # the rollup the recipe-run pane shows: where the whole ledger stands after this round
        n = {st: sum(x["status"] == st for x in led.doc["routes"]) for st in STATUSES}
        write_json(os.path.join(a.evid, "backfill.json"), {
            "status": "pass" if n["TESTED"] == len(led.doc["routes"]) else "partial",
            "summary": ", ".join("%d %s" % (n[st], st) for st in STATUSES if n[st])
                       + ". Last: %s %s (%s)." % (r["id"], res["action"], res["failure_class"])})
        outp = a.out or os.path.join(a.evid, "gate", r["id"], "round-%d.json" % rnd)
        os.makedirs(os.path.dirname(outp), exist_ok=True)
        p = subprocess.run([sys.executable, EMIT, "--contract", C_GATE, "--out", outp, "--from-json", "-", "--no-timing"],
                           input=json.dumps(res), text=True, capture_output=True)
        if p.returncode != 0:
            raise Usage("gate result failed its own contract: %s" % (p.stderr or p.stdout).strip()[-400:])
    finally:
        led.close()
    out({"ok": True, "route": res["route"], "round": rnd, "action": res["action"], "failure_class": res["failure_class"],
         "status": res["status_after"], "reason": res["reason"], "gaps": len(res["gaps"]), "retriage": len(res["retriage"]),
         "out": outp})


# ---------- a person parks or reopens a route ----------

def cmd_block(a, ctx):
    if not a.by or not a.reason:
        raise Usage("block needs --by <name> and --reason")
    led = Ledger(ctx)
    try:
        r = led.route(a.route)
        led.move(r, "BLOCKED", "block", a.reason, by="person:" + a.by)
        led.save()
    finally:
        led.close()
    out({"ok": True, "route": a.route, "status": "BLOCKED"})


def cmd_reset(a, ctx):
    if not a.by:
        raise Usage("--by <name>: only a person reopens a BLOCKED route")
    led = Ledger(ctx)
    try:
        r = led.route(a.route)
        if r["status"] != "BLOCKED":
            raise Usage("route is %s; reset reopens BLOCKED only" % r["status"])
        to = "APPROVED" if a.to == "APPROVED" and os.path.exists(ctx.lock_path(r["id"])) and r["evidence"].get("lock_sha256") else "CLAIMS_READY"
        if to == "CLAIMS_READY" and not os.path.exists(ctx.claims_path(r["id"])):
            to = "PENDING"
        r["rounds"] = 0
        led.move(r, to, "reset", a.reason or "reopened", by="person:" + a.by)
        led.save()
    finally:
        led.close()
    out({"ok": True, "route": a.route, "status": to})


# ---------- check: every status must be backed by what is on disk ----------

def cmd_check(a, ctx):
    led = Ledger(ctx)
    probs = []
    try:
        d = led.doc
        if d.get("seal") != seal(d):
            probs.append("ledger: the seal does not match; a status, round or history entry was edited by hand")
        for r in d["routes"]:
            rid, st, ev = r["id"], r["status"], r.get("evidence") or {}
            if st not in STATUSES:
                probs.append("%s: unknown status %r" % (rid, st))
                continue
            h, prev = r["history"], "PENDING"
            for e in h:
                if e["from"] != prev:
                    probs.append("%s: history jumps from %s to an entry starting at %s" % (rid, prev, e["from"]))
                if not (e["by"] == "gate" or e["by"].startswith("person:")):
                    probs.append("%s: a status move by %r; only the gate script or a named person moves status" % (rid, e["by"]))
                prev = e["to"]
            if prev != st:
                probs.append("%s: status is %s but the history ends at %s" % (rid, st, prev))
            if st == "BLOCKED":
                if not r.get("blocked_reason"):
                    probs.append("%s: BLOCKED with no reason" % rid)
                continue
            if st == "PENDING":
                continue
            cs = file_sha(ctx.claims_path(rid))
            if cs is None or cs != ev.get("claims_sha256"):
                probs.append("%s: %s, but the claims file is missing or is not the one the gate checked" % (rid, st))
                continue
            if st == "CLAIMS_READY":
                continue
            if not os.path.exists(ctx.lock_path(rid)):
                probs.append("%s: %s with no lock file" % (rid, st))
                continue
            lock = read_json(ctx.lock_path(rid), "lock")
            if lock.get("sha256") != lock_digest(lock) or lock["sha256"] != ev.get("lock_sha256"):
                probs.append("%s: %s, but the lock does not match its hash" % (rid, st))
            if not lock.get("by"):
                probs.append("%s: the lock names no person" % rid)
            cur = src_hashes(ctx, r)
            moved = [p for p in sorted(lock["src"]) if cur.get(p) != lock["src"][p]]
            if moved:
                probs.append("%s: %s, but %s changed after approval; run the gate to send it back to triage" % (rid, st, ", ".join(moved)))
            if st != "TESTED":
                continue
            g = ev.get("gate")
            if not g:
                probs.append("%s: TESTED with no gate evidence" % rid)
                continue
            tdir = os.path.join(ctx.tests_root, rid)
            files = ["%s/%s%s.test.js" % (tdir, c["id"], ".todo" if c["mark"] == "known-bug" else "")
                     for c in lock["claims"] if c["mark"] != "unknown"]
            if tests_sha(ctx, files) != g.get("tests_sha256"):
                probs.append("%s: TESTED, but its test files are not the ones the gate passed" % rid)
            if a.evid:
                rp = os.path.join(a.evid, "gate", rid, "round-%d" % g["round"], "mutation.json")
                if g.get("report_sha256") and os.path.exists(rp) and file_sha(rp) != g["report_sha256"]:
                    probs.append("%s: the mutation report on disk is not the one the gate read" % rid)
        if ctx.harness_sha() != d.get("harness_sha256"):
            probs.append("harness: changed since the ledger was created")
    finally:
        led.close()
    out({"ok": not probs, "routes": len(d["routes"]), "problems": probs})
    return 1 if probs else 0


def cmd_suite(a, ctx):
    """Every TESTED route's files together, shuffled, stable_runs times. Shuffling one route alone
    cannot show a test that leaks into another route's; this can. It moves no status: a file that
    changes its answer is named, and the caller holds the pull request until it is fixed."""
    led = Ledger(ctx)
    try:
        routes = [r for r in led.doc["routes"] if r["status"] == "TESTED"]
    finally:
        led.close()
    files = {}
    for r in routes:
        lock = read_json(ctx.lock_path(r["id"]), "lock")
        for c in lock["claims"]:
            if c["mark"] != "unknown":
                files["%s/%s/%s%s.test.js" % (ctx.tests_root, r["id"], c["id"], ".todo" if c["mark"] == "known-bug" else "")] = c["mark"]
    runner = ReplayRunner(a.replay) if a.replay else LiveRunner(ctx, a.evid)
    n, tzs = int(ctx.limits["stable_runs"]), ctx.limits["timezones"]
    seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1, 2 ** 31)
    bad = []
    try:
        for run in range(1, n + 1):
            order = sorted(files)
            random.Random(seed + run).shuffle(order)
            tz = tzs[(run - 1) % len(tzs)]
            for f in order:
                rc, text = runner.run_file(f, tz, run)
                if rc == 70 or "Bail out! infra" in text:
                    raise Infra(text.strip()[-200:])
                pts = parse_tap(text)
                if files[f] == "known-bug":
                    good = bool(pts) and rc == 0 and all((not k) and d == "TODO" for k, _, d in pts)
                else:
                    good = bool(pts) and rc == 0 and all(k and not d for k, _, d in pts)
                if not good:
                    bad.append({"file": f, "run": run, "tz": tz, "seed": seed, "after": [os.path.basename(x) for x in order[:order.index(f)]][-5:]})
    except Infra as e:
        out({"ok": False, "infra": True, "error": "the test database or harness is not up: %s" % e})
        return 2
    out({"ok": not bad, "routes": len(routes), "files": len(files), "runs": n, "seed": seed, "failures": bad})
    return 1 if bad else 0


def cmd_report(a, ctx):
    led = Ledger(ctx)
    try:
        d = led.doc
    finally:
        led.close()
    n = {s: sum(r["status"] == s for r in d["routes"]) for s in STATUSES}
    L = ["## Backfill ledger", "", "Routes: " + " · ".join("%d %s" % (n[s], s) for s in STATUSES if n[s]) + ".", "",
         "| Route | Risk | Status | Claims | Tested | Todo (known bug) | Unknown | Waived | Rounds |", "|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(d["routes"], key=lambda x: -x["risk"]["score"]):
        c = r["counts"]
        L.append("| `%s %s` | %s | %s | %d | %d | %d | %d | %d | %d |" % (
            r["method"], r["path"], r["risk"]["score"], r["status"], c["claims"], c["tests"], c["todo"], c["unknown"], c["waived"], r["rounds"]))
    blocked = [r for r in d["routes"] if r["status"] == "BLOCKED"]
    if blocked:
        L += ["", "### Blocked", ""] + ["- `%s %s`: %s" % (r["method"], r["path"], r["blocked_reason"]) for r in blocked]
    bugs = []
    for r in d["routes"]:
        if os.path.exists(ctx.lock_path(r["id"])):
            for c in read_json(ctx.lock_path(r["id"]), "lock")["claims"]:
                if c["mark"] == "known-bug":
                    bugs.append("- `%s %s` %s: today %s Expected: %s" % (r["method"], r["path"], c["id"], c["statement"].rstrip(".") + ".", c["expected"]))
    if bugs:
        L += ["", "### Known bugs (todo tests, not fixed here)", ""] + bugs
    L += ["", "TESTED means every approved claim has a test that killed a mutant and held for %d shuffled runs. "
          "It says nothing about the claims marked unknown." % d["limits"]["stable_runs"]]
    text = "\n".join(L) + "\n"
    if a.out:
        with open(a.out, "w") as fh:
            fh.write(text)
    sys.stdout.write(text)


def out(obj):
    print(json.dumps(obj))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, route=True):
        s = sub.add_parser(name)
        s.add_argument("--app", required=True, help="the app root, where backfill.config.json lives")
        s.add_argument("--limits", help="loop-limits.json (default: the kit's)")
        if route:
            s.add_argument("--route", required=True)
        return s

    s = add("init", route=False)
    s.add_argument("--seam", required=True)
    add("claims")
    for name in ("lock", "waive"):
        s = add(name)
        s.add_argument("--by")
        s.add_argument("--answers")
        s.add_argument("--answer-id")
        s.add_argument("--no-answer-evidence", action="store_true")
        s.add_argument("--base-commit")
    s = add("gate")
    s.add_argument("--evid", required=True, help="where round results and StrykerJS reports go")
    s.add_argument("--out")
    s.add_argument("--replay")
    s.add_argument("--seed", type=int)
    s.add_argument("--paused", default="false")
    s.add_argument("--budget-spent", type=float, default=0)
    s.add_argument("--budget-cap", type=float)
    s = add("block")
    s.add_argument("--by")
    s.add_argument("--reason")
    s = add("reset")
    s.add_argument("--by")
    s.add_argument("--reason")
    s.add_argument("--to", choices=["APPROVED", "CLAIMS_READY"], default="APPROVED")
    s = add("check", route=False)
    s.add_argument("--evid")
    s = add("suite", route=False)
    s.add_argument("--evid", default="")
    s.add_argument("--replay")
    s.add_argument("--seed", type=int)
    s = add("report", route=False)
    s.add_argument("--out")
    a = ap.parse_args()
    try:
        ctx = Ctx(a)
        rc = {"init": cmd_init, "claims": cmd_claims, "lock": cmd_lock, "waive": cmd_waive, "gate": cmd_gate,
              "block": cmd_block, "reset": cmd_reset, "check": cmd_check, "suite": cmd_suite, "report": cmd_report}[a.cmd](a, ctx)
    except Usage as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
