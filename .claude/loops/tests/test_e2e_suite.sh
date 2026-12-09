#!/usr/bin/env bash
# Regression: the e2e suite loop (qa-suite-run, qa-suite-triage, qa-suite-heal, qa-loop-e2e-suite).
# Offline: recorded Playwright JSON reports, a fake playwright runner and a fake kb. No browser, no
# brain, no network. What each block is the last line of defence for:
#   parse      counts come from the runner's report; zero tests and a missing report are blocked
#   flakiness  one data point per executed attempt; a quarantined failure does not make a run red
#   re-run     a re-run-unsafe test is refused
#   guard      every way of making a test pass by testing less is refused; real fixes pass
#   triage     environment signatures pre-classify; check_triage catches lies about coverage/flakes
#   heal       healed only when the re-run passes, failed attempts are reverted, a repeat is refused
#   router     order and caps; writeback plans exactly what was proven
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
F="$ROOT/.claude/loops/tests/fixtures/e2e-suite"
SK="$ROOT/.claude/skills"
RUN="$SK/qa-suite-run/scripts/suite_run.py"
PREP="$SK/qa-suite-triage/scripts/triage_prep.py"
CHECK="$SK/qa-suite-triage/scripts/check_triage.py"
GUARD="$SK/qa-suite-heal/scripts/heal_guard.py"
HEAL="$SK/qa-suite-heal/scripts/heal.py"
ROUTER="$SK/qa-loop-e2e-suite/scripts/e2e_router.py"
WB="$SK/qa-loop-e2e-suite/scripts/writeback.py"
REPORT="$SK/qa-loop-e2e-suite/scripts/render_report.py"
T="${E2E_T:-$(mktemp -d)}"; [ -z "$E2E_T" ] && trap "rm -rf $T" EXIT
export KB_BIN="$F/fake_kb.py" FAKE_KB_LOG="$T/kb.log"
unset AGENT_KIT_PROJECT LOOPS_CFG__APP__REPO_DIR LOOPS_CFG__EVIDENCE__ROOT LOOPS_CFG__STACK__E2E__COMMAND
C=(--no-config --conventions "$F/conventions.json")
pass=0; fail=0
ok(){ pass=$((pass+1)); }
no(){ echo "  [FAIL] $1"; fail=$((fail+1)); }
j(){ python3 -c "import json,sys; d=json.load(open('$1')); print($2)"; }

S2='shop/browse.spec.ts > S-1 browse > S-2: selector drift on the buy button'
S3='shop/browse.spec.ts > S-1 browse > S-3: total is wrong'
S9='shop/checkout.spec.ts > S-9 checkout > S-9: places an order'

# ── parse ──────────────────────────────────────────────────────────────────────────────────
python3 "$RUN" run --run-key P1 --report "$F/report.json" "${C[@]}" --evid-root "$T" --kb off >/dev/null; rc=$?
[ "$rc" = 1 ] && ok || no "red report exits 1 (got $rc)"
[ "$(j "$T/P1/suite-run.json" "d['status'], d['results']")" = "red {'passed': 2, 'failed': 2, 'flaky': 0, 'skipped': 1, 'total': 4}" ] && ok || no "red report counts"
[ "$(j "$T/P1/suite-run.json" "[t['rerun_safe'] for t in d['tests'] if t['id']=='$S9']")" = "[False]" ] && ok || no "tagged test is re-run unsafe"
[ "$(j "$T/P1/suite-run.json" "[t['area'] for t in d['tests'] if t['id'] in ('$S2','$S9')]")" = "['browse', 'checkout']" ] && ok || no "area_map applied"
[ "$(j "$T/P1/suite-run.json" "[t['error']['signature'] for t in d['tests'] if t['id']=='$S2'][0]")" = "TimeoutError: locator.click: Timeout <n>ms exceeded. | - waiting for locator('#buy-now')" ] && ok || no "signature strips volatile parts"
python3 "$RUN" run --run-key P2 --report "$F/report-flaky.json" "${C[@]}" --evid-root "$T" --kb off >/dev/null
[ "$(j "$T/P2/suite-run.json" "d['results']['flaky'], d['tests'][0]['attempts']")" = "1 2" ] && ok || no "flaky folded with 2 attempts"
python3 "$RUN" run --run-key P3 --report "$F/report-empty.json" "${C[@]}" --evid-root "$T" --kb off >/dev/null; rc=$?
[ "$rc" = 3 ] && [ "$(j "$T/P3/suite-run.json" "d['status']")" = "blocked-empty" ] && ok || no "zero tests is blocked-empty, exit 3"
python3 "$RUN" run --run-key P4 --report "$T/none.json" "${C[@]}" --evid-root "$T" --kb off >/dev/null; rc=$?
[ "$rc" = 3 ] && [ "$(j "$T/P4/suite-run.json" "d['status'], d['report_found']")" = "blocked-environment False" ] && ok || no "missing report is blocked-environment"

# ── flakiness writes + quarantine ─────────────────────────────────────────────────────────
: > "$T/kb.log"
python3 "$RUN" run --run-key P5 --report "$F/report.json" "${C[@]}" --evid-root "$T" --kb write >/dev/null
[ "$(grep -c '"write", "flakiness"' "$T/kb.log")" = 4 ] && ok || no "one flakiness write per executed test"
[ "$(grep '"write", "flakiness"' "$T/kb.log" | grep -c -- '--failed')" = 2 ] && ok || no "failed attempts carry --failed"
export FAKE_KB_FLAKES="{\"$S2\": {\"spec\": \"$S2\", \"quarantined\": true, \"flake_rate\": 0.5, \"runs\": 8}, \"$S3\": {\"spec\": \"$S3\", \"quarantined\": true, \"flake_rate\": 0.4, \"runs\": 6}}"
python3 "$RUN" run --run-key P6 --report "$F/report.json" "${C[@]}" --evid-root "$T" --kb write >/dev/null; rc=$?
[ "$rc" = 0 ] && [ "$(j "$T/P6/suite-run.json" "d['status'], len(d['quarantined_failing'])")" = "green 2" ] && ok || no "quarantined failures do not gate (rc $rc)"
unset FAKE_KB_FLAKES

# ── re-run refusal ────────────────────────────────────────────────────────────────────────
mkdir -p "$T/repo/tests/shop"
cat > "$T/repo/tests/shop/browse.spec.ts" <<'EOF'
import {test, expect} from '@playwright/test';
test.describe('S-1 browse', () => {
  test('S-2: selector drift on the buy button', async ({page}) => {
    await page.setContent(html);
    await page.locator('#buy-now').click({timeout: 1500});
  });
});
EOF
export LOOPS_CFG__STACK__E2E__COMMAND="python3 $F/fake_playwright.py"
python3 "$RUN" run --run-key P7 --cwd "$T/repo" "${C[@]}" --evid-root "$T" --kb off --only "$S9" >/dev/null; rc=$?
[ "$rc" = 2 ] && ok || no "re-run of an unsafe test refused (got $rc)"

# ── guard ─────────────────────────────────────────────────────────────────────────────────
for d in ok-selector ok-locator-in-expect warn-first; do
  python3 "$GUARD" check --diff "$F/diffs/$d.patch" --conventions "$F/conventions.json" --no-config >/dev/null && ok || no "guard passes $d"
done
for d in bad-expected-value bad-skip bad-protected bad-force bad-removed-assert bad-guard-file bad-protected-line; do
  python3 "$GUARD" check --diff "$F/diffs/$d.patch" --conventions "$F/conventions.json" --no-config >/dev/null && no "guard refuses $d" || ok
done

# ── triage prep + check ───────────────────────────────────────────────────────────────────
python3 - "$T/P1/suite-run.json" "$T/E1/suite-run.json" <<'PY'
import json, sys, os
d = json.load(open(sys.argv[1])); d["run_key"] = "E1"
for t in d["tests"]:
    if t.get("error"):
        t["error"]["message"] = "GuardError: BASE_URL host www.example.com is not on the staging allowlist"
os.makedirs(os.path.dirname(sys.argv[2]), exist_ok=True); json.dump(d, open(sys.argv[2], "w"))
PY
python3 "$PREP" --run "$T/E1/suite-run.json" "${C[@]}" --kb off >/dev/null
[ "$(j "$T/E1/triage-brief.json" "sorted({f['pre_class'] for f in d['failures']}), d['environment_suspected'], d['rerun_candidates']")" = "['environment'] True []" ] && ok || no "environment signature pre-classifies"
python3 "$PREP" --run "$T/P1/suite-run.json" "${C[@]}" --kb dry-run >/dev/null
[ "$(j "$T/P1/triage-brief.json" "len(d['failures']), len(d['rerun_candidates'])")" = "2 2" ] && ok || no "unclassified safe reds are re-run candidates"
grep -q '"search", "fix_lessons"' "$T/kb.log" && ok || no "triage prep recalls fix lessons"
cp "$ROOT/contracts/samples/EXAMPLE-e2e-suite/triage.json" "$T/P1/triage.json"
python3 "$CHECK" --triage "$T/P1/triage.json" >/dev/null && ok || no "check_triage passes the sample"
python3 - "$T/P1/triage.json" "$T/P1/triage.missing.json" "$T/P1/triage.flaky.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
m = dict(d, failures=d["failures"][:1]); json.dump(m, open(sys.argv[2], "w"))
f = json.loads(json.dumps(d)); f["failures"][1].update({"class": "flaky", "healable": False}); f["failures"][1].pop("ticket_draft")
json.dump(f, open(sys.argv[3], "w"))
PY
python3 "$CHECK" --triage "$T/P1/triage.missing.json" --brief "$T/P1/triage-brief.json" | grep -q '"T1"' && ok || no "check_triage T1 catches a missing red"
python3 "$CHECK" --triage "$T/P1/triage.flaky.json" --brief "$T/P1/triage-brief.json" | grep -q '"T2"' && ok || no "check_triage T2 catches a flake with no evidence"

# ── heal (a real git worktree, the fake runner) ───────────────────────────────────────────
( cd "$T/repo" && git init -q && git add -A && git -c user.name=t -c user.email=t@example.invalid commit -qm init )
mkdir -p "$T/H/HK"; cp "$T/P1/suite-run.json" "$T/H/HK/suite-run.json"
python3 - "$T/H/HK/suite-run.json" <<'PY'
import json, sys; d = json.load(open(sys.argv[1])); d["run_key"] = "HK"; json.dump(d, open(sys.argv[1], "w"))
PY
HC=(--run-key HK --repo "$T/repo" --sandboxes "$T/sb" --evid-root "$T/H" "${C[@]}" --kb off)
cat > "$T/nofix.patch" <<'EOF'
diff --git a/tests/shop/browse.spec.ts b/tests/shop/browse.spec.ts
--- a/tests/shop/browse.spec.ts
+++ b/tests/shop/browse.spec.ts
@@ -5,1 +5,1 @@
-    await page.locator('#buy-now').click({timeout: 1500});
+    await page.locator('#buy-now ').click({timeout: 1500});
EOF
cat > "$T/fix.patch" <<'EOF'
diff --git a/tests/shop/browse.spec.ts b/tests/shop/browse.spec.ts
--- a/tests/shop/browse.spec.ts
+++ b/tests/shop/browse.spec.ts
@@ -5,1 +5,1 @@
-    await page.locator('#buy-now').click({timeout: 1500});
+    await page.getByRole('button', {name: 'Add to cart'}).click({timeout: 1500});
EOF
python3 "$HEAL" attempt "${HC[@]}" --test-id "$S2" --diff "$F/diffs/bad-force.patch" --attempt 1 >/dev/null; rc=$?
[ "$rc" = 1 ] && [ "$(j "$T/H/HK/heal/s-2-selector-drift-on-the-buy-button-a1.json" "d['status']")" = "rejected" ] && ok || no "guard violation is rejected, nothing applied"
SHA1=$(python3 -c "import hashlib;print(hashlib.sha256(open('$F/diffs/bad-force.patch').read().encode()).hexdigest())")
python3 "$HEAL" attempt "${HC[@]}" --test-id "$S2" --diff "$F/diffs/bad-force.patch" --attempt 2 --previous-sha "$SHA1" >/dev/null; rc=$?
[ "$rc" = 2 ] && ok || no "a repeated diff is refused (got $rc)"
python3 "$HEAL" attempt "${HC[@]}" --test-id "$S2" --diff "$T/nofix.patch" --attempt 2 --previous-sha "$SHA1" >/dev/null; rc=$?
[ "$rc" = 1 ] && [ "$(j "$T/H/HK/heal/s-2-selector-drift-on-the-buy-button-a2.json" "d['status']")" = "failed" ] && ok || no "a fix that stays red is failed (got $rc)"
[ -z "$(git -C "$T/sb/heal-HK" status --porcelain --untracked-files=no)" ] && ok || no "a failed attempt is reverted"
SHA2=$(python3 -c "import hashlib;print(hashlib.sha256(open('$T/nofix.patch').read().encode()).hexdigest())")
python3 "$HEAL" attempt "${HC[@]}" --test-id "$S2" --diff "$T/fix.patch" --attempt 3 --previous-sha "$SHA2" --fix-shape "id selector replaced by role + accessible name" >/dev/null; rc=$?
[ "$rc" = 0 ] && [ "$(j "$T/H/HK/heal/s-2-selector-drift-on-the-buy-button-a3.json" "d['status']")" = "healed" ] && ok || no "a fix that re-runs green is healed (got $rc)"
[ "$(git -C "$T/repo" log --oneline HEAD..heal/HK | wc -l | tr -d ' ')" = 1 ] && ok || no "one commit on the heal branch"
git -C "$T/repo" log -1 --format=%B heal/HK | grep -qiE 'claude|anthropic|co-authored' && no "commit message carries tool wording" || ok
[ -z "$(git -C "$T/repo" status --porcelain)" ] && grep -q '#buy-now' "$T/repo/tests/shop/browse.spec.ts" && ok || no "the repo's own checkout is untouched"
python3 - "$T/H/HK/suite-run.json" <<'PY'
import json, sys; d = json.load(open(sys.argv[1]))
for t in d["tests"]:
    t["rerun_safe"] = False
json.dump(d, open(sys.argv[1], "w"))
PY
cat > "$T/unsafe.patch" <<'EOF'
diff --git a/tests/shop/browse.spec.ts b/tests/shop/browse.spec.ts
--- a/tests/shop/browse.spec.ts
+++ b/tests/shop/browse.spec.ts
@@ -5,1 +5,1 @@
-    await page.getByRole('button', {name: 'Add to cart'}).click({timeout: 1500});
+    await page.getByRole('button', {name: /add to cart/i}).click({timeout: 1500});
EOF
python3 "$HEAL" attempt "${HC[@]}" --test-id "$S3" --diff "$T/unsafe.patch" --attempt 1 >/dev/null; rc=$?
[ "$(j "$T/H/HK/heal/s-3-total-is-wrong-a1.json" "d['status'], d['verify']['ran']")" = "proposed False" ] && ok || no "a re-run-unsafe test gets a proposed patch, not a commit"
[ -z "$(git -C "$T/sb/heal-HK" status --porcelain --untracked-files=no)" ] && [ "$(git -C "$T/repo" log --oneline HEAD..heal/HK | wc -l | tr -d ' ')" = 1 ] && ok || no "a proposed patch is reverted and not committed"
unset LOOPS_CFG__STACK__E2E__COMMAND

# ── router + writeback + report ───────────────────────────────────────────────────────────
R="$T/R/RK"; mkdir -p "$R"
nx(){ python3 "$ROUTER" next --run-dir "$R" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['action'], d.get('attempt',''))"; }
[ "$(nx)" = "run " ] && ok || no "router: run first"
cp "$T/P1/suite-run.json" "$R/suite-run.json"
[ "$(nx)" = "prep " ] && ok || no "router: prep after a red run"
cp "$T/P1/triage-brief.json" "$R/triage-brief.json"
[ "$(nx)" = "rerun " ] && ok || no "router: re-run candidates before triage"
python3 - "$R/triage-brief.json" <<'PY'
import json, sys; d = json.load(open(sys.argv[1])); d["rerun_candidates"] = []
for f in d["failures"]: f["reruns"] = ["failed", "failed"]
json.dump(d, open(sys.argv[1], "w"))
PY
[ "$(nx)" = "triage " ] && ok || no "router: triage once the brief is settled"
cp "$ROOT/contracts/samples/EXAMPLE-e2e-suite/triage.json" "$R/triage.json"
[ "$(nx)" = "heal 1" ] && ok || no "router: heal attempt 1"
mkdir -p "$R/heal"; python3 - "$ROOT/contracts/samples/EXAMPLE-e2e-suite/heal.json" "$R/heal/x-a1.json" <<'PY'
import json, sys; d = json.load(open(sys.argv[1])); d.update(status="failed", verify={"ran": True, "result": "failed"}); d.pop("commit", None)
json.dump(d, open(sys.argv[2], "w"))
PY
[ "$(nx)" = "heal 2" ] && ok || no "router: attempt 2 after a failed attempt"
python3 - "$ROOT/contracts/samples/EXAMPLE-e2e-suite/heal.json" "$R/heal/x-a2.json" <<'PY'
import json, sys; d = json.load(open(sys.argv[1])); d.update(attempt=2, previous_diff_sha256="0"*64); json.dump(d, open(sys.argv[2], "w"))
PY
[ "$(nx)" = "writeback " ] && ok || no "router: writeback once healed"
python3 "$WB" --run-dir "$R" --kb-off >/dev/null
[ "$(j "$R/writeback.json" "sorted({p['what'] for p in d['planned']}), d['applied']")" = "['app_map', 'fix_lesson', 'lesson', 'metric'] False" ] && ok || no "writeback plans fix lesson, app_map, lesson, metrics"
[ "$(nx)" = "report " ] && ok || no "router: report after writeback"
python3 "$REPORT" --run-dir "$R" >/dev/null && grep -q "healed" "$R/FINAL-REPORT.md" && grep -q "app bug" "$R/FINAL-REPORT.md" && ok || no "report names the heal and the app bug"
[ "$(nx)" = "done " ] && ok || no "router: done"
R="$T/R/RB"; mkdir -p "$R"; cp "$T/P3/suite-run.json" "$R/"
[ "$(nx)" = "writeback " ] && ok || no "router: a blocked run goes straight to writeback"

echo "  e2e_suite: $pass passed, $fail failed"
[ "$fail" = 0 ]
