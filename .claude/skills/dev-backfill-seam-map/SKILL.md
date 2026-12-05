---
name: dev-backfill-seam-map
description: >-
  Stage 1 of the test backfill, with no model in it. Trigger for "map the routes", "which routes
  should we test first", "rank the routes by risk", "build the seam map", "start the backfill
  ledger", or when dev-loop-backfill-tests begins or the source has moved. seam_map.py boots the
  Koa app without a port, reads every route from the router's own table, finds each handler's
  lines, the modules it names with their import closure, the middleware every request passes
  through and the edge clients it calls, counts git churn, and ranks routes by a declared sum.
  backfill_gate.py init turns the map into the ledger with every route PENDING. Does NOT read
  code for meaning, write claims or tests, or decide what is a bug.
allowed-tools: Read, Bash
---

# dev-backfill-seam-map: list the routes before anyone reads them

An app with no tests has no map of what there is to test. Which routes exist, what each one
touches and which ones change most are facts, and a model that works them out by reading is
slower and less repeatable than a script that asks the app. So this stage is a script. On the
same commit it writes the same map, which is what lets the ledger survive a re-run.

## What this block does NOT do (atomic boundary)

It does not explain a route, judge its code or pick what to assert. It writes `seam-map.json`
and, through the gate script, the ledger. `dev-backfill-claims` reads the routes it lists.

## Success criteria and failure categories (declared first)

- **Written:** `seam-map.json` validates against `contracts/dev-backfill-seam-map.json` (the
  script writes through `contracts/emit.py`) and the ledger lists every route as `PENDING`, or
  with the status it already had.
- **Cannot boot (exit 1):** the app listens on a port when it is built, needs a live service to
  load, or exports no `createApp`. That is the foundation stage's job (`dev-backfill-foundation`).
  Say which, and stop; do not edit the app to make the map work.
- **Thin but honest:** no git history, a shallow clone or a handful of commits still writes a map; `notes` says churn is
  missing or undercounted, so the rank rests on method, edges and size.

## Procedure

```bash
EVID="$EVID_ROOT/backfill-$PROJECT"
python3 .claude/skills/dev-backfill-seam-map/scripts/seam_map.py --app "$APP" --out "$EVID/seam-map.json"
python3 .claude/skills/dev-loop-backfill-tests/scripts/backfill_gate.py init --app "$APP" --seam "$EVID/seam-map.json"
```

Run from the kit root. `$APP` is the directory holding `backfill.config.json` (edge weights are its
`edge_risk`; an edge with no weight adds 0); an evidence directory the caller gives replaces `$EVID`. `init` refuses to run until the
foundation is signed, and keeps the status of any route already in the ledger.

Then read the map before handing it on, and say three things in your reply (the map file is the
script's; do not edit it):

1. **The order.** Risk is method (3 for a route that writes) + the configured weight of each edge
   the route calls + log2(1 + commits touching its files) + log2(1 + lines reached / 50). It only
   orders the work. A route you know matters more than its rank is the owner's call to move.
2. **What is shared.** Files most routes reach, and all app-level middleware, are `shared`. A
   route is held to the shared lines its own tests run, so shared code is proved by whichever
   routes exercise it. Lines no route's tests ever run stay unproved, and the report says so. The
   `owner` the map gives a shared file matters only when the config sets `shared_mutation: "owner"`.
3. **What the map cannot see.** Reach is static: a handler that calls a module through a
   registry, an event or a queue reaches more than the map shows. A grep for dynamic `require`,
   `emit`/`on(` and lookups keyed by a variable is enough to name such a route; its claim writer
   needs to know. That grep is the only reading this stage does.

## Key principles

1. **Ask the app, do not parse it.** Routes come from the router the app built.
2. **Coverage is a map.** Reach and, later, the lines tests run decide where to look. Nothing in
   this recipe treats a coverage number as a goal.
3. **No status here.** The seam map never writes a status; `init` writes `PENDING` and only that.
