#!/usr/bin/env bash
# Regression: dev-codebase-deep-review's checker refuses a review it cannot stand behind. The sample
# review of the seeded fixture passes; then one defect at a time must fail: a cite whose line moved,
# a high finding nobody independently verified, a suspected critical, a committed secret's value
# copied into the report, a finding missing from the report, a missing report section, a tier 1 area
# skimmed with no reason. The write-back plans only verified patterns and refuses a failing review.
# Offline: scratch copies only, no brain, no network, no model.
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
TMP="$(mktemp -d 2>/dev/null)" || { echo "  deep_review: SKIPPED (mktemp failed)"; exit 0; }
trap 'rm -rf "$TMP"' EXIT
ROOT="$ROOT" TMP="$TMP" python3 - <<'PY'
import copy, json, os, subprocess, sys
ROOT, TMP = os.environ["ROOT"], os.environ["TMP"]
SK = os.path.join(ROOT, ".claude/skills/dev-codebase-deep-review/scripts")
REPO = os.path.join(ROOT, ".claude/loops/tests/fixtures/deep-review-repo")
SAMPLE = os.path.join(ROOT, "contracts/samples/EXAMPLE-deep-review")
GOOD = json.load(open(os.path.join(SAMPLE, "findings.json")))
REPORT = open(os.path.join(SAMPLE, "report.md")).read()
passed = failed = 0
n = [0]

def run(doc, report=REPORT, script="check_review.py", extra=()):
    n[0] += 1
    f = os.path.join(TMP, "f%d.json" % n[0]); r = os.path.join(TMP, "r%d.md" % n[0])
    json.dump(doc, open(f, "w")); open(r, "w").write(report)
    p = subprocess.run([sys.executable, os.path.join(SK, script), "--repo", REPO, "--findings", f,
                        "--report", r] + list(extra), capture_output=True, text=True)
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = {"_raw": p.stdout + p.stderr}
    return p.returncode, out

def ck(desc, cond):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print("  [FAIL] " + desc)

def must_fail(desc, doc, report=REPORT, needle=""):
    rc, out = run(doc, report)
    ck(desc + " (exit %s, %s)" % (rc, out.get("errors")), rc == 1 and any(needle in e for e in out.get("errors", [])))

v = subprocess.run([sys.executable, os.path.join(ROOT, "contracts/validate.py"),
                    os.path.join(ROOT, "contracts/dev-codebase-deep-review.json"),
                    os.path.join(SAMPLE, "findings.json")], capture_output=True, text=True)
ck("sample validates against the contract", v.returncode == 0)
rc, out = run(GOOD)
ck("the sample review checks clean: %s" % out, rc == 0 and out.get("ok"))

d = copy.deepcopy(GOOD); d["findings"][0]["cites"][0]["line_start"] = 3; d["findings"][0]["cites"][0]["line_end"] = 4
must_fail("a drifted cite is caught", d, needle="symbol-absent")
d = copy.deepcopy(GOOD); d["findings"][0]["cites"][0]["path"] = "app/nope.py"
must_fail("a cite to a missing file is caught", d, needle="bad-path")
d = copy.deepcopy(GOOD); d["findings"][0]["cites"][0]["path"] = "../../../../../README.md"
must_fail("a cite that climbs out of the repo is caught", d, needle="bad-path")
d = copy.deepcopy(GOOD); del d["findings"][1]["verified_by"]
must_fail("a critical without an independent check is refused", d, needle="verified_by=independent")
d = copy.deepcopy(GOOD); d["findings"][2]["confidence"] = "suspected"
must_fail("a suspected high is refused", d, needle="only suspected")
must_fail("a secret value copied into the report is refused", GOOD,
          report=REPORT + "\nThe key is pq7Zr2Lw9Xc4Vb8Nm3Kd.\n", needle="secret value")
d = copy.deepcopy(GOOD); d["findings"][2]["what"] = "PAYMENT_API_SECRET = pq7Zr2Lw9Xc4Vb8Nm3Kd"
must_fail("a secret value copied into findings.json is refused", d, needle="secret value")
must_fail("a finding missing from the report is refused", GOOD,
          report=REPORT.replace("F-04", "the pattern"), needle="missing from the report")
must_fail("a report naming an unknown finding is refused", GOOD,
          report=REPORT + "\nSee also F-09.\n", needle="not in findings.json")
must_fail("a missing report section is refused", GOOD,
          report=REPORT.replace("## Coverage Ledger", "## Coverage"), needle="Coverage Ledger")
d = copy.deepcopy(GOOD); d["findings"][3]["id"] = "F-01"
must_fail("duplicate ids are refused", d, needle="duplicate")
d = copy.deepcopy(GOOD); del d["findings"][3]["instances"]
must_fail("a pattern without a count is refused", d, needle="instance count")
d = copy.deepcopy(GOOD); d["coverage"][0]["depth"] = "sampled"
must_fail("a tier 1 area skimmed without a reason is refused", d, needle="tier 1 area")
d = copy.deepcopy(GOOD); d["coverage"][0]["depth"] = "sampled"; d["coverage"][0]["notes"] = "split to a later run"
rc, out = run(d); ck("a tier 1 area skimmed WITH a reason passes", rc == 0)
d = copy.deepcopy(GOOD)
for c in d["coverage"]: c["depth"] = "sampled"; c["notes"] = "time"
rc, out = run(d); ck("all-sampled coverage warns on non-provisional grades", rc == 0 and any("provisional" in w for w in out.get("warnings", [])))

rc, out = run(GOOD, script="writeback.py", extra=["--project", "shopfront"])
lessons = [c for c in out.get("calls", []) if c["store"] == "lessons"]
ck("write-back is a dry run by default", rc == 0 and out.get("mode") == "dry-run")
ck("write-back plans only the verified pattern (F-04)", [c["finding_id"] for c in lessons] == ["F-04"])
ck("write-back plans the coverage metric", any(c.get("name") == "deep_review_tier1_full_ratio" for c in out.get("calls", [])))
ck("no planned call carries the secret", "pq7Zr2Lw9Xc4Vb8Nm3Kd" not in json.dumps(out))
d = copy.deepcopy(GOOD); d["findings"][3]["confidence"] = "likely"
rc, out = run(d, script="writeback.py", extra=["--project", "shopfront"])
ck("a likely pattern is held, not written", rc == 0 and out.get("held") == ["F-04"])
d = copy.deepcopy(GOOD); d["findings"][0]["cites"][0]["path"] = "app/nope.py"
rc, out = run(d, script="writeback.py", extra=["--project", "shopfront"])
ck("write-back refuses a review that does not check", rc == 1)

print("  deep_review: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
PY
