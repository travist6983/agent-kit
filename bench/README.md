# bench: does a kit change keep quality while cutting cost?

`scripts/bench` runs one benchmark task, finds every Claude Code session the run made, prices
its tokens, and appends one row to a results sheet. You grade the row afterwards. Compare the
full kit (A), bare Claude Code (B) and the kit with one piece cut (C) on the same tasks.

Results live outside the repo, in `$AGENT_KIT_BENCH_DIR` or `~/.agent-kit-bench`
(`results.csv`, `runs/<run_id>/`, and your `tasks.json` with its prompts). Real task text stays
there, not in this public repo.

## Where Claude Code puts the logs

`agent-kit run <project>` changes into the kit checkout before it starts Claude Code. So a kit
session is filed under the kit's folder, not the target repo's:

```
<config dir>/projects/<kit path with every non-letter, non-digit as "-">/<session id>.jsonl
e.g. ~/.claude/projects/-Users-you-dev-agent-kit/1f0c...e2.jsonl
```

`<config dir>` is `$CLAUDE_CONFIG_DIR` when it is set (a per-account alias such as
`claude-<client>` sets it to `~/.claude-<client>`), otherwise `~/.claude`. Agents a session
spawns write their own transcripts beside it, and a Claude process started inside a worktree
is filed under that worktree's path. `bench where --repo <bench clone>` prints every folder that
applies on your machine. `bench finish` does not rely on folder names: it takes records written
during the run whose working directory is the kit, the repo or one of their worktrees, then adds
everything else those sessions wrote.

## Setup, once

1. Clone the target repo a second time for benchmarking and mark it:
   `touch <clone>/.git/agent-kit-bench`. `start` checks out old commits there and refuses any
   repo without that mark or with local changes.
2. For variants A and C, add a bench project to your overlay (`agent-kit init <clone>`) whose
   `app.repo_dir` is the bench clone, and give it its own brain project so runs neither read
   lessons from the real work nor write new ones into it. Wipe it between runs.
3. Point the bench project's `issue_tracker` at the `file` provider and its `vcs_host` at
   `git-local`. The kit then reads frozen tickets instead of the live tracker, where a finished
   ticket's comments and linked PR hold the answer, and nothing reaches the real tracker or host.
4. Copy `bench/tasks.example.json` to `<out>/tasks.json` with your tasks: start commit and a
   prompt per variant. Keep the answer out of the prompt and out of the frozen ticket.

A task can also list `fixtures` (files copied in at start, with what an earlier run left beside
them cleared: a frozen `<KEY>.md` ticket for the file tracker, a PR record for git-local) and
`branches` (`bench/...` names pointed at commits, for a PR review task). `{name}` in a fixture's
`to` comes from the tasks file's top-level `paths` map.

## A run

```
scripts/bench start 3 --variant A --repo ~/bench/crm --project crm-bench --effort medium
scripts/bench start 3 --variant C --cut tier-by-size --repo ~/bench/crm --project crm-bench
scripts/bench start 3 --variant B --repo ~/bench/crm
scripts/bench score <run_id> 7 --notes "missed the cross store test"
scripts/bench list
```

By default `start` runs headless (`claude -p ... --output-format json`) and finishes the row
itself. `--interactive` opens a normal session that you drive; `--no-launch` only records the
start so you can run Claude however you like. Either way, run `bench finish <run_id>` when done.
If `finish` reports more than one session and one is unrelated (another window open on the kit
during the run), rerun it with `--session <id>` for each session that belongs.

For variant C, check out the kit branch that holds the cut first; the row records the kit
commit, so each cut stays traceable.

## The numbers

- `cost_usd_est`: tokens from the session logs times `bench/prices.json`, over every session
  and spawned agent. Use this one to compare runs.
- `cost_usd_harness`: `total_cost_usd` from the headless JSON result, when there is one.
- Both are list price estimates. Under a subscription they are not a bill.
- A model missing from `prices.json` is named in the row's notes and left out of the estimate,
  never guessed. Update the table when prices change; it records the date it was taken.
- `human_touches` counts your typed messages after the first prompt.

Tests: `python3 scripts/test_bench.py` (offline, no Claude needed).
