---
name: qa-suite-run
description: >-
  Run a target repo's browser spec suite (Playwright) once, from its own command, and write
  suite-run.json: every test flattened with a stable id, status, scenario ids, area, tags,
  re-run safety, error signature and attachments, with the counts taken from the runner's own
  JSON report. Writes one brain flakiness data point per executed attempt, pass or fail, and
  reads each test's quarantine and flake rate first. Also re-runs named tests (a flake check, or
  a heal's proof in its worktree) and refuses any test tagged re-run unsafe. Trigger for "run the
  e2e suite", "run the playwright tests and record them", "re-run these two specs three times",
  or as the run stage of qa-loop-e2e-suite. Zero tests or no report is blocked, never green. Does
  NOT classify failures (qa-suite-triage), fix tests (qa-suite-heal) or run unit tests
  (qa-regression).
allowed-tools: Bash, Read
---

# qa-suite-run: one honest run of a spec suite

Everything downstream (triage, heal, the brain's flake rates) trusts this artifact, so it is
deterministic and says only what the runner's own report says. All the work is in
`scripts/suite_run.py`; this skill is how to call it and what the result means.

## Success criteria and failure categories (declared first)

**Done** means `suite-run.json` exists, validates against `contracts/qa-suite-run.json`
(QA-SUITE-RUN-Z1 included: green needs at least one executed test and no failure outside
quarantine), and `flakiness_writes` equals the executed attempts when the brain is in write mode.

| Status | What happened | What the recipe does |
|---|---|---|
| `green` | every executed test passed or is quarantined | writeback, report |
| `red` | a failure or a flip outside quarantine | triage |
| `blocked-environment` | no report, the runner crashed, or a global error before tests ran | stop, report, escalate; no flakiness points for a run that never reached the tests |
| `blocked-empty` | the report shows zero executed tests | stop: a filter, a config or the suite is wrong; never green |

## Inputs

- `stack.e2e.command` in stack.config (default `npx playwright test`), run in `app.repo_dir` or
  `--cwd`. The script appends `--reporter=list,json` and `--output=<evid>/<run_key>/test-results.<tag>`,
  and points `PLAYWRIGHT_JSON_OUTPUT_NAME` into the evidence dir. The repo needs no reporter config
  and gets no run output.
- Conventions `e2e` block: `scenario_id_regex`, `area_map`, `rerun_unsafe_tags`.
- The brain (`--kb write` in a loop; `dry-run` prints the plan; `off` for offline work).

## Run it

```bash
S=.claude/skills/qa-suite-run/scripts/suite_run.py
python3 $S run --run-key "$KEY" --kb write                                    # the whole suite
python3 $S run --run-key "$KEY" --kb write --only "<id>" --only "<id>" --repeat 2  # flake check
python3 $S list                                                                # ids, tags, re-run safety
```

Exit 0 green, 1 red, 2 usage or refused re-run, 3 blocked. One JSON line on stdout; the artifact is
at `<evid>/<run_key>/suite-run.json` (full run) or `reruns/<n>.json` (re-run).

## What the fields mean

- **`id`** is `<file> > <describe…> > <title>`: the brain's flakiness key. Titles carry scenario
  ids, so a renamed test starts a new history (qa-suite-heal refuses title changes for that reason).
- **`rerun_safe: false`** marks a test carrying a re-run-unsafe tag (it creates real records, or a
  failed sign-in counts toward a lockout). `--only` refuses such a test with exit 2. Its flake rate
  builds from one data point per run, across runs.
- **`error.signature`** is the failure with numbers, timeouts, paths and hex ids taken out. Triage
  recalls fix lessons with it, so the same failure shape finds the same lesson next run.
- **`quarantined`** comes from the brain before this run's point is written. A quarantined failure
  is listed in `quarantined_failing`, reported, and does not make the run red. It is never dropped.

## Brain

Reads `kb search flakiness --spec <id>` per executed test. Writes `kb write flakiness --spec <id>
--area <area> --source qa-suite-run [--failed]` once per executed attempt (a repeat of 2 is two
points). Nothing else. The run key is the receipt ticket (`LOOP_TICKET`), so `kb receipt --ticket
<KEY>` shows exactly what the run wrote and `kb undo --ticket <KEY>` reverses it.

## Stops

- Never edits the target repo, never installs, never changes the suite's config.
- Never re-runs a re-run-unsafe test, and never adds retries to a full run.
- A run that cannot start writes `blocked-environment`; it does not invent counts.
