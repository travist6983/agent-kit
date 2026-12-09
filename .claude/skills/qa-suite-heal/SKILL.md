---
name: qa-suite-heal
description: >-
  Fix ONE test-side failure of a spec suite (a test_bug from qa-suite-triage: a moved selector, a
  wait that ends too soon, stale test data) as the smallest diff, checked by heal_guard.py before
  anything is applied, applied in a heal worktree on its own branch, proven by re-running that
  test there, and committed on the branch only when it passes. Never merges or pushes. The guard
  refuses changed expected values, removed assertions or tests, skip/fixme/only, force clicks,
  whole-page locators, protected files and config. A test tagged re-run unsafe gets a saved patch,
  not a commit. Trigger for "heal this failing spec", "fix the selector drift in the e2e test",
  "repair this playwright test on a branch", or as the heal stage of qa-loop-e2e-suite. Does NOT
  touch product code, heal a flake or an app bug, or classify failures.
allowed-tools: Bash, Read, Write, Glob, Grep
---

# qa-suite-heal: make the test right about a correct app, on a branch

The cheapest way to turn a red test green is to stop it testing anything. That is the failure this
skill exists to prevent, so the deterministic guard runs before any change lands, the change is
proven by a real re-run, and a person still merges it.

## Success criteria and failure categories (declared first)

**Done** means one `heal/<slug>-a<n>.json` that validates against `contracts/qa-suite-heal.json`
(QA-SUITE-HEAL-V1), written by `scripts/heal.py attempt`. You never write it by hand.

| Status | Meaning | What the recipe does next |
|---|---|---|
| `healed` | guard passed, test re-ran green in the worktree, committed on `heal/<run_key>` | writeback records the fix lesson; a person reviews the branch |
| `proposed` | guard passed but the test is re-run unsafe: patch saved, change reverted | report lists the patch for a person or the next run |
| `rejected` | the guard refused the diff | one more attempt with a different shape, else a person |
| `failed` | applied, still red; change reverted | classify again, one more attempt with a different shape |

A second attempt must change the fix shape: `heal.py` refuses a diff identical to the previous one
(`--previous-sha`), and `--attempt-reason` must say what you learned from the first.

## Inputs

- The router's `heal` action: `test_id`, `attempt`, `fix_hypothesis`, `cause`, `brain_hits`, and on
  attempt 2 `previous_sha` and `previous_status`.
- `triage-brief.json` for the test: error, page snapshot, source excerpt, screenshot, and the brain
  rows (a recalled fix_lesson's `fix_shape` is the first shape to try; an app_map selector for the
  area is the first locator to try).
- Conventions `e2e.heal`: `allowed_globs`, `protected_globs`, extra forbidden and warn patterns.

## Method

1. Read the failing test file and the page snapshot. Find the element or state the test wanted in
   the snapshot. Prefer, in order: role + accessible name, label, test id, text; a CSS id or class
   only when nothing semantic exists. Prefer waiting on a visible state over a fixed sleep.
2. Write the smallest unified diff (paths relative to the repo root, `git diff` format) to a file.
   Change locators, waits, navigation and test-data setup only. Never an expected value, never an
   assertion count, never a title.
3. Optional dry check: `python3 scripts/heal_guard.py check --diff fix.patch`. Fix any violation
   by changing the approach, not by hiding it.
4. Apply and prove:
   ```bash
   python3 .claude/skills/qa-suite-heal/scripts/heal.py attempt --run-key "$KEY" \
     --test-id "<id>" --diff fix.patch --attempt 1 \
     --symptom "<error signature>" --root-cause "<why the test was wrong>" \
     --fix-shape "<the reusable shape, e.g. id selector replaced by role + accessible name>" \
     --app-map-json '[{"kind":"selector","key":"<area>_<element>","value":{"locator":"..."}}]' --kb write
   ```
   `--fix-shape` is what the next run recalls: write it for a stranger with a different test.
   `--app-map-json` only for a locator or route you confirmed in the page snapshot.
5. Report the status line. Do not retry inside this skill; the recipe decides whether there is an
   attempt 2.

## What the guard refuses (and why)

`heal_guard.py` blocks: a file outside `allowed_globs` or inside `protected_globs` (guards,
gates, config, `.env*`); a removed or changed assertion matcher (`.toHaveText('$12.00')` →
anything else); fewer assertions or tests; a changed test title; added `skip`/`fixme`/`only`/
`fail`, `expect.soft`, `force: true`, a `body`/`html`/`*` locator, or a `.catch(() => {})`.
It warns on `waitForTimeout` and `.first()`/`.nth()`: allowed, but say why in the fix shape.

## Stops

Never edits the repo's own checkout (only the worktree), never merges, pushes or opens a PR, never
commits with tool or assistant wording in the message (heal.py refuses), never heals a test the
triager did not mark healable.
