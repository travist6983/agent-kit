---
name: dev-backfill-claims
description: >-
  Stage 2 of the test backfill: read one route's source and write what it does as plain-language
  behaviour claims, each citing the lines that implement it. Trigger for "write the claims for
  this route", "what does POST /orders actually do", "describe this route's behaviour before we
  test it", "propose a claim for these surviving mutants", or when dev-loop-backfill-tests has a
  PENDING route or the gate returns unclaimed survivors. One claim is one behaviour a caller could
  observe: a response, database rows, or a call that leaves the process. Flags what looks wrong as
  suspect and never decides it. Writes claims/<route>.json; backfill_gate.py claims checks it and
  writes the triage file. Does NOT write test code, mark a claim intended or buggy, edit src/, or
  set any status.
allowed-tools: Read, Glob, Grep, Write, Bash
---

# dev-backfill-claims: say what the route does, in words a reviewer can mark

A test written straight from untested code pins whatever the code does, bugs included. The claim
is the step in between: a sentence a person can read and mark `intended`, `known-bug` or
`unknown` without opening an editor. Your job is to make that marking easy and honest. You are not
deciding what is right; you are describing what is there, precisely enough that a wrong behaviour
is visible as a sentence.

## What this block does NOT do (atomic boundary)

No test code, no fixes, no marks, no status. You read `src/` and write one JSON file. The person
triages; `dev-backfill-write` writes tests from what they approve.

## Success criteria and failure categories (declared first)

- **Accepted:** `backfill_gate.py claims --route <id>` prints `ok: true` and the route becomes
  `CLAIMS_READY`. The script, not you, moves the status.
- **Refused (exit 1):** the errors name the claim. Fix the file and run it again. The usual
  causes: code in a statement (backticks, arrows, call syntax, operators like `===`), a cite to a file the route does not reach, a cite past the end of
  the file, a suspect claim with no reason.
- **Nothing to claim:** a route whose handler only delegates to code the seam map could not see.
  Write the claims you can cite, list the rest under `not_claimed` (a list of plain sentences), and say so.

## Inputs

- `APP`, `ROUTE` (the ledger id), and the route's entry in `<state_dir>/ledger.json`: its
  `handler` lines and its `reach`. Read those files; cite only those files.
- On a re-run after `unclaimed-survivor`: the gate result's `retriage` list. Each item is a line
  and a mutation no approved claim covers. Read the line, work out what behaviour it carries, and
  add a claim for it (new id, existing claims untouched, so their marks survive).
- The schema baseline, when a claim concerns stored rows.

## Writing a claim

```json
{ "id": "C4", "statement": "The payment service is asked to charge the account for the total; when the charge does not succeed the request is refused with 402 payment_declined and no order is stored.",
  "observable": "outbound", "cites": [{ "path": "src/routes/orders.js", "line_start": 21, "line_end": 22 }],
  "suspect": false }
```

- **One behaviour a caller could observe.** `observable` is `response`, `database` or `outbound`,
  the three things a test is allowed to assert. If a behaviour shows up in none of them (a log
  line, a private cache), it is not a claim; put it in `not_claimed`.
- **Plain language, concrete values.** Name the status code, the error code, the column, the
  boundary ("at least 1", "over 100.00"). No identifiers a reviewer would have to look up, and no
  code: the gate refuses a statement with code in it, because a claim a person cannot read is a
  claim nobody triaged.
- **Describe the code as it is.** If the comment says "100.00 or more" and the comparison says
  more than, the claim says what the comparison does. Then set `suspect: true` and put the
  mismatch in `suspect_reason`. That is how a bug reaches the person: as a true sentence about
  today, with your doubt beside it. Never write the claim as what the code should do.
- **Split at the boundary.** A rule and its edge are two claims when they could be marked
  differently. "Orders over 100.00 get ten percent off" and "an order of exactly 100.00 gets none"
  are separate, so the second can be a known bug while the first is tested.
- **Cite tightly.** The cite is what ties a surviving mutant back to a claim. Cite the lines that
  implement this behaviour and no others. A suspect claim cites only the suspect lines: mutants
  there are set aside until the bug is fixed, so a wide cite hides working code from the gate.
- **Include the failure paths.** Refusals, not-found, the error handler, what is left behind when
  a step fails half way. They are where untested code is usually wrong. If you cannot tell how a
  path is reached, claim it anyway and say so in `suspect_reason`; the person can mark it unknown.
- **Edge modules cannot be cited.** They are faked in tests and never mutated. Cite the line in
  the route that makes the call.
- **A suspect with no line of its own** (a check that is missing, steps in the wrong order) cites
  the narrowest line where it shows, and its `suspect_reason` names any other claim on that line.
  If the person marks it a known bug, mutants on that line are set aside for every claim there;
  they need to know that when they mark it.
- **How fine to cut.** Split where two parts could get different marks or need different inputs
  to see. Do not split one outcome into its fields. A long list is fine; a claim nobody can mark
  is not.
- **Shared code counts.** If the route runs shared lines (an id parser, the error middleware),
  the behaviour it gets from them is this route's claim too, cited to the shared file.

Write `<state_dir>/claims/<route>.json` with `route` and `claims` (ids `C1`, `C2`, ...), then:

```bash
python3 .claude/skills/dev-loop-backfill-tests/scripts/backfill_gate.py claims --app "$APP" --route "$ROUTE"
```

Report the count, the suspect claims with their reasons, and anything under `not_claimed`.

## Key principles

1. **A claim is for a person.** If they cannot mark it in ten seconds, rewrite it.
2. **True about today.** Suspicion goes in `suspect`, never into the statement.
3. **No code, no tests, no status.** Each is someone else's job, and the gate checks.
