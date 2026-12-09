---
name: qa-suite-triage
description: >-
  Classify every red test of a spec-suite run (suite-run.json) as environment, flaky, test_bug,
  app_bug or blocked, in that order, and write triage.json: evidence from the failure screenshot
  read FIRST, the page snapshot and the error, the brain rows that informed the call, a fix
  hypothesis for a test bug, a ticket draft for an app bug, and whether the healer may touch it.
  Recalls fix lessons, selectors and lessons from the brain before reading any source, so a
  failure seen before is recognised. Trigger for "triage the e2e failures", "why did these specs
  fail", "which reds are real bugs", or as the triage stage of qa-loop-e2e-suite. Low confidence
  is never healable. Does NOT run tests (qa-suite-run), edit anything (qa-suite-heal), or diagnose
  a generated case run (qa-diagnose).
allowed-tools: Bash, Read, Write, Glob, Grep
---

# qa-suite-triage: the class decides what happens next

A red e2e test is not one thing. Healing a real app bug hides it; filing a flake as a bug wastes a
person's morning; healing a flake just moves it. So every red gets exactly one class, from
evidence, before anyone changes anything. This is principle 3 of the kit: classify before adapting.

## Success criteria and failure categories (declared first)

**Done** means `triage.json` validates against `contracts/qa-suite-triage.json`
(QA-SUITE-TRIAGE-H1) and `scripts/check_triage.py` exits 0: every red test in the brief has
exactly one entry, every flaky call has flip or rate evidence, no environment pre-class became a
test or app bug, and `next_action` matches the entries.

| Class | Tell | Healable | What follows |
|---|---|---|---|
| `environment` | an environment signature (guard refused the host, DNS, connection refused, 5xx gateway, browser missing); several unrelated tests failing the same way at navigation | no | escalate; the run is not evidence |
| `flaky` | the brief's pre_class is `flaky-flipped` or `flaky-known`, or a re-run passed | no | writeback records it; quarantine at R7 |
| `test_bug` | the app looks right in the screenshot and the test is wrong about it: a locator that no longer matches (the element is visibly there under another name/role/id), a wait that ends before a slow render, data the test assumed and the page does not have | yes, if confidence is high or medium | the healer gets `fix_hypothesis` |
| `app_bug` | the app is visibly wrong against what the test (and the scenario) expects: wrong value, missing feature, error page, a step that should succeed and does not | never | a ticket draft for a person |
| `blocked` | a gate skipped work mid-test, a product question is open, an expected record is missing on a shared environment | no | named in the report |

When test_bug and app_bug both fit, it is app_bug with `confidence: low` unless the evidence
clearly shows the app is right. An expected value in an assertion is a product decision: a test
that disagrees with the page on a value, a price or a text is an app_bug until a person says the
expectation changed.

## Inputs

- `<evid>/<run_key>/triage-brief.json` from `scripts/triage_prep.py` (deterministic): per red test
  the error and signature, screenshot / trace / page-snapshot paths, the source around the failing
  line, re-run history, flake rate, a pre-class, and brain recall (fix_lessons by signature,
  app_map for the area, lessons by title; also from conventions `e2e.recall_projects`).
- The recipe re-runs `rerun_candidates` before calling you; if a candidate has no re-run yet, stop
  and say so: a flake check comes first.

## Method

1. `python3 .claude/skills/qa-suite-triage/scripts/triage_prep.py --run <evid>/<key>/suite-run.json --kb dry-run`
   (the recipe usually did this). Read the brief.
2. **Brain first.** For each red, read its `brain` block before any source. A fix_lesson with high
   similarity is your first hypothesis (cite its id in `brain_hits.fix_lessons`); an app_map
   selector for the area is the first candidate locator. Cite only rows that actually informed the
   call: `brain_hits` is how the loop measures whether it is learning.
3. **Screenshot first, then the rest.** Open the screenshot with Read (it is an image) before the
   error text, then the page snapshot (`page_snapshot`: the accessibility tree at failure), then
   the source excerpt. Set `screenshot_read: true` only if you looked at it. With no screenshot,
   say so in `evidence` and lower confidence one step.
4. Respect the pre-class: `environment` stays environment; `flaky-*` stays flaky.
5. Classify in order environment → flaky → test_bug → app_bug → blocked. Write one or two
   sentences of `evidence` that someone could check against the screenshot.
6. For a test_bug, write the smallest `fix_hypothesis` (what to change, not a diff) and set
   `healable` true only at high or medium confidence. For an app_bug, write `ticket_draft`
   `{title, body}`: what the page showed, what was expected, the test id and scenario ids, the
   screenshot path.
7. Facts about the environment worth remembering (a host shows a real captcha, a feature flag is
   off on staging) go in `env_facts`; they become proposed lessons a person blesses.
8. Set `next_action`: `heal` if anything is healable; `escalate-environment` if every red is
   environment; else `report`. Write the file with `contracts/emit.py --contract
   contracts/qa-suite-triage.json --out <evid>/<key>/triage.json --from-json -`, then run
   `scripts/check_triage.py --triage <evid>/<key>/triage.json` and fix until it exits 0.

## Stops

Never edits the target repo, never re-runs a test itself, never files a ticket (the recipe's
writeback does, through the issue_tracker adapter), never blesses a brain row. When unsure, say so
with `confidence: low`; that sends the test to a person, which is the right outcome.
