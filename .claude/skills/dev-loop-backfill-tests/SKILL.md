---
name: dev-loop-backfill-tests
description: >-
  Recipe: backfill-tests. Adds tests to an existing Koa + Postgres codebase that has none, where
  every test has to prove it can fail. Trigger for "backfill tests", "add tests to this untested
  app", "this codebase has no tests, give it a safety net", "run backfill-tests on <repo>", or
  "continue the test backfill". Foundation first, then five stages: seam map (script), claim
  writer (model), claim triage (a person, through ask_human; the run stops and waits), test
  writer (model, tests/ only), integrity gate (script: mutants killed, five shuffled green runs,
  real boundary, outcomes only). Only backfill_gate.py moves a route's status; three failed
  rounds end in BLOCKED. THIN orchestrator: the work lives in dev-backfill-foundation, -seam-map,
  -claims and -write. Not a bug-fixing recipe: a known bug becomes a todo test of the correct
  behaviour, never a test that pins it. Works on a branch and opens a PR; never commits to main.
allowed-tools: Read, Write, Bash, Agent, Skill, ToolSearch, mcp__recipe-run__ask_human
---

# dev-loop-backfill-tests: a safety net you can trust, one route at a time

A thin orchestrator. It sequences four skills and one script, waits for a person where a person
is needed, and never writes a claim, a test or a status itself. The design, and the holes each
rule closes, is `docs/backfill-tests.md`.

The decisions are scripts, tested by `.claude/loops/tests/test_backfill_gate.sh`:

| Script | Decides | Writes |
|---|---|---|
| `scripts/backfill_gate.py` | every route status, and the one next action after a gate round | the ledger, locks, triage files, `gate/<route>/round-<n>.json` |
| `dev-backfill-foundation/scripts/foundation_check.py` | whether the app is ready for tests | `foundation.lock.json` |
| `dev-backfill-seam-map/scripts/seam_map.py` | the routes, their reach and their order | `seam-map.json` |
| `scripts/backfill_writeback.py` | what reaches the brain | a plan; the brain on `--apply` |
| `scripts/prove_toy.py` | nothing; it proves the gate on the toy app, live | a pass/fail list |

## The sequence

```
 dev-backfill-foundation ─▶ dev-backfill-seam-map ─▶ gate init ─▶ [ per batch of routes, riskiest first ]
                                                                        │
   ┌────────────────────────────────────────────────────────────────────┘
   ▼
 dev-backfill-claims (∥ per route) ─▶ gate claims ─▶ ask_human: triage ─▶ gate lock
                ▲                                         ▲                    │
                │ unclaimed survivor, stale               │ red test,          ▼
                │                                         │ green todo,   dev-backfill-write (∥ per route)
                │                                         │ waiver             │
                └───────────────── retriage ◀─────────────┴──── gate ◀────────┘
                                                                 │  ▲
                                               advance ◀─────────┤  └─ rewrite (the gaps; a round spent)
                                               blocked ◀─────────┘
 gate suite ─▶ gate check ─▶ gate report ─▶ write-back ─▶ PR
```

`APP` is the directory holding `backfill.config.json`. `EVID="<evid_root>/backfill-<project>"`
(`evidence.root` from stack.config, default `runs`); `backfill-<project>` is also the `key` for
every `ask_human` call, so questions and answers land in `$EVID`. Route state that outlives the
run (ledger, claims, triage, locks, waivers) lives in the app repo under `state_dir` and is
committed with the tests.

`G="python3 .claude/skills/dev-loop-backfill-tests/scripts/backfill_gate.py"` below.

## How a run goes

0. **Gates and branch.** `kb pause --status` (R9): set or unreadable halts before any agent is
   spawned; pass it as `--paused` to every `gate` call, with `--budget-spent`/`--budget-cap` (R5).
   Create a branch off `project.default_branch`. Nothing in this recipe commits to the default
   branch, and nothing but the foundation's one reviewed seam commit changes `src/`.
1. **Foundation.** If `<state_dir>/foundation.lock.json` is missing or `$G init` refuses it, run
   `dev-backfill-foundation`. It stops for the owner twice (the seam diff, the seed review). Its
   PR is separate from the tests' and goes first.
2. **Seam map.** `dev-backfill-seam-map`, then `$G init`. Re-running keeps every status.
3. **Claims.** Take the next `routes_per_triage_batch` `PENDING` routes in ledger order. Spawn
   one `dev-backfill-claims` agent per route **in one batch**, as `Agent` calls with fresh
   contexts. Each ends by running `$G claims`; a route whose claims are refused twice is reported
   and left `PENDING`.
4. **Triage: stop and wait.** Tell the person which files to mark
   (`<state_dir>/triage/<route>.md`, one per route, suspect claims called out), then call
   `ask_human` (`kind: blocking`, `key: backfill-<project>`): "Triage is ready for N routes:
   ... Mark every claim intended, known-bug (with what it should do) or unknown, then answer
   done." If nobody answers, stop the run there and say so. Never mark a claim, pick a default
   for the person, or go on to step 5 for an untriaged route: an unmarked claim stays `unknown`
   and produces nothing, which is the safe outcome. On the answer:
   ```bash
   $G lock --app "$APP" --route "$R" --by "<the person's name>" --answers "$EVID/answers.jsonl" --answer-id "<id of that answer>"
   ```
   A refused lock (a bad mark, a known bug with no expected behaviour) goes back to the person
   with the script's errors.
5. **Write.** For each `APPROVED` route, spawn a `dev-backfill-write` agent (fresh context, never
   the claim writer's), at most `max_parallel_writers` at once. Writers touch only their own
   route's directory, so they share the branch.
6. **Gate.** One route at a time (the ledger lock serializes it; StrykerJS workers share the test
   databases):
   ```bash
   $G gate --app "$APP" --route "$R" --evid "$EVID" --paused "$PAUSED" --budget-spent "$SPENT"
   ```
   Then act on `action`, and on nothing else:

   | action | failure_class | do |
   |---|---|---|
   | `advance` | | the route is `TESTED`; next route |
   | `rewrite` | survivors, vacuous-test, flaky, boundary-violation, structure, allowlist-violation | a fresh `dev-backfill-write` agent with `round-<n>.json`; then gate again. A round was spent |
   | `retriage` | red-test, todo-green | `$G claims` (reopens triage, keeps the other marks), then step 4 for that route with the gate's reason: the claim contradicts the code, or the todo passes |
   | `retriage` | unclaimed-survivor | `dev-backfill-claims` with the `retriage` list, then step 4. Never hand these to the test writer: a test for a line nobody approved pins whatever the code does |
   | `retriage` | waiver-pending | step 4 with `<state_dir>/triage/<route>.waivers.md`, then `$G waive --by ... --answers ... --answer-id ...`, then gate again |
   | `retriage` | stale-claims | the source moved after approval: `dev-backfill-claims` re-reads, then step 4 |
   | `retry-infra` | infra | bring the database up (`sh tests/harness/db-up.sh`) and gate once more; a second infra result escalates |
   | `blocked` | | the route is `BLOCKED`; leave its files, go on. Only a person reopens it (`$G reset --by`) |
   | `escalate`, `stop-budget`, `halt-paused` | | no more agents; go to step 8 in dry run and report |

   A writer that hands a claim back itself (its test of an intended claim is red) is the same as
   `red-test`: re-triage, no gate round.
7. **Before the PR.**
   ```bash
   $G suite --app "$APP" --evid "$EVID"     # every TESTED route together, shuffled: a leak between routes fails here
   $G check --app "$APP" --evid "$EVID"     # every status backed by its evidence
   $G report --app "$APP" --out "$EVID/report.md"
   ```
   A failing `suite` or `check` holds the PR. Do not edit the ledger to make `check` pass; find
   what moved.
8. **Write back.** `scripts/backfill_writeback.py --app "$APP" --project "$PROJECT"` plans;
   `--apply` only when the run may write to the brain. Known bugs a person marked and loop-health
   metrics, nothing else.
9. **PR.** Commit the tests and `state_dir` on the branch and open the PR through `infra-ship`
   (R9, the R6 scan, the branch guard). The body carries `report.md` verbatim: the counts beside
   each status, every BLOCKED route with its reason, every known bug with the expected behaviour.

## The run report

Lead with what needs a person: routes waiting on triage, routes `BLOCKED` and why, waivers
pending, known bugs found (they are not fixed here; each has a todo test). Then routes `TESTED`
this run with rounds taken, and what was not attempted. Say `TESTED` only of a route the ledger
says is `TESTED`, and print its unknown count beside it.

## Stop conditions

- Triage unanswered: stop and wait. This is the normal end of a session.
- Three rounds on a route: the gate marks it `BLOCKED`; the run goes on to the next route.
- Two infra results in a row, `escalate`, R5, R9: stop.
- No `PENDING` or `APPROVED` routes left: finish with steps 7 to 9.

## Key principles

1. **Thin.** Sequence and wait; the skills do the work, the gate script decides.
2. **Only the gate moves status.** No agent edits the ledger, and `check` would show it.
3. **A person approves behaviour; a script proves tests.** Neither job is a model's.
4. **Classify before adapting.** Each failure class has one destination. A survivor nobody
   approved goes to a person, never to the test writer.
5. **A producer never grades itself.** Claim writer, test writer and gate are three parties; the
   writers are fresh `Agent` spawns.
6. **Coverage is the map, never the target.** No number in this recipe is a coverage threshold.
