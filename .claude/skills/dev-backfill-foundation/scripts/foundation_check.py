#!/usr/bin/env python3
"""foundation_check: is this app ready for tests to be written against it? No model.

Static checks, all offline:
  config    backfill.config.json names the entry, the harness, the edges and the database files
  schema    the baseline is schema only: no rows, no roles, no passwords, no foreign-server secrets
  seeds     every seeded table is on the lookup allowlist a person wrote; no secret-shaped or
            personal-looking value in any seed row
  harness   the harness files are present and the generic ones are the kit's, unedited
  compose   the test database is bound to loopback and keeps no volume
With --boot (needs the app's node_modules): the app builds without listening on a port.

--sign --by NAME writes <state_dir>/foundation.lock.json: who reviewed the schema and seeds, and
the hash of every file reviewed. backfill_gate.py init refuses to start without a lock that still
matches those files, so a changed seed is reviewed again before any test is written.

Usage: foundation_check.py --app <app-root> [--boot] [--sign --by NAME [--answers F --answer-id ID | --no-answer-evidence]]
Exit 0 ready · 1 findings (nothing is signed) · 2 bad usage.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
ASSETS = os.path.realpath(os.path.join(HERE, "..", "assets", "harness"))
LIST_ROUTES = os.path.realpath(os.path.join(HERE, "..", "..", "dev-backfill-seam-map", "scripts", "list_routes.cjs"))
GENERIC = ["index.js", "guard.js", "txpool.js", "db-up.sh"]  # adapter.js and factories.js belong to the app

SECRETS = [
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "a private key"),
    (r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{8,}", "a payment-style API key"),
    (r"\bAKIA[0-9A-Z]{16}\b", "a cloud access key id"),
    (r"\bgh[pousr]_[A-Za-z0-9]{20,}", "a source-host token"),
    (r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.", "a signed web token"),
    (r"\$2[aby]\$\d\d\$[./A-Za-z0-9]{20,}", "a password hash"),
    (r"\b[A-Fa-f0-9]{32,}\b", "a long hex string (a key or a hash)"),
    (r"\b[A-Za-z0-9+/]{40,}={0,2}", "a long encoded string (a key or a token)"),
    (r"(?i)\b(?:postgres|mysql|mongodb|redis|amqp)(?:ql)?://[^\s'\"]*:[^\s'\"@]+@", "a connection string with a password"),
]
PERSONAL = [
    (r"\b[A-Za-z0-9._%+-]+@(?!example\.(?:com|org|net|test)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "an email address"),
    (r"(?<![\w.])\+?\d[\d ().-]{8,}\d(?![\w.])", "a phone-like number"),
]
SECRET_COLUMNS = re.compile(r"(?i)\b\w*(?:password|passwd|secret|token|api_?key|private_?key|ssn|card_?number)\w*\b")


def sha_file(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def table_of(stmt):
    m = re.match(r"(?is)\s*(?:INSERT\s+INTO|COPY)\s+(?:ONLY\s+)?((?:\"?[\w$]+\"?\.)?\"?[\w$]+\"?)", stmt)
    return m.group(1).replace('"', "").split(".")[-1].lower() if m else None


def scan_values(rel, text, findings, personal=True):
    for i, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("--"):
            continue
        for pat, what in SECRETS + (PERSONAL if personal else []):
            if re.search(pat, line):
                findings.append("%s:%d holds %s" % (rel, i, what))


def check(app, cfg, boot):
    findings, notes, files = [], [], {}
    db = cfg.get("database") or {}
    for key in ("app_entry", "create_app", "harness_dir", "state_dir", "tests_root", "edge_modules"):
        if not cfg.get(key):
            findings.append("config: backfill.config.json has no `%s`" % key)
    allow = [t.lower() for t in db.get("lookup_allowlist") or []]
    if not db.get("schema"):
        findings.append("config: database.schema names no schema baseline")
    if db.get("seeds") and not allow:
        findings.append("config: seeds are listed but database.lookup_allowlist is empty; a person names the lookup tables")
    for e, p in (cfg.get("edge_modules") or {}).items():
        if not os.path.exists(os.path.join(app, p)):
            findings.append("config: edge %s points at %s, which does not exist" % (e, p))

    # the schema baseline: structure only
    sp = db.get("schema")
    if sp and os.path.exists(os.path.join(app, sp)):
        text = open(os.path.join(app, sp)).read()
        files[sp] = sha_file(os.path.join(app, sp))
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("--"))
        for pat, what in [(r"(?im)^\s*COPY\s+[\w.\"]+.*FROM\s+stdin", "table data (COPY ... FROM stdin)"),
                          (r"(?im)^\s*INSERT\s+INTO\b", "table data (INSERT)"),
                          (r"(?i)\b(?:CREATE|ALTER)\s+(?:ROLE|USER)\b(?!\s+MAPPING)", "roles (dump with --no-owner --no-privileges)"),
                          (r"(?i)\bCREATE\s+USER\s+MAPPING\b", "a foreign-server user mapping, which carries credentials"),
                          (r"(?i)\bPASSWORD\s+'", "a password"),
                          (r"(?im)^\s*(?:GRANT|REVOKE)\b", "grants (dump with --no-privileges)")]:
            if re.search(pat, code):
                findings.append("schema: %s holds %s" % (sp, what))
        if re.search(r"(?m)^\\", text):
            notes.append("schema: %s holds psql meta-commands; load it with psql, as db-up.sh does" % sp)
        scan_values(sp, text, findings, personal=False)
    elif sp:
        findings.append("schema: %s does not exist" % sp)

    # a seed file nobody listed is still a file that gets committed: it is scanned by being refused
    listed_seeds = set(os.path.normpath(r) for r in db.get("seeds") or [])
    for d in sorted(set(os.path.dirname(r) for r in listed_seeds)):
        for f in sorted(os.listdir(os.path.join(app, d))) if os.path.isdir(os.path.join(app, d)) else []:
            rel = os.path.normpath(os.path.join(d, f))
            if rel not in listed_seeds and os.path.isfile(os.path.join(app, rel)):
                findings.append("seeds: %s sits beside the seeds but is not listed in database.seeds; list it so it is scanned, or remove it" % rel)

    # seeds: lookup tables a person listed, and nothing that looks like a secret or a person
    for rel in db.get("seeds") or []:
        full = os.path.join(app, rel)
        if not os.path.exists(full):
            findings.append("seeds: %s does not exist" % rel)
            continue
        text = open(full).read()
        files[rel] = sha_file(full)
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("--"))
        stmts = [s for s in re.split(r";\s*(?:\n|$)", code) if s.strip()]
        for s in stmts:
            t = table_of(s)
            if t is None:
                if not re.match(r"(?is)\s*(?:SET|SELECT\s+pg_catalog\.setval|\\\.)", s):
                    findings.append("seeds: %s holds a statement that is not a row for a table: %s" % (rel, " ".join(s.split())[:60]))
            elif t not in allow:
                findings.append("seeds: %s writes to `%s`, which is not on the lookup allowlist" % (rel, t))
            m = re.match(r"(?is)\s*INSERT\s+INTO\s+[\w.\"]+\s*\(([^)]*)\)", s)
            for col in (m.group(1).split(",") if m else []):
                if SECRET_COLUMNS.search(col):
                    findings.append("seeds: %s fills column `%s`, which reads like a secret" % (rel, col.strip()))
        scan_values(rel, text, findings)

    # the harness: present, and the generic part is the kit's
    hd = os.path.join(app, cfg.get("harness_dir", "tests/harness"))
    for f in GENERIC + ["adapter.js", "factories.js"]:
        if not os.path.exists(os.path.join(hd, f)):
            findings.append("harness: %s is missing" % os.path.join(cfg.get("harness_dir", "tests/harness"), f))
        elif f in GENERIC and os.path.exists(os.path.join(ASSETS, f)) and sha_file(os.path.join(hd, f)) != sha_file(os.path.join(ASSETS, f)):
            findings.append("harness: %s differs from the kit's copy; app-specific code goes in adapter.js and factories.js" % f)

    # the test database: loopback, throwaway
    cp = os.path.join(app, "docker-compose.yml")
    if os.path.exists(cp):
        text = open(cp).read()
        for m in re.finditer(r"(?m)^\s*-\s*[\"']?([^\s\"']*:\d+)[\"']?\s*$", text):
            if not m.group(1).startswith(("127.0.0.1:", "localhost:")):
                findings.append("compose: port %s is not bound to loopback" % m.group(1))
        if re.search(r"(?m)^\s*volumes\s*:", text):
            findings.append("compose: the test database keeps a volume; it should forget everything when it stops")
    else:
        notes.append("compose: no docker-compose.yml at the app root; the test database is started some other way")
    url = (db.get("url") or "")
    if url and not re.search(r"@(127\.0\.0\.1|localhost|\[::1\])[:/]", url):
        findings.append("config: database.url is not a loopback address; tests never point at a shared database")

    if boot:
        p = subprocess.run(["node", LIST_ROUTES, app], capture_output=True, text=True, cwd=app)
        try:
            d = json.loads(p.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            d = {"error": (p.stderr or "no output").strip()[-300:]}
        if "error" in d:
            findings.append("boot: %s" % d["error"])
        else:
            notes.append("boot: the app builds without a port and exposes %d routes" % len(d["routes"]))
    else:
        notes.append("boot: not checked (pass --boot once the app's dependencies are installed)")
    return findings, notes, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app", required=True)
    ap.add_argument("--boot", action="store_true")
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--by")
    ap.add_argument("--answers")
    ap.add_argument("--answer-id")
    ap.add_argument("--no-answer-evidence", action="store_true")
    a = ap.parse_args()
    app = os.path.realpath(a.app)
    try:
        cfg = json.load(open(os.path.join(app, "backfill.config.json")))
    except (OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": "backfill.config.json unreadable: %s" % e}))
        return 2
    findings, notes, files = check(app, cfg, a.boot)
    out = {"ok": not findings, "findings": findings, "notes": notes, "signed": False}
    if a.sign and not findings:
        aid = None
        if not a.by:
            print(json.dumps({"ok": False, "error": "--sign needs --by <name>: a person reviews the schema and the seeds"}))
            return 2
        if a.answers:
            try:
                rows = [json.loads(x) for x in open(a.answers) if x.strip()]
            except (OSError, ValueError) as e:
                print(json.dumps({"ok": False, "error": "answers file unreadable: %s" % e}))
                return 2
            if not any(str(r.get("id")) == str(a.answer_id) and r.get("by") == "human" for r in rows):
                print(json.dumps({"ok": False, "error": "no answer %r written by a person in %s" % (a.answer_id, a.answers)}))
                return 2
            aid = str(a.answer_id)
        elif not a.no_answer_evidence:
            print(json.dumps({"ok": False, "error": "pass --answers <answers.jsonl> --answer-id <id>, or --no-answer-evidence to record that there is none"}))
            return 2
        lock = {"by": a.by, "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "answer_id": aid, "files": files}
        lp = os.path.join(app, cfg.get("state_dir", "tests/backfill"), "foundation.lock.json")
        os.makedirs(os.path.dirname(lp), exist_ok=True)
        with open(lp, "w") as fh:
            json.dump(lock, fh, indent=2)
            fh.write("\n")
        out.update(signed=True, lock=lp)
    print(json.dumps(out))
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main())
