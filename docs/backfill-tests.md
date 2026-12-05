# The test backfill: tests for code that has none, each one proved

`dev-loop-backfill-tests` adds tests to an existing Koa + Postgres codebase that has none. It is
not a bug-fixing recipe. Its rule is that every test has to prove it can fail, and its fear is the
ordinary way of backfilling tests: read the code, assert what it does, and so write down every bug
in the codebase as a requirement.

## The shape

```
 foundation ─▶ 1 seam map ─▶ 2 claims ─▶ 3 triage ─▶ 4 tests ─▶ 5 gate ─▶ TESTED | BLOCKED
   (once)       script        model       a person     model      script
```

| Stage | Who | Reads | Writes | May not |
|---|---|---|---|---|
| Foundation | `dev-backfill-foundation` + the owner | a schema-only dump, lookup rows the owner names | schema baseline, seeds, factories, harness, one seam commit in `src/` | hold a customer, order or account row; touch `src/` beyond the seams |
| 1 Seam map | `seam_map.py` | the booted app, git history | `seam-map.json`, then the ledger | use a model |
| 2 Claims | `dev-backfill-claims` | `src/` | `claims/<route>.json` | write test code, mark anything |
| 3 Triage | a person, through `ask_human` | the triage file | marks: `intended`, `known-bug`, `unknown` | be skipped or defaulted |
| 4 Tests | `dev-backfill-write` | the locked claims, `src/` (read only) | `tests/routes/<route>/<claim>.test.js` | change anything outside `tests/routes/**` |
| 5 Gate | `backfill_gate.py` | the tests, real runs, StrykerJS | the route's status | be a model |

## Why a claim sits between the code and the test

A model reading untested code can say what the code does. It cannot say what the code should do.
So it writes the first as a plain sentence with the lines beside it, flags what looks wrong as
`suspect`, and a person marks each sentence:

- `intended` gets a test that must pass today and kill a mutant.
- `known-bug` gets a `todo` test asserting what the person wrote under `expected`. node:test
  still runs a todo test, so the gate requires it to be **red today**. A todo that passes either
  pins the bug or cannot fail, and is refused. Mutants on a known bug's lines are set aside: the
  mutant that fixes the bug must not be killed by a test.
- `unknown` gets nothing, and its lines are left out of the gate. Every claim starts as
  `unknown`, so a claim nobody looked at produces no test.

The marks are hashed with the source files they describe and locked. Change the claims, or the
source, and the route goes back to triage.

## One claim, one file

StrykerJS's tap runner treats a file as one test. A vacuous test beside a real one in the same
file is invisible: the file gets the credit. So each claim has its own file, each file holds one
scenario, and the gate requires every file to kill at least one mutant. That is what "every test
proves it can fail" means here, mechanically.

## The gate

`backfill_gate.py gate` runs, in order, and stops at the first that fails:

| Check | Fails as | Goes to | Round spent |
|---|---|---|---|
| The lock still matches claims and source | `stale-claims` | a person (re-triage) | no |
| The harness is unedited | `harness-changed` | escalate | no |
| Only `tests/routes/**` changed | `allowlist-violation` | the writer | yes |
| One file per approved claim, none extra | `structure` | the writer | yes |
| **c, d** Each file imports only the harness; no mocks; calls the route; asserts | `boundary-violation` | the writer | yes |
| Intended tests green, todo tests red | `red-test`, `todo-green` | a person | no |
| **b** Five runs in a row, shuffled order, five time zones | `flaky` | the writer | yes |
| **a** StrykerJS, scoped to the route's reach, running the route's files | | | |
| · a file that kills nothing | `vacuous-test` | the writer | yes |
| · a survivor on an intended claim's lines | `survivors` | the writer, as file:line + mutation | yes |
| · a survivor on no claim's lines | `unclaimed-survivor` | a person, as a proposed claim | no |
| · a survivor with a waiver proposed | `waiver-pending` | a person | no |
| · more mutants than the cap | `scope-too-large` | BLOCKED | |
| Database down, StrykerJS crashed | `infra` | retry | no |

Three spent rounds and the route is `BLOCKED`. Only a named person reopens it.

**The row that matters most** is `unclaimed-survivor`. Sending every survivor to the test writer
would make the gate itself the pressure to pin unreviewed behaviour: the writer's only way to
kill a mutant on a line nobody approved is to assert whatever that line does. So a survivor is
the writer's only when an approved claim cites its line.

**Checks c and d are an import allowlist, not a search for the word "mock".** A test file may
import the harness and nothing else. The harness exposes the response, the database rows and the
calls that left the process. A test that cannot reach inside the app cannot mock it or assert on
its internals. A runtime guard backs it: a test process that opens a socket to anything but the
test database, or a port, fails.

**There is no kill-rate threshold.** Every in-scope mutant on an approved line is killed, or
carries a waiver the writer proposed and a person approved (dead code, a guard a constraint
already enforces). A threshold would be a number to tune toward; this has none.

## Status belongs to the script

`PENDING → CLAIMS_READY → APPROVED → TESTED`, or `BLOCKED`. No model writes a status. Each move
is a history entry by `gate` or `person:<name>`; the ledger carries a seal; and `check` re-derives
every status from what is on disk (the claims file the gate checked, a lock whose hash matches,
test files identical to the ones that passed). A status edited by hand fails `check` even with
the seal forged, because nothing stands behind it.

`TESTED` is narrower than it sounds, so the ledger keeps counts beside it and the report prints
them: claims, tested, todo, unknown, waived.

## The harness

Each test runs in one transaction that is rolled back. The app is handed a one-client pool whose
`BEGIN` and `COMMIT` become savepoints, so the app's own transactions work and still vanish.
Three things that would otherwise be invisible are checked on every scenario: no network beyond
the test database, every pooled client released, every transaction the app opened closed. The
last one exists because the gate found it: deleting the app's `COMMIT` changed nothing a
rollback-only harness could see.

StrykerJS workers each get their own database, cloned from a template, so a lock wait is never
counted as a kill.

## What the toy proves

`.claude/loops/tests/fixtures/backfill-toy` is a five-route order service with planted bugs
(`PLANTED.md`). `scripts/prove_toy.py` runs the real gate on it: Docker, npm, StrykerJS, nothing
replayed, with the model and the person played by fixed files so the run repeats.

1. **A weak test is caught.** Status-only and vacuous tests for `POST /orders` come back as a
   named vacuous file and survivors with file, line, mutation and claim. The strong set is TESTED.
2. **A planted bug becomes a todo test.** The discount boundary and the refund amount are todo
   tests, red today. A todo rewritten to assert the buggy value is refused.
3. **BLOCKED after three rounds.** A dead clamp in the balance route cannot be killed through
   the route. Rewrite, rewrite, blocked; reopened by a person; TESTED once the waivers are approved.

It also found two things nobody planted: the error handler leaks the database's error code, and
the harness could not see a missing commit.

## What this does not close

- **The gate cannot prove a person did the triage.** It records a name and the `ask_human` answer
  written by the pane. An agent that marks a triage file is breaking a rule, not tripping a check.
- **`intended` is only as good as the reviewer.** A rubber-stamped claim pins a bug with a proof
  of strength attached. Batches are kept small for that reason.
- **Killed mutants show the tests notice change on those lines.** They do not show the claims
  cover everything the route should do.
- **Reach is static.** A handler that reaches code through a registry, an event or a queue
  reaches more than the seam map shows.
- **Shared lines no route's tests run are never proved.** They are counted, not hidden.
- **Rollback hides commit-time behaviour** (deferred constraints, notifications, a second
  connection). Such a route is blocked with `needs-commit-semantics` by a person, not tested.
- **The import allowlist is a regex over the test file.** It stops honest mistakes; a file built
  to evade it is caught by the network guard or by review, not by the gate.
- **Koa with koa-router and node:test only.** The seam map reads that router's table.

## Numbers

`loop-limits.json` → `backfill_tests`. Three rounds and five runs are the owner's. The mutant cap,
the StrykerJS time limit, the triage batch size and the parallel writers are argued, not measured.
