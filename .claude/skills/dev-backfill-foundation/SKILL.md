---
name: dev-backfill-foundation
description: >-
  The prerequisite stage of the test backfill: make an untested Koa + Postgres app testable
  before any test exists. Trigger for "set up the test foundation", "get this app ready for
  tests", "we have a schema dump, set up the test database", "make the app boot without
  listening", "add the test harness", or when dev-loop-backfill-tests finds no signed
  foundation. Builds a schema baseline from a schema-only pg_dump, seeds for lookup tables a
  person names (scanned for secrets and personal data, never customer, order or account rows),
  per-test factories, a throwaway Postgres in Docker with every test in a rolled-back
  transaction, and an app that builds without a port with fakes only at the network edge.
  foundation_check.py proves it and records the sign-off. Does NOT write route tests or claims.
allowed-tools: Read, Glob, Grep, Write, Edit, Bash, mcp__recipe-run__ask_human
---

# dev-backfill-foundation: make the app testable, and change as little as possible doing it

Everything later in the backfill rests on five things being true: the test database has the real
schema and no real people in it; each test starts from the same state; the app can be called
without a port; nothing leaves the process except through a fake someone declared; and the code
that enforces all this is not something a test writer can soften. This stage builds them and
proves them. It is also the only stage allowed to touch `src/`, which is untested code, so that
change is kept small, reviewed by a person, and made once.

## What this block does NOT do (atomic boundary)

No route tests, no claims, no bug fixes, no refactors beyond the seams below. It never connects to
a database that holds real data: the schema and any seed rows are files a person supplies.

## Success criteria and failure categories (declared first)

- **Ready:** `foundation_check.py --app "$APP" --boot` exits 0, a canary scenario passes against
  the Docker database, and a person has signed (`--sign --by`).
- **Findings (exit 1):** each line names the file and the problem (row data in the schema, a seed
  for a table off the allowlist, a value shaped like a key or an email, a port open beyond
  loopback, an edited generic harness file, an app that listens when built). Fix the cause.
  Never edit a finding away by loosening the scan.
- **Needs the owner:** no schema dump, no list of lookup tables, a seed value the scan flags that
  might be legitimate, or the seam change to `src/`. Ask with `ask_human` (blocking) and stop.

## Inputs (from the owner; ask, do not derive)

- A schema-only dump of a reference database: `pg_dump --schema-only --no-owner --no-privileges`.
  No data. Note the server's major version (the dump's header has it; ask if it does not); the
  Docker image is pinned to it.
- The names of the lookup tables, and a data-only dump of those tables alone. A lookup table is
  one a person says is one. Nothing is inferred to be reference data from its name or size.
- Which outside services the app calls (mail, search, tax, payment, ...).

## What to build

Look at what is already there first; build only what is missing, and skip the seam approval when
`src/` needs no change.

Copy `assets/` into the app and adapt only what is marked as the app's:

| Piece | From | Yours to adapt |
|---|---|---|
| `backfill.config.json` | `assets/backfill.config.example.json` | all of it: entry, edges and their risk weights, database files, lookup allowlist |
| `docker-compose.yml` | `assets/docker-compose.yml` | the image tag (match the reference server) and the port |
| `tests/harness/{index,guard,txpool}.js`, `db-up.sh` | `assets/harness/` | nothing; the check compares them to the kit's copies |
| `tests/harness/adapter.js` | `assets/harness/adapter.js` | how to build this app; each edge call and its default answer |
| `tests/harness/factories.js` | `assets/harness/factories.js` | one factory per entity tests need: customers, orders, accounts |
| `db/schema.sql`, `db/seeds/*.sql` | the owner's dumps | file layout only |

Dev dependencies: `@stryker-mutator/core`, `@stryker-mutator/tap-runner`, `light-my-request`.

**The seams in `src/`.** The harness needs three things from the app, and an untested app usually
lacks them:

1. A function that builds the app and returns it without listening (`createApp`), with the
   `listen` call moved to a file tests never load.
2. The database handle passed in, not created at import. The harness passes a one-client pool
   whose `BEGIN` and `COMMIT` become savepoints, so the app's own transactions work inside the
   test's and roll back with it.
3. Each outside-service client passed in or replaceable at one declared module. That module is
   the network edge; it is listed in `edge_modules`, faked in tests and never mutated.

Make the smallest diff that gives those three and nothing else: move lines, add parameters, keep
behaviour. No renames, no cleanup, no fixes, even obvious ones (a bug you notice goes in your
report for the claim stage). Put it in its own commit, show the diff to the owner through
`ask_human` (blocking; "approve the seam diff?"), and do not proceed without a yes. This is the
one unreviewed-by-tests change the recipe makes to production code, which is why a person reads it.

**A seed the owner asks for that is not a lookup table** (sample customers "so the tests have
something") is refused with the reason: tests get those rows from factories. Ask before deleting
the file; never list it, and never add its table to the allowlist. Every `.sql` file beside the
seeds must be listed or removed, so nothing is committed unscanned.

**Factories** make fake rows per test with obviously fake values (`@example.test` emails). They
never copy a real row. **Seeds** hold lookup rows only; a factory never writes to a lookup table.

## Prove it

```bash
npm install && sh tests/harness/db-up.sh
python3 .claude/skills/dev-backfill-foundation/scripts/foundation_check.py --app "$APP" --boot
```

If a database already answers on the port, use it; `db-up.sh` started from a second directory
would try to start another on the same port.

Then write one throwaway scenario that calls a route that writes and calls an outside service, and run it, to see the database, the
transaction and the guard work together; delete it afterwards (route tests come from claims).
If it fails with `backfill guard: outbound connection ...`, an edge is missing from `adapter.js`.

When the check is clean, show the owner the seed files and the findings list (empty) and ask them
to confirm the review with `ask_human`. Sign with their name and that answer:

```bash
python3 .claude/skills/dev-backfill-foundation/scripts/foundation_check.py --app "$APP" --boot \
  --sign --by "<their name>" --answers "$EVID/answers.jsonl" --answer-id "<id>"
```

Outside a recipe run there is no answers file: sign with `--no-answer-evidence`, which records
that. The lock records the hash of the schema and every seed. If one changes, `backfill_gate.py init`
refuses until it is reviewed and signed again.

## Limits to say out loud

- **Rollback hides commit-time behaviour.** Deferred constraints, `LISTEN/NOTIFY`, a read on a
  second connection. A route that depends on one cannot be tested this way; it is blocked with
  the reason `needs-commit-semantics` (`backfill_gate.py block`), not given a test that lies.
- **The scan is a net, not a proof.** It catches key-shaped and person-shaped values. The
  allowlist and the owner's read are what keep real data out.
- **The foundation's files look risky to the ship gate on purpose.** A schema file, a compose
  file and test config sit near the R6 denylist (migrations, env, infra). The foundation PR goes
  through the forced human gate; do not rename files to slip past it.

## Key principles

1. **No real people in the test database.** Schema from a dump, lookups from an allowlist,
   everything else from a factory.
2. **One small, reviewed change to `src/`.** Then never again in this recipe.
3. **The harness is the judge's.** Generic files stay byte-identical to the kit's.
4. **Signed by a person.** The scan finds; a person decides.
