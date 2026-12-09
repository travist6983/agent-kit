---
name: qa-loop-e2e-suite
description: >-
  The e2e suite loop: run a repo's browser spec suite against its environment, re-run reds that
  might be flakes, classify every red, heal test-side breakage on a branch (proven by a re-run,
  never merged or pushed), draft tickets for real app bugs, and write what was proven back to the
  brain so the next run recognises the same failure. A thin recipe: e2e_router.py decides every
  step and cap; qa-suite-run, qa-suite-triage and qa-suite-heal do the work. Trigger for "run the
  e2e suite loop", "run the e2e tests and heal what broke", "nightly e2e run", "self-healing e2e
  run", or "run the playwright suite and learn from it". Not for one structured case
  (qa-run-case), a release's acceptance criteria (qa-loop-release-ac), or unit tests
  (qa-regression).
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, Agent
---

# qa-loop-e2e-suite: run, classify, heal, remember

```
preflight → run → [rerun → prep] → triage → heal ×≤N → writeback → report
```

A weak loop fixes this run's broken selector. A strong one recognises the same breakage next time
before reading any code, stops paging people about the same flake, and leaves a person a branch to
review instead of a pile of red. The router (`scripts/e2e_router.py`) owns order and caps; you do
one action at a time and ask it again.

## Success criteria and failure categories (declared first)

**Done** means the router answers `done` and the run directory holds `suite-run.json`,
`writeback.json` and `FINAL-REPORT.md` (plus `triage-brief.json`, `triage.json` and `heal/*.json`
when the run was red). Every artifact validates against its contract.

| Outcome | Meaning | Who acts |
|---|---|---|
| green | nothing failed outside quarantine | nobody |
| red, healed | test bugs fixed on `heal/<run_key>`, proven by re-runs | a person reviews and merges the branch |
| red, app bugs | ticket drafts filed through the issue_tracker adapter | a person |
| blocked | environment or empty run | a person; the report says what failed |
| preflight failed | brain unreachable, kill switch on, suite does not list, app down | a person; nothing ran |

## Run it

Use `$AGENT_KIT_PROJECT` (an `agent-kit run <project>` session). `S=.claude/skills`.

1. **Preflight**: `python3 $S/qa-loop-e2e-suite/scripts/e2e_router.py preflight`. Any failed
   check: stop and report it. `paused` anything but false means stop (fail closed, R9).
2. **Run key**: `KEY=$(python3 $S/qa-loop-e2e-suite/scripts/e2e_router.py new-key | jq -r .run_key)`;
   `RUN=<evidence.root>/$KEY`.
3. **Loop**: `python3 $S/qa-loop-e2e-suite/scripts/e2e_router.py next --run-dir $RUN`, do the
   action, repeat until `done`:

| action | do |
|---|---|
| `run` | `python3 $S/qa-suite-run/scripts/suite_run.py run --run-key $KEY --kb write` |
| `prep` | `python3 $S/qa-suite-triage/scripts/triage_prep.py --run $RUN/suite-run.json --kb dry-run` |
| `rerun` | `suite_run.py run --run-key $KEY --kb write --repeat <repeat> --only "<id>"` for each listed test |
| `triage` | follow `qa-suite-triage` (read screenshots first; if `problems` came back, fix them) |
| `heal` | follow `qa-suite-heal` for the named test and attempt (pass `--previous-sha` on attempt 2) |
| `writeback` | `python3 $S/qa-loop-e2e-suite/scripts/writeback.py --run-dir $RUN --apply` |
| `report` | `python3 $S/qa-loop-e2e-suite/scripts/render_report.py --run-dir $RUN` |

4. **Finish**: print the report's first lines and the heal branch, if any. With `escalate: true`,
   say what needs a person.

Triage is judgment: run it in this session or one `Agent` (model `strong`) given the brief path.
Heal attempts may run as one `Agent` per test, one at a time (the worktree is shared).

## Caps (loop-limits `e2e_suite_loop`)

`heal_max_tests` (3) tests per run, `heal_max_attempts` (2) per test, `flake_reruns` (2) repeats
per flake check. The router enforces them; never work around them. A second heal attempt must
change the fix shape (heal.py refuses a repeated diff).

## Brain

| Stage | Reads | Writes |
|---|---|---|
| run | flakiness (quarantine, rate) | flakiness, one point per executed attempt |
| prep | fix_lessons by signature, app_map by area, lessons (+ `e2e.recall_projects`) | nothing |
| writeback | flakiness (R7) | fix_lessons and app_map for healed tests, confirm for cited app_map rows, proposed project-fact lessons, quarantine at R7, metrics (`e2e_*`, including `e2e_recall_hits`) |

Every write carries the run key as its receipt ticket: `kb receipt --ticket $KEY` lists them and
`kb undo --ticket $KEY --yes` reverses a bad run. qa-dream harvests the run directory nightly.

## Safety

- The target suite's own guards (allowed hosts, payment gates, tracker blocking) stay in force:
  the loop runs the repo's command and never edits those files (heal's `protected_globs`).
- Tests tagged re-run unsafe run once per run, never again inside it.
- Nothing is merged, pushed or filed outside the configured adapters. The heal branch is for a
  person.
- R9: preflight reads the kill switch and stops unless it reads `paused: false`.
