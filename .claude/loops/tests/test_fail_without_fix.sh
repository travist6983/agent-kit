#!/usr/bin/env bash
# Regression: qa-regression's fail-without-fix check (scripts/fail_without_fix.py).
#
# The invariant under test: a test only counts as proof when it PASSES on the branch and FAILS on
# the base commit for a reason that is not "the code is absent" or "the machine broke". A new test
# that passes without the fix proves nothing and makes the verdict unproven. Every run that cannot
# be judged is blocked (exit 3), never proof. The base run happens in a throwaway detached worktree
# that is always removed, and the checkout under test is never edited.
#
# Offline: throwaway git repos, a stdlib mini test runner that writes JUnit like pytest does
# (collection failures as an <error> case, assertion failures as <failure>), a stack.config +
# conventions fixture. No DB, no network, no model calls.
SK="$(cd "$(dirname "$0")/../../skills" && pwd)"
FWF="$SK/qa-regression/scripts/fail_without_fix.py"
VAL="$(cd "$SK/../.." && pwd)/contracts/validate.py"
CONTRACT="$(cd "$SK/../.." && pwd)/contracts/qa-regression.json"
SAMPLE="$(cd "$SK/../.." && pwd)/contracts/samples/EXAMPLE-defect-loop/regression.json"
pass=0; fail=0
ok(){ pass=$((pass+1)); }
bad(){ echo "  [FAIL] $*"; fail=$((fail+1)); }
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
unset AGENT_KIT_OVERLAY AGENT_KIT_PROJECT
export TMPDIR="$TMP/tmpdir"; mkdir -p "$TMPDIR"

# ---------- fixture: the mini runner ----------------------------------------------------------
cat > "$TMP/minirun.py" <<'PY'
"""Stdlib test runner: python3 minirun.py <test files>. Writes test-results/junit.xml (xunit2-like)."""
import importlib.util, os, sys, traceback
from xml.sax.saxutils import quoteattr
sys.path.insert(0, os.getcwd())
os.makedirs("test-results", exist_ok=True)
absolute = os.environ.get("MINIRUN_ABS") == "1"
cases, failed = [], 0
for f in sys.argv[1:]:
    mod_name = f[:-3].replace("/", ".")
    owner = os.path.abspath(f) if absolute else mod_name
    try:
        spec = importlib.util.spec_from_file_location(mod_name, f)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    except Exception as e:
        cases.append('<testcase classname="" name=%s><error message=%s/></testcase>'
                     % (quoteattr(mod_name), quoteattr("collection failure: %s: %s" % (type(e).__name__, e))))
        failed += 1
        continue
    for name in sorted(n for n in dir(mod) if n.startswith("test_") and callable(getattr(mod, n))):
        body = ""
        try:
            getattr(mod, name)()
        except getattr(mod, "Skip", ()) as e:
            body = "<skipped message=%s/>" % quoteattr(str(e))
        except Exception as e:
            body = "<failure message=%s>%s</failure>" % (quoteattr("%s: %s" % (type(e).__name__, e)), "trace")
            failed += 1
        cases.append('<testcase classname=%s name=%s>%s</testcase>' % (quoteattr(owner), quoteattr(name), body))
with open("test-results/junit.xml", "w") as fh:
    fh.write('<testsuites><testsuite name="minirun">%s</testsuite></testsuites>' % "".join(cases))
sys.exit(1 if failed else 0)
PY

CFG="$TMP/cfg/.claude/loops"; mkdir -p "$CFG"
R="$TMP/app"
cat > "$CFG/conventions.json" <<'JSON'
{"test_path_regex": "(\\.spec\\.|\\.test\\.|_test\\.|_spec\\.|(^|/)tests?/|(^|/)__tests__/|(^|/)spec/|(^|/)mocks?/|(^|/)fixtures?/)",
 "projects": [], "shared_core_globs": []}
JSON
cat > "$CFG/stack.config.json" <<JSON
{"project": {"name": "fixture", "default_branch": "main"},
 "app": {"repo_dir": "$R"},
 "stack": {"conventions_file": "$CFG/conventions.json", "unit_test_command": "python3 minirun.py",
           "test_report": {"format": "junit", "glob": "test-results/*.xml"}}}
JSON

# base: a buggy add(), one existing test file, the runner
newrepo(){
  rm -rf "$R"; mkdir -p "$R/tests"
  ( cd "$R" && git init -q -b main && git config user.email t@t && git config user.name t
    cp "$TMP/minirun.py" .
    printf 'test-results/\n__pycache__/\n' > .gitignore
    printf 'def add(a, b):\n    return a - b\n\ndef sub(a, b):\n    return a - b\n' > calc.py
    printf 'from calc import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n' > tests/test_old.py
    git add -A && git commit -qm base && git checkout -qb fix/PROJ-1 )
}
fixadd(){ printf 'def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n' > "$R/calc.py"; }
commit(){ ( cd "$R" && git add -A && git commit -qm "$1" ); }

run(){ OUT=$(python3 "$FWF" --config "$CFG/stack.config.json" --cwd "$R" "$@" 2>"$TMP/err"); RC=$?; }
f(){ printf '%s' "$OUT" | python3 -c "
import sys, json
v = json.load(sys.stdin)
for k in '$1'.split('.'):
    v = v.get(k) if isinstance(v, dict) else None
print(v if isinstance(v, str) else json.dumps(v))" 2>/dev/null; }
want(){ local desc="$1" verdict="$2" rc="$3"
  if [ "$(f verdict)" = "$verdict" ] && [ "$RC" = "$rc" ]; then ok
  else bad "$desc: verdict=$(f verdict) exit=$RC (want $verdict / $rc) $(f detail) $(head -c 300 "$TMP/err")"; fi; }
eq(){ local desc="$1" field="$2" want="$3"
  [ "$(f "$field")" = "$want" ] && ok || bad "$desc: $field=$(f "$field") (want $want)"; }
bucket(){ printf '%s' "$OUT" | python3 -c "
import sys, json
for t in json.load(sys.stdin)['tests']:
    if t['spec'].endswith('$1'): print(t['bucket'], t['new'])"; }
clean_tree(){ local desc="$1"
  [ "$(git -C "$R" worktree list | wc -l | tr -d ' ')" = 1 ] && ok || bad "$desc: base worktree left registered"
  [ -z "$(ls -A "$TMPDIR")" ] && ok || bad "$desc: temp dir left behind: $(ls -A "$TMPDIR")"; }

# ---------- (a) the refund case: a new test that fails without the fix ---------------------------
newrepo; fixadd
printf 'from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n' > "$R/tests/test_add.py"
commit fix
BEFORE=$(git -C "$R" status --porcelain; git -C "$R" rev-parse HEAD)
run; want "new failing-on-base test" proven 0
printf '%s' "$OUT" > "$TMP/proven.json"
[ "$(bucket test_add)" = "fails-on-base True" ] && ok || bad "test_add bucket: $(bucket test_add)"
eq "proven" counts.fails_on_base 1
eq "proven" counts.passes_on_base 0
eq "proven" base_commit "$(git -C "$R" merge-base main HEAD)"
printf '%s' "$(f summary)" | grep -q "1 fail without the fix" && ok || bad "summary: $(f summary)"
AFTER=$(git -C "$R" status --porcelain; git -C "$R" rev-parse HEAD)
[ "$BEFORE" = "$AFTER" ] && ok || bad "the checkout changed"
[ "$(cat "$R/calc.py" | grep -c 'a + b')" = 1 ] && ok || bad "the fix was touched"
clean_tree "proven"
# the old, untouched test file is not part of the check
[ -z "$(bucket test_sub)" ] && ok || bad "an unchanged test file was run"

# ---------- (b) a new guard test that passes without the fix is counted, not a lower verdict --------
# (a real fix's suite holds guards for cases the old code got right: VEU-316 had 5 catches, 3 guards)
printf 'from calc import add, sub\n\ndef test_add():\n    assert add(2, 2) == 4\n\ndef test_sub_again():\n    assert sub(5, 2) == 3\n' > "$R/tests/test_add.py"
commit "add a guard test the bug never touched"
run; want "catch + guard" proven 0
[ "$(bucket test_sub_again)" = "passes-on-base True" ] && ok || bad "test_sub_again bucket: $(bucket test_sub_again)"
eq "catch + guard" counts.new_passes_on_base 1
eq "catch + guard" counts.fails_on_base 1
clean_tree "catch + guard"
# only guards, no catch: nothing shows the fix
newrepo; fixadd
printf 'from calc import sub\n\ndef test_sub_again():\n    assert sub(5, 2) == 3\n' > "$R/tests/test_guard.py"
commit "guard only"
run; want "guard only" unproven 1
eq "guard only" counts.new_passes_on_base 1
eq "guard only" counts.fails_on_base 0
printf '%s' "$OUT" > "$TMP/unproven.json"
clean_tree "guard only"

# ---------- (c) new code: the test cannot even import on base -> weak, not proof -----------------
newrepo
printf 'def discount(p):\n    return p * 0.9\n' > "$R/discount.py"
printf 'from discount import discount\n\ndef test_discount():\n    assert discount(100) == 90\n' > "$R/tests/test_discount.py"
commit feature
run; want "module absent on base" weak 1
[ "$(bucket test_discount)" = "errors-on-base True" ] && ok || bad "test_discount bucket: $(bucket test_discount)"
eq "weak" counts.errors_on_base 1

# a name that is missing (not a module) is also "code absent", not a caught bug
newrepo
printf 'def add(a, b):\n    return a - b\n\ndef sub(a, b):\n    return a - b\n\ndef mul(a, b):\n    return a * b\n' > "$R/calc.py"
printf 'import calc\n\ndef test_mul():\n    assert calc.mul(2, 3) == 6\n' > "$R/tests/test_mul.py"
commit feature
run; want "attribute absent on base" weak 1
[ "$(bucket test_mul)" = "errors-on-base True" ] && ok || bad "test_mul bucket: $(bucket test_mul)"

# ---------- (d) an edited existing test that passes on base is reported, not counted as new -------
newrepo; fixadd
printf 'from calc import sub, add\n\ndef test_sub():\n    assert sub(3, 1) == 2  # reworded\n\ndef test_add():\n    assert add(1, 1) == 2\n' > "$R/tests/test_old.py"
commit "extend old test file"
run; want "edited existing test + new failing test" proven 0
[ "$(bucket test_sub)" = "passes-on-base False" ] && ok || bad "test_sub bucket: $(bucket test_sub)"
eq "edited" counts.existing_passes_on_base 1
eq "edited" counts.new_passes_on_base 0

# a renamed test file keeps its tests "existing" (looked up under the old path)
newrepo
( cd "$R" && git mv tests/test_old.py tests/test_renamed.py )
commit rename
run; want "renamed file, test still passes on base" unproven 1
[ "$(bucket test_sub)" = "passes-on-base False" ] && ok || bad "renamed test_sub bucket: $(bucket test_sub)"
eq "renamed" counts.new_passes_on_base 0

# ---------- (e) selection: support files copied, not run; untracked tests included; --tests -------
newrepo; fixadd
mkdir -p "$R/tests/fixtures"
printf '{"a": 2, "b": 2, "want": 4}\n' > "$R/tests/fixtures/case.json"
printf 'import json\n\ndef load():\n    return json.load(open("tests/fixtures/case.json"))\n' > "$R/tests/helpers.py"
printf 'from calc import add\nfrom tests.helpers import load\n\ndef test_add_fixture():\n    c = load()\n    assert add(c["a"], c["b"]) == c["want"]\n' > "$R/tests/test_fixture.py"
commit "helpers and fixture"
printf 'from calc import add\n\ndef test_add_untracked():\n    assert add(1, 2) == 3\n' > "$R/tests/test_untracked.py"
run; want "support files + untracked test" proven 0
[ "$(bucket test_add_fixture)" = "fails-on-base True" ] && ok || bad "fixture test bucket: $(bucket test_add_fixture) (helpers not copied?)"
[ "$(bucket test_add_untracked)" = "fails-on-base True" ] && ok || bad "untracked test bucket: $(bucket test_add_untracked)"
printf '%s' "$OUT" | grep -q 'helpers.py >' && bad "helpers.py was run as a test file" || ok
run --tests tests/test_untracked.py; want "--tests" proven 0
[ -z "$(bucket test_add_fixture)" ] && ok || bad "--tests ran another file"
rm -f "$R/tests/test_untracked.py"

# ---------- (f) a test that is red on the branch is never proof ---------------------------------
newrepo
printf 'from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n' > "$R/tests/test_add.py"
commit "test without fix"
run; want "red on branch" unproven 1
[ "$(bucket test_add)" = "not-green-on-branch True" ] && ok || bad "red test bucket: $(bucket test_add)"
eq "red" counts.not_green_on_branch 1

# skipped on base is not proof
newrepo; fixadd
printf 'import os\nfrom calc import add\nclass Skip(Exception):\n    pass\n\ndef test_add():\n    if "fwf-base-" in os.getcwd():\n        raise Skip("no fixture here")\n    assert add(2, 2) == 4\n' > "$R/tests/test_skip.py"
commit skip
run; want "skipped on base" unproven 1
[ "$(bucket test_add)" = "skipped-on-base True" ] && ok || bad "skip bucket: $(bucket test_add)"

# ---------- (g) no changed tests -----------------------------------------------------------------
newrepo; fixadd; commit "fix, no test"
run; want "no changed test file" no-changed-tests 1
clean_tree "no tests"
# a changed support file alone is not a runnable test
mkdir -p "$R/tests/fixtures"; printf '{}\n' > "$R/tests/fixtures/x.json"; commit fixture
run; want "fixture only" no-changed-tests 1

# ---------- (h) blocked: fails closed, worktree still removed ------------------------------------
newrepo; fixadd
printf 'from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n' > "$R/tests/test_add.py"
commit fix
OUT=$(LOOPS_CFG__STACK__UNIT_TEST_COMMAND=null python3 "$FWF" --config "$CFG/stack.config.json" --cwd "$R" 2>/dev/null); RC=$?
want "no unit_test command" blocked 3
OUT=$(LOOPS_CFG__STACK__UNIT_TEST_COMMAND='"true"' python3 "$FWF" --config "$CFG/stack.config.json" --cwd "$R" 2>/dev/null); RC=$?
want "runner wrote no report" blocked 3
clean_tree "no report"
# a stale report left from an earlier run is not read
( cd "$R" && python3 minirun.py tests/test_add.py >/dev/null 2>&1 )
OUT=$(LOOPS_CFG__STACK__UNIT_TEST_COMMAND='"true"' python3 "$FWF" --config "$CFG/stack.config.json" --cwd "$R" 2>/dev/null); RC=$?
want "stale report ignored" blocked 3
OUT=$(LOOPS_CFG__STACK__UNIT_TEST_COMMAND='"sleep 5"' python3 "$FWF" --config "$CFG/stack.config.json" --cwd "$R" --timeout 1 2>/dev/null); RC=$?
want "timeout" blocked 3
clean_tree "timeout"
# every base failure is the environment -> blocked, not proof and not weak
printf 'import os\nfrom calc import add\n\ndef test_add():\n    if "fwf-base-" in os.getcwd():\n        raise ConnectionRefusedError("[Errno 111] Connection refused")\n    assert add(2, 2) == 4\n' > "$R/tests/test_add.py"
commit env
run; want "environment-only base failures" blocked 3
printf '%s' "$(f detail)" | grep -q "environment" && ok || bad "env detail: $(f detail)"
clean_tree "env"

# ---------- (i) --link: dependency dirs, refused when they reach the branch's code ----------------
newrepo; fixadd
printf 'from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n' > "$R/tests/test_add.py"
commit fix
mkdir -p "$R/deps/lib"; printf 'x\n' > "$R/deps/lib/plain.txt"
printf 'deps/\n.venv/\n' >> "$R/.git/info/exclude"
run --link deps; want "safe link" proven 0
eq "safe link" linked '["deps"]'
mkdir -p "$R/.venv/lib/python3.99/site-packages"
printf '%s\n' "$R" > "$R/.venv/lib/python3.99/site-packages/_app.pth"
run --link .venv; want "editable install refused" blocked 3
printf '%s' "$(f detail)" | grep -q "editable install" && ok || bad "pth detail: $(f detail)"
clean_tree "pth refused"
rm -rf "$R/.venv"; ln -s ../../calc.py "$R/deps/lib/calc_link.py"
run --link deps; want "symlink into the branch refused" blocked 3
clean_tree "symlink refused"
run --link ../outside; [ "$RC" = 2 ] && ok || bad "--link outside the checkout: exit $RC (want 2)"
run --link nope; want "missing link source" blocked 3

# ---------- (j) absolute paths in the report are normalized between the two checkouts ------------
newrepo; fixadd
printf 'from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n' > "$R/tests/test_add.py"
commit fix
OUT=$(MINIRUN_ABS=1 python3 "$FWF" --config "$CFG/stack.config.json" --cwd "$R" 2>/dev/null); RC=$?
want "absolute report paths" proven 0
printf '%s' "$OUT" | grep -q "$R" && bad "a checkout path leaked into the specs" || ok

# ---------- (j2) working_dir: a project whose tests run from a subfolder ---------------------------
CFG2="$TMP/cfg2/.claude/loops"; mkdir -p "$CFG2"
python3 - "$CFG2" "$R" <<'PY'
import json, sys
cfg, repo = sys.argv[1], sys.argv[2]
json.dump({"test_path_regex": "(^|/)tests?/", "shared_core_globs": [],
           "projects": [{"name": "pkg", "path_globs": ["pkg/**"], "unit_test": "python3 ../minirun.py",
                         "working_dir": "pkg", "test_report": {"format": "junit", "glob": "pkg/test-results/*.xml"}}]},
          open(cfg + "/conventions.json", "w"))
json.dump({"project": {"name": "fixture", "default_branch": "main"}, "app": {"repo_dir": repo},
           "stack": {"conventions_file": cfg + "/conventions.json", "unit_test_command": None}},
          open(cfg + "/stack.config.json", "w"))
PY
newrepo
( cd "$R" && git checkout -q main && mkdir -p pkg/tests && git mv calc.py pkg/calc.py && printf 'pkg/test-results/\n' >> .gitignore \
  && git add -A && git commit -qm "move to pkg" && git checkout -qb fix/PROJ-2 )
printf 'def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n' > "$R/pkg/calc.py"
printf 'from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n' > "$R/pkg/tests/test_add.py"
commit "fix in pkg"
OUT=$(python3 "$FWF" --config "$CFG2/stack.config.json" --cwd "$R" 2>"$TMP/err"); RC=$?
want "working_dir" proven 0
[ "$(bucket test_add)" = "fails-on-base True" ] && ok || bad "working_dir test_add bucket: $(bucket test_add)"
clean_tree "working_dir"
for wd in ../elsewhere /abs newdir; do
  python3 - "$CFG2/conventions.json" "$TMP/cfgwd.json" "$wd" <<'PY'
import json, sys
c = json.load(open(sys.argv[1])); c["projects"][0]["working_dir"] = sys.argv[3]; json.dump(c, open(sys.argv[2], "w"))
PY
  OUT=$(LOOPS_CFG__STACK__CONVENTIONS_FILE="$TMP/cfgwd.json" python3 "$FWF" --config "$CFG2/stack.config.json" --cwd "$R" 2>/dev/null); RC=$?
  want "working_dir $wd" blocked 3
done
clean_tree "working_dir refused"

# ---------- (k) usage errors --------------------------------------------------------------------
OUT=$(LOOPS_CFG__PROJECT__DEFAULT_BRANCH=null python3 "$FWF" --config "$CFG/stack.config.json" --cwd "$R" 2>/dev/null); RC=$?
[ "$RC" = 2 ] && ok || bad "no base branch: exit $RC (want 2)"
OUT=$(python3 "$FWF" --config "$CFG/stack.config.json" --cwd "$TMP/cfg" 2>/dev/null); RC=$?
[ "$RC" = 2 ] && ok || bad "not a git checkout: exit $RC (want 2)"

# ---------- (l) the output is the contract's fail_without_fix field --------------------------------
for mode in proven unproven; do
  cp "$TMP/$mode.json" "$TMP/fwf.json"
  python3 - "$SAMPLE" "$TMP/fwf.json" "$TMP/reg.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); d["fail_without_fix"] = json.load(open(sys.argv[2]))
json.dump(d, open(sys.argv[3], "w"))
PY
  python3 "$VAL" "$CONTRACT" "$TMP/reg.json" >/dev/null 2>&1 && ok || bad "$mode output fails the contract: $(python3 "$VAL" "$CONTRACT" "$TMP/reg.json" | tail -5)"
done
# QA-REGRESSION-F1: a forged verdict fails validation
python3 - "$TMP/reg.json" "$TMP/forged.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); d["fail_without_fix"]["verdict"] = "proven"
json.dump(d, open(sys.argv[2], "w"))
PY
python3 "$VAL" "$CONTRACT" "$TMP/forged.json" 2>&1 | grep -q "QA-REGRESSION-F1" && ok || bad "proven with nothing failing on base validated"
python3 - "$TMP/proven.json" "$SAMPLE" "$TMP/forged4.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[2])); f = json.load(open(sys.argv[1])); f["verdict"] = "unproven"
d["fail_without_fix"] = f; json.dump(d, open(sys.argv[3], "w"))
PY
python3 "$VAL" "$CONTRACT" "$TMP/forged4.json" 2>&1 | grep -q "QA-REGRESSION-F1" && ok || bad "unproven over a test that fails on base validated"
python3 - "$TMP/reg.json" "$TMP/forged2.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); d["fail_without_fix"]["counts"]["fails_on_base"] += 3
json.dump(d, open(sys.argv[2], "w"))
PY
python3 "$VAL" "$CONTRACT" "$TMP/forged2.json" 2>&1 | grep -q "QA-REGRESSION-F1" && ok || bad "counts that disagree with the tests validated"
python3 - "$TMP/reg.json" "$TMP/forged3.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); d["fail_without_fix"]["verdict"] = "great"
json.dump(d, open(sys.argv[2], "w"))
PY
python3 "$VAL" "$CONTRACT" "$TMP/forged3.json" >/dev/null 2>&1 && bad "an off-enum verdict validated" || ok

# ---------- (m) tripwire: no network, no push, no brain write in the script -----------------------
grep -nE 'urllib|requests|socket|http\.client|git", "push|kb\.py|"kb"' "$FWF" >/dev/null && bad "network/push/brain call in the script" || ok

echo "fail_without_fix: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
