---
name: dev-backfill-write
description: >-
  Stage 4 of the test backfill: write the tests for one route from its approved, locked claims.
  Trigger for "write the tests for this route", "the route is APPROVED, write its tests", "the
  gate came back rewrite, close the gaps", "kill these surviving mutants", or when
  dev-loop-backfill-tests has an APPROVED route or a gate result with gaps. One file per claim:
  an intended claim gets a test that passes today; a known bug gets a todo test that asserts the
  behaviour the reviewer wrote down and fails today. Tests call the route through the harness and
  assert only the response, database rows and outbound calls. On a later round it closes the
  exact gaps the gate names, or proposes a waiver for a mutant no test can reach. Does NOT edit
  src/, the harness, claims or the ledger, fix a bug, or pin one.
allowed-tools: Read, Glob, Grep, Write, Edit, Bash
---

# dev-backfill-write: one claim, one file, one proof

You are writing tests for code that has none, and the tests will be judged by a script that
mutates the source and checks that each of your files notices. Two things follow. A test that
merely runs the route proves nothing and will come back. And the easy way to make a mutant die,
asserting whatever the code currently returns, is the one thing this recipe exists to prevent
when no person has said that behaviour is right. So you write from the locked claims, and only
from them.

## What this block does NOT do (atomic boundary)

It does not touch `src/` (read it as much as you like), the harness, the claims, the triage or
lock files, the ledger or `package.json`. It does not fix a bug it finds and does not write a
test for behaviour no approved claim covers. It writes under `tests/routes/<route>/` and, when
needed, one waiver proposal file. The gate checks the diff.

## Success criteria and failure categories (declared first)

Success is the gate's word, not yours: `backfill_gate.py gate` returns `advance`. You may run a
file yourself to see it pass (`node --test-reporter=tap tests/routes/<route>/C1.test.js`); you do
not run the gate, and you never report a route as tested.

What comes back, and what each one asks of you:

| Gap kind | Meaning | Do |
|---|---|---|
| `survivor` | A change at `file:line` (`mutator` → `replacement`) under claim `Cn` went unnoticed. | Read the line with the replacement in mind and ask what a caller would see differ. Assert that, in `Cn`'s file. |
| `vacuous-test` | The file killed no mutant: nothing shows it can fail. | It asserts something no code change affects. Assert the claim's actual outcome. |
| `flaky` | The file gave two answers across shuffled runs; the detail has the seed, time zone and order. | Find the dependence: time, order of rows, a value shared between tests. |
| `boundary`, `missing-test`, `unclaimed-test`, `allowlist` | The file breaks a rule in the detail. | Fix the file. Delete a test no claim stands behind. Revert anything outside your directory. |

Not yours, so stop and hand back rather than spend a round (say which assertion is red and what
the code returned; do not propose new claim wording, and leave no probe files behind): a `red-test` (your test of an
intended claim fails against the code, which means the claim is wrong or the code is: a person
decides), a survivor you cannot attribute to the claim it is listed under, a missing edge fake or
factory.

## Inputs

- `APP`, `ROUTE`, and `<state_dir>/locks/<route>.lock.json`: the claims, each with its `mark`,
  its `cites`, and for a known bug the reviewer's `expected`. The lock is the spec. The claims
  file and the triage file are not: read the lock.
- `references/harness-api.md`: the whole surface a test may use. Read it first.
- On a later round: `<evid>/gate/<route>/round-<n>.json` (the caller gives the evidence
  directory), its `gaps` list. After a waiver-only round there is nothing to re-run.

## Writing the files

`tests/routes/<route>/<claim-id>.test.js` for an `intended` claim, `<claim-id>.todo.test.js`
for a `known-bug`. Nothing for `unknown`. Each file holds exactly one `scenario`.

**Intended.** Assert every observable part of the claim's sentence, with exact values:
`deepEqual` on the whole body, the stored row's columns, the outbound call's arguments. Assert the
absences too ("nothing is charged" is `h.outbound('payment')` being empty). Put the boundary in
the test: if the claim says "at least 1", try 0 and 1. That is not gold-plating; a boundary
nobody tried is the mutant that survives. One scenario may send several requests. For the
accepted side of a boundary, asserting it was not refused that way (not 400, not `bad_id`) is
enough when the rest of the outcome belongs to another claim. Assert the absences your own claim
names; another claim's outbound calls are that claim's file's job.

**Known bug.** Use `scenario.todo`. Assert the behaviour in `expected`, the reviewer's words,
never the behaviour in the statement. The test must fail today: the gate runs it and refuses a
todo that passes, because a passing todo either pins the bug or cannot fail. Do not add a second
test that asserts the buggy value "for now".

**Stay inside the claim.** If killing a mutant needs an assertion about something the claim does
not say (an exact error message, a field the sentence never mentions), that behaviour has no
approval. Leave it; the gate will send the line back to triage as an unclaimed survivor. Reading
`src/` tells you how to reach a line, not what to assert.

**A mutant no test can reach.** Dead code, a guard a database constraint already enforces, an
equivalent change (`<` to `<=` where both give the same result). A gap whose detail says the
line was never run wants an input that reaches it first; a waiver only if none can. Do not contort a test. Add it to
`<state_dir>/waivers/<route>.proposed.json`:

```json
{ "waivers": [{ "fingerprint": "<the gap's fingerprint, verbatim>", "change": "ConditionalExpression -> false",
                "reason": "balance and credit both carry a >= 0 check, so the sum is never negative" }] }
```

Those three fields are the whole entry. Create the `waivers/` directory if it is missing; this
file is the one thing outside your route's directory the gate lets you write. The reason has to
be something a person can check. They approve or refuse it; a refused one comes
back as a gap.

## Report

Per claim: the file, and for a later round which gap it closed and how. Then anything handed
back, with the reason. Never a status.

## Key principles

1. **From the lock, only.** No approved claim, no test.
2. **Never pin a bug.** Correct behaviour as a todo, or nothing.
3. **Outcomes, through the harness.** Response, rows, outbound calls.
4. **The gate decides.** You do not grade your own tests.
