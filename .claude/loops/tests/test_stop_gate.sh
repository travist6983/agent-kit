#!/usr/bin/env bash
# Regression: loop.stop_before → stop_gate.py hands the loop to a human before an outward stage, saves
# the uncommitted change as a patch (untracked files included, the sandbox's index untouched), and
# sandbox.sh teardown KEEPS a handed-off worktree until --force. Hermetic: scratch repo + LOOPS_CFG__*.
SK="$(cd "$(dirname "$0")/../../skills" && pwd)"
G="$SK/dev-loop-defect/scripts/stop_gate.py"
S="$SK/infra-worktree/scripts/sandbox.sh"
pass=0; fail=0
ok(){ pass=$((pass+1)); }
no(){ echo "  [FAIL] $1"; fail=$((fail+1)); }
j(){ python3 -c "import sys,json;d=json.load(sys.stdin);print(eval(sys.argv[1]))" "$1" 2>/dev/null; }

if ! command -v git >/dev/null 2>&1; then echo "  stop_gate: SKIP (needs git)"; exit 0; fi
ROOT="$(mktemp -d)"; APP="$ROOT/app"; mkdir -p "$APP"; trap 'rm -rf "$ROOT"' EXIT
git -C "$APP" init -q -b main
echo base > "$APP/a.txt"; git -C "$APP" add a.txt
git -C "$APP" -c user.name=t -c user.email=t@example.com -c commit.gpgsign=false -c core.hooksPath=/dev/null \
  commit -q -m init

export LOOP_SANDBOX_STATE="$ROOT/state"; mkdir -p "$LOOP_SANDBOX_STATE"
export LOOPS_CFG__APP__REPO_DIR="$APP"
export LOOPS_CFG__APP__URL="http://localhost:4000"
export LOOPS_CFG__PROJECT__NAME="example-app"
export LOOPS_CFG__PROJECT__DEFAULT_BRANCH="main"
export LOOPS_CFG__ADAPTERS__SANDBOX__PROVIDER="git-worktree"
export LOOPS_CFG__ADAPTERS__SANDBOX__CONFIG__SANDBOXES_DIR="$ROOT/sandboxes"
export LOOPS_CFG__ADAPTERS__SANDBOX__CONFIG__DB_CLONE_COMMAND=null
export LOOPS_CFG__ADAPTERS__SANDBOX__CONFIG__DB_DROP_COMMAND=null
export LOOPS_CFG__EVIDENCE__ROOT="$ROOT/runs"

gate(){ python3 "$G" --before "$1" --key PROJ-1 --sandbox-key PROJ-1-x --sandbox-dir "$DIR"; }

# 1. unset → continue everywhere
P=$(bash "$S" provision --key PROJ-1-x --type fix); DIR=$(echo "$P" | j 'd["dir"]')
[ -d "$DIR" ] && ok || no "provision gave no dir: $P"
out=$(gate dev-pre-pr); rc=$?
[ $rc -eq 0 ] && [ "$(echo "$out" | j 'd["action"]')" = continue ] && ok || no "unset stop_before → continue ($rc $out)"

# 2. a later stop does not stop an earlier stage
export LOOPS_CFG__LOOP__STOP_BEFORE="infra-ship"
out=$(gate dev-pre-pr); rc=$?
[ $rc -eq 0 ] && ok || no "stop_before=infra-ship must let dev-pre-pr run ($rc $out)"

# 3. stop_before=dev-pre-pr → handoff at dev-pre-pr, with a patch of tracked + untracked changes
export LOOPS_CFG__LOOP__STOP_BEFORE="dev-pre-pr"
echo changed > "$DIR/a.txt"; echo new > "$DIR/b.txt"
before_idx=$(git -C "$DIR" diff --cached --name-only)
out=$(gate dev-pre-pr); rc=$?
[ $rc -eq 3 ] && [ "$(echo "$out" | j 'd["action"]')" = handoff ] && ok || no "stop_before=dev-pre-pr → handoff exit 3 ($rc $out)"
PATCH="$ROOT/runs/PROJ-1/handoff.patch"
grep -q '^+changed' "$PATCH" 2>/dev/null && grep -q 'b.txt' "$PATCH" && ok || no "patch holds tracked and untracked changes"
[ -f "$ROOT/runs/PROJ-1/handoff.json" ] && [ -f "$ROOT/runs/handoffs/PROJ-1-x.json" ] && ok || no "handoff.json + marker written"
[ "$(git -C "$DIR" diff --cached --name-only)" = "$before_idx" ] && ok || no "sandbox index must be untouched"
[ "$(git -C "$DIR" rev-list --count HEAD)" = 1 ] && ok || no "no commit may be made"
( cd "$ROOT" && git -C "$APP" apply --check "$PATCH" ) && ok || no "patch applies to the base checkout"

# 4. a later stage also hands off once stopped earlier
out=$(gate infra-ship); rc=$?
[ $rc -eq 3 ] && ok || no "stop_before=dev-pre-pr must also stop infra-ship ($rc)"

# 5. unknown value fails CLOSED
export LOOPS_CFG__LOOP__STOP_BEFORE="dev-pre-rp"
out=$(gate infra-ship); rc=$?
[ $rc -eq 3 ] && echo "$out" | grep -q "failing CLOSED" && ok || no "unknown stop_before must hand off ($rc $out)"

# 6. teardown keeps a handed-off sandbox; --force removes it and clears the marker
T=$(bash "$S" teardown --key PROJ-1-x)
[ "$(echo "$T" | j 'd.get("kept")')" = True ] && [ -d "$DIR" ] && [ -f "$DIR/b.txt" ] && ok || no "teardown must keep a handed-off sandbox: $T"
T=$(bash "$S" teardown --key PROJ-1-x --force)
[ ! -d "$DIR" ] && [ ! -f "$ROOT/runs/handoffs/PROJ-1-x.json" ] && ok || no "teardown --force removes it and the marker: $T"

# 7. a bad sandbox dir → error exit 1 (never a silent continue)
DIR="$ROOT/missing"; out=$(gate dev-pre-pr); rc=$?
[ $rc -eq 1 ] && ok || no "unsavable change must exit 1 ($rc $out)"

echo "  stop_gate: $pass passed, $fail failed"
[ $fail -eq 0 ]
