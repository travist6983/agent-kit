#!/usr/bin/env bash
# Regression: dev-loop-backfill-tests' gate script is the only thing that moves a route's status,
# and every move is earned. Runs backfill_gate.py against a scratch copy of the toy fixture with
# RECORDED node, git and StrykerJS output (--replay), so it needs no Docker, npm or network:
#   - the foundation lock is required before the ledger exists, and a changed seed voids it
#   - claims with code in them, or citing lines the route does not reach, are refused
#   - a lock needs a named person and a sign of one; a known bug needs the expected behaviour
#   - the gate classifies before it routes: survivors, vacuous test, flaky, boundary, structure
#     and allowlist spend a round; red test, green todo, unclaimed survivor, pending waiver and
#     stale claims go back to a person and spend none; infra spends none and moves nothing
#   - three failed rounds end in BLOCKED, which only a named person reopens
#   - a known bug's mutants are deferred, an unknown claim's are left alone, a shared line the
#     route never runs is another route's
#   - `check` fails a ledger whose status was edited by hand, even with the seal forged
# Also: foundation_check.py's scans, the kit harness staying in sync with the toy's copy, and the
# seam map on a dependency-free fake app (skipped without node).
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
TMP="$(mktemp -d 2>/dev/null)" || { echo "  backfill_gate: SKIPPED (mktemp failed)"; exit 0; }
trap 'rm -rf "$TMP"' EXIT
ROOT="$ROOT" TMP="$TMP" python3 - <<'PY'
import copy, hashlib, json, os, shutil, subprocess, sys
ROOT, TMP = os.environ["ROOT"], os.environ["TMP"]
GATE = os.path.join(ROOT, ".claude/skills/dev-loop-backfill-tests/scripts/backfill_gate.py")
FOUND = os.path.join(ROOT, ".claude/skills/dev-backfill-foundation/scripts/foundation_check.py")
SEAMPY = os.path.join(ROOT, ".claude/skills/dev-backfill-seam-map/scripts/seam_map.py")
ASSETS = os.path.join(ROOT, ".claude/skills/dev-backfill-foundation/assets/harness")
TOY = os.path.join(ROOT, ".claude/loops/tests/fixtures/backfill-toy")
PROOF = os.path.join(ROOT, ".claude/loops/tests/fixtures/backfill-toy-proof")
V = os.path.join(ROOT, "contracts/validate.py")
passed = failed = 0

def ck(desc, got, want=True):
    global passed, failed
    if got == want:
        passed += 1
    else:
        failed += 1
        print("  [FAIL] %s: got %r want %r" % (desc, got, want))

def run(script, *args):
    p = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True)
    try:
        d = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        d = {"_raw": (p.stdout + p.stderr)[-600:]}
    d["_rc"] = p.returncode
    return d

def valid(contract, path):
    return subprocess.run([sys.executable, V, os.path.join(ROOT, "contracts", contract), path], capture_output=True).returncode == 0

# ---- a seam map written by hand, so this suite needs no node ----
O, A, H, AC, PR = "src/routes/orders.js", "src/app.js", "src/lib/http.js", "src/routes/accounts.js", "src/lib/pricing.js"
MW = {"path": A, "kind": "shared", "line_start": 15, "line_end": 22, "lines": 8}
def route(rid, method, path, hp, a, b, extra):
    return {"id": rid, "method": method, "path": path, "handler": {"path": hp, "line_start": a, "line_end": b},
            "reach": [{"path": hp, "kind": "handler", "line_start": a, "line_end": b, "lines": b - a + 1}] + extra + [MW],
            "owner_of": [], "churn": 0, "risk": {"score": 1.0, "factors": {"method": 0.0, "edges": 0.0, "churn": 0.0, "reach": 1.0}}}
SH = {"path": H, "kind": "shared", "lines": 16}
SEAM = {"project": "backfill-toy", "commit": "", "app_entry": "src/app.js", "shared": [], "notes": [], "routes": [
    route("post-orders", "POST", "/orders", O, 6, 49, [SH, {"path": PR, "kind": "module", "lines": 26}, {"path": "src/edges/payment.js", "kind": "edge", "lines": 16}]),
    route("post-orders-id-cancel", "POST", "/orders/:id/cancel", O, 51, 63, [SH]),
    route("get-accounts-id-balance", "GET", "/accounts/:id/balance", AC, 5, 14, [SH]),
    route("get-customers-id-orders", "GET", "/customers/:id/orders", O, 65, 72, [SH]),
    route("get-health", "GET", "/health", A, 26, 28, []),
]}
MARKS = json.load(open(os.path.join(PROOF, "marks.json")))
n_app = [0]

def new_app(lock=True, routes=("get-accounts-id-balance",), marks=None, sign=True, limits=None):
    """A scratch copy of the toy with a signed foundation, a ledger, and the named routes locked."""
    n_app[0] += 1
    app = os.path.join(TMP, "app%d" % n_app[0])
    shutil.copytree(TOY, app, ignore=shutil.ignore_patterns("node_modules", ".stryker-tmp", "reports", "backfill", ".git"))
    seam = os.path.join(app, "seam-map.json")
    json.dump(SEAM, open(seam, "w"))
    if sign:
        run(FOUND, "--app", app, "--sign", "--by", "tester", "--no-answer-evidence")
        run(GATE, "init", "--app", app, "--seam", seam)
    for rid in routes if lock else ():
        claims(app, rid)
        triage(app, rid, (marks or MARKS)[rid])
        d = run(GATE, "lock", "--app", app, "--route", rid, "--by", "tester", "--no-answer-evidence", "--base-commit", "base")
        assert d.get("ok"), d
        tests(app, rid)
    return app

def claims(app, rid, mutate=None):
    doc = json.load(open(os.path.join(PROOF, "claims", rid + ".json")))
    if mutate:
        mutate(doc)
    p = os.path.join(app, "tests/backfill/claims", rid + ".json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(doc, open(p, "w"), indent=2)
    return run(GATE, "claims", "--app", app, "--route", rid)

def triage(app, rid, marks):
    p = os.path.join(app, "tests/backfill/triage", rid + ".md")
    out, cur = [], None
    for line in open(p).read().splitlines():
        if line.startswith("### "):
            cur = line[4:].strip()
        if line.startswith("- mark:") and cur in marks:
            line = "- mark: " + marks[cur]["mark"]
        if line.startswith("- expected:") and cur in marks:
            line = "- expected: " + marks[cur]["expected"]
        out.append(line)
    open(p, "w").write("\n".join(out) + "\n")

def tests(app, rid, variant="strong"):
    dst = os.path.join(app, "tests/routes", rid)
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(os.path.join(PROOF, "tests", variant, rid), dst)

def led(app, rid):
    return next(r for r in json.load(open(os.path.join(app, "tests/backfill/ledger.json")))["routes"] if r["id"] == rid)

n_rep = [0]
def replay(app, rid, mutants=None, taps=None, changed=None, killers=None):
    """Recorded output for one gate run. By default: every test green (todo red), one mutant
    killed by every plain file, nothing changed outside the allowlist."""
    n_rep[0] += 1
    d = os.path.join(TMP, "replay%d" % n_rep[0])
    os.makedirs(os.path.join(d, "tap"))
    tdir = os.path.join(app, "tests/routes", rid)
    files = sorted(f for f in os.listdir(tdir) if f.endswith(".js"))
    for f in files:
        open(os.path.join(d, "tap", f + ".tap"), "w").write("TAP version 13\n" + ("not ok 1 - t # TODO\n" if ".todo." in f else "ok 1 - t\n") + "1..1\n")
    for spec, text in (taps or {}).items():  # "C1.test.js" or "3/C1.test.js" for run 3 only
        p = os.path.join(d, "tap", spec + ".tap")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(text)
    json.dump(changed if changed is not None else ["tests/routes/%s/%s" % (rid, f) for f in files], open(os.path.join(d, "changed.json"), "w"))
    plain = ["tests/routes/%s/%s" % (rid, f) for f in files if ".todo." not in f]
    ids = {f: str(i) for i, f in enumerate(plain)}
    hp = led(app, rid)["handler"]
    ms = [m(hp["path"], hp["line_start"] + 1, "Killed", by=killers if killers is not None else plain)] + (mutants if isinstance(mutants, list) else [])
    rep = {"files": {}, "testFiles": {f: {"tests": [{"id": i, "name": f}]} for f, i in ids.items()}}
    for k, x in enumerate(ms):
        x = dict(x)
        path = x.pop("_path")
        x["id"] = str(k)
        x["killedBy"] = [ids[f] for f in x.pop("_by")]
        rep["files"].setdefault(path, {"mutants": []})["mutants"].append(x)
    if mutants != "none":
        json.dump(rep, open(os.path.join(d, "mutation.json"), "w"))
    return d

def m(path, line, status, mutator="ConditionalExpression", repl="false", by=()):
    return {"_path": path, "_by": list(by), "mutatorName": mutator, "replacement": repl, "status": status,
            "location": {"start": {"line": line, "column": 4}, "end": {"line": line, "column": 9}}}

def gate(app, rid, rep, *extra):
    d = run(GATE, "gate", "--app", app, "--route", rid, "--evid", os.path.join(app, "evid"), "--replay", rep, "--seed", "7", *extra)
    if d.get("out"):
        d["res"] = json.load(open(d["out"]))
        d["valid"] = valid("dev-loop-backfill-tests.json", d["out"])
    return d

BAL, CAN, ORD, CUS = "get-accounts-id-balance", "post-orders-id-cancel", "post-orders", "get-customers-id-orders"

# 1. the foundation comes first
app = new_app(lock=False, sign=False)
seam = os.path.join(app, "seam-map.json")
d = run(GATE, "init", "--app", app, "--seam", seam)
ck("init without a foundation lock is refused", (d["_rc"], "foundation" in d.get("error", "")), (2, True))
d = run(FOUND, "--app", app, "--sign", "--by", "tester")
ck("a foundation sign-off needs a sign of a person", d["_rc"], 2)
d = run(FOUND, "--app", app, "--sign", "--by", "tester", "--no-answer-evidence")
ck("foundation signs a clean toy", (d.get("ok"), d.get("signed")), (True, True))
open(os.path.join(app, "db/seeds/regions.sql"), "a").write("INSERT INTO public.regions (code, name) VALUES ('west', 'West');\n")
ck("a seed changed after sign-off voids the lock", run(GATE, "init", "--app", app, "--seam", seam)["_rc"], 2)
run(FOUND, "--app", app, "--sign", "--by", "tester", "--no-answer-evidence")
d = run(GATE, "init", "--app", app, "--seam", seam)
ck("init writes five PENDING routes", (d.get("routes"), d.get("pending")), (5, 5))
ck("ledger is contract-valid", valid("dev-loop-backfill-tests.ledger.json", os.path.join(app, "tests/backfill/ledger.json")))
ck("check passes on a fresh ledger", run(GATE, "check", "--app", app)["_rc"], 0)

# 2. foundation scans
def found(change):
    a2 = new_app(lock=False, sign=False)
    change(a2)
    return run(FOUND, "--app", a2)
def has(d, text):
    return d["_rc"] == 1 and any(text in f for f in d.get("findings", []))
d = found(lambda a: open(os.path.join(a, "db/seeds/regions.sql"), "a").write("INSERT INTO public.customers (email, name) VALUES ('a@example.com', 'x');\n"))
ck("seed for a table off the allowlist is a finding", has(d, "not on the lookup allowlist"))
d = found(lambda a: open(os.path.join(a, "db/seeds/customers_sample.sql"), "w").write("INSERT INTO public.customers (email, name) VALUES ('a@example.com', 'x');\n"))
ck("a seed file nobody listed is a finding, not a file the scan never opens", has(d, "not listed in database.seeds"))
d = found(lambda a: open(os.path.join(a, "db/seeds/regions.sql"), "a").write("INSERT INTO public.regions (code, name) VALUES ('w', 'pat.lee@corp-mail.io');\n"))
ck("an email in a seed row is a finding", has(d, "an email address"))
d = found(lambda a: open(os.path.join(a, "db/seeds/regions.sql"), "a").write("INSERT INTO public.regions (code, name) VALUES ('k', '" + "9f" * 20 + "');\n"))
ck("a key-shaped value in a seed row is a finding", has(d, "long hex string"))
d = found(lambda a: open(os.path.join(a, "db/schema.sql"), "a").write("COPY public.customers (id, email) FROM stdin;\n1\tx\n\\.\n"))
ck("row data in the schema baseline is a finding", has(d, "table data"))
d = found(lambda a: open(os.path.join(a, "db/schema.sql"), "a").write("CREATE USER MAPPING FOR app SERVER remote OPTIONS (user 'u', password 'p');\n"))
ck("a foreign-server credential in the schema is a finding", has(d, "user mapping"))
d = found(lambda a: open(os.path.join(a, "docker-compose.yml"), "w").write(open(os.path.join(TOY, "docker-compose.yml")).read().replace("127.0.0.1:55432:5432", "55432:5432")))
ck("a test database open beyond loopback is a finding", has(d, "not bound to loopback"))
d = found(lambda a: open(os.path.join(a, "tests/harness/guard.js"), "a").write("// softened\n"))
ck("an edited generic harness file is a finding", has(d, "differs from the kit's copy"))
for f in ("index.js", "guard.js", "txpool.js", "db-up.sh", "adapter.js", "factories.js"):
    same = open(os.path.join(ASSETS, f)).read() == open(os.path.join(TOY, "tests/harness", f)).read()
    ck("kit harness asset %s matches the toy's copy" % f, same)

# 3. claims
app = new_app(lock=False)
def code(doc): doc["claims"][0]["statement"] = "assert.equal(res.status, 200) when the account exists"
d = claims(app, BAL, code)
ck("a claim holding test code is refused", (d["_rc"], led(app, BAL)["status"]), (1, "PENDING"))
def far(doc): doc["claims"][0]["cites"] = [{"path": PR, "line_start": 1, "line_end": 2}]
ck("a cite to a file the route does not reach is refused", claims(app, BAL, far)["_rc"], 1)
def long(doc): doc["claims"][0]["cites"][0]["line_end"] = 9999
ck("a cite past the end of the file is refused", claims(app, BAL, long)["_rc"], 1)
def nocite(doc): doc["claims"][0]["cites"] = []
ck("a claim with no cite is refused", claims(app, BAL, nocite)["_rc"], 1)
d = claims(app, BAL)
ck("valid claims move the route to CLAIMS_READY", (d.get("status"), led(app, BAL)["status"]), ("CLAIMS_READY", "CLAIMS_READY"))
ck("claims file is contract-valid", valid("dev-backfill-claims.json", os.path.join(app, "tests/backfill/claims", BAL + ".json")))
tri = open(os.path.join(app, "tests/backfill/triage", BAL + ".md")).read()
ck("triage defaults every claim to unknown", tri.count("- mark: unknown"), 4)

# 4. lock
G = lambda *x: run(GATE, "lock", "--app", app, "--route", BAL, *x)
ck("lock without --by is refused", G("--no-answer-evidence")["_rc"], 2)
ck("lock without a sign of a person is refused", G("--by", "tester")["_rc"], 2)
ans = os.path.join(TMP, "answers.jsonl")
open(ans, "w").write(json.dumps({"id": "q1", "answer": "done", "by": "agent"}) + "\n" + json.dumps({"id": "q2", "answer": "done", "by": "human"}) + "\n")
ck("an answer not written by a person is no evidence", G("--by", "tester", "--answers", ans, "--answer-id", "q1")["_rc"], 2)
d = G("--by", "tester", "--answers", ans, "--answer-id", "q2")
ck("all-unknown triage ends BLOCKED nothing-approved", (d.get("status"), "nothing-approved" in (led(app, BAL)["blocked_reason"] or "")), ("BLOCKED", True))
ck("the answer id is kept as evidence", led(app, BAL)["evidence"].get("answer_id"), "q2")
ck("a BLOCKED route is not reopened by claims", claims(app, BAL)["_rc"], 2)
run(GATE, "reset", "--app", app, "--route", BAL, "--by", "tester", "--to", "CLAIMS_READY")
ck("reset --to CLAIMS_READY reopens it for triage", led(app, BAL)["status"], "CLAIMS_READY")
triage(app, BAL, {"C1": {"mark": "maybe", "expected": ""}})
ck("a mark outside the three is refused", G("--by", "tester", "--no-answer-evidence")["_rc"], 1)
triage(app, BAL, {"C1": {"mark": "known-bug", "expected": ""}})
ck("a known bug without the expected behaviour is refused", G("--by", "tester", "--no-answer-evidence")["_rc"], 1)
triage(app, BAL, MARKS[BAL])
d = G("--by", "tester", "--no-answer-evidence")
ck("a proper triage locks to APPROVED", (d.get("status"), d.get("marks")), ("APPROVED", {"intended": 3, "known-bug": 0, "unknown": 1}))

# 5. the gate: pass
app = new_app()
d = gate(app, BAL, replay(app, BAL))
ck("all checks pass -> advance, TESTED", (d.get("action"), d.get("status"), d.get("valid")), ("advance", "TESTED", True))
ck("every check ran", set(d["res"]["checks"].values()), {"pass"})
ck("five shuffled runs across time zones", (d["res"]["stable"]["runs"], len(set(d["res"]["stable"]["timezones"]))), (5, 5))
ck("counts sit beside the status", led(app, BAL)["counts"], {"claims": 4, "intended": 3, "known_bug": 0, "unknown": 1, "tests": 3, "todo": 0, "waived": 0})
ck("check passes with a TESTED route", run(GATE, "check", "--app", app)["_rc"], 0)

# 6. tampering is caught by check
lp = os.path.join(app, "tests/backfill/ledger.json")
good = open(lp).read()
doc = json.loads(good)
r = next(x for x in doc["routes"] if x["id"] == CAN)
r["status"] = "TESTED"
open(lp, "w").write(json.dumps(doc))
ck("a hand-edited status breaks the seal", run(GATE, "check", "--app", app)["_rc"], 1)
doc["seal"] = hashlib.sha256(json.dumps([[x["id"], x["status"], x["rounds"], x["blocked_reason"], x["history"]] for x in doc["routes"]], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
open(lp, "w").write(json.dumps(doc))
d = run(GATE, "check", "--app", app)
ck("a forged seal still fails: the status has no history and no evidence", (d["_rc"], any(CAN in p for p in d["problems"])), (1, True))
r["history"] = [{"at": "x", "from": "PENDING", "to": "TESTED", "by": "claude", "command": "gate", "reason": "x"}]
doc["seal"] = hashlib.sha256(json.dumps([[x["id"], x["status"], x["rounds"], x["blocked_reason"], x["history"]] for x in doc["routes"]], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
open(lp, "w").write(json.dumps(doc))
d = run(GATE, "check", "--app", app)
ck("a status move by anyone but the gate or a named person fails", any("only the gate script" in p for p in d["problems"]))
open(lp, "w").write(good)
tf = os.path.join(app, "tests/routes", BAL, "C2.test.js")
open(tf, "a").write("// weakened after the gate\n")
d = run(GATE, "check", "--app", app)
ck("a test edited after TESTED fails check", (d["_rc"], any("not the ones the gate passed" in p for p in d["problems"])), (1, True))

# 7. the test writer's failures spend a round; three end in BLOCKED
app = new_app()
surv = [m(AC, 10, "Survived", repl="true"), m(AC, 11, "NoCoverage", "BlockStatement", "{}")]
d = gate(app, BAL, replay(app, BAL, surv))
g = d["res"]["gaps"]
ck("survivors -> rewrite, round 1, still APPROVED", (d.get("action"), d.get("failure_class"), led(app, BAL)["rounds"], d.get("status")), ("rewrite", "survivors", 1, "APPROVED"))
ck("a gap is file:line, mutator, replacement and claim", [(x["file"], x["line"], x["mutator"], x["replacement"], x["claim"]) for x in g], [(AC, 10, "ConditionalExpression", "true", "C1"), (AC, 11, "BlockStatement", "{}", "C1")])
ck("gate result with gaps is contract-valid", d.get("valid"))
d = gate(app, BAL, replay(app, BAL, surv))
ck("round 2 -> rewrite", (d.get("action"), led(app, BAL)["rounds"]), ("rewrite", 2))
d = gate(app, BAL, replay(app, BAL, surv))
ck("round 3 -> blocked, BLOCKED", (d.get("action"), d.get("status"), "survivors" in (led(app, BAL)["blocked_reason"] or "")), ("blocked", "BLOCKED", True))
ck("a BLOCKED route cannot be gated", gate(app, BAL, replay(app, BAL))["_rc"], 2)
ck("reset without a name is refused", run(GATE, "reset", "--app", app, "--route", BAL)["_rc"], 2)
d = run(GATE, "reset", "--app", app, "--route", BAL, "--by", "tester")
ck("a named person reopens it with the rounds cleared", (d.get("status"), led(app, BAL)["rounds"], led(app, BAL)["history"][-1]["by"]), ("APPROVED", 0, "person:tester"))
ck("check accepts a person's move", run(GATE, "check", "--app", app)["_rc"], 0)

# 8. waivers: proposed by the writer, approved by a person
fps = [x["fingerprint"] for x in g]
wp = os.path.join(app, "tests/backfill/waivers", BAL + ".proposed.json")
os.makedirs(os.path.dirname(wp))
json.dump({"waivers": [{"fingerprint": f, "change": "x", "reason": "dead code"} for f in fps]}, open(wp, "w"))
d = gate(app, BAL, replay(app, BAL, surv))
ck("a proposed waiver waits for a person and spends no round", (d.get("action"), d.get("failure_class"), led(app, BAL)["rounds"]), ("retriage", "waiver-pending", 0))
wt = os.path.join(app, "tests/backfill/triage", BAL + ".waivers.md")
text = open(wt).read()
ck("the waiver file starts at approve: no", text.count("- approve: no"), 2)
open(wt, "w").write(text.split("### W2")[0])
ck("a proposal left without a decision is refused", run(GATE, "waive", "--app", app, "--route", BAL, "--by", "tester", "--no-answer-evidence")["_rc"], 1)
open(wt, "w").write(text.replace("- approve: no", "- approve: yes", 1))
d = run(GATE, "waive", "--app", app, "--route", BAL, "--by", "tester", "--no-answer-evidence")
ck("one approved, one refused", (d.get("approved"), d.get("refused")), (1, 1))
d = gate(app, BAL, replay(app, BAL, surv))
ck("the refused mutant is a gap again, the approved one is not", (d.get("action"), [x["line"] for x in d["res"]["gaps"]], d["res"]["mutation"]["waived"]), ("rewrite", [11], 1))

# 9. each writer-side class
app = new_app()
d = gate(app, BAL, replay(app, BAL, killers=["tests/routes/%s/C1.test.js" % BAL, "tests/routes/%s/C2.test.js" % BAL]))
ck("a file that kills nothing is vacuous", (d.get("failure_class"), [(x["kind"], os.path.basename(x["file"])) for x in d["res"]["gaps"]]), ("vacuous-test", [("vacuous-test", "C3.test.js")]))
app = new_app()
d = gate(app, BAL, replay(app, BAL, taps={"3/C2.test.js": "not ok 1 - t\n"}))
ck("green then red across runs is flaky, with the seed", (d.get("failure_class"), d.get("action"), "seed 7" in d["res"]["gaps"][0]["detail"]), ("flaky", "rewrite", True))
app = new_app()
d = gate(app, BAL, replay(app, BAL, changed=["tests/routes/%s/C1.test.js" % BAL, "src/routes/accounts.js", "package.json", "tests/harness/guard.js"]))
ck("src, package.json and the harness are outside the allowlist", (d.get("failure_class"), sorted(x["file"] for x in d["res"]["gaps"])), ("allowlist-violation", ["package.json", "src/routes/accounts.js", "tests/harness/guard.js"]))
app = new_app()
shutil.copy(os.path.join(app, "tests/routes", BAL, "C1.test.js"), os.path.join(app, "tests/routes", BAL, "C9.test.js"))
os.remove(os.path.join(app, "tests/routes", BAL, "C2.test.js"))
d = gate(app, BAL, replay(app, BAL))
ck("a missing and an unclaimed test file", (d.get("failure_class"), sorted(x["kind"] for x in d["res"]["gaps"])), ("structure", ["missing-test", "unclaimed-test"]))
def bound(body, name="C2.test.js"):
    a2 = new_app()
    open(os.path.join(a2, "tests/routes", BAL, name), "w").write(body)
    d = gate(a2, BAL, replay(a2, BAL))
    return d.get("failure_class"), " | ".join(x["detail"] for x in d["res"]["gaps"])
HEAD = "const { scenario, assert } = require('../../harness');\n"
BODY = "scenario('x', async (h) => { const r = await h.request('GET', '/x'); assert.equal(r.status, 404); });\n"
fc, why = bound("const p = require('../../../src/lib/pricing');\n" + HEAD + BODY)
ck("importing from src/ breaks the boundary", (fc, "may import the harness and nothing else" in why), ("boundary-violation", True))
fc, why = bound(HEAD + "const { mock } = require('node:test');\n" + BODY)
ck("node:test's mock is refused", (fc, "nothing else" in why), ("boundary-violation", True))
fc, why = bound(HEAD + "scenario('x', async (h) => { const r = await h.request('GET', '/x'); h.mock.method(r, 'x'); assert.ok(r); });\n")
ck("a mock call is refused", (fc, "uses a mock" in why), ("boundary-violation", True))
fc, why = bound(HEAD + "const n = 'pricing'; const p = require('../../../src/lib/' + n);\n" + BODY)
ck("a computed require is refused", (fc, "not a plain string" in why), ("boundary-violation", True))
fc, why = bound(HEAD + "scenario('x', async (h) => { assert.equal(1, 1); });\n")
ck("a test that never calls the route is refused", (fc, "never calls the route" in why), ("boundary-violation", True))
fc, why = bound(HEAD + "scenario.todo('x', async (h) => { const r = await h.request('GET', '/x'); assert.equal(r.status, 200); });\n")
ck("a todo in an intended claim's file is refused", fc, "boundary-violation")
fc, why = bound(HEAD + BODY + BODY)
ck("two scenarios in one file is refused: one file, one claim, one proof", fc, "boundary-violation")
fc, why = bound(HEAD + "process.env.X = '1';\n" + BODY)
ck("reaching for process.env is refused", fc, "boundary-violation")
fc, why = bound(HEAD + BODY)
ck("a clean file passes the boundary", fc, "none")

# 10. what goes back to a person, with no round spent
app = new_app()
d = gate(app, BAL, replay(app, BAL, taps={"C2.test.js": "not ok 1 - t\n"}))
ck("a red test on an intended claim -> retriage, no round", (d.get("action"), d.get("failure_class"), led(app, BAL)["rounds"], d["res"]["retriage"][0]["claim"]), ("retriage", "red-test", 0, "C2"))
app = new_app(routes=(CAN,))
d = gate(app, CAN, replay(app, CAN, taps={"C2.todo.test.js": "ok 1 - t # TODO\n"}))
ck("a todo test that passes today -> retriage", (d.get("action"), d.get("failure_class"), led(app, CAN)["rounds"]), ("retriage", "todo-green", 0))
d = gate(app, CAN, replay(app, CAN, taps={"C2.todo.test.js": "ok 1 - t\n"}))
ck("a todo file whose test is not a todo at all -> todo-green", d.get("failure_class"), "todo-green")
d = gate(app, CAN, replay(app, CAN, [m(O, 59, "Survived", "ObjectLiteral", "{}"), m(A, 20, "Survived", "StringLiteral", '""'), m(H, 4, "NoCoverage"), m(A, 19, "NoCoverage")]))
ck("known-bug lines deferred, unknown-claim lines left alone, unrun shared lines ignored -> TESTED",
   (d.get("action"), d["res"]["mutation"]["deferred"], d["res"]["mutation"]["unknown_claim"], d["res"]["mutation"]["no_coverage"]), ("advance", 1, 1, 2))
ck("todo tests are counted", (led(app, CAN)["counts"]["todo"], led(app, CAN)["counts"]["tests"]), (1, 3))
d = gate(app, CAN, replay(app, CAN, [m(O, 57, "Survived")]))
ck("a survivor on a line no claim cites -> retriage as a proposed claim, no round", (d.get("action"), d.get("failure_class"), d["res"]["retriage"][0]["kind"], led(app, CAN)["rounds"], d.get("status")), ("retriage", "unclaimed-survivor", "unclaimed-survivor", 0, "APPROVED"))
d = gate(app, CAN, replay(app, CAN, [m(H, 12, "Survived")]))
ck("a shared line the route's tests do run counts against it", (d.get("failure_class"), d["res"]["gaps"][0]["claim"]), ("survivors", "C4"))

# 11. nobody's fault, and stops
app = new_app()
d = gate(app, BAL, replay(app, BAL, taps={"C1.test.js": "INFRA connection refused"}))
ck("a dead database is infra: no round, no move", (d.get("action"), d.get("failure_class"), led(app, BAL)["rounds"], d.get("status")), ("retry-infra", "infra", 0, "APPROVED"))
d = gate(app, BAL, replay(app, BAL, mutants="none"))
ck("no StrykerJS report is infra", (d.get("action"), led(app, BAL)["rounds"]), ("retry-infra", 0))
d = gate(app, BAL, replay(app, BAL), "--paused", "true")
ck("R9 pause halts before anything runs", (d.get("action"), d["res"]["checks"]["lock"], d.get("status")), ("halt-paused", "skipped", "APPROVED"))
d = gate(app, BAL, replay(app, BAL), "--paused", "unreadable")
ck("an unreadable pause fails closed", d.get("action"), "halt-paused")
d = gate(app, BAL, replay(app, BAL), "--budget-spent", "5", "--budget-cap", "5")
ck("R5 cap stops the route", d.get("action"), "stop-budget")
lim = os.path.join(TMP, "limits.json")
json.dump({"backfill_tests": {"max_mutants_per_route": 1}}, open(lim, "w"))
d = gate(app, BAL, replay(app, BAL, [m(AC, 9, "Killed", by=["tests/routes/%s/C1.test.js" % BAL])]), "--limits", lim)
ck("more mutants than the cap -> BLOCKED scope-too-large", (d.get("action"), d.get("status"), "scope-too-large" in (led(app, BAL)["blocked_reason"] or "")), ("blocked", "BLOCKED", True))
app = new_app()
open(os.path.join(app, "tests/harness/guard.js"), "a").write("// softened\n")
d = gate(app, BAL, replay(app, BAL))
ck("a harness edited after the ledger was made -> escalate", (d.get("action"), d.get("failure_class")), ("escalate", "harness-changed"))
app = new_app(lock=False)
src = os.path.join(app, AC)
body = open(src).read()
open(src, "w").write(body.replace("    if (available < 0) {", "    // Stryker disable next-line all\n    if (available < 0) {"))
claims(app, BAL, lambda doc: [ct.update(line_start=ct["line_start"] + 1, line_end=ct["line_end"] + 1) for c in doc["claims"] for ct in c["cites"] if ct["path"] == AC and ct["line_start"] >= 9])
triage(app, BAL, MARKS[BAL])
run(GATE, "lock", "--app", app, "--route", BAL, "--by", "tester", "--no-answer-evidence", "--base-commit", "base")
tests(app, BAL)
d = gate(app, BAL, replay(app, BAL))
ck("a Stryker directive in the source -> escalate", (d.get("action"), d.get("failure_class")), ("escalate", "stryker-directive"))

# 12. the source moved after approval
app = new_app()
gate(app, BAL, replay(app, BAL))
open(os.path.join(app, AC), "a").write("// changed\n")
ck("check names the stale route", any("changed after approval" in p for p in run(GATE, "check", "--app", app)["problems"]))
d = gate(app, BAL, replay(app, BAL))
ck("stale claims -> retriage, back to CLAIMS_READY", (d.get("action"), d.get("failure_class"), d.get("status")), ("retriage", "stale-claims", "CLAIMS_READY"))
d = claims(app, BAL)
tri = open(os.path.join(app, "tests/backfill/triage", BAL + ".md")).read()
ck("re-checked claims keep the marks of claims that did not change", (tri.count("- mark: intended"), tri.count("- mark: unknown")), (3, 1))

# 13. the report
app = new_app(routes=(CAN,))
gate(app, CAN, replay(app, CAN))
p = subprocess.run([sys.executable, GATE, "report", "--app", app], capture_output=True, text=True)
ck("report lists the known bug with the expected behaviour", "The refund is the order's total" in p.stdout and "| `POST /orders/:id/cancel` |" in p.stdout)
ck("report says what TESTED does not mean", "says nothing about the claims marked unknown" in p.stdout)

# 13b. the whole suite shuffled, and the write-back plan
app = new_app(routes=(BAL, CAN))
gate(app, BAL, replay(app, BAL)); gate(app, CAN, replay(app, CAN))
def suite_replay(taps=None):
    n_rep[0] += 1
    d = os.path.join(TMP, "replay%d" % n_rep[0])
    os.makedirs(os.path.join(d, "tap"))
    for rid in (BAL, CAN):
        for f in os.listdir(os.path.join(app, "tests/routes", rid)):
            open(os.path.join(d, "tap", f + ".tap"), "w").write("not ok 1 - t # TODO\n" if ".todo." in f else "ok 1 - t\n")
    for spec, text in (taps or {}).items():
        os.makedirs(os.path.dirname(os.path.join(d, "tap", spec)), exist_ok=True)
        open(os.path.join(d, "tap", spec + ".tap"), "w").write(text)
    return d
d = run(GATE, "suite", "--app", app, "--replay", suite_replay(), "--seed", "3")
ck("suite: two TESTED routes, every file, five runs, green", (d["_rc"], d.get("routes"), d.get("files"), d.get("runs")), (0, 2, 7, 5))
d = run(GATE, "suite", "--app", app, "--replay", suite_replay({"4/C4.test.js": "not ok 1 - t\n"}), "--seed", "3")
ck("suite: a file that fails only in one shuffled run is named with the run and what ran before it", (d["_rc"], d["failures"][0]["run"], "after" in d["failures"][0]), (1, 4, True))
WB = os.path.join(ROOT, ".claude/skills/dev-loop-backfill-tests/scripts/backfill_writeback.py")
p = subprocess.run([sys.executable, WB, "--app", app, "--project", "demo"], capture_output=True, text=True)
plan = json.loads(p.stdout)
ck("write-back is a dry run by default: one known-bug lesson, metrics, nothing called", (plan["mode"], plan["lessons"], plan["metrics"] >= 3, any("exit" in c for c in plan["calls"])), ("dry-run", 1, True, False))
ck("the lesson carries what the person expected, and no unmarked claim", ("The refund is the order's total" in plan["calls"][0]["argv"][7], sum(c["store"] == "lessons" for c in plan["calls"])), (True, 1))
open(os.path.join(app, "tests/routes", BAL, "C1.test.js"), "a").write("// edited\n")
p = subprocess.run([sys.executable, WB, "--app", app, "--project", "demo"], capture_output=True, text=True)
ck("write-back refuses a ledger that does not check", p.returncode, 1)

# 14. the seam map on a fake app with no dependencies
if shutil.which("node"):
    fa = os.path.join(TMP, "fake")
    os.makedirs(os.path.join(fa, "src/lib"))
    json.dump({"project": "fake", "app_entry": "src/app.js", "create_app": "createApp", "edge_modules": {"payment": "src/pay.js"}, "edge_risk": {"payment": 3}}, open(os.path.join(fa, "backfill.config.json"), "w"))
    open(os.path.join(fa, "src/pay.js"), "w").write("module.exports = {};\n")
    open(os.path.join(fa, "src/lib/deep.js"), "w").write("module.exports = { d: 1 };\n")
    open(os.path.join(fa, "src/lib/calc.js"), "w").write("const deep = require('./deep');\nmodule.exports = { add: (a) => a + deep.d };\n")
    open(os.path.join(fa, "src/lib/util.js"), "w").write("module.exports = { id: (x) => x };\n")
    open(os.path.join(fa, "src/app.js"), "w").write("""const calc = require('./lib/calc');
const { id } = require('./lib/util');
function createApp({ db, edges }) {
  const stack = [];
  const add = (methods, path, fn) => stack.push({ methods, path, stack: [fn] });
  add(['HEAD', 'GET'], '/a', async (ctx) => {
    ctx.body = id(1);
  });
  add(['POST'], '/a', async (ctx) => {
    await ctx.edges.payment.charge();
    ctx.body = calc.add(id(1));
  });
  add(['GET'], '/b/:id', async (ctx) => { ctx.body = id(2); });
  const dispatch = () => {};
  dispatch.router = { stack };
  return { middleware: [async function guard(ctx, next) {
    await next();
  }, dispatch] };
}
module.exports = { createApp };
""")
    out = os.path.join(TMP, "seam.json")
    d = run(SEAMPY, "--app", fa, "--out", out)
    ck("seam map boots the app and ranks the writing, paying route first", (d.get("ok"), d.get("order")), (True, ["post-a", "get-a", "get-b-id"]))
    ck("seam map is contract-valid", valid("dev-backfill-seam-map.json", out))
    s = json.load(open(out))
    post = s["routes"][0]
    ck("handler lines come from the engine", (post["handler"]["path"], post["handler"]["line_start"], post["handler"]["line_end"]), ("src/app.js", 9, 12))
    kinds = {(x["path"], x["kind"]) for x in post["reach"]}
    ck("reach: the named module and its import closure, the shared helper, the middleware, the edge",
       kinds, {("src/app.js", "handler"), ("src/lib/calc.js", "module"), ("src/lib/deep.js", "module"), ("src/lib/util.js", "shared"), ("src/app.js", "shared"), ("src/pay.js", "edge")})
    ck("a module the handler does not name is not reached", any(x["path"] == "src/lib/calc.js" for x in s["routes"][1]["reach"]), False)
    ck("no git history is said, not hidden", any("not a git checkout" in n for n in s["notes"]))
    d2 = run(SEAMPY, "--app", fa, "--out", os.path.join(TMP, "seam2.json"))
    ck("same tree, same map", open(out).read() == open(os.path.join(TMP, "seam2.json")).read())
    open(os.path.join(fa, "src/app.js"), "a").write("require('node:http').createServer().listen(0);\n")
    d = run(SEAMPY, "--app", fa, "--out", out)
    ck("an app that listens when loaded cannot be mapped", (d["_rc"], "listens on a port" in d.get("error", "")), (1, True))
else:
    print("  backfill_gate: seam map checks SKIPPED (needs node)")

print("  backfill_gate: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
PY
