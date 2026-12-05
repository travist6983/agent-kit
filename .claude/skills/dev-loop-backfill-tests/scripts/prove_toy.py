#!/usr/bin/env python3
"""prove_toy: run the backfill gate for real on the toy Koa + Postgres fixture and check what it does.

Live: Docker (a throwaway Postgres), npm install, node, and real StrykerJS runs. Nothing is
replayed. The claim writer, the person at triage and the test writer are played by files under
.claude/loops/tests/fixtures/backfill-toy-proof/ so the run is the same every time; the gate, the
harness, the database and the mutants are the real ones. It works on a scratch copy of the toy,
never on the fixture.

What it proves:
  1. a weak test is caught: status-only and vacuous tests come back as exact gaps, and the
     strong set then earns TESTED
  2. a planted bug becomes a todo test that is red today; a todo that pins the bug is refused
  3. a route whose mutants cannot be killed is BLOCKED after three rounds, and stays so until a
     person approves a waiver
  plus: unknown claims get no test, a hand-edited ledger fails `check`, a change to src/ is refused.

Usage: prove_toy.py [--keep] [--work DIR]      exit 0 all proved · 1 a proof failed · 3 skipped (no Docker/npm)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.realpath(os.path.join(HERE, "..", "..", "..", ".."))
TOY = os.path.join(ROOT, ".claude", "loops", "tests", "fixtures", "backfill-toy")
PROOF = os.path.join(ROOT, ".claude", "loops", "tests", "fixtures", "backfill-toy-proof")
GATE = os.path.join(HERE, "backfill_gate.py")
SEAM = os.path.join(ROOT, ".claude", "skills", "dev-backfill-seam-map", "scripts", "seam_map.py")
FOUNDATION = os.path.join(ROOT, ".claude", "skills", "dev-backfill-foundation", "scripts", "foundation_check.py")
BY = "fixture-answer-key"
results = []


def sh(cmd, cwd=None, check=True, env=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)
    if check and p.returncode != 0:
        raise SystemExit("command failed: %s\n%s\n%s" % (" ".join(cmd), p.stdout[-800:], p.stderr[-800:]))
    return p


def ok(desc, cond, detail=""):
    results.append(bool(cond))
    print("  [%s] %s%s" % ("PASS" if cond else "FAIL", desc, "" if cond else "  <- " + str(detail)[:400]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="leave the scratch copy and the database up")
    ap.add_argument("--work")
    a = ap.parse_args()
    for tool in ("docker", "node", "npm", "git"):
        if not shutil.which(tool):
            print("  backfill toy proof: SKIPPED (needs %s)" % tool)
            return 3
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        print("  backfill toy proof: SKIPPED (Docker is not running)")
        return 3
    work = a.work or tempfile.mkdtemp(prefix="backfill-toy-")
    app, evid = os.path.join(work, "app"), os.path.join(work, "evid")
    shutil.copytree(TOY, app, ignore=shutil.ignore_patterns("node_modules", ".stryker-tmp", "reports", "backfill"))
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    sh(["git", "init", "-q"], app, env=env)
    sh(["git", "add", "-A"], app, env=env)
    sh(["git", "commit", "-qm", "the app, with no tests"], app, env=env)
    print("  installing and starting the throwaway database (about a minute)...")
    sh(["npm", "install", "--no-audit", "--no-fund"], app)
    sh(["sh", "tests/harness/db-up.sh"], app)

    def gate(*args, expect=0):
        p = sh([sys.executable, GATE] + list(args[:1]) + ["--app", app] + list(args[1:]), check=False)
        try:
            d = json.loads(p.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            d = {"_raw": p.stdout + p.stderr}
        d["_rc"] = p.returncode
        return d

    def run_gate(rid):
        d = gate("gate", "--route", rid, "--evid", evid)
        d["result"] = json.load(open(d["out"])) if d.get("out") else {}
        return d

    def put_tests(rid, variant):
        dst = os.path.join(app, "tests", "routes", rid)
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(os.path.join(PROOF, "tests", variant, rid), dst)

    def ledger(rid):
        doc = json.load(open(os.path.join(app, "tests", "backfill", "ledger.json")))
        return next(r for r in doc["routes"] if r["id"] == rid)

    try:
        # the foundation: checked, then signed by the person who reviewed the schema and seeds
        seam = os.path.join(evid, "seam-map.json")
        os.makedirs(evid, exist_ok=True)
        fc = [sys.executable, FOUNDATION, "--app", app, "--boot"]
        d = json.loads(sh(fc, check=False).stdout)
        ok("foundation: schema, seeds, harness and a port-free boot all check out", d.get("ok") and any("5 routes" in n for n in d["notes"]), d)
        seed = os.path.join(app, "db", "seeds", "regions.sql")
        clean = open(seed).read()
        open(seed, "w").write(clean + "INSERT INTO public.customers (email, name) VALUES ('someone@corp-mail.io', 'A Person');\n")
        d = json.loads(sh(fc, check=False).stdout)
        ok("foundation: a customer row in a seed file is refused", not d.get("ok") and any("not on the lookup allowlist" in f for f in d["findings"]) and any("email" in f for f in d["findings"]), d)
        open(seed, "w").write(clean)
        d = json.loads(sh(fc + ["--sign", "--by", BY, "--no-answer-evidence"]).stdout)
        ok("foundation: signed", d.get("signed"), d)

        # stage 1: the seam map and the ledger
        d = json.loads(sh([sys.executable, SEAM, "--app", app, "--out", seam]).stdout)
        ok("seam map lists the five routes, riskiest first", d["order"][0] == "post-orders" and len(d["order"]) == 5, d)
        d = gate("init", "--seam", seam)
        ok("ledger starts with every route PENDING", d.get("pending") == 5, d)

        # stage 2 and 3: claims in, a person's marks locked
        marks = json.load(open(os.path.join(PROOF, "marks.json")))
        for rid in marks:
            os.makedirs(os.path.join(app, "tests", "backfill", "claims"), exist_ok=True)
            shutil.copy(os.path.join(PROOF, "claims", rid + ".json"), os.path.join(app, "tests", "backfill", "claims"))
            d = gate("claims", "--route", rid)
            if d.get("status") != "CLAIMS_READY":
                ok("claims accepted for %s" % rid, False, d)
        ok("claims move every route to CLAIMS_READY", all(ledger(r)["status"] == "CLAIMS_READY" for r in marks))
        d = gate("gate", "--route", "get-health", "--evid", evid)
        ok("the gate refuses a route nobody triaged", d["_rc"] == 2, d)
        d = gate("lock", "--route", "get-health", "--by", BY)
        ok("a lock with no sign of a person is refused", d["_rc"] == 2, d)
        for rid, ms in marks.items():
            tp = os.path.join(app, "tests", "backfill", "triage", rid + ".md")
            text = open(tp).read()
            ok("triage for %s defaults every claim to unknown" % rid, len(re.findall(r"- mark: unknown", text)) == len(ms)) if rid == "post-orders" else None
            for cid, m in ms.items():
                text = re.sub(r"(### %s\n.*?- mark: )unknown(\n- expected: )" % cid,
                              lambda x, m=m: x.group(1) + m["mark"] + x.group(2) + m["expected"], text, flags=re.S)
            open(tp, "w").write(text)
            d = gate("lock", "--route", rid, "--by", BY, "--no-answer-evidence")
            if d.get("status") != "APPROVED":
                ok("lock %s" % rid, False, d)
        ok("locked marks move every route to APPROVED", all(ledger(r)["status"] == "APPROVED" for r in marks))

        # proof 1: a weak test is caught
        put_tests("post-orders", "weak")
        d = run_gate("post-orders")
        gaps = d["result"].get("gaps", [])
        ok("weak tests: the gate sends the route back (rewrite), it does not pass", d.get("action") == "rewrite" and ledger("post-orders")["status"] == "APPROVED", d)
        ok("weak tests: the vacuous file is named", any(g["kind"] == "vacuous-test" and g["file"].endswith("C6.test.js") for g in gaps), gaps[:3])
        surv = [g for g in gaps if g["kind"] == "survivor"]
        ok("weak tests: survivors come back as file:line + mutation + claim", bool(surv) and all(g["file"] and g["line"] and g["mutator"] and g["claim"] for g in surv), surv[:2])
        ok("weak tests: a pricing survivor is pinned to its claim", any(g["file"] == "src/lib/pricing.js" and "C7" in g["claim"] for g in surv), [(g["file"], g["line"], g["claim"]) for g in surv][:8])
        print("        e.g. %s:%d %s -> %r (claim %s)" % (surv[0]["file"], surv[0]["line"], surv[0]["mutator"], surv[0]["replacement"][:40], surv[0]["claim"]) if surv else "")
        put_tests("post-orders", "strong")
        d = run_gate("post-orders")
        ok("strong tests: the same route is TESTED on round 2", d.get("action") == "advance" and ledger("post-orders")["status"] == "TESTED", {k: d.get(k) for k in ("action", "failure_class", "reason")} | {"gaps": d["result"].get("gaps", [])[:4], "retriage": d["result"].get("retriage", [])[:4]})
        mu = d["result"].get("mutation", {})
        print("        mutation: %s" % mu)

        # proof 2: a planted bug becomes a todo test
        c = ledger("post-orders")["counts"]
        ok("planted bugs A and D: two todo tests beside the passing ones", c["todo"] == 2 and c["known_bug"] == 2, c)
        ok("planted bug A: its mutants are deferred, not pinned by a test", mu.get("deferred", 0) >= 1, mu)
        tap = sh(["node", "--test-reporter=tap", "tests/routes/post-orders/C8.todo.test.js"], app, check=False)
        ok("planted bug A: the todo test is red today and fails nothing", "not ok 1" in tap.stdout and "# TODO" in tap.stdout and tap.returncode == 0, tap.stdout[:200])
        put_tests("post-orders-id-cancel", "strong")
        todo = os.path.join(app, "tests", "routes", "post-orders-id-cancel", "C2.todo.test.js")
        right = open(todo).read()
        open(todo, "w").write(right.replace("amount_cents: 1080", "amount_cents: 1000"))
        d = run_gate("post-orders-id-cancel")
        ok("planted bug B: a todo test that pins the bug (passes today) is refused", d.get("failure_class") == "todo-green" and d.get("action") == "retriage", d)
        ok("planted bug B: that refusal spends no round", ledger("post-orders-id-cancel")["rounds"] == 0)
        open(todo, "w").write(right)
        d = run_gate("post-orders-id-cancel")
        ok("planted bug B: the todo asserting the right refund earns TESTED", d.get("action") == "advance", {k: d.get(k) for k in ("action", "failure_class")} | {"gaps": d["result"].get("gaps", [])[:4], "retriage": d["result"].get("retriage", [])[:4]})

        # proof 3: BLOCKED after three rounds
        rid = "get-accounts-id-balance"
        put_tests(rid, "strong")
        acts = []
        for _ in range(3):
            d = run_gate(rid)
            acts.append(d.get("action"))
        ok("unkillable mutants: rewrite, rewrite, then blocked", acts == ["rewrite", "rewrite", "blocked"], acts)
        r = ledger(rid)
        ok("unkillable mutants: the ledger says BLOCKED with the reason", r["status"] == "BLOCKED" and "survivors" in (r["blocked_reason"] or ""), r["blocked_reason"])
        last = d["result"]["gaps"]
        ok("unkillable mutants: every gap is on the dead clamp", bool(last) and all(g["file"] == "src/routes/accounts.js" and 10 <= g["line"] <= 12 for g in last), [(g["file"], g["line"]) for g in last])
        d = gate("gate", "--route", rid, "--evid", evid)
        ok("a BLOCKED route cannot be gated again", d["_rc"] == 2, d)
        d = gate("reset", "--route", rid)
        ok("only a named person reopens it", d["_rc"] == 2, d)
        os.makedirs(os.path.join(app, "tests", "backfill", "waivers"), exist_ok=True)
        json.dump({"waivers": [{"fingerprint": g["fingerprint"], "change": "%s -> %s" % (g["mutator"], g["replacement"]),
                                "reason": "balance_cents and credit_cents both carry a >= 0 check, so the sum is never negative"} for g in last]},
                  open(os.path.join(app, "tests", "backfill", "waivers", rid + ".proposed.json"), "w"))
        gate("reset", "--route", rid, "--by", BY)
        d = run_gate(rid)
        ok("proposed waivers wait for a person (retriage, no round)", d.get("failure_class") == "waiver-pending" and ledger(rid)["rounds"] == 0, d)
        wp = os.path.join(app, "tests", "backfill", "triage", rid + ".waivers.md")
        text = open(wp).read()
        open(wp, "w").write(text.replace("- approve: no", "- approve: yes"))
        d = gate("waive", "--route", rid, "--by", BY, "--no-answer-evidence")
        ok("a person approves the waivers", d.get("approved") == len(last), d)
        d = run_gate(rid)
        ok("with the waivers approved the route is TESTED", d.get("action") == "advance" and ledger(rid)["counts"]["waived"] == len(last), d)

        # the rest, and the rules around the gate
        for rid in ("get-customers-id-orders", "get-health"):
            put_tests(rid, "strong")
            d = run_gate(rid)
            ok("%s is TESTED" % rid, d.get("action") == "advance", {k: d.get(k) for k in ("action", "failure_class")} | {"gaps": d["result"].get("gaps", [])[:4], "retriage": d["result"].get("retriage", [])[:4]})
        c = ledger("get-customers-id-orders")["counts"]
        ok("unknown claims get no test and are counted beside the status", c["unknown"] == 2 and c["tests"] == 2, c)
        d = gate("check", "--evid", evid)
        ok("check: every status is backed by evidence", d["_rc"] == 0, d)
        lp = os.path.join(app, "tests", "backfill", "ledger.json")
        good = open(lp).read()
        open(lp, "w").write(good.replace('"status": "APPROVED"', '"status": "TESTED"').replace('"status": "BLOCKED"', '"status": "TESTED"')
                            if '"status": "APPROVED"' in good or '"status": "BLOCKED"' in good else good.replace('"rounds": 0', '"rounds": 7', 1))
        d = gate("check")
        ok("check: a ledger edited by hand fails", d["_rc"] == 1, d)
        open(lp, "w").write(good)
        extra = os.path.join(app, "tests", "routes", "get-health", "extra.test.js")
        shutil.copy(os.path.join(app, "tests", "routes", "get-health", "C1.test.js"), extra)
        d = run_gate("get-health")
        ok("a test with no approved claim behind it is refused", d.get("failure_class") == "structure", d)
        os.remove(extra)
        src = os.path.join(app, "src", "lib", "pricing.js")
        orig = open(src).read()
        open(src, "w").write(orig.replace("subtotalCents > DISCOUNT_FLOOR_CENTS", "subtotalCents >= DISCOUNT_FLOOR_CENTS"))
        d = run_gate("post-orders")
        ok("fixing the bug in src/ sends the route back to triage, it is not waved through", d.get("failure_class") == "stale-claims" and ledger("post-orders")["status"] == "CLAIMS_READY", d)
        open(src, "w").write(orig)
        open(os.path.join(app, "src", "lib", "extra.js"), "w").write("module.exports = 1;\n")
        d = run_gate("get-health")
        ok("a new file under src/ breaks the diff allowlist", d.get("failure_class") == "allowlist-violation", d)
        os.remove(os.path.join(app, "src", "lib", "extra.js"))
        print(sh([sys.executable, GATE, "report", "--app", app]).stdout)
    finally:
        if not a.keep:
            sh(["docker", "compose", "down", "-v"], app, check=False)
            shutil.rmtree(work, ignore_errors=True)
        else:
            print("  kept: %s" % work)
    n = len(results)
    print("  backfill toy proof: %d passed, %d failed" % (sum(results), n - sum(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
