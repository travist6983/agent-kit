---
name: dev-codebase-deep-review
description: >-
  Audit a WHOLE repository or module, not a diff: what the system is, where it will hurt you, cited
  evidence per finding, what was and was not read, and what to fix first. Trigger for "deep review
  this repo", "audit the codebase", "we're taking this over, how bad is it", "health check before
  launch", "security review of the whole API", "biggest risks in this code", "due diligence on this
  repo". Read only: inventory, system map, risk-tiered reading (auth, money, personal data, input
  parsing, migrations first), sweeps, an independent knock-down of every critical and high, then a
  report plus findings.json that check_review.py proves against the repo. For a PR or diff use
  dev-code-review or the built-in code-review; to learn a repo, dev-loop-onboard. Does NOT fix,
  commit, or open tickets unless asked.
allowed-tools: Read, Glob, Grep, Bash, Agent, Write, Edit
---

# dev-codebase-deep-review: audit a codebase you cannot hold in your head

A diff fits in one context. A codebase does not, and three things follow:

1. **Coverage is a claim you have to earn.** A review that quietly skips half the code and still
   says "the codebase" is worse than none, because the reader trusts it. Track what you read and at
   what depth, and publish it.
2. **Depth follows risk.** Spend reading where a bug costs the most: authentication, authorization,
   money, personal data, anything that parses outside input, anything that writes or migrates data.
   Presentational code gets sampled.
3. **Patterns beat instances.** The same flaw 40 times is one finding with a count and three
   representative locations. The reader needs the habit, not the list.

## What this block does NOT do (atomic boundary)

It does not fix, reformat, commit or "quickly fix" anything in the target repo: fixes come after the
reader has seen the report and picked finding ids, as their own task (`dev-fix` in a loop, or plain
work). It does not review a diff (`dev-code-review`), build a map for agents to work from
(`dev-loop-onboard`), or open tickets unless the person asks.

## Success criteria and failure categories (declared first)

**Done** means all of these, and `check_review.py` exits 0:
- `findings.json` validates against `contracts/dev-codebase-deep-review.json` (written through
  `contracts/emit.py`, so an invalid one never lands).
- Every cite resolves at the reviewed commit, with a symbol from the cited lines.
- Every critical and high finding survived an independent knock-down (`verified_by: independent`)
  and is `verified` or `likely`, never `suspected`.
- The report has every template section, names exactly the ids in findings.json, and copies no
  secret value.
- The coverage ledger says, for every area, the tier and the depth actually reached; a tier 1 area
  not read in full says why.

**Failure classes** (each changes what you do next, never a blind retry):

| Class | What happened | What changes |
|---|---|---|
| `no-repo` | No checkout found (no `app.repo_dir`, no path given, not in cwd) | Ask where the code is; nothing else runs. |
| `scope-too-large` | Tier 1 + tier 2 will not fit one careful pass | Split by module across `Agent` readers; if that still does not fit, narrow tier 2, say so in the ledger, and suggest per-module runs. Never trade tier 1 depth for breadth. |
| `cite-drift` | check_review.py reports `bad-line` / `symbol-absent` | Re-open the file and correct the cite. A finding whose code is not where you said is not yet a finding. |
| `unverifiable` | The knock-down could not confirm a critical or high | Downgrade severity or confidence, or move it to Open Questions. Never ship it as verified. |
| `secret-leak` | A credential value reached the report or notes | Remove it everywhere it landed, then re-run the check. The finding keeps file, line and type. |
| `tool-unavailable` | Tests, linter, type checker or audit tool cannot run without installing or touching real data | Record it in `not_run` with the reason; grade the affected dimension provisional. Do not install. |

## Inputs and outputs

- **Repo:** the path given, else `app.repo_dir` of the active project (read through
  `lib.adapters.config`, which resolves `$AGENT_KIT_OVERLAY/projects/$AGENT_KIT_PROJECT/stack.config.json`),
  else the current directory if it is a checkout. Read only, always.
- **Scope and focus:** from the request, e.g. `shopfront-api/src/admin security`. Default: whole repo,
  every dimension.
- **Project brief (optional):** `$AGENT_KIT_OVERLAY/projects/<project>/deep-review.md`. The owner's
  standing context for this repo: why it is being reviewed, which parts are sensitive, known
  incidents, files people fear, things already known and accepted. Read it in phase 0; it outranks
  your inference about emphasis, never the evidence.
- **House rules:** `stack.repo_guidelines_file` and `stack.conventions_file`, so findings judge the
  code against the team's own standards and flag where docs and code disagree.
- **Run directory:** `<evidence.root>/deep-review/<project>/<YYYY-MM-DD>/` (`evidence.root` from
  stack.config, default `runs/`), never inside the target repo:
  - `notes.md`: working notes, appended as you go (inventory, map, plan, coverage, raw leads)
  - `findings.json`: the machine half, contract `dev-codebase-deep-review.json`
  - `codebase-review-<YYYY-MM-DD>.md`: the report, from `assets/report-template.md`
  - `check.json`, and `writeback-plan.json` when the brain step runs

Create the run directory and `notes.md` before reading anything. Long reviews outlive the context
window; the notes are what let you finish accurately, and what a resumed session reads first.

## Ground rules

- **Read only on the target.** Listing, searching, `git log`/`show`/`blame`, and already-installed
  local tooling (test runner, linter, type checker, an audit tool in offline mode) are fine. Do not
  install packages, run migrations, start services that touch real data, or call any production or
  staging system without asking.
- **Never print a secret.** Report file, line and type ("ERP API client secret"), and say
  it needs rotating. Not in notes, report, chat, or a subagent prompt. Mark the finding `secret: true`
  so the checker can prove the value did not leak.
- **Every finding carries evidence:** path, line, the triggering condition, why it matters. Re-open
  the file before writing the finding; recalled line numbers drift.
- **Do not pad.** No finding beats a speculative one. Style nits belong only as a pattern.

## The review

Set up a task list with these phases so progress is visible.

### 0. Frame
From the README, docs, the guidelines file and the project brief, work out what the system does and
who uses it, what data it holds (personal data, payments, credentials, anything regulated), how it is
deployed, and why this review is happening. The reason sets the emphasis: a takeover asks "can a new
team run, change and deploy this safely"; a pre-launch asks about security and failure modes. Ask
only what you cannot infer, in one batch, and proceed on a stated assumption if nobody answers.

Then check the brain before re-exploring: `kb search lessons "<repo> architecture auth data" --k 10`
returns this project's verified codebase lessons (from onboarding and earlier deep reviews), and an
onboarding map at `<evidence.root>/onboard/<project>/map.json` gives verified areas and owners. Use
what they cover; note what they got wrong.

### 1. Inventory
Count before you read. Start with the onboarding survey, which is deterministic and already knows
how to skip vendored and generated code:

```bash
python3 .claude/skills/dev-onboard-survey/scripts/survey.py --repo "$REPO" --project "$PROJECT" \
  --out "$RUN/survey.json"
```

It gives languages by lines, manifests, declared commands with their lines, entry points, tests,
docs, churn hotspots and a first cut of areas. Add what it does not: runtime and framework versions
(`.nvmrc`, `engines`, `TargetFramework`, `requires-python`), the data layer (schemas, migrations,
ORMs, raw query locations), config and env handling (example env files, tracked config files), CI/CD
and infra files, last commit per area and contributors per area (`git shortlog -sn -- <dir>`), and
the TODO/FIXME/HACK count. Record what you excluded.

### 2. Map
Write a short system map into the notes: components and how they talk, data stores and what lives in
each, external services, the authentication and authorization model (where identity is established,
where permissions are checked), every trust boundary where untrusted input enters (HTTP, uploads,
webhooks, queues, imports, inbound SMS/email, admin tools), and where secrets and config are loaded.

Then trace two or three critical flows end to end through the code: sign-in, the main write path,
and whatever moves money or personal data. Tracing real flows finds more than reading in directory order.

### 3. Rank and plan
Sort areas into tiers and write the plan into the notes before deep reading.

| Tier | Depth | What belongs here |
|---|---|---|
| 1 | Every line | Auth, sessions, permission checks, payments and money math, personal data, input parsing and deserialization, upload and download, query construction, crypto, admin functions, public API handlers, webhook receivers, migrations, and any file that is both high-churn and complex |
| 2 | Key functions, skim the rest | Core business logic, data access, shared utilities, background jobs, integration clients |
| 3 | Sample | Presentational UI, tests, scripts, static config, docs |

The project brief and the person's words can move an area up a tier ("this handles card data").
Nothing moves one down below what its content demands.

### 4. Deep passes
Read by tier against the eight dimensions in `references/dimensions.md` (security, data integrity,
correctness, performance, reliability, dependencies, testing, maintainability).

**Fan out when it will not fit.** If tier 1 plus tier 2 is more than one careful pass, give each
module to a reader: an `Agent` spawn in a fresh context with the module's paths, the system map from
the notes, the dimension list, the tier plan for its files, and the finding shape (title, severity,
confidence, category, cites with path, line and a symbol from the line, what, why, fix). Each reader
returns raw findings plus its own coverage (files read, depth) and writes nothing to the target.
Spawn independent readers in one message. A reader that returns nothing is a coverage gap you record,
never a clean area.

Run the tests, linter and type checker if they run without installing or touching shared data (the
repo's declared commands from the survey). Record pass/fail and duration, or `not_run` with why.
Tools write caches into the tree (`__pycache__`, `.pytest_cache`, `.mypy_cache`, `.eslintcache`,
`bin/obj`), which breaks read only: run them with the caches pointed away
(`PYTHONDONTWRITEBYTECODE=1`, `pytest -p no:cacheprovider`, `mypy --cache-dir "$RUN/.mypy"`) and
end with `git -C "$REPO" status --porcelain` empty. If something still landed, remove only what
the tool created and say so in the notes.

### 5. Sweeps
Search the whole repo for the known-bad patterns in `references/sweeps.md`, adapted to the stack, so
tier 3 still gets checked for the worst mistakes. Run the secret searches so they print locations,
not lines (`git grep -n -E '<pattern>' | cut -d: -f1,2`), and classify a hit by the name on its line
(`grep -noE '[A-Za-z_]*(secret|key|token|passw)[A-Za-z_]*' <file>`), not by printing the line: a
value echoed into tool output has already left the repo. A hit is a lead: open it and confirm before it goes
anywhere near the report. Many confirmed hits of one kind become one pattern finding.

### 6. Verify (a producer never grades its own work)
Before writing the report, hand every critical and high finding to an independent checker: one fresh
`Agent` spawn per batch (or per finding when they span unrelated code), given only the finding's
claim and cites, not your reasoning, and asked to knock it down: re-open the code as it is now,
trace back to an entry point (can untrusted input or a real user reach it), look for the control you
missed (middleware, a framework default, ORM parameterization, an upstream validator, a
`[Authorize]` fallback policy), and say what would have to be true for it to be a non-issue.

Tag each survivor: **verified** (traced end to end, or reproduced safely against nothing live),
**likely** (one link unconfirmed), **suspected** (worth a human look). Set `verified_by: independent`
on what went through the checker. A critical or high that comes back suspected is downgraded or moved
to Open Questions. Never test an exploit against anything live.

Severity is impact times reachability:

| Level | Meaning |
|---|---|
| critical | Exploitable now, or actively losing or corrupting data. Fix before anything else ships. |
| high | Serious flaw needing a specific condition or some access. Fix this sprint. |
| medium | Real problem with limited blast radius, or a strong contributor to future incidents. Schedule it. |
| low | Fix when nearby. Roll up into patterns where possible. |

A dramatic bug in dead code is low. A dull bug on the login path may be critical.

### 7. Write, then prove
Write `findings.json` through the contract emitter, then the report from `assets/report-template.md`:

```bash
python3 contracts/emit.py --contract contracts/dev-codebase-deep-review.json \
  --out "$RUN/findings.json" --from-json "$RUN/findings.draft.json"
python3 .claude/skills/dev-codebase-deep-review/scripts/check_review.py --repo "$REPO" \
  --findings "$RUN/findings.json" --report "$RUN/codebase-review-$DATE.md" --notes "$RUN/notes.md" \
  | tee "$RUN/check.json"
```

Fix every error the checker names (each names the finding id) and re-run until it exits 0. Treat
warnings as questions you answer in the report. Grade honestly: a scorecard of straight Bs tells the
reader nothing, and a dimension graded from sampled code is marked provisional.

### 8. Leave the brain smarter
Plan the write-back; it is a dry run by default:

```bash
python3 .claude/skills/dev-codebase-deep-review/scripts/writeback.py --repo "$REPO" \
  --findings "$RUN/findings.json" --report "$RUN/codebase-review-$DATE.md" --notes "$RUN/notes.md" \
  --project "$PROJECT" --out "$RUN/writeback-plan.json"
```

Only verified systemic patterns become `codebase` lessons (the habit a later fixer or reviewer must
know before touching that code), plus finding-count and tier 1 coverage metrics. Single findings stay
in findings.json: they get fixed and go stale. Add `--apply` when the person asked for the write-back
or the run is part of a loop that authorizes it; otherwise show the plan and say how to apply it.

## In chat

Give the bottom line, the top five findings (id, title, severity, confidence, location), what was
not covered, and the report path. Do not paste the report.

## If asked for tickets

Check first whether a finding is already known: `python3 lib/adapters/cli.py issue_tracker search
query="<title words>"`, and record the key in `known_issue`. Offer tickets for critical and high
findings; create them only when the person says so, through `issue_tracker create_ticket`, one per
finding id, with the finding's what/why/fix and cites (never a secret value). Source control
connected through `vcs_host` can add open PRs, CI status and branch protection to the reliability
dimension; read only.

## Key principles

- **Coverage is published, not implied.** The ledger is part of the finding set.
- **Risk sets the reading order.** Tier 1 depth is never traded for breadth.
- **A lead is not a finding** until the file is open and the path to it is traced.
- **The author does not verify the author.** Critical and high go through a fresh context.
- **Read only.** The report is the deliverable; fixes are a separate, chosen task.
